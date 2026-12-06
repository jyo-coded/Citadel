from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import serializers as ser
from app.api.deps import client_ip, csrf_protect, current_user
from app.core.errors import NotFound
from app.db import get_session
from app.models import Event, User
from app.models.enums import EventStatus
from app.services import members as member_service
from app.services import ratelimit, standings

router = APIRouter(tags=["public"])


@router.get("/api/public/invites/{token}")
async def invite_preview(token: str, request: Request, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await ratelimit.enforce(f"invite:ip:{client_ip(request)}", limit=600, window_seconds=600)
    invite, event = await member_service.get_invite(session, token)
    return {
        "role": invite.role,
        "label": invite.label,
        "problem": member_service.invite_problem(invite),
        "event": ser.event_public(event),
    }


@router.post("/api/invites/{token}/accept", dependencies=[Depends(csrf_protect)])
async def accept_invite(token: str, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    user = await session.merge(user)
    event, member = await member_service.accept_invite(session, token, user)
    await session.commit()
    return {"event_id": event.id, "slug": event.slug, "role": member.role}


async def _public_event(session: AsyncSession, slug: str) -> Event:
    event = (await session.execute(select(Event).where(Event.slug == slug))).scalar_one_or_none()
    if event is None or event.status == EventStatus.DRAFT:
        raise NotFound("Event not found.")
    return event


@router.get("/api/public/events/{slug}")
async def public_event(slug: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return ser.event_public(await _public_event(session, slug))


@router.get("/api/public/events/{slug}/leaderboard")
async def public_leaderboard(slug: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    event = await _public_event(session, slug)
    if not event.public_leaderboard:
        raise NotFound("This event does not have a public leaderboard.")
    view = await standings.participant_view(session, event)
    return {"event": ser.event_public(event), "standings": view}
