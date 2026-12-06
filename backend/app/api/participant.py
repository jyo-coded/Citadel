"""Participant endpoints: /api/events/{event_id}/p/..."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import serializers as ser
from app.api.deps import EventContext, csrf_protect, member_access, my_team, participant_access
from app.core.errors import InvalidState, NotFound
from app.core.timeutil import utcnow
from app.db import get_session
from app.models import (
    Commit,
    Criterion,
    HelpRequest,
    JudgeAssignment,
    JudgeScore,
    Message,
    MessageReceipt,
    ProblemStatement,
    Round,
    RoundResult,
    Team,
    TimelineEntry,
    User,
)
from app.models.enums import AssignmentStatus, EventStatus, RoundKind, TeamStatus
from app.schemas import requests as rq
from app.services import evaluations as eval_service
from app.services import help as help_service
from app.services import messages as message_service
from app.services import problems as problem_service
from app.services import rounds as round_service
from app.services import standings
from app.services import teams as team_service
from app.services import timeline as timeline_service
from app.services.auth import profile_missing

router = APIRouter(prefix="/api/events/{event_id}/p", tags=["participant"], dependencies=[Depends(csrf_protect)])


async def _team_or_404(session: AsyncSession, ctx: EventContext, *, lock: bool = False) -> Team:
    team = await my_team(session, ctx.event.id, ctx.user.id, lock=lock)
    if team is None:
        raise NotFound("You are not in a team yet.", code="no_team")
    return team


async def _unread(session: AsyncSession, ctx: EventContext, team_id: uuid.UUID | None) -> int:
    visible = message_service._visibility_clause(ctx.event.id, ctx.role, team_id)  # noqa: SLF001
    read_ids = select(MessageReceipt.message_id).where(MessageReceipt.user_id == ctx.user.id, MessageReceipt.read_at.is_not(None))
    return int((await session.execute(select(func.count()).select_from(Message).where(visible, ~Message.id.in_(read_ids)))).scalar_one())


@router.get("/dashboard")
async def dashboard(ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    event = ctx.event
    team = await my_team(session, event.id, ctx.user.id)
    team_block = None
    help_block = timeline_block = None
    schedule: list[dict[str, Any]] = []
    if team is not None:
        members = await team_service.team_members(session, team.id)
        readiness = await team_service.team_readiness(session, event, team)
        ps = await session.get(ProblemStatement, team.problem_statement_id) if team.problem_statement_id else None
        submission_sha = None
        if event.status in (EventStatus.SUBMISSION_CLOSED, EventStatus.RESULTS_PUBLISHED, EventStatus.ARCHIVED):
            from app.models import Submission

            submission = (await session.execute(select(Submission).where(Submission.team_id == team.id))).scalar_one_or_none()
            submission_sha = submission.sha if submission else None
        team_block = {
            **ser.team_for_member(team),
            "is_leader": team.leader_id == ctx.user.id,
            "members": [
                {**ser.user_brief(u), "is_leader": u.id == team.leader_id, "profile_complete": not profile_missing(u, event.required_profile_fields), "is_me": u.id == ctx.user.id}
                for _, u in members
            ],
            "readiness": readiness,
            "problem": {"id": ps.id, "code": ps.code, "title": ps.title} if ps else None,
            "submission_sha": submission_sha,
            "status_reason": team.status_reason if team.status != TeamStatus.ACTIVE else None,
        }
        if not event.show_repo_health:
            team_block["repo_health"] = None
        help_block = await help_service.status_for_team(session, event, team)
        timeline_block = await timeline_service.slot_status(session, event, team)
        schedule = await round_service.team_schedule(session, team.id)
    return {
        "event": ser.event_public(event),
        "server_time": utcnow(),
        "me": {**ser.user_self(ctx.user), "profile_missing": profile_missing(ctx.user, event.required_profile_fields)},
        "team": team_block,
        "help": help_block,
        "timeline": timeline_block,
        "schedule": schedule,
        "unread_messages": await _unread(session, ctx, team.id if team else None),
        "can": {
            "edit_team": team_service.teams_editable(event),
            "choose_problem": team_service.ps_editable(event),
            "link_repo": event.status in (EventStatus.REGISTRATION, EventStatus.LIVE) and (team is None or not team.repo_url or event.status == EventStatus.REGISTRATION),
            "post_update": event.status == EventStatus.LIVE,
        },
    }


@router.post("/teams")
async def create_team(body: rq.TeamCreateIn, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await team_service.create_team(session, ctx.event, ctx.user, body.name)
    await session.commit()
    return ser.team_for_member(team)


@router.post("/teams/join")
async def join_team(body: rq.TeamJoinIn, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await team_service.join_team(session, ctx.event, ctx.user, body.code)
    await session.commit()
    return {"team_id": team.id, "name": team.name}


@router.get("/teams/lookup/{code}")
async def lookup_team(code: str, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = (await session.execute(select(Team).where(Team.event_id == ctx.event.id, Team.join_code == code.strip().upper()))).scalar_one_or_none()
    if team is None:
        raise NotFound("No team uses that join code.", code="invalid_join_code")
    count = await team_service.member_count(session, team.id)
    leader = await session.get(User, team.leader_id)
    return {"name": team.name, "members": count, "max": ctx.event.team_max_size, "leader": leader.full_name if leader else None, "open": team.join_enabled}


@router.post("/team/leave")
async def leave_team(ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    await team_service.leave_team(session, ctx.event, ctx.user)
    await session.commit()
    return {"ok": True}


@router.patch("/team")
async def patch_team(body: rq.TeamPatchIn, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await _team_or_404(session, ctx, lock=True)
    await team_service.update_team(session, ctx.event, team, ctx.user, body.model_dump(exclude_unset=True))
    await session.commit()
    return ser.team_for_member(team)


@router.post("/team/rotate-code")
async def rotate_code(ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    team = await _team_or_404(session, ctx, lock=True)
    code = await team_service.rotate_join_code(session, team, ctx.user)
    await session.commit()
    return {"join_code": code}


@router.post("/team/members/{user_id}/remove")
async def remove_member(user_id: uuid.UUID, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    team = await _team_or_404(session, ctx, lock=True)
    await team_service.remove_member(session, ctx.event, team, ctx.user, user_id)
    await session.commit()
    return {"ok": True}


@router.post("/team/transfer")
async def transfer(body: rq.UserRefIn, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    team = await _team_or_404(session, ctx, lock=True)
    await team_service.transfer_leadership(session, ctx.event, team, ctx.user, body.user_id)
    await session.commit()
    return {"ok": True}


@router.get("/problems")
async def problems(ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rows = await problem_service.list_problems(session, ctx.event.id, include_inactive=False)
    return {
        "problems": [
            {
                "id": ps.id, "code": ps.code, "title": ps.title, "description": ps.description, "track": ps.track,
                "max_teams": ps.max_teams, "teams": n, "full": ps.max_teams is not None and n >= ps.max_teams,
                "features": [{"title": f.title, "description": f.description, "weight": f.weight} for f in feats],
                "required_paths": ps.required_paths, "expected_stack": ps.expected_stack,
            }
            for ps, feats, n in rows
        ]
    }


@router.post("/team/problem")
async def choose_problem(body: rq.ChooseProblemIn, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await _team_or_404(session, ctx, lock=True)
    await team_service.choose_problem(session, ctx.event, team, ctx.user, body.problem_statement_id)
    await session.commit()
    return ser.team_for_member(team)


@router.post("/team/repo")
async def link_repo(body: rq.RepoIn, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await _team_or_404(session, ctx, lock=True)
    await team_service.link_repo(session, ctx.event, team, ctx.user, body.url, body.branch)
    await session.commit()
    return ser.team_for_member(team)


@router.get("/team/commits")
async def commits(limit: int = Query(default=100, le=500), ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await _team_or_404(session, ctx)
    rows = (await session.execute(select(Commit).where(Commit.team_id == team.id).order_by(Commit.first_seen_at.desc(), Commit.id.desc()).limit(limit))).scalars().all()
    return {"commits": [ser.commit(c) for c in rows]}


@router.get("/team/timeline")
async def timeline(ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await _team_or_404(session, ctx)
    rows = (
        await session.execute(
            select(TimelineEntry, User.full_name).outerjoin(User, User.id == TimelineEntry.author_id).where(TimelineEntry.team_id == team.id).order_by(TimelineEntry.created_at.desc()).limit(300)
        )
    ).tuples().all()
    return {"entries": [ser.timeline_entry(e, name) for e, name in rows], "slots": await timeline_service.slot_status(session, ctx.event, team)}


@router.post("/team/timeline")
async def post_update(body: rq.TimelineIn, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await _team_or_404(session, ctx, lock=True)
    if team.status != TeamStatus.ACTIVE:
        raise InvalidState("Your team is not active.")
    entry = await timeline_service.post_update(session, ctx.event, team, ctx.user, body.title, body.body)
    await session.commit()
    return ser.timeline_entry(entry, ctx.user.full_name)


@router.get("/help")
async def help_history(ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await _team_or_404(session, ctx)
    claimer = select(User.id, User.full_name).subquery()
    rows = (
        await session.execute(
            select(HelpRequest, claimer.c.full_name).outerjoin(claimer, claimer.c.id == HelpRequest.claimed_by).where(HelpRequest.team_id == team.id).order_by(HelpRequest.created_at.desc())
        )
    ).tuples().all()
    return {"requests": [ser.help_request(h, claimed_by_name=name) for h, name in rows], "status": await help_service.status_for_team(session, ctx.event, team)}


@router.post("/help")
async def call_help(body: rq.HelpIn, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await _team_or_404(session, ctx)
    if team.status != TeamStatus.ACTIVE:
        raise InvalidState("Your team is not active.")
    request = await help_service.create_request(session, ctx.event, team, ctx.user, body.category, body.message)
    await session.commit()
    return ser.help_request(request)


@router.post("/help/{help_id}/cancel")
async def cancel_help(help_id: uuid.UUID, ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await _team_or_404(session, ctx)
    request = await help_service.cancel_request(session, ctx.event, team, ctx.user, help_id)
    await session.commit()
    return ser.help_request(request)


# Messages are shared by every role (participants, judges, staff).
messages_router = APIRouter(prefix="/api/events/{event_id}/messages", tags=["messages"], dependencies=[Depends(csrf_protect)])


async def _team_id(session: AsyncSession, ctx: EventContext) -> uuid.UUID | None:
    if ctx.role != "participant":
        return None
    team = await my_team(session, ctx.event.id, ctx.user.id)
    return team.id if team else None


@messages_router.get("")
async def inbox(ctx: EventContext = Depends(member_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team_id = await _team_id(session, ctx)
    return {"messages": await message_service.inbox(session, ctx.event, ctx.user, ctx.role, team_id)}


@messages_router.post("/{message_id}/read")
async def mark_read(message_id: uuid.UUID, ctx: EventContext = Depends(member_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    await message_service.mark_read(session, ctx.event, ctx.user, ctx.role, await _team_id(session, ctx), message_id)
    await session.commit()
    return {"ok": True}


@messages_router.post("/{message_id}/ack")
async def acknowledge(message_id: uuid.UUID, body: rq.AckIn, ctx: EventContext = Depends(member_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    await message_service.acknowledge(session, ctx.event, ctx.user, ctx.role, await _team_id(session, ctx), message_id, body.note)
    await session.commit()
    return {"ok": True}


@router.get("/leaderboard")
async def leaderboard(ctx: EventContext = Depends(member_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    view = await standings.participant_view(session, ctx.event)
    team = await my_team(session, ctx.event.id, ctx.user.id) if ctx.role == "participant" else None
    return {"standings": view, "my_team_id": team.id if team else None}


@router.get("/feedback")
async def feedback(ctx: EventContext = Depends(participant_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    event = ctx.event
    team = await _team_or_404(session, ctx)
    published = event.status in (EventStatus.RESULTS_PUBLISHED, EventStatus.ARCHIVED)
    out: dict[str, Any] = {"judges": None, "ai": None, "available": published}
    if not published:
        return out
    if event.share_judge_feedback:
        rounds = (
            await session.execute(select(Round).where(Round.event_id == event.id, Round.kind == RoundKind.JUDGE.value, Round.results_published.is_(True)).order_by(Round.position))
        ).scalars().all()
        judge_rounds = []
        for rnd in rounds:
            criteria = (await session.execute(select(Criterion).where(Criterion.rubric_id == rnd.rubric_id).order_by(Criterion.position))).scalars().all()
            assignments = (
                await session.execute(select(JudgeAssignment).where(JudgeAssignment.round_id == rnd.id, JudgeAssignment.team_id == team.id, JudgeAssignment.status == AssignmentStatus.SUBMITTED.value))
            ).scalars().all()
            scores = (await session.execute(select(JudgeScore).where(JudgeScore.assignment_id.in_([a.id for a in assignments])))).scalars().all() if assignments else []
            result = (await session.execute(select(RoundResult).where(RoundResult.round_id == rnd.id, RoundResult.team_id == team.id))).scalar_one_or_none()
            judge_rounds.append(
                {
                    "round": rnd.name,
                    "score": float(result.score) if result and result.score is not None else None,
                    "criteria": [
                        {
                            "title": c.title,
                            "average": round(sum(float(s.score) for s in scores if s.criterion_id == c.id) / max(1, sum(1 for s in scores if s.criterion_id == c.id)), 2),
                            "comments": [s.comment for s in scores if s.criterion_id == c.id and s.comment],
                        }
                        for c in criteria
                    ],
                    "comments": [a.overall_comment for a in assignments if a.overall_comment],
                }
            )
        out["judges"] = judge_rounds
    if event.share_ai_report:
        finals = await eval_service.final_for_submission(session, event.id)
        evaluation = finals.get(team.id)
        if evaluation is not None:
            overrides = await eval_service.overrides_for(session, [evaluation.id])
            score, criteria = eval_service.effective(evaluation, overrides.get(evaluation.id))
            signals = evaluation.signals or {}
            out["ai"] = {
                "score": score,
                "criteria": {k: {"title": v.get("title"), "score": v.get("score"), "detail": v.get("detail")} for k, v in criteria.items()},
                "features": [{"title": f["title"], "status": f["status"], "reason": f.get("reason")} for f in evaluation.features or []],
                "security": [{"title": f["title"], "severity": f["severity"], "path": f["path"], "line": f["line"], "owasp": f["owasp"], "advice": f.get("advice")} for f in (signals.get("security") or {}).get("findings", [])[:30]],
                "quality": (signals.get("quality") or {}).get("components"),
                "practices": (signals.get("practices") or {}).get("checklist"),
            }
    return out
