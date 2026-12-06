"""Health probes and the GitHub webhook receiver."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import Forbidden, NotFound
from app.core.security import constant_time_equals, hmac_sha256_hex
from app.db import get_session
from app.models import Event, Team
from app.models.enums import EventStatus, TeamStatus
from app.realtime.hub import hub
from app.services import jobs

router = APIRouter(tags=["system"])


@router.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/ready")
async def ready(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await session.execute(text("SELECT 1"))
    return {"status": "ready", "realtime": hub.connected.is_set(), "subscribers": hub.subscriber_count}


@router.post("/api/webhooks/github")
async def github_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None),
    x_github_event: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    secret = get_settings().github_webhook_secret
    if not secret:
        raise NotFound("Webhooks are not configured.")
    body = await request.body()
    if len(body) > 5_000_000:
        raise Forbidden("Payload too large.")
    expected = "sha256=" + hmac_sha256_hex(secret, body)
    if not x_hub_signature_256 or not constant_time_equals(expected, x_hub_signature_256):
        raise Forbidden("Invalid signature.")
    if x_github_event == "ping":
        return {"ok": True}
    if x_github_event != "push":
        return {"ignored": x_github_event}
    payload = json.loads(body)
    full_name = str((payload.get("repository") or {}).get("full_name", "")).lower()
    ref = str(payload.get("ref", ""))
    if not full_name:
        return {"ignored": "no repository"}
    teams = (
        await session.execute(
            select(Team)
            .join(Event, Event.id == Team.event_id)
            .where(Team.repo_full_name == full_name, Team.status == TeamStatus.ACTIVE.value, Event.status.in_([EventStatus.REGISTRATION.value, EventStatus.LIVE.value]))
        )
    ).scalars().all()
    queued = 0
    for team in teams:
        if team.repo_branch and ref != f"refs/heads/{team.repo_branch}":
            continue
        if await jobs.enqueue(
            session, "repo.sync", {"team_id": str(team.id), "source": "webhook"}, requires=jobs.CAP_REPO, priority=jobs.PRIO_HIGH,
            unique_key=f"repo.sync:{team.id}", event_id=team.event_id,
        ):
            queued += 1
    await session.commit()
    return {"queued": queued}
