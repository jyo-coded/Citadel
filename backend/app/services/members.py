"""Event membership: invite links, allowlist, roles."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, Conflict, Forbidden, InvalidState, NotFound
from app.core.security import new_token
from app.core.timeutil import ensure_aware, utcnow
from app.models import (
    AllowlistEntry,
    ConflictOfInterest,
    Event,
    EventInvite,
    EventMember,
    JudgeAssignment,
    Round,
    TeamMember,
    User,
)
from app.models.enums import AssignmentStatus, EventRole, EventStatus
from app.realtime.publisher import aud_staff, publish
from app.services.audit import audit
from app.services.auth import normalize_email

JOINABLE_STATUSES = {
    EventRole.PARTICIPANT: {EventStatus.REGISTRATION, EventStatus.LIVE},
    EventRole.JUDGE: {EventStatus.DRAFT, EventStatus.REGISTRATION, EventStatus.LIVE, EventStatus.SUBMISSION_CLOSED},
    EventRole.VOLUNTEER: {EventStatus.DRAFT, EventStatus.REGISTRATION, EventStatus.LIVE, EventStatus.SUBMISSION_CLOSED},
    EventRole.ORGANIZER: {EventStatus.DRAFT, EventStatus.REGISTRATION, EventStatus.LIVE, EventStatus.SUBMISSION_CLOSED},
}


async def create_invite(
    session: AsyncSession,
    event: Event,
    *,
    role: str,
    label: str | None,
    max_uses: int | None,
    expires_at: datetime | None,
    actor_id: uuid.UUID,
) -> EventInvite:
    if role not in {r.value for r in EventRole}:
        raise AppError("Unknown role.", code="invalid_role")
    if role != EventRole.PARTICIPANT and max_uses is None:
        max_uses = 25  # elevated roles never get unlimited links
    if max_uses is not None and not 1 <= max_uses <= 10000:
        raise AppError("Max uses must be between 1 and 10000.", code="invalid_invite")
    invite = EventInvite(
        event_id=event.id,
        role=role,
        token=new_token(18),
        label=(label or "").strip()[:80] or None,
        max_uses=max_uses,
        expires_at=expires_at,
        created_by=actor_id,
    )
    session.add(invite)
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="invite.create",
        entity_type="invite",
        entity_id=None,
        summary=f"Created {role} invite link",
        data={"role": role, "max_uses": max_uses},
    )
    return invite


async def revoke_invite(session: AsyncSession, event: Event, invite_id: uuid.UUID, *, actor_id: uuid.UUID) -> None:
    invite = await session.get(EventInvite, invite_id)
    if invite is None or invite.event_id != event.id:
        raise NotFound("Invite not found.")
    invite.revoked_at = utcnow()
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="invite.revoke",
        entity_type="invite",
        entity_id=invite.id,
        summary=f"Revoked {invite.role} invite link",
    )


async def get_invite(session: AsyncSession, token: str) -> tuple[EventInvite, Event]:
    row = (
        await session.execute(
            select(EventInvite, Event).join(Event, Event.id == EventInvite.event_id).where(EventInvite.token == token)
        )
    ).first()
    if row is None:
        raise NotFound("This invite link is not valid.", code="invalid_invite")
    invite, event = row
    return invite, event


def invite_problem(invite: EventInvite) -> str | None:
    if invite.revoked_at is not None:
        return "This invite link has been revoked."
    expires = ensure_aware(invite.expires_at)
    if expires and expires <= utcnow():
        return "This invite link has expired."
    if invite.max_uses is not None and invite.uses >= invite.max_uses:
        return "This invite link has reached its limit."
    return None


async def accept_invite(session: AsyncSession, token: str, user: User) -> tuple[Event, EventMember]:
    invite = (
        await session.execute(select(EventInvite).where(EventInvite.token == token).with_for_update())
    ).scalar_one_or_none()
    if invite is None:
        raise NotFound("This invite link is not valid.", code="invalid_invite")
    event = await session.get(Event, invite.event_id)
    assert event is not None
    existing = (
        await session.execute(
            select(EventMember).where(EventMember.event_id == event.id, EventMember.user_id == user.id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.role == invite.role:
            return event, existing
        raise Conflict(
            f"You are already part of this event as a {existing.role}. One account can hold one role per event.",
            code="role_conflict",
        )
    problem = invite_problem(invite)
    if problem:
        raise InvalidState(problem, code="invite_unusable")
    role = EventRole(invite.role)
    if event.status not in JOINABLE_STATUSES[role]:
        raise InvalidState(f"This event is not accepting new {role.value}s right now.", code="event_closed")
    if role == EventRole.PARTICIPANT and event.require_allowlist:
        entry = (
            await session.execute(
                select(AllowlistEntry)
                .where(AllowlistEntry.event_id == event.id, AllowlistEntry.email == user.email)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if entry is None:
            raise Forbidden(
                "Your email is not on this event's registration list. Sign up with the email you registered with, "
                "or contact the organizers.",
                code="not_allowlisted",
            )
        entry.claimed_by = user.id
        entry.claimed_at = utcnow()
    member = EventMember(event_id=event.id, user_id=user.id, role=role.value)
    session.add(member)
    invite.uses += 1
    await session.flush()
    await audit(
        session,
        actor_id=user.id,
        event_id=event.id,
        action="member.join",
        entity_type="member",
        entity_id=member.id,
        summary=f"{user.full_name} joined as {role.value}",
    )
    await publish(
        session,
        event_id=event.id,
        audiences=aud_staff(event.id),
        type="member.joined",
        payload={"role": role.value},
    )
    return event, member


async def update_member(
    session: AsyncSession, event: Event, member_id: uuid.UUID, patch: dict[str, Any], *, actor_id: uuid.UUID
) -> EventMember:
    member = await session.get(EventMember, member_id)
    if member is None or member.event_id != event.id:
        raise NotFound("Member not found.")
    if "expertise" in patch:
        tags = patch["expertise"] or []
        if not isinstance(tags, list) or len(tags) > 20:
            raise AppError("Expertise must be a list of at most 20 tags.", code="invalid_member")
        member.expertise = sorted({str(t).strip().lower()[:40] for t in tags if str(t).strip()})
    if "affiliation" in patch:
        member.affiliation = (patch["affiliation"] or "").strip()[:160] or None
    if "max_load" in patch:
        value = patch["max_load"]
        if value is not None and not 1 <= int(value) <= 500:
            raise AppError("Max load must be between 1 and 500.", code="invalid_member")
        member.max_load = value
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="member.update",
        entity_type="member",
        entity_id=member.id,
        summary="Updated member details",
        data=patch,
    )
    return member


async def remove_member(session: AsyncSession, event: Event, member_id: uuid.UUID, *, actor_id: uuid.UUID) -> None:
    member = await session.get(EventMember, member_id)
    if member is None or member.event_id != event.id:
        raise NotFound("Member not found.")
    if member.is_owner:
        raise Forbidden("The event owner cannot be removed.")
    if member.user_id == actor_id:
        raise Forbidden("You cannot remove yourself.")
    if member.role == EventRole.PARTICIPANT:
        in_team = (
            await session.execute(
                select(TeamMember.id).where(TeamMember.event_id == event.id, TeamMember.user_id == member.user_id)
            )
        ).first()
        if in_team:
            raise InvalidState("Remove this participant from their team first.", code="in_team")
    if member.role == EventRole.JUDGE:
        scored = (
            await session.execute(
                select(func.count())
                .select_from(JudgeAssignment)
                .join(Round, Round.id == JudgeAssignment.round_id)
                .where(
                    Round.event_id == event.id,
                    JudgeAssignment.judge_id == member.user_id,
                    JudgeAssignment.status == AssignmentStatus.SUBMITTED.value,
                )
            )
        ).scalar_one()
        if scored:
            raise InvalidState("This judge has submitted scores; recuse their assignments instead.", code="judge_has_scores")
        await session.execute(
            delete(JudgeAssignment).where(
                JudgeAssignment.judge_id == member.user_id,
                JudgeAssignment.round_id.in_(select(Round.id).where(Round.event_id == event.id)),
            )
        )
        await session.execute(
            delete(ConflictOfInterest).where(
                ConflictOfInterest.event_id == event.id, ConflictOfInterest.judge_id == member.user_id
            )
        )
    await session.delete(member)
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="member.remove",
        entity_type="member",
        entity_id=member.id,
        summary=f"Removed a {member.role}",
    )


def parse_allowlist_csv(content: str) -> list[dict[str, str | None]]:
    """Accepts exports with an email column (any header containing 'email'); name and id columns optional."""
    content = content.lstrip("﻿")
    rows = list(csv.reader(io.StringIO(content)))
    if not rows:
        return []
    header = [h.strip().lower() for h in rows[0]]
    email_idx = next((i for i, h in enumerate(header) if "email" in h), None)
    if email_idx is None:
        # No header row: treat any cell with @ as the email.
        start, name_idx, ref_idx = 0, None, None
    else:
        start = 1
        name_idx = next((i for i, h in enumerate(header) if "name" in h and "team" not in h), None)
        ref_idx = next((i for i, h in enumerate(header) if h in {"id", "registration id", "reg id", "unstop id", "ref"}), None)
    out: list[dict[str, str | None]] = []
    for row in rows[start:]:
        if email_idx is not None and email_idx < len(row):
            email = row[email_idx]
        else:
            email = next((cell for cell in row if "@" in cell), "")
        email = email.strip()
        if not email:
            continue
        out.append(
            {
                "email": email,
                "name": row[name_idx].strip() if name_idx is not None and name_idx < len(row) else None,
                "external_ref": row[ref_idx].strip() if ref_idx is not None and ref_idx < len(row) else None,
            }
        )
    return out


async def import_allowlist(
    session: AsyncSession, event: Event, entries: list[dict[str, str | None]], *, actor_id: uuid.UUID
) -> dict[str, int]:
    added = invalid = 0
    seen: set[str] = set()
    for entry in entries[:20000]:
        try:
            email = normalize_email(entry.get("email") or "")
        except AppError:
            invalid += 1
            continue
        if email in seen:
            continue
        seen.add(email)
        stmt = (
            pg_insert(AllowlistEntry)
            .values(
                id=uuid.uuid4(),
                event_id=event.id,
                email=email,
                name=(entry.get("name") or None) and str(entry["name"])[:160],
                external_ref=(entry.get("external_ref") or None) and str(entry["external_ref"])[:120],
            )
            .on_conflict_do_nothing(index_elements=["event_id", "email"])
        )
        result = await session.execute(stmt)
        added += result.rowcount or 0
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="allowlist.import",
        entity_type="event",
        entity_id=event.id,
        summary=f"Imported {added} allowlist entries ({invalid} invalid, {len(seen) - added} duplicates)",
    )
    return {"added": added, "invalid": invalid, "duplicates": len(seen) - added}
