"""Transactional outbox for realtime events.

`publish` inserts a `stream_events` row and issues `pg_notify` inside the caller's transaction, so
clients are only notified about changes that actually committed, and anything missed while
disconnected is replayed from the outbox on reconnect.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import StreamEvent

CHANNEL = "citadel_events"
_MAX_NOTIFY_BYTES = 7000


def aud_event(event_id: uuid.UUID | str) -> str:
    return f"e:{event_id}"


def aud_role(event_id: uuid.UUID | str, role: str) -> str:
    return f"r:{event_id}:{role}"


def aud_team(team_id: uuid.UUID | str) -> str:
    return f"t:{team_id}"


def aud_user(user_id: uuid.UUID | str) -> str:
    return f"u:{user_id}"


def aud_staff(event_id: uuid.UUID | str) -> list[str]:
    return [aud_role(event_id, "organizer"), aud_role(event_id, "volunteer")]


async def publish(
    session: AsyncSession,
    *,
    event_id: uuid.UUID | None,
    audiences: Iterable[str],
    type: str,
    payload: dict[str, Any] | None = None,
) -> None:
    audience_list = sorted(set(audiences))
    if not audience_list:
        return
    row = StreamEvent(event_id=event_id, audiences=audience_list, type=type, payload=payload or {})
    session.add(row)
    await session.flush()
    note: dict[str, Any] = {
        "id": row.id,
        "aud": audience_list,
        "type": type,
        "event_id": str(event_id) if event_id else None,
        "payload": payload or {},
    }
    data = json.dumps(note, default=str, separators=(",", ":"))
    if len(data.encode("utf-8")) > _MAX_NOTIFY_BYTES:
        note["payload"] = {"truncated": True}
        data = json.dumps(note, default=str, separators=(",", ":"))
    await session.execute(text("SELECT pg_notify(:channel, :data)"), {"channel": CHANNEL, "data": data})
