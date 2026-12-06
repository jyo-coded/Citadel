"""Periodic duties. Each tick runs under a Postgres advisory lock, so with several workers only one
performs a given duty at a time."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import delete, func, select, update

from app.config import get_settings
from app.core.timeutil import db_now, ensure_aware
from app.db import sessionmaker
from app.models import AuthSession, Event, RateLimitHit, Round, StreamEvent, Team, Worker
from app.models.enums import EventStatus, RoundStatus, TeamStatus
from app.services import events as event_service
from app.services import help as help_service
from app.services import jobs
from app.services import rounds as round_service
from app.worker import queue

log = logging.getLogger("citadel.scheduler")

LOCK_TICK = 724_001
LOCK_CLEANUP = 724_002


async def tick() -> dict[str, int]:
    """One scheduler pass. Safe to call concurrently from many workers."""
    stats = {"frozen": 0, "rounds": 0, "polls": 0, "escalated": 0, "recovered": 0}
    async with sessionmaker()() as session:
        got = (await session.execute(select(func.pg_try_advisory_xact_lock(LOCK_TICK)))).scalar()
        if not got:
            return stats
        now = await db_now(session)

        # 1. automatic submission freeze at the deadline (+ grace)
        live = (
            await session.execute(
                select(Event).where(Event.status == EventStatus.LIVE.value, Event.auto_freeze.is_(True), Event.hack_ends_at.is_not(None)).with_for_update(skip_locked=True)
            )
        ).scalars().all()
        for event in live:
            deadline = ensure_aware(event.hack_ends_at) + timedelta(seconds=event.freeze_grace_seconds)  # type: ignore[operator]
            if deadline <= now:
                await event_service.transition(session, event, EventStatus.SUBMISSION_CLOSED.value, actor_id=None, automatic=True, reason="Deadline reached")
                stats["frozen"] += 1

        # 2. rounds that open/close on a schedule
        due_open = (await session.execute(select(Round).where(Round.status == RoundStatus.DRAFT.value, Round.opens_at.is_not(None), Round.opens_at <= now))).scalars().all()
        for rnd in due_open:
            event = await session.get(Event, rnd.event_id)
            try:
                async with session.begin_nested():
                    await round_service.open_round(session, event, rnd, actor_id=None)  # type: ignore[arg-type]
                stats["rounds"] += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("could not auto-open round %s: %s", rnd.id, exc)
                rnd.opens_at = None  # stop retrying every tick; organizers see it stays in draft
        due_close = (await session.execute(select(Round).where(Round.status == RoundStatus.OPEN.value, Round.closes_at.is_not(None), Round.closes_at <= now))).scalars().all()
        for rnd in due_close:
            event = await session.get(Event, rnd.event_id)
            try:
                async with session.begin_nested():
                    await round_service.close_round(session, event, rnd, actor_id=None)  # type: ignore[arg-type]
                stats["rounds"] += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("could not auto-close round %s: %s", rnd.id, exc)
                rnd.closes_at = None

        # 3. repository polling
        due = (
            await session.execute(
                select(Team)
                .join(Event, Event.id == Team.event_id)
                .where(
                    Team.repo_url.is_not(None),
                    Team.status == TeamStatus.ACTIVE.value,
                    Event.status.in_([EventStatus.REGISTRATION.value, EventStatus.LIVE.value]),
                    (Team.repo_next_poll_at.is_(None)) | (Team.repo_next_poll_at <= now),
                )
                .order_by(Team.repo_next_poll_at.nulls_first())
                .limit(400)
            )
        ).scalars().all()
        interval = get_settings().repo_poll_interval_seconds
        for team in due:
            team.repo_next_poll_at = now + timedelta(seconds=interval)
            if await jobs.enqueue(session, "repo.sync", {"team_id": str(team.id), "source": "poll"}, requires=jobs.CAP_REPO, priority=jobs.PRIO_NORMAL, unique_key=f"repo.sync:{team.id}", event_id=team.event_id):
                stats["polls"] += 1

        # 4. help requests nobody picked up
        stats["escalated"] = await help_service.escalate_stale(session)
        await session.commit()

    stats["recovered"] = await queue.recover_expired_leases()
    return stats


async def cleanup() -> None:
    settings = get_settings()
    async with sessionmaker()() as session:
        got = (await session.execute(select(func.pg_try_advisory_xact_lock(LOCK_CLEANUP)))).scalar()
        if not got:
            return
        now = await db_now(session)
        await session.execute(delete(StreamEvent).where(StreamEvent.created_at < now - timedelta(minutes=settings.stream_replay_minutes * 2)))
        await session.execute(delete(AuthSession).where(AuthSession.expires_at < now - timedelta(days=7)))
        await session.execute(delete(RateLimitHit).where(RateLimitHit.window_start < now - timedelta(days=1)))
        await session.execute(delete(Worker).where(Worker.last_heartbeat_at < now - timedelta(days=2)))
        await session.execute(update(Team).where(Team.repo_next_poll_at.is_(None), Team.repo_url.is_not(None)).values(repo_next_poll_at=now))
        await session.commit()
    await queue.purge_finished()
