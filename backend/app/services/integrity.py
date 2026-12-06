"""Integrity flags: raised by automated checks, decided by organizers."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, NotFound
from app.core.timeutil import utcnow
from app.models import IntegrityFlag
from app.models.enums import FlagStatus
from app.realtime.publisher import aud_staff, publish
from app.services.audit import audit


def fingerprint(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:64]


async def raise_flag(
    session: AsyncSession,
    *,
    event_id: uuid.UUID,
    team_id: uuid.UUID | None,
    kind: str,
    severity: str,
    title: str,
    details: dict[str, Any],
    key: str,
    other_team_id: uuid.UUID | None = None,
) -> bool:
    """Insert a flag once per (event, fingerprint). Returns True if it is new."""
    fp = fingerprint(kind, team_id, other_team_id, key)
    stmt = (
        pg_insert(IntegrityFlag)
        .values(
            id=uuid.uuid4(),
            event_id=event_id,
            team_id=team_id,
            other_team_id=other_team_id,
            kind=kind,
            severity=severity,
            title=title[:200],
            details=details,
            fingerprint=fp,
            status=FlagStatus.OPEN.value,
        )
        .on_conflict_do_nothing(index_elements=["event_id", "fingerprint"])
        .returning(IntegrityFlag.id)
    )
    created = (await session.execute(stmt)).scalar_one_or_none()
    if created:
        await publish(
            session,
            event_id=event_id,
            audiences=aud_staff(event_id),
            type="integrity.flag",
            payload={"flag_id": str(created), "team_id": str(team_id) if team_id else None, "kind": kind, "severity": severity, "title": title[:120]},
        )
    return created is not None


async def review_flag(session: AsyncSession, event_id: uuid.UUID, flag_id: uuid.UUID, *, status: str, note: str | None, actor_id: uuid.UUID) -> IntegrityFlag:
    flag = (await session.execute(select(IntegrityFlag).where(IntegrityFlag.id == flag_id))).scalar_one_or_none()
    if flag is None or flag.event_id != event_id:
        raise NotFound("Flag not found.")
    if status not in {s.value for s in FlagStatus}:
        raise AppError("Unknown status.", code="invalid_flag_status")
    if status != FlagStatus.OPEN and not (note or "").strip():
        raise AppError("Add a short note explaining the decision.", code="reason_required")
    flag.status = status
    flag.review_note = (note or "").strip() or None
    flag.reviewed_by = actor_id
    flag.reviewed_at = utcnow()
    await audit(
        session,
        actor_id=actor_id,
        event_id=event_id,
        action="integrity.review",
        entity_type="flag",
        entity_id=flag.id,
        summary=f"Marked flag '{flag.title[:80]}' as {status}",
        note=note,
        data={"team_id": flag.team_id, "kind": flag.kind},
    )
    await publish(session, event_id=event_id, audiences=aud_staff(event_id), type="integrity.updated", payload={"flag_id": str(flag.id)})
    return flag
