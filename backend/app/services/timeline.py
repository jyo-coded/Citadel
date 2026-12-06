"""Team progress timeline. Updates automatically attach the commits pushed since the previous update,
so every claim can be checked against real diffs."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, InvalidState, RateLimited
from app.core.timeutil import db_now, ensure_aware, utcnow
from app.models import Commit, Event, Team, TimelineEntry, User
from app.models.enums import EventStatus, TimelineKind
from app.realtime.publisher import aud_staff, aud_team, publish

MIN_SECONDS_BETWEEN_UPDATES = 180


def slot_index(event: Event, at: datetime) -> int | None:
    start = ensure_aware(event.went_live_at)
    if start is None or event.timeline_interval_minutes <= 0:
        return None
    elapsed = (ensure_aware(at) - start).total_seconds()
    if elapsed < 0:
        return None
    return int(elapsed // (event.timeline_interval_minutes * 60))


def slots_expected(event: Event, until: datetime | None = None) -> int:
    start = ensure_aware(event.went_live_at)
    if start is None or event.timeline_interval_minutes <= 0:
        return 0
    end = ensure_aware(until) or ensure_aware(event.frozen_at) or utcnow()
    elapsed = max(0.0, (end - start).total_seconds())
    return max(1, math.ceil(elapsed / (event.timeline_interval_minutes * 60)))


async def post_update(session: AsyncSession, event: Event, team: Team, user: User, title: str, body: str) -> TimelineEntry:
    if event.status != EventStatus.LIVE:
        raise InvalidState("Progress updates can be posted while the event is live.")
    title = " ".join((title or "").split())
    body = (body or "").strip()
    if not 3 <= len(title) <= 140:
        raise AppError("Give the update a short title (3–140 characters).", code="invalid_update")
    if len(body) > 4000:
        raise AppError("Keep the update under 4000 characters.", code="invalid_update")
    last = (
        await session.execute(
            select(TimelineEntry)
            .where(TimelineEntry.team_id == team.id, TimelineEntry.kind == TimelineKind.UPDATE.value)
            .order_by(TimelineEntry.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    now = await db_now(session)
    if last and (now - ensure_aware(last.created_at)).total_seconds() < MIN_SECONDS_BETWEEN_UPDATES:
        raise RateLimited("Your team posted an update a moment ago. Wait a few minutes before the next one.")
    # Commits since the previous update are found by insertion order (commit ids), which is immune to
    # clock steps. Before a team's first update with commits, anything first seen after go-live counts
    # (with a two-minute tolerance for clock adjustments around the go-live moment).
    boundary_id = (
        await session.execute(
            select(func.max(Commit.id))
            .join(TimelineEntry, (TimelineEntry.team_id == Commit.team_id) & (TimelineEntry.commit_to == Commit.sha))
            .where(Commit.team_id == team.id, TimelineEntry.kind == TimelineKind.UPDATE.value)
        )
    ).scalar_one()
    stmt = select(Commit).where(Commit.team_id == team.id)
    if boundary_id is not None:
        stmt = stmt.where(Commit.id > boundary_id)
    else:
        since = (ensure_aware(event.went_live_at) or now - timedelta(days=1)) - timedelta(minutes=2)
        stmt = stmt.where(Commit.first_seen_at > since)
    commits = (await session.execute(stmt.order_by(Commit.id))).scalars().all()
    entry = TimelineEntry(
        event_id=event.id,
        team_id=team.id,
        author_id=user.id,
        kind=TimelineKind.UPDATE.value,
        title=title,
        body=body,
        slot_index=slot_index(event, now),
        commit_from=commits[0].sha if commits else None,
        commit_to=commits[-1].sha if commits else None,
        commit_count=len(commits),
        additions=sum(c.additions for c in commits),
        deletions=sum(c.deletions for c in commits),
    )
    session.add(entry)
    await session.flush()
    await publish(
        session,
        event_id=event.id,
        audiences=[aud_team(team.id), *aud_staff(event.id)],
        type="timeline.created",
        payload={"team_id": str(team.id), "entry_id": str(entry.id)},
    )
    return entry


async def timeline(session: AsyncSession, team_id: Any, limit: int = 300) -> list[TimelineEntry]:
    rows = await session.execute(
        select(TimelineEntry).where(TimelineEntry.team_id == team_id).order_by(TimelineEntry.created_at.desc()).limit(limit)
    )
    return list(rows.scalars().all())


async def slot_status(session: AsyncSession, event: Event, team: Team) -> dict[str, Any]:
    expected = slots_expected(event)
    if expected == 0:
        return {"enabled": False}
    rows = await session.execute(
        select(TimelineEntry.slot_index).where(
            TimelineEntry.team_id == team.id, TimelineEntry.kind == TimelineKind.UPDATE.value, TimelineEntry.slot_index.is_not(None)
        )
    )
    filled = sorted({r for (r,) in rows.all() if r is not None and r < expected})
    current = slot_index(event, await db_now(session))
    start = ensure_aware(event.went_live_at)
    next_due = start + timedelta(minutes=event.timeline_interval_minutes * ((current or 0) + 1)) if start else None
    return {
        "enabled": True,
        "interval_minutes": event.timeline_interval_minutes,
        "expected": expected,
        "filled": len(filled),
        "filled_slots": filled,
        "current_slot": current,
        "current_slot_filled": current in filled if current is not None else False,
        "next_slot_at": next_due,
    }


async def filled_slot_count(session: AsyncSession, event: Event, team_id: Any) -> int:
    expected = slots_expected(event)
    if not expected:
        return 0
    return (
        await session.execute(
            select(func.count(func.distinct(TimelineEntry.slot_index))).where(
                TimelineEntry.team_id == team_id,
                TimelineEntry.kind == TimelineKind.UPDATE.value,
                TimelineEntry.slot_index < expected,
            )
        )
    ).scalar_one()
