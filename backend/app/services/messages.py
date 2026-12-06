"""Organizer messages: announcements, review calls and direct messages with acknowledgements."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, NotFound
from app.core.timeutil import utcnow
from app.models import Event, Message, MessageReceipt, MessageTarget, Team, User
from app.models.enums import EventRole, MessageAudience, MessageKind, MessagePriority, TeamStatus
from app.realtime.publisher import aud_event, aud_role, aud_staff, aud_team, publish
from app.services.audit import audit


async def send(
    session: AsyncSession,
    event: Event,
    sender: User,
    *,
    kind: str,
    priority: str,
    audience: str,
    title: str,
    body: str,
    team_ids: list[uuid.UUID],
    requires_ack: bool,
) -> Message:
    if kind not in {k.value for k in MessageKind} or priority not in {p.value for p in MessagePriority}:
        raise AppError("Unknown message kind or priority.", code="invalid_message")
    if audience not in {a.value for a in MessageAudience}:
        raise AppError("Unknown audience.", code="invalid_message")
    title = " ".join((title or "").split())
    if not 2 <= len(title) <= 160:
        raise AppError("Give the message a title (2–160 characters).", code="invalid_message")
    body = (body or "").strip()
    if len(body) > 5000:
        raise AppError("Keep the message under 5000 characters.", code="invalid_message")
    targets: list[Team] = []
    if audience == MessageAudience.TEAMS:
        unique_ids = list(dict.fromkeys(team_ids))
        if not unique_ids:
            raise AppError("Select at least one team.", code="invalid_message")
        targets = list(
            (await session.execute(select(Team).where(Team.event_id == event.id, Team.id.in_(unique_ids)))).scalars().all()
        )
        if len(targets) != len(unique_ids):
            raise AppError("Some selected teams do not belong to this event.", code="invalid_message")
    message = Message(
        event_id=event.id,
        sender_id=sender.id,
        kind=kind,
        priority=priority,
        audience=audience,
        title=title,
        body=body,
        requires_ack=requires_ack,
    )
    session.add(message)
    await session.flush()
    for team in targets:
        session.add(MessageTarget(message_id=message.id, team_id=team.id))
    audiences = set(aud_staff(event.id))
    if audience == MessageAudience.EVERYONE:
        audiences.add(aud_event(event.id))
    elif audience == MessageAudience.PARTICIPANTS:
        audiences.add(aud_role(event.id, EventRole.PARTICIPANT.value))
    elif audience == MessageAudience.JUDGES:
        audiences.add(aud_role(event.id, EventRole.JUDGE.value))
    elif audience == MessageAudience.TEAMS:
        audiences.update(aud_team(t.id) for t in targets)
    await publish(
        session,
        event_id=event.id,
        audiences=audiences,
        type="message.created",
        payload={"message_id": str(message.id), "title": title, "priority": priority, "kind": kind, "requires_ack": requires_ack},
    )
    await audit(
        session,
        actor_id=sender.id,
        event_id=event.id,
        action="message.send",
        entity_type="message",
        entity_id=message.id,
        summary=f"Sent {kind.replace('_', ' ')} to {audience}: {title}",
        data={"teams": [t.name for t in targets]},
    )
    return message


def _visibility_clause(event_id: uuid.UUID, role: str, team_id: uuid.UUID | None):  # noqa: ANN202
    if role in (EventRole.ORGANIZER, EventRole.VOLUNTEER):
        return Message.event_id == event_id
    clauses = [Message.audience == MessageAudience.EVERYONE.value]
    if role == EventRole.PARTICIPANT:
        clauses.append(Message.audience == MessageAudience.PARTICIPANTS.value)
        if team_id is not None:
            clauses.append(
                and_(
                    Message.audience == MessageAudience.TEAMS.value,
                    Message.id.in_(select(MessageTarget.message_id).where(MessageTarget.team_id == team_id)),
                )
            )
    if role == EventRole.JUDGE:
        clauses.append(Message.audience == MessageAudience.JUDGES.value)
    return and_(Message.event_id == event_id, or_(*clauses))


async def inbox(session: AsyncSession, event: Event, user: User, role: str, team_id: uuid.UUID | None, limit: int = 200) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(Message, User.full_name)
            .outerjoin(User, User.id == Message.sender_id)
            .where(_visibility_clause(event.id, role, team_id))
            .order_by(Message.created_at.desc())
            .limit(limit)
        )
    ).all()
    ids = [m.id for m, _ in rows]
    mine = {}
    team_acks: dict[uuid.UUID, str] = {}
    if ids:
        for receipt in (
            await session.execute(select(MessageReceipt).where(MessageReceipt.message_id.in_(ids), MessageReceipt.user_id == user.id))
        ).scalars():
            mine[receipt.message_id] = receipt
        if team_id is not None:
            ack_rows = await session.execute(
                select(MessageReceipt.message_id, User.full_name)
                .join(User, User.id == MessageReceipt.user_id)
                .where(MessageReceipt.message_id.in_(ids), MessageReceipt.team_id == team_id, MessageReceipt.acked_at.is_not(None))
            )
            for message_id, name in ack_rows.all():
                team_acks.setdefault(message_id, name)
    out = []
    for message, sender_name in rows:
        receipt = mine.get(message.id)
        out.append(
            {
                "id": message.id,
                "kind": message.kind,
                "priority": message.priority,
                "audience": message.audience,
                "title": message.title,
                "body": message.body,
                "requires_ack": message.requires_ack,
                "created_at": message.created_at,
                "sender_name": sender_name,
                "read": bool(receipt and receipt.read_at),
                "acked": bool(receipt and receipt.acked_at) or message.id in team_acks,
                "acked_by": team_acks.get(message.id),
            }
        )
    return out


async def _receipt(session: AsyncSession, message_id: uuid.UUID, user_id: uuid.UUID, team_id: uuid.UUID | None) -> MessageReceipt:
    stmt = (
        pg_insert(MessageReceipt)
        .values(id=uuid.uuid4(), message_id=message_id, user_id=user_id, team_id=team_id)
        .on_conflict_do_nothing(index_elements=["message_id", "user_id"])
    )
    await session.execute(stmt)
    return (
        await session.execute(select(MessageReceipt).where(MessageReceipt.message_id == message_id, MessageReceipt.user_id == user_id))
    ).scalar_one()


async def _visible_message(session: AsyncSession, event: Event, role: str, team_id: uuid.UUID | None, message_id: uuid.UUID) -> Message:
    message = (
        await session.execute(select(Message).where(Message.id == message_id, _visibility_clause(event.id, role, team_id)))
    ).scalar_one_or_none()
    if message is None:
        raise NotFound("Message not found.")
    return message


async def mark_read(session: AsyncSession, event: Event, user: User, role: str, team_id: uuid.UUID | None, message_id: uuid.UUID) -> None:
    await _visible_message(session, event, role, team_id, message_id)
    receipt = await _receipt(session, message_id, user.id, team_id)
    if receipt.read_at is None:
        receipt.read_at = utcnow()


async def acknowledge(session: AsyncSession, event: Event, user: User, role: str, team_id: uuid.UUID | None, message_id: uuid.UUID, note: str | None) -> None:
    message = await _visible_message(session, event, role, team_id, message_id)
    receipt = await _receipt(session, message_id, user.id, team_id)
    now = utcnow()
    receipt.read_at = receipt.read_at or now
    if receipt.acked_at is None:
        receipt.acked_at = now
        receipt.ack_note = (note or "").strip()[:280] or None
        audiences = set(aud_staff(event.id))
        if team_id:
            audiences.add(aud_team(team_id))
        await publish(
            session,
            event_id=event.id,
            audiences=audiences,
            type="message.acked",
            payload={"message_id": str(message.id), "team_id": str(team_id) if team_id else None, "by": user.full_name},
        )


async def staff_overview(session: AsyncSession, event: Event, limit: int = 200) -> list[dict[str, Any]]:
    messages = (
        await session.execute(
            select(Message, User.full_name)
            .outerjoin(User, User.id == Message.sender_id)
            .where(Message.event_id == event.id)
            .order_by(Message.created_at.desc())
            .limit(limit)
        )
    ).all()
    active_teams = (
        await session.execute(select(func.count()).select_from(Team).where(Team.event_id == event.id, Team.status == TeamStatus.ACTIVE.value))
    ).scalar_one()
    out = []
    for message, sender_name in messages:
        targets = (
            await session.execute(
                select(Team.id, Team.name).join(MessageTarget, MessageTarget.team_id == Team.id).where(MessageTarget.message_id == message.id)
            )
        ).all()
        acked_teams = (
            await session.execute(
                select(func.count(func.distinct(MessageReceipt.team_id))).where(
                    MessageReceipt.message_id == message.id, MessageReceipt.acked_at.is_not(None), MessageReceipt.team_id.is_not(None)
                )
            )
        ).scalar_one()
        read_count = (
            await session.execute(
                select(func.count()).select_from(MessageReceipt).where(MessageReceipt.message_id == message.id, MessageReceipt.read_at.is_not(None))
            )
        ).scalar_one()
        expected_teams = len(targets) if message.audience == MessageAudience.TEAMS else (
            active_teams if message.audience in (MessageAudience.EVERYONE, MessageAudience.PARTICIPANTS) else 0
        )
        out.append(
            {
                "id": message.id,
                "kind": message.kind,
                "priority": message.priority,
                "audience": message.audience,
                "title": message.title,
                "body": message.body,
                "requires_ack": message.requires_ack,
                "created_at": message.created_at,
                "sender_name": sender_name,
                "targets": [{"id": tid, "name": name} for tid, name in targets],
                "acked_teams": acked_teams,
                "expected_teams": expected_teams,
                "read_count": read_count,
            }
        )
    return out


async def ack_details(session: AsyncSession, event: Event, message_id: uuid.UUID) -> list[dict[str, Any]]:
    message = await session.get(Message, message_id)
    if message is None or message.event_id != event.id:
        raise NotFound("Message not found.")
    if message.audience == MessageAudience.TEAMS:
        teams = (
            await session.execute(select(Team).join(MessageTarget, MessageTarget.team_id == Team.id).where(MessageTarget.message_id == message.id))
        ).scalars().all()
    else:
        teams = (
            await session.execute(select(Team).where(Team.event_id == event.id, Team.status == TeamStatus.ACTIVE.value).order_by(Team.name))
        ).scalars().all()
    acks = (
        await session.execute(
            select(MessageReceipt.team_id, func.min(MessageReceipt.acked_at), func.max(MessageReceipt.ack_note))
            .where(MessageReceipt.message_id == message.id, MessageReceipt.acked_at.is_not(None))
            .group_by(MessageReceipt.team_id)
        )
    ).all()
    by_team = {team_id: (at, note) for team_id, at, note in acks}
    return [
        {"team_id": t.id, "team_name": t.name, "desk": t.desk, "acked_at": by_team.get(t.id, (None, None))[0], "note": by_team.get(t.id, (None, None))[1]}
        for t in teams
    ]
