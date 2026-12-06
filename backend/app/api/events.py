from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import serializers as ser
from app.api.auth import memberships
from app.api.deps import EventContext, csrf_protect, current_user, member_access, my_team, platform_admin
from app.db import get_session
from app.models import Event, User
from app.schemas.requests import EventCreateIn
from app.services import events as event_service

router = APIRouter(tags=["events"], dependencies=[Depends(csrf_protect)])


@router.get("/api/events")
async def my_events(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return {"events": await memberships(session, user)}


@router.post("/api/events")
async def create_event(body: EventCreateIn, admin: User = Depends(platform_admin), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    event = await event_service.create_event(session, creator_id=admin.id, data=body.model_dump())
    await session.commit()
    return ser.event_full(event)


@router.get("/api/admin/events")
async def all_events(admin: User = Depends(platform_admin), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    events = (await session.execute(select(Event).order_by(Event.created_at.desc()))).scalars().all()
    return {"events": [ser.event_public(e) for e in events]}


@router.get("/api/events/{event_id}")
async def event_detail(ctx: EventContext = Depends(member_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await my_team(session, ctx.event.id, ctx.user.id) if ctx.role == "participant" else None
    return {
        "event": ser.event_full(ctx.event) if ctx.is_staff else ser.event_public(ctx.event),
        "role": ctx.role,
        "is_owner": bool(ctx.member and ctx.member.is_owner),
        "team_id": team.id if team else None,
    }
