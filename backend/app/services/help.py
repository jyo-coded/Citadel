"""Help desk: call-for-help requests with quotas, cooldowns and one active request per team.

The team row is locked while a request is created, so two members pressing the button at the same
moment cannot exceed the quota; a partial unique index is the final backstop.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, Conflict, Forbidden, InvalidState, NotFound
from app.core.timeutil import db_now, ensure_aware
from app.models import Event, HelpRequest, Team, User
from app.models.enums import ACTIVE_HELP_STATUSES, EventStatus, HelpCategory, HelpStatus
from app.realtime.publisher import aud_staff, aud_team, publish
from app.services.audit import audit

CANCEL_REFUND_SECONDS = 120
HELP_OPEN_STATUSES = {EventStatus.REGISTRATION, EventStatus.LIVE, EventStatus.SUBMISSION_CLOSED}


async def status_for_team(session: AsyncSession, event: Event, team: Team) -> dict[str, Any]:
    used = (
        await session.execute(
            select(func.count()).select_from(HelpRequest).where(HelpRequest.team_id == team.id, HelpRequest.counts_against_quota.is_(True))
        )
    ).scalar_one()
    last = (
        await session.execute(
            select(func.max(HelpRequest.created_at)).where(HelpRequest.team_id == team.id, HelpRequest.counts_against_quota.is_(True))
        )
    ).scalar_one()
    active = (
        await session.execute(
            select(HelpRequest).where(HelpRequest.team_id == team.id, HelpRequest.status.in_(ACTIVE_HELP_STATUSES))
        )
    ).scalar_one_or_none()
    cooldown_until = None
    now = await db_now(session)
    if last is not None and event.help_cooldown_minutes:
        candidate = ensure_aware(last) + timedelta(minutes=event.help_cooldown_minutes)
        if candidate > now:
            cooldown_until = candidate
    return {
        "quota": event.help_quota,
        "used": used,
        "remaining": max(0, event.help_quota - used),
        "cooldown_until": cooldown_until,
        "active_id": active.id if active else None,
        "active_status": active.status if active else None,
        "enabled": event.status in HELP_OPEN_STATUSES,
    }


async def create_request(session: AsyncSession, event: Event, team: Team, user: User, category: str, message: str | None) -> HelpRequest:
    if event.status not in HELP_OPEN_STATUSES:
        raise InvalidState("The help desk is not open right now.")
    if category not in {c.value for c in HelpCategory}:
        raise AppError("Choose a help category.", code="invalid_category")
    message = (message or "").strip()[:500] or None
    locked = (await session.execute(select(Team).where(Team.id == team.id).with_for_update())).scalar_one()
    status = await status_for_team(session, event, locked)
    if status["active_id"]:
        raise Conflict("Your team already has an open help request. An organizer is on the way.", code="help_active")
    if status["remaining"] <= 0:
        raise InvalidState(f"Your team has used all {event.help_quota} help requests.", code="help_quota_exhausted")
    if status["cooldown_until"]:
        wait = int((status["cooldown_until"] - await db_now(session)).total_seconds() // 60) + 1
        raise InvalidState(f"Please wait about {wait} minute(s) before calling for help again.", code="help_cooldown")
    request = HelpRequest(event_id=event.id, team_id=team.id, created_by=user.id, category=category, message=message)
    session.add(request)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise Conflict("Your team already has an open help request.", code="help_active") from exc
    await publish(
        session,
        event_id=event.id,
        audiences=[aud_team(team.id), *aud_staff(event.id)],
        type="help.created",
        payload={"help_id": str(request.id), "team_id": str(team.id), "team_name": team.name, "desk": team.desk, "category": category},
    )
    return request


async def _load(session: AsyncSession, event: Event, help_id: uuid.UUID) -> HelpRequest:
    request = (
        await session.execute(select(HelpRequest).where(HelpRequest.id == help_id).with_for_update())
    ).scalar_one_or_none()
    if request is None or request.event_id != event.id:
        raise NotFound("Help request not found.")
    return request


async def cancel_request(session: AsyncSession, event: Event, team: Team, user: User, help_id: uuid.UUID) -> HelpRequest:
    request = await _load(session, event, help_id)
    if request.team_id != team.id:
        raise Forbidden("This request belongs to another team.")
    if request.status not in ACTIVE_HELP_STATUSES:
        raise InvalidState("This request is already closed.")
    now = await db_now(session)
    request.status = HelpStatus.CANCELLED.value
    request.resolved_at = now
    request.resolved_by = user.id
    if (now - ensure_aware(request.created_at)).total_seconds() <= CANCEL_REFUND_SECONDS:
        request.counts_against_quota = False
    await _notify(session, event, request, "help.updated")
    return request


async def claim_request(session: AsyncSession, event: Event, staff: User, help_id: uuid.UUID) -> HelpRequest:
    request = await _load(session, event, help_id)
    if request.status != HelpStatus.OPEN:
        if request.status == HelpStatus.CLAIMED and request.claimed_by == staff.id:
            return request
        raise Conflict("Someone else already took this request.", code="help_taken")
    request.status = HelpStatus.CLAIMED.value
    request.claimed_by = staff.id
    request.claimed_at = await db_now(session)
    await _notify(session, event, request, "help.updated", extra={"claimed_by_name": staff.full_name})
    return request


async def release_request(session: AsyncSession, event: Event, staff: User, help_id: uuid.UUID) -> HelpRequest:
    request = await _load(session, event, help_id)
    if request.status != HelpStatus.CLAIMED:
        raise InvalidState("Only claimed requests can be released.")
    request.status = HelpStatus.OPEN.value
    request.claimed_by = None
    request.claimed_at = None
    await _notify(session, event, request, "help.updated")
    return request


async def resolve_request(session: AsyncSession, event: Event, staff: User, help_id: uuid.UUID, note: str | None, refund: bool) -> HelpRequest:
    request = await _load(session, event, help_id)
    if request.status not in ACTIVE_HELP_STATUSES:
        raise InvalidState("This request is already closed.")
    request.status = HelpStatus.RESOLVED.value
    request.resolved_at = await db_now(session)
    request.resolved_by = staff.id
    request.resolution = (note or "").strip()[:500] or None
    if refund:
        request.counts_against_quota = False
        await audit(session, actor_id=staff.id, event_id=event.id, action="help.refund", entity_type="help", entity_id=request.id, summary="Help request refunded to the team's quota")
    if request.claimed_by is None:
        request.claimed_by = staff.id
        request.claimed_at = request.resolved_at
    await _notify(session, event, request, "help.updated")
    return request


async def _notify(session: AsyncSession, event: Event, request: HelpRequest, type_: str, extra: dict[str, Any] | None = None) -> None:
    await publish(
        session,
        event_id=event.id,
        audiences=[aud_team(request.team_id), *aud_staff(event.id)],
        type=type_,
        payload={"help_id": str(request.id), "team_id": str(request.team_id), "status": request.status, **(extra or {})},
    )


async def escalate_stale(session: AsyncSession) -> int:
    """Re-alert staff about open requests nobody has picked up (run by the scheduler)."""
    now = await db_now(session)
    rows = (
        await session.execute(
            select(HelpRequest, Event, Team)
            .join(Event, Event.id == HelpRequest.event_id)
            .join(Team, Team.id == HelpRequest.team_id)
            .where(HelpRequest.status == HelpStatus.OPEN.value, HelpRequest.escalated_at.is_(None))
        )
    ).tuples().all()
    count = 0
    for request, event, team in rows:
        if now - ensure_aware(request.created_at) >= timedelta(minutes=event.help_escalate_minutes):
            await session.execute(update(HelpRequest).where(HelpRequest.id == request.id).values(escalated_at=now))
            await publish(
                session,
                event_id=event.id,
                audiences=aud_staff(event.id),
                type="help.escalated",
                payload={"help_id": str(request.id), "team_id": str(team.id), "team_name": team.name, "desk": team.desk},
            )
            count += 1
    return count
