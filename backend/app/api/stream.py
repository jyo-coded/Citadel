"""Server-Sent Events: realtime notifications with replay (Last-Event-ID) and heartbeats."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.api.deps import SESSION_COOKIE, EventContext, member_access, my_team
from app.config import get_settings
from app.core.timeutil import utcnow
from app.db import get_session, sessionmaker
from app.models import StreamEvent
from app.realtime.hub import RESYNC, hub
from app.realtime.publisher import aud_event, aud_role, aud_team, aud_user
from app.services import auth as auth_service

router = APIRouter(tags=["realtime"])


def _format(event_id: int | None, data: dict[str, Any]) -> str:
    payload = json.dumps({"type": data.get("type"), "payload": data.get("payload") or {}}, default=str, separators=(",", ":"))
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}data: {payload}\n\n"


@router.get("/api/events/{event_id}/stream")
async def stream(request: Request, ctx: EventContext = Depends(member_access), session=Depends(get_session)) -> StreamingResponse:  # noqa: ANN001
    settings = get_settings()
    keys = {aud_event(ctx.event.id), aud_role(ctx.event.id, ctx.role), aud_user(ctx.user.id)}
    if ctx.role == "participant":
        team = await my_team(session, ctx.event.id, ctx.user.id)
        if team is not None:
            keys.add(aud_team(team.id))
    try:
        last_id = int(request.headers.get("last-event-id") or request.query_params.get("last_event_id") or 0)
    except ValueError:
        last_id = 0
    await session.close()  # never hold a pooled connection for the life of the stream
    token = request.cookies.get(SESSION_COOKIE)
    event_uuid: uuid.UUID = ctx.event.id

    async def generator() -> AsyncIterator[str]:
        sub = hub.subscribe(keys)
        try:
            yield "retry: 3000\n\n"
            yield _format(None, {"type": "hello", "payload": {"keys": len(keys)}})
            sent = last_id
            if last_id:
                async with sessionmaker()() as s:
                    rows = (
                        await s.execute(
                            select(StreamEvent)
                            .where(
                                StreamEvent.id > last_id,
                                StreamEvent.event_id == event_uuid,
                                StreamEvent.audiences.overlap(list(keys)),
                                StreamEvent.created_at > utcnow() - timedelta(minutes=settings.stream_replay_minutes),
                            )
                            .order_by(StreamEvent.id)
                            .limit(500)
                        )
                    ).scalars().all()
                for row in rows:
                    sent = row.id
                    yield _format(row.id, {"type": row.type, "payload": row.payload})
                if len(rows) == 500:
                    yield _format(None, RESYNC)
            last_auth_check = time.monotonic()
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(sub.queue.get(), timeout=settings.stream_heartbeat_seconds)
                except TimeoutError:
                    yield ": ping\n\n"
                    if time.monotonic() - last_auth_check > 300:
                        last_auth_check = time.monotonic()
                        async with sessionmaker()() as s:
                            if await auth_service.resolve_session(s, token) is None:
                                yield _format(None, {"type": "session.expired"})
                                break
                    continue
                if item is RESYNC or item.get("type") == "resync":
                    yield _format(None, RESYNC)
                    continue
                item_id = item.get("id")
                if isinstance(item_id, int) and item_id <= sent:
                    continue
                if isinstance(item_id, int):
                    sent = item_id
                yield _format(item_id, item)
        finally:
            hub.unsubscribe(sub)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )
