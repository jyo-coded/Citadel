"""Judge endpoints: /api/events/{event_id}/judge/..."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import EventContext, csrf_protect, judge_access
from app.db import get_session
from app.models import ConflictOfInterest, Team
from app.models.enums import TeamStatus
from app.schemas import requests as rq
from app.services import judging

router = APIRouter(prefix="/api/events/{event_id}/judge", tags=["judge"], dependencies=[Depends(csrf_protect)])


@router.get("/assignments")
async def assignments(ctx: EventContext = Depends(judge_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return {"rounds": await judging.my_assignments(session, ctx.event, ctx.user)}


@router.get("/assignments/{assignment_id}")
async def assignment(assignment_id: uuid.UUID, ctx: EventContext = Depends(judge_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return await judging.assignment_detail(session, ctx.event, ctx.user, assignment_id)


@router.put("/assignments/{assignment_id}/scores")
async def save_scores(assignment_id: uuid.UUID, body: rq.ScoresIn, ctx: EventContext = Depends(judge_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    assignment = await judging.save_scores(
        session, ctx.event, ctx.user, assignment_id,
        scores=[s.model_dump() for s in body.scores], overall_comment=body.overall_comment, submit=body.submit,
    )
    await session.commit()
    return {"status": assignment.status, "submitted_at": assignment.submitted_at}


@router.post("/assignments/{assignment_id}/recuse")
async def recuse(assignment_id: uuid.UUID, body: rq.RecuseIn, ctx: EventContext = Depends(judge_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    assignment = await judging.recuse(session, ctx.event, ctx.user, assignment_id, body.reason)
    await session.commit()
    return {"status": assignment.status}


@router.get("/teams")
async def teams(ctx: EventContext = Depends(judge_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Team names only, so judges can declare conflicts of interest up front."""
    rows = (await session.execute(select(Team.id, Team.name).where(Team.event_id == ctx.event.id, Team.status == TeamStatus.ACTIVE.value).order_by(Team.name))).tuples().all()
    declared = {t for (t,) in (await session.execute(select(ConflictOfInterest.team_id).where(ConflictOfInterest.event_id == ctx.event.id, ConflictOfInterest.judge_id == ctx.user.id))).all()}
    return {"teams": [{"id": tid, "name": name, "conflict": tid in declared} for tid, name in rows]}


@router.post("/conflicts")
async def declare_conflict(body: rq.ConflictIn, ctx: EventContext = Depends(judge_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    await judging.declare_conflict(session, ctx.event, ctx.user, body.team_id, body.reason, declared_by=ctx.user.id)
    await session.commit()
    return {"ok": True}
