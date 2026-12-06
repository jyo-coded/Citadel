"""Organizer and volunteer endpoints: /api/events/{event_id}/org/..."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import serializers as ser
from app.api.deps import EventContext, csrf_protect, organizer_access, staff_access
from app.config import get_settings
from app.core.errors import AppError, Forbidden, InvalidState, NotFound
from app.core.timeutil import db_now, ensure_aware, utcnow
from app.db import get_session
from app.models import (
    AllowlistEntry,
    AuditLog,
    Commit,
    ConflictOfInterest,
    Evaluation,
    EvaluationOverride,
    EventInvite,
    EventMember,
    HelpRequest,
    IntegrityFlag,
    Job,
    JudgeAssignment,
    Panel,
    PanelJudge,
    ProblemStatement,
    RoundResult,
    Rubric,
    Submission,
    Team,
    TeamMember,
    TimelineEntry,
    User,
    Worker,
)
from app.models.enums import (
    ACTIVE_HELP_STATUSES,
    EvaluationKind,
    EventRole,
    FlagStatus,
    JobStatus,
    TeamStatus,
    TimelineKind,
)
from app.realtime.publisher import aud_staff, aud_team, publish
from app.schemas import requests as rq
from app.services import auth as auth_service
from app.services import evaluations as eval_service
from app.services import events as event_service
from app.services import help as help_service
from app.services import integrity as integrity_service
from app.services import jobs, judging, standings
from app.services import members as member_service
from app.services import messages as message_service
from app.services import problems as problem_service
from app.services import rounds as round_service
from app.services import rubrics as rubric_service
from app.services import teams as team_service
from app.services.audit import audit
from app.services.timeline import filled_slot_count, slots_expected

router = APIRouter(prefix="/api/events/{event_id}/org", tags=["organizer"], dependencies=[Depends(csrf_protect)])


# ---------------------------------------------------------------------------------------------
# overview & settings


@router.get("/overview")
async def overview(ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    eid = ctx.event.id
    now = utcnow()

    async def scalar(stmt: Any) -> int:
        return int((await session.execute(stmt)).scalar_one() or 0)

    teams_total = await scalar(select(func.count()).select_from(Team).where(Team.event_id == eid, Team.status == TeamStatus.ACTIVE.value))
    roles = dict((await session.execute(select(EventMember.role, func.count()).where(EventMember.event_id == eid).group_by(EventMember.role))).tuples().all())
    help_counts = dict((await session.execute(select(HelpRequest.status, func.count()).where(HelpRequest.event_id == eid).group_by(HelpRequest.status))).tuples().all())
    pushes_hour = await scalar(
        select(func.count()).select_from(Commit).join(Team, Team.id == Commit.team_id).where(Team.event_id == eid, Commit.first_seen_at > now - timedelta(hours=1))
    )
    commits_total = await scalar(select(func.count()).select_from(Commit).join(Team, Team.id == Commit.team_id).where(Team.event_id == eid))
    repos_linked = await scalar(select(func.count()).select_from(Team).where(Team.event_id == eid, Team.repo_url.is_not(None), Team.status == TeamStatus.ACTIVE.value))
    repo_errors = await scalar(select(func.count()).select_from(Team).where(Team.event_id == eid, Team.repo_last_error.is_not(None)))
    flags = dict(
        (await session.execute(select(IntegrityFlag.severity, func.count()).where(IntegrityFlag.event_id == eid, IntegrityFlag.status == FlagStatus.OPEN.value).group_by(IntegrityFlag.severity))).tuples().all()
    )
    workers = (await session.execute(select(Worker).where(Worker.last_heartbeat_at > now - timedelta(seconds=60)))).scalars().all()
    queue = dict(
        (await session.execute(select(Job.status, func.count()).where(Job.event_id == eid).group_by(Job.status))).tuples().all()
    )
    unassigned_ps = await scalar(select(func.count()).select_from(Team).where(Team.event_id == eid, Team.problem_statement_id.is_(None), Team.status == TeamStatus.ACTIVE.value))
    recent_updates = await scalar(
        select(func.count()).select_from(TimelineEntry).where(TimelineEntry.event_id == eid, TimelineEntry.kind == TimelineKind.UPDATE.value, TimelineEntry.created_at > now - timedelta(hours=1))
    )
    return {
        "event": ser.event_full(ctx.event),
        "server_time": now,
        "teams": teams_total,
        "teams_without_problem": unassigned_ps,
        "repos_linked": repos_linked,
        "repo_errors": repo_errors,
        "members": roles,
        "help": help_counts,
        "commits_last_hour": pushes_hour,
        "commits_total": commits_total,
        "updates_last_hour": recent_updates,
        "flags_open": flags,
        "evaluations": await eval_service.queue_stats(session, eid),
        "jobs": queue,
        "workers_online": [
            {"id": w.id, "capabilities": w.capabilities, "info": w.info, "running": w.running_jobs, "last_heartbeat_at": w.last_heartbeat_at}
            for w in workers
        ],
    }


@router.patch("/settings")
async def update_settings(body: rq.EventUpdateIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    event = await event_service.update_event(session, ctx.event, body.model_dump(exclude_unset=True), actor_id=ctx.user.id)
    await session.commit()
    return ser.event_full(event)


@router.get("/preflight")
async def preflight(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return await event_service.readiness_summary(session, ctx.event)


@router.post("/transition")
async def transition(body: rq.TransitionIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    event = (await session.execute(select(type(ctx.event)).where(type(ctx.event).id == ctx.event.id).with_for_update())).scalar_one()
    notes = await event_service.transition(session, event, body.to, actor_id=ctx.user.id, reason=body.reason)
    await session.commit()
    return {"event": ser.event_full(event), "notes": notes}


# ---------------------------------------------------------------------------------------------
# members, invites, allowlist


@router.get("/members")
async def list_members(role: str | None = Query(default=None), ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    stmt = select(EventMember, User).join(User, User.id == EventMember.user_id).where(EventMember.event_id == ctx.event.id)
    if role:
        stmt = stmt.where(EventMember.role == role)
    rows = (await session.execute(stmt.order_by(User.full_name))).tuples().all()
    teams = dict(
        (await session.execute(select(TeamMember.user_id, Team.name).join(Team, Team.id == TeamMember.team_id).where(TeamMember.event_id == ctx.event.id))).tuples().all()
    )
    return {
        "members": [
            {
                "member_id": m.id,
                "role": m.role,
                "is_owner": m.is_owner,
                "expertise": m.expertise,
                "affiliation": m.affiliation,
                "max_load": m.max_load,
                "team_name": teams.get(u.id),
                "joined_at": m.created_at,
                "user": ser.user_for_staff(u, ctx.event.required_profile_fields),
            }
            for m, u in rows
        ]
    }


@router.patch("/members/{member_id}")
async def update_member(member_id: uuid.UUID, body: rq.MemberPatchIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    member = await member_service.update_member(session, ctx.event, member_id, body.model_dump(exclude_unset=True), actor_id=ctx.user.id)
    await session.commit()
    return {"member_id": member.id, "expertise": member.expertise, "affiliation": member.affiliation, "max_load": member.max_load}


@router.delete("/members/{member_id}")
async def remove_member(member_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    await member_service.remove_member(session, ctx.event, member_id, actor_id=ctx.user.id)
    await session.commit()
    return {"ok": True}


@router.post("/members/{member_id}/reset-link")
async def reset_link(member_id: uuid.UUID, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    member = await session.get(EventMember, member_id)
    if member is None or member.event_id != ctx.event.id:
        raise NotFound("Member not found.")
    if member.role == EventRole.ORGANIZER and not (ctx.member and ctx.member.is_owner):
        raise Forbidden("Only the event owner can reset another organizer's password.")
    if member.role == EventRole.ORGANIZER and ctx.role == EventRole.VOLUNTEER:
        raise Forbidden("Volunteers cannot reset organizer passwords.")
    user = await session.get(User, member.user_id)
    assert user is not None
    if user.is_platform_admin:
        raise Forbidden("Platform administrators reset their own passwords.")
    token = await auth_service.create_reset(session, user=user, created_by=ctx.user.id, hours=2)
    await audit(session, actor_id=ctx.user.id, event_id=ctx.event.id, action="member.reset_link", entity_type="member", entity_id=member.id, summary=f"Issued a password reset link for {user.full_name}")
    await session.commit()
    return {"url": f"{get_settings().public_url.rstrip('/')}/reset/{token}", "expires_in_minutes": 120}


@router.get("/invites")
async def list_invites(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rows = (await session.execute(select(EventInvite).where(EventInvite.event_id == ctx.event.id).order_by(EventInvite.created_at))).scalars().all()
    url = get_settings().public_url
    return {"invites": [ser.invite(i, url) for i in rows]}


@router.post("/invites")
async def create_invite(body: rq.InviteIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    invite = await member_service.create_invite(session, ctx.event, role=body.role, label=body.label, max_uses=body.max_uses, expires_at=body.expires_at, actor_id=ctx.user.id)
    await session.commit()
    return ser.invite(invite, get_settings().public_url)


@router.delete("/invites/{invite_id}")
async def revoke_invite(invite_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    await member_service.revoke_invite(session, ctx.event, invite_id, actor_id=ctx.user.id)
    await session.commit()
    return {"ok": True}


@router.get("/allowlist")
async def list_allowlist(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rows = (await session.execute(select(AllowlistEntry).where(AllowlistEntry.event_id == ctx.event.id).order_by(AllowlistEntry.email))).scalars().all()
    return {
        "entries": [{"id": r.id, "email": r.email, "name": r.name, "external_ref": r.external_ref, "claimed": r.claimed_by is not None, "claimed_at": r.claimed_at} for r in rows],
        "total": len(rows),
        "claimed": sum(1 for r in rows if r.claimed_by),
    }


@router.post("/allowlist")
async def import_allowlist(body: rq.AllowlistIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    entries: list[dict[str, Any]] = [e.model_dump() for e in body.entries or []]
    if body.csv:
        entries.extend(member_service.parse_allowlist_csv(body.csv))
    if not entries:
        raise AppError("Provide entries or a CSV export with an email column.", code="empty_allowlist")
    result = await member_service.import_allowlist(session, ctx.event, entries, actor_id=ctx.user.id)
    await session.commit()
    return result


@router.delete("/allowlist/{entry_id}")
async def delete_allowlist_entry(entry_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    entry = await session.get(AllowlistEntry, entry_id)
    if entry is None or entry.event_id != ctx.event.id:
        raise NotFound("Entry not found.")
    await session.delete(entry)
    await session.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------------------------
# problem statements


def _problem_out(ps: ProblemStatement, features: list[Any], teams: int) -> dict[str, Any]:
    return {
        "id": ps.id,
        "code": ps.code,
        "title": ps.title,
        "description": ps.description,
        "track": ps.track,
        "max_teams": ps.max_teams,
        "is_active": ps.is_active,
        "required_paths": ps.required_paths,
        "expected_stack": ps.expected_stack,
        "evaluator_notes": ps.evaluator_notes,
        "teams": teams,
        "features": [{"id": f.id, "title": f.title, "description": f.description, "weight": f.weight, "hints": f.hints} for f in features],
    }


@router.get("/problems")
async def list_problems(ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rows = await problem_service.list_problems(session, ctx.event.id, include_inactive=True)
    return {"problems": [_problem_out(ps, feats, n) for ps, feats, n in rows]}


@router.post("/problems")
async def create_problem(body: rq.ProblemIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    ps = await problem_service.upsert_problem(session, ctx.event, body.model_dump(), actor_id=ctx.user.id)
    await session.commit()
    rows = await problem_service.list_problems(session, ctx.event.id, include_inactive=True)
    return next(_problem_out(p, f, n) for p, f, n in rows if p.id == ps.id)


@router.put("/problems/{problem_id}")
async def update_problem(problem_id: uuid.UUID, body: rq.ProblemIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    ps = await problem_service.upsert_problem(session, ctx.event, body.model_dump(), actor_id=ctx.user.id, problem_id=problem_id)
    await session.commit()
    rows = await problem_service.list_problems(session, ctx.event.id, include_inactive=True)
    return next(_problem_out(p, f, n) for p, f, n in rows if p.id == ps.id)


@router.delete("/problems/{problem_id}")
async def delete_problem(problem_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    await problem_service.delete_problem(session, ctx.event, problem_id, actor_id=ctx.user.id)
    await session.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------------------------
# teams


@router.get("/teams")
async def list_teams(ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    eid = ctx.event.id
    teams = (await session.execute(select(Team).where(Team.event_id == eid).order_by(Team.name))).scalars().all()
    member_rows = (
        await session.execute(select(TeamMember.team_id, User).join(User, User.id == TeamMember.user_id).where(TeamMember.event_id == eid))
    ).tuples().all()
    members: dict[uuid.UUID, list[User]] = {}
    for team_id, user in member_rows:
        members.setdefault(team_id, []).append(user)
    problems = {p.id: p.code for p in (await session.execute(select(ProblemStatement).where(ProblemStatement.event_id == eid))).scalars()}
    help_used = dict(
        (await session.execute(select(HelpRequest.team_id, func.count()).where(HelpRequest.event_id == eid, HelpRequest.counts_against_quota.is_(True)).group_by(HelpRequest.team_id))).tuples().all()
    )
    active_help = dict(
        (await session.execute(select(HelpRequest.team_id, HelpRequest.status).where(HelpRequest.event_id == eid, HelpRequest.status.in_(ACTIVE_HELP_STATUSES)))).tuples().all()
    )
    # Commits per hour for the last 6 hours (oldest first), measured on the database clock.
    now = await db_now(session)
    activity: dict[uuid.UUID, list[int]] = {}
    hour_rows = (
        await session.execute(
            select(Commit.team_id, func.floor(func.extract("epoch", now - Commit.first_seen_at) / 3600).label("h"), func.count())
            .join(Team, Team.id == Commit.team_id)
            .where(Team.event_id == eid, Commit.first_seen_at > now - timedelta(hours=6))
            .group_by(Commit.team_id, "h")
        )
    ).tuples().all()
    for team_id, hours_ago, count in hour_rows:
        bucket = activity.setdefault(team_id, [0] * 6)
        index = 5 - min(5, max(0, int(hours_ago)))
        bucket[index] += int(count)
    flags = dict(
        (await session.execute(select(IntegrityFlag.team_id, func.count()).where(IntegrityFlag.event_id == eid, IntegrityFlag.status == FlagStatus.OPEN.value).group_by(IntegrityFlag.team_id))).tuples().all()
    )
    commit_stats = {
        team_id: (count, last)
        for team_id, count, last in (
            await session.execute(
                select(Commit.team_id, func.count(), func.max(Commit.first_seen_at)).join(Team, Team.id == Commit.team_id).where(Team.event_id == eid).group_by(Commit.team_id)
            )
        ).tuples().all()
    }
    updates = dict(
        (
            await session.execute(
                select(TimelineEntry.team_id, func.count(func.distinct(TimelineEntry.slot_index)))
                .where(TimelineEntry.event_id == eid, TimelineEntry.kind == TimelineKind.UPDATE.value)
                .group_by(TimelineEntry.team_id)
            )
        ).tuples().all()
    )
    latest_evals = await eval_service.latest_by_team(session, eid)
    overrides = await eval_service.overrides_for(session, [e.id for e in latest_evals.values()])
    expected_slots = slots_expected(ctx.event)
    required = ctx.event.required_profile_fields
    out = []
    for team in teams:
        team_members = members.get(team.id, [])
        evaluation = latest_evals.get(team.id)
        score = eval_service.effective(evaluation, overrides.get(evaluation.id))[0] if evaluation else None
        count, last = commit_stats.get(team.id, (0, None))
        out.append(
            {
                **ser.team_brief(team),
                "problem_code": problems.get(team.problem_statement_id),
                "members": [{"id": u.id, "full_name": u.full_name, "is_leader": u.id == team.leader_id, "profile_complete": not auth_service.profile_missing(u, required)} for u in team_members],
                "member_count": len(team_members),
                "help_used": help_used.get(team.id, 0),
                "help_active": team.id in active_help,
                "help_status": active_help.get(team.id),
                "activity": activity.get(team.id, [0] * 6),
                "open_flags": flags.get(team.id, 0),
                "commits": count,
                "last_commit_at": last,
                "updates_filled": updates.get(team.id, 0),
                "updates_expected": expected_slots,
                "evaluation": {"kind": evaluation.kind, "status": evaluation.status, "score": score} if evaluation else None,
            }
        )
    return {"teams": out}


@router.get("/teams/{team_id}")
async def team_detail(team_id: uuid.UUID, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await session.get(Team, team_id)
    if team is None or team.event_id != ctx.event.id:
        raise NotFound("Team not found.")
    members = await team_service.team_members(session, team.id)
    entries = (
        await session.execute(
            select(TimelineEntry, User.full_name).outerjoin(User, User.id == TimelineEntry.author_id).where(TimelineEntry.team_id == team.id).order_by(TimelineEntry.created_at.desc()).limit(300)
        )
    ).tuples().all()
    commits = (await session.execute(select(Commit).where(Commit.team_id == team.id).order_by(Commit.first_seen_at.desc(), Commit.id.desc()).limit(200))).scalars().all()
    flags = (await session.execute(select(IntegrityFlag).where(IntegrityFlag.event_id == ctx.event.id, (IntegrityFlag.team_id == team.id) | (IntegrityFlag.other_team_id == team.id)).order_by(IntegrityFlag.created_at.desc()))).scalars().all()
    names = dict((await session.execute(select(Team.id, Team.name).where(Team.event_id == ctx.event.id))).tuples().all())
    evaluations = (await session.execute(select(Evaluation).where(Evaluation.team_id == team.id).order_by(Evaluation.created_at.desc()).limit(20))).scalars().all()
    overrides = await eval_service.overrides_for(session, [e.id for e in evaluations])
    help_rows = (await session.execute(select(HelpRequest).where(HelpRequest.team_id == team.id).order_by(HelpRequest.created_at.desc()))).scalars().all()
    submission = (await session.execute(select(Submission).where(Submission.team_id == team.id))).scalar_one_or_none()
    readiness = await team_service.team_readiness(session, ctx.event, team)
    ps = await session.get(ProblemStatement, team.problem_statement_id) if team.problem_statement_id else None
    return {
        "team": {**ser.team_brief(team), "join_code": team.join_code, "repo_health": team.repo_health, "status_reason": team.status_reason},
        "problem": {"id": ps.id, "code": ps.code, "title": ps.title} if ps else None,
        "readiness": readiness,
        "members": [{**ser.user_for_staff(u, ctx.event.required_profile_fields), "is_leader": u.id == team.leader_id, "joined_at": m.joined_at} for m, u in members],
        "timeline": [ser.timeline_entry(e, name) for e, name in entries],
        "commits": [ser.commit(c) for c in commits],
        "flags": [ser.flag(f, names) for f in flags],
        "evaluations": [ser.evaluation_summary(e, eval_service.effective(e, overrides.get(e.id))[0]) for e in evaluations],
        "help": [ser.help_request(h) for h in help_rows],
        "submission": {"sha": submission.sha, "frozen_at": submission.frozen_at, "source": submission.source, "archived": submission.archived, "note": submission.note} if submission else None,
        "updates_expected": slots_expected(ctx.event),
        "updates_filled": await filled_slot_count(session, ctx.event, team.id),
    }


@router.patch("/teams/{team_id}")
async def staff_update_team(team_id: uuid.UUID, body: rq.StaffTeamPatchIn, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = (await session.execute(select(Team).where(Team.id == team_id).with_for_update())).scalar_one_or_none()
    if team is None or team.event_id != ctx.event.id:
        raise NotFound("Team not found.")
    patch = body.model_dump(exclude_unset=True)
    if "desk" in patch:
        team.desk = (patch["desk"] or "").strip()[:40] or None
        await publish(session, event_id=ctx.event.id, audiences=[aud_team(team.id)], type="team.updated", payload={"team_id": str(team.id)})
    if ctx.role != EventRole.ORGANIZER and set(patch) - {"desk"}:
        raise Forbidden("Volunteers can only change desk locations.")
    if "status" in patch and patch["status"] and patch["status"] != team.status:
        reason = (patch.get("status_reason") or "").strip()
        if patch["status"] != TeamStatus.ACTIVE and len(reason) < 5:
            raise AppError("Give a reason (shown to the team and recorded in the audit log).", code="reason_required")
        await audit(session, actor_id=ctx.user.id, event_id=ctx.event.id, action="team.status", entity_type="team", entity_id=team.id, summary=f"{team.name}: {team.status} → {patch['status']}", note=reason)
        team.status = patch["status"]
        team.status_reason = reason or None
        await publish(session, event_id=ctx.event.id, audiences=[aud_team(team.id), *aud_staff(ctx.event.id)], type="team.updated", payload={"team_id": str(team.id)})
    if patch.get("problem_statement_id"):
        await team_service.choose_problem(session, ctx.event, team, ctx.user, patch["problem_statement_id"], by_staff=True)
    if patch.get("repo_url"):
        await team_service.link_repo(session, ctx.event, team, ctx.user, patch["repo_url"], patch.get("repo_branch"), by_staff=True)
    await session.commit()
    return ser.team_brief(team)


@router.post("/desks")
async def assign_desks(body: rq.DesksIn, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, int]:
    teams = {t.id: t for t in (await session.execute(select(Team).where(Team.event_id == ctx.event.id, Team.id.in_(list(body.desks))))).scalars()}
    for team_id, desk in body.desks.items():
        if team_id in teams:
            teams[team_id].desk = (desk or "").strip()[:40] or None
    await audit(session, actor_id=ctx.user.id, event_id=ctx.event.id, action="team.desks", entity_type="event", entity_id=ctx.event.id, summary=f"Assigned desks for {len(teams)} teams")
    await session.commit()
    return {"updated": len(teams)}


@router.post("/teams/{team_id}/members/{user_id}/remove")
async def staff_remove_member(team_id: uuid.UUID, user_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    team = await session.get(Team, team_id)
    if team is None or team.event_id != ctx.event.id:
        raise NotFound("Team not found.")
    await team_service.remove_member(session, ctx.event, team, ctx.user, user_id, by_staff=True)
    await session.commit()
    return {"ok": True}


@router.post("/teams/{team_id}/leader")
async def staff_set_leader(team_id: uuid.UUID, body: rq.UserRefIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    team = await session.get(Team, team_id)
    if team is None or team.event_id != ctx.event.id:
        raise NotFound("Team not found.")
    await team_service.transfer_leadership(session, ctx.event, team, ctx.user, body.user_id, by_staff=True)
    await session.commit()
    return {"ok": True}


@router.post("/teams/{team_id}/sync")
async def staff_sync_repo(team_id: uuid.UUID, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    team = await session.get(Team, team_id)
    if team is None or team.event_id != ctx.event.id or not team.repo_url:
        raise NotFound("Team or repository not found.")
    job_id = await jobs.enqueue(session, "repo.sync", {"team_id": str(team.id), "source": "manual"}, requires=jobs.CAP_REPO, priority=jobs.PRIO_HIGH, unique_key=f"repo.sync:{team.id}", event_id=ctx.event.id)
    await session.commit()
    return {"queued": job_id is not None}


# ---------------------------------------------------------------------------------------------
# help desk


@router.get("/help")
async def list_help(scope: str = Query(default="active"), ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    claimer = select(User.id, User.full_name).subquery()
    stmt = (
        select(HelpRequest, Team.name, Team.desk, claimer.c.full_name)
        .join(Team, Team.id == HelpRequest.team_id)
        .outerjoin(claimer, claimer.c.id == HelpRequest.claimed_by)
        .where(HelpRequest.event_id == ctx.event.id)
    )
    if scope == "active":
        stmt = stmt.where(HelpRequest.status.in_(ACTIVE_HELP_STATUSES))
    else:
        stmt = stmt.limit(500)
    rows = (await session.execute(stmt.order_by(HelpRequest.created_at.desc()))).tuples().all()
    return {"requests": [ser.help_request(h, team_name=name, desk=desk, claimed_by_name=claimed) for h, name, desk, claimed in rows]}


@router.post("/help/{help_id}/claim")
async def claim_help(help_id: uuid.UUID, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    request = await help_service.claim_request(session, ctx.event, ctx.user, help_id)
    await session.commit()
    return ser.help_request(request, claimed_by_name=ctx.user.full_name)


@router.post("/help/{help_id}/release")
async def release_help(help_id: uuid.UUID, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    request = await help_service.release_request(session, ctx.event, ctx.user, help_id)
    await session.commit()
    return ser.help_request(request)


@router.post("/help/{help_id}/resolve")
async def resolve_help(help_id: uuid.UUID, body: rq.HelpResolveIn, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    request = await help_service.resolve_request(session, ctx.event, ctx.user, help_id, body.note, body.refund)
    await session.commit()
    return ser.help_request(request)


# ---------------------------------------------------------------------------------------------
# messages


@router.get("/messages")
async def list_messages(ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return {"messages": await message_service.staff_overview(session, ctx.event)}


@router.post("/messages")
async def send_message(body: rq.MessageIn, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    if ctx.role == EventRole.VOLUNTEER and body.audience not in ("teams", "staff"):
        raise Forbidden("Volunteers can message selected teams or staff only.")
    message = await message_service.send(
        session, ctx.event, ctx.user, kind=body.kind, priority=body.priority, audience=body.audience, title=body.title,
        body=body.body, team_ids=body.team_ids, requires_ack=body.requires_ack,
    )
    await session.commit()
    return {"id": message.id}


@router.get("/messages/{message_id}/acks")
async def message_acks(message_id: uuid.UUID, ctx: EventContext = Depends(staff_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return {"teams": await message_service.ack_details(session, ctx.event, message_id)}


# ---------------------------------------------------------------------------------------------
# rubrics


@router.get("/rubrics")
async def list_rubrics(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rubrics = (await session.execute(select(Rubric).where(Rubric.event_id == ctx.event.id).order_by(Rubric.kind, Rubric.created_at))).scalars().all()
    out = []
    for r in rubrics:
        out.append(ser.rubric(r, await rubric_service.criteria_for(session, r.id), await rubric_service.is_rubric_locked(session, r)))
    return {"rubrics": out}


@router.post("/rubrics")
async def create_rubric(body: rq.RubricIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    data = body.model_dump(exclude_none=True)
    rubric = await rubric_service.create_rubric(session, ctx.event, data, actor_id=ctx.user.id)
    await session.commit()
    return ser.rubric(rubric, await rubric_service.criteria_for(session, rubric.id), False)


@router.patch("/rubrics/{rubric_id}")
async def update_rubric(rubric_id: uuid.UUID, body: rq.RubricPatchIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rubric = await rubric_service.get_rubric(session, ctx.event, rubric_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("criteria") is not None:
        data["criteria"] = [c for c in data["criteria"]]
    await rubric_service.update_rubric(session, ctx.event, rubric, data, actor_id=ctx.user.id)
    await session.commit()
    return ser.rubric(rubric, await rubric_service.criteria_for(session, rubric.id), await rubric_service.is_rubric_locked(session, rubric))


@router.delete("/rubrics/{rubric_id}")
async def delete_rubric(rubric_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    rubric = await rubric_service.get_rubric(session, ctx.event, rubric_id)
    await rubric_service.delete_rubric(session, ctx.event, rubric, actor_id=ctx.user.id)
    await session.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------------------------
# rounds, panels, assignments


@router.get("/rounds")
async def list_rounds(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rounds = await round_service.ordered_rounds(session, ctx.event.id)
    out = []
    for r in rounds:
        item = ser.round_(r)
        if r.kind == "judge":
            item["progress"] = {k: v for k, v in (await round_service.progress(session, ctx.event, r)).items() if k in ("total", "submitted")}
        out.append(item)
    total_weight = sum(float(r.weight) for r in rounds)
    return {"rounds": out, "total_weight": total_weight}


@router.post("/rounds")
async def create_round(body: rq.RoundIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rnd = await round_service.create_round(session, ctx.event, body.model_dump(exclude_none=True), actor_id=ctx.user.id)
    await session.commit()
    return ser.round_(rnd)


@router.patch("/rounds/{round_id}")
async def update_round(round_id: uuid.UUID, body: rq.RoundPatchIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rnd = await round_service.get_round(session, ctx.event, round_id, lock=True)
    await round_service.update_round(session, ctx.event, rnd, body.model_dump(exclude_unset=True), actor_id=ctx.user.id)
    await session.commit()
    return ser.round_(rnd)


@router.delete("/rounds/{round_id}")
async def delete_round(round_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    rnd = await round_service.get_round(session, ctx.event, round_id, lock=True)
    await round_service.delete_round(session, ctx.event, rnd, actor_id=ctx.user.id)
    await session.commit()
    return {"ok": True}


@router.post("/rounds/{round_id}/action")
async def round_action(round_id: uuid.UUID, body: rq.RoundActionIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rnd = await round_service.get_round(session, ctx.event, round_id, lock=True)
    result: dict[str, Any] = {}
    if body.action == "open":
        await round_service.open_round(session, ctx.event, rnd, actor_id=ctx.user.id)
    elif body.action == "close":
        result = await round_service.close_round(session, ctx.event, rnd, actor_id=ctx.user.id)
    elif body.action == "reopen":
        await round_service.reopen_round(session, ctx.event, rnd, actor_id=ctx.user.id)
    elif body.action == "finalize":
        await round_service.finalize_round(session, ctx.event, rnd, actor_id=ctx.user.id)
    elif body.action == "compute":
        if rnd.status not in ("closed", "open"):
            raise InvalidState("Results can be computed for open or closed rounds.")
        result = await round_service.compute_round(session, ctx.event, rnd)
    else:
        await round_service.set_published(session, ctx.event, rnd, body.action == "publish", actor_id=ctx.user.id)
    await session.commit()
    return {"round": ser.round_(rnd), "result": result}


@router.get("/rounds/{round_id}/panels")
async def get_panels(round_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rnd = await round_service.get_round(session, ctx.event, round_id)
    panels = (await session.execute(select(Panel).where(Panel.round_id == rnd.id).order_by(Panel.name))).scalars().all()
    judges = (await session.execute(select(PanelJudge).where(PanelJudge.panel_id.in_([p.id for p in panels])))).scalars().all() if panels else []
    by_panel: dict[uuid.UUID, list[uuid.UUID]] = {}
    for pj in judges:
        by_panel.setdefault(pj.panel_id, []).append(pj.user_id)
    return {"panels": [{"id": p.id, "name": p.name, "location": p.location, "judge_ids": by_panel.get(p.id, [])} for p in panels]}


@router.put("/rounds/{round_id}/panels")
async def save_panels(round_id: uuid.UUID, body: rq.PanelsIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rnd = await round_service.get_round(session, ctx.event, round_id, lock=True)
    panels = await round_service.save_panels(session, ctx.event, rnd, [p.model_dump() for p in body.panels], actor_id=ctx.user.id)
    await session.commit()
    return {"panels": len(panels)}


@router.post("/rounds/{round_id}/assign")
async def generate_assignments(round_id: uuid.UUID, body: rq.AssignIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rnd = await round_service.get_round(session, ctx.event, round_id, lock=True)
    result = await round_service.generate_assignments(session, ctx.event, rnd, actor_id=ctx.user.id, seed=body.seed)
    await session.commit()
    return result


@router.get("/rounds/{round_id}/assignments")
async def list_assignments(round_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rnd = await round_service.get_round(session, ctx.event, round_id)
    judge = select(User.id, User.full_name).subquery()
    rows = (
        await session.execute(
            select(JudgeAssignment, Team.name, Team.desk, judge.c.full_name, Panel.name)
            .join(Team, Team.id == JudgeAssignment.team_id)
            .join(judge, judge.c.id == JudgeAssignment.judge_id)
            .outerjoin(Panel, Panel.id == JudgeAssignment.panel_id)
            .where(JudgeAssignment.round_id == rnd.id)
            .order_by(Team.name, judge.c.full_name)
        )
    ).tuples().all()
    return {
        "assignments": [
            {
                "id": a.id, "team_id": a.team_id, "team_name": tname, "desk": desk, "judge_id": a.judge_id, "judge_name": jname,
                "panel": pname, "status": a.status, "slot_start": a.slot_start, "slot_end": a.slot_end, "submitted_at": a.submitted_at,
                "recuse_reason": a.recuse_reason,
            }
            for a, tname, desk, jname, pname in rows
        ],
        "progress": await round_service.progress(session, ctx.event, rnd),
        "stats": (rnd.stats or {}).get("assignment"),
    }


@router.post("/rounds/{round_id}/assignments")
async def edit_assignment(round_id: uuid.UUID, body: rq.AssignmentEditIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    rnd = await round_service.get_round(session, ctx.event, round_id, lock=True)
    await round_service.set_assignment(session, ctx.event, rnd, team_id=body.team_id, judge_id=body.judge_id, remove=body.remove, actor_id=ctx.user.id)
    await session.commit()
    return {"ok": True}


@router.get("/rounds/{round_id}/results")
async def round_results(round_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rnd = await round_service.get_round(session, ctx.event, round_id)
    rows = (
        await session.execute(select(RoundResult, Team.name).join(Team, Team.id == RoundResult.team_id).where(RoundResult.round_id == rnd.id).order_by(RoundResult.score.desc().nulls_last()))
    ).tuples().all()
    return {
        "round": ser.round_(rnd),
        "results": [
            {"team_id": r.team_id, "team_name": name, "raw_score": float(r.raw_score) if r.raw_score is not None else None, "score": float(r.score) if r.score is not None else None,
             "judge_count": r.judge_count, "breakdown": r.breakdown, "flags": r.flags, "advanced": r.advanced}
            for r, name in rows
        ],
    }


# ---------------------------------------------------------------------------------------------
# conflicts of interest


@router.get("/conflicts")
async def list_conflicts(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    judge = select(User.id, User.full_name).subquery()
    rows = (
        await session.execute(
            select(ConflictOfInterest, judge.c.full_name, Team.name)
            .join(judge, judge.c.id == ConflictOfInterest.judge_id)
            .join(Team, Team.id == ConflictOfInterest.team_id)
            .where(ConflictOfInterest.event_id == ctx.event.id)
        )
    ).tuples().all()
    return {"conflicts": [{"id": c.id, "judge_id": c.judge_id, "judge_name": j, "team_id": c.team_id, "team_name": t, "reason": c.reason, "created_at": c.created_at} for c, j, t in rows]}


@router.post("/conflicts")
async def add_conflict(body: rq.ConflictIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    if body.judge_id is None:
        raise AppError("Choose a judge.", code="invalid_conflict")
    judge = await session.get(User, body.judge_id)
    member = (await session.execute(select(EventMember).where(EventMember.event_id == ctx.event.id, EventMember.user_id == body.judge_id, EventMember.role == EventRole.JUDGE.value))).scalar_one_or_none()
    if judge is None or member is None:
        raise NotFound("Judge not found.")
    await judging.declare_conflict(session, ctx.event, judge, body.team_id, body.reason, declared_by=ctx.user.id)
    await session.commit()
    return {"ok": True}


@router.delete("/conflicts/{conflict_id}")
async def delete_conflict(conflict_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    conflict = await session.get(ConflictOfInterest, conflict_id)
    if conflict is None or conflict.event_id != ctx.event.id:
        raise NotFound("Conflict not found.")
    await session.delete(conflict)
    await audit(session, actor_id=ctx.user.id, event_id=ctx.event.id, action="conflict.delete", entity_type="conflict", entity_id=conflict_id, summary="Removed a conflict of interest")
    await session.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------------------------
# evaluations


@router.get("/evaluations")
async def list_evaluations(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    latest = await eval_service.latest_by_team(session, ctx.event.id)
    overrides = await eval_service.overrides_for(session, [e.id for e in latest.values()])
    team_rows = (await session.execute(select(Team.id, Team.name, Team.repo_head_sha).where(Team.event_id == ctx.event.id))).tuples().all()
    names = {tid: name for tid, name, _ in team_rows}
    heads = {tid: head for tid, _, head in team_rows}
    items = []
    for team_id, evaluation in latest.items():
        score, criteria = eval_service.effective(evaluation, overrides.get(evaluation.id))
        items.append({
            **ser.evaluation_summary(evaluation, score),
            "team_name": names.get(team_id),
            "head_sha": heads.get(team_id),
            "criteria": {k: v.get("score") for k, v in criteria.items()},
        })
    items.sort(key=lambda x: (x["team_name"] or "").casefold())
    return {
        "evaluations": items,
        "stats": await eval_service.queue_stats(session, ctx.event.id),
        "pinned_model": ctx.event.eval_model,
        "pinned_digest": ctx.event.eval_model_digest,
    }


@router.get("/evaluations/{evaluation_id}")
async def get_evaluation(evaluation_id: uuid.UUID, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    evaluation = await session.get(Evaluation, evaluation_id)
    if evaluation is None or evaluation.event_id != ctx.event.id:
        raise NotFound("Evaluation not found.")
    overrides = await eval_service.overrides_for(session, [evaluation.id])
    score, criteria = eval_service.effective(evaluation, overrides.get(evaluation.id))
    history = (
        await session.execute(
            select(EvaluationOverride, User.full_name).outerjoin(User, User.id == EvaluationOverride.created_by).where(EvaluationOverride.evaluation_id == evaluation.id).order_by(EvaluationOverride.created_at)
        )
    ).tuples().all()
    team = await session.get(Team, evaluation.team_id)
    return {
        **ser.evaluation_full(
            evaluation, score, criteria,
            [{"criterion_key": o.criterion_key, "original_score": float(o.original_score) if o.original_score is not None else None, "new_score": float(o.new_score), "reason": o.reason, "by": name, "at": o.created_at} for o, name in history],
        ),
        "team_name": team.name if team else None,
        "repo_url": team.repo_url if team else None,
    }


@router.post("/evaluations/run")
async def run_evaluations(body: rq.EvalRunIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    if body.kind == EvaluationKind.FINAL:
        count = await eval_service.queue_final_evaluations(session, ctx.event, body.team_ids, actor_id=ctx.user.id)
    else:
        stmt = select(Team).where(Team.event_id == ctx.event.id, Team.status == TeamStatus.ACTIVE.value, Team.repo_head_sha.is_not(None))
        if body.team_ids:
            stmt = stmt.where(Team.id.in_(body.team_ids))
        count = 0
        for team in (await session.execute(stmt)).scalars():
            if await eval_service.queue_evaluation(session, ctx.event, team, kind=EvaluationKind.CHECKPOINT.value, sha=team.repo_head_sha, priority=jobs.PRIO_NORMAL):  # type: ignore[arg-type]
                count += 1
        await audit(session, actor_id=ctx.user.id, event_id=ctx.event.id, action="evaluation.queue_checkpoint", entity_type="event", entity_id=ctx.event.id, summary=f"Queued {count} checkpoint evaluation(s)")
    await session.commit()
    return {"queued": count}


@router.post("/evaluations/{evaluation_id}/override")
async def override_evaluation(evaluation_id: uuid.UUID, body: rq.OverrideIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await eval_service.override(session, ctx.event, evaluation_id, criterion_key=body.criterion_key, score=body.score, reason=body.reason, actor_id=ctx.user.id)
    await session.commit()
    return {"ok": True}


@router.post("/evaluations/{evaluation_id}/review")
async def review_evaluation(evaluation_id: uuid.UUID, body: rq.ReviewIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await eval_service.mark_reviewed(session, ctx.event, evaluation_id, actor_id=ctx.user.id, note=body.note)
    await session.commit()
    return {"ok": True}


@router.post("/evaluations/reset-pin")
async def reset_pin(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    await eval_service.reset_pin(session, ctx.event, actor_id=ctx.user.id)
    await session.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------------------------
# integrity


@router.get("/integrity")
async def list_flags(status: str | None = Query(default=None), ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    stmt = select(IntegrityFlag).where(IntegrityFlag.event_id == ctx.event.id)
    if status:
        stmt = stmt.where(IntegrityFlag.status == status)
    flags = (await session.execute(stmt.order_by(IntegrityFlag.created_at.desc()).limit(1000))).scalars().all()
    names = dict((await session.execute(select(Team.id, Team.name).where(Team.event_id == ctx.event.id))).tuples().all())
    return {"flags": [ser.flag(f, names) for f in flags]}


@router.patch("/integrity/{flag_id}")
async def review_flag(flag_id: uuid.UUID, body: rq.FlagReviewIn, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    flag = await integrity_service.review_flag(session, ctx.event.id, flag_id, status=body.status, note=body.note, actor_id=ctx.user.id)
    await session.commit()
    return {"id": flag.id, "status": flag.status}


@router.post("/integrity/similarity")
async def run_similarity(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    job_id = await jobs.enqueue(session, "integrity.similarity", {"event_id": str(ctx.event.id)}, requires=jobs.CAP_REPO, priority=jobs.PRIO_NORMAL, unique_key=f"integrity.similarity:{ctx.event.id}", event_id=ctx.event.id)
    await session.commit()
    return {"queued": job_id is not None}


# ---------------------------------------------------------------------------------------------
# standings, system, audit


@router.get("/standings")
async def staff_standings(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    published = await standings.latest_published(session, ctx.event.id)
    return {
        "standings": await standings.compute_standings(session, ctx.event, audience="staff"),
        "published_version": published.version if published else None,
        "published_at": published.published_at if published else None,
    }


@router.get("/system")
async def system_status(ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    now = utcnow()
    workers = (await session.execute(select(Worker).order_by(Worker.last_heartbeat_at.desc()).limit(50))).scalars().all()
    by_kind = (
        await session.execute(select(Job.kind, Job.status, func.count()).where(Job.event_id == ctx.event.id).group_by(Job.kind, Job.status))
    ).tuples().all()
    dead = (await session.execute(select(Job).where(Job.event_id == ctx.event.id, Job.status == JobStatus.DEAD.value).order_by(Job.finished_at.desc()).limit(50))).scalars().all()
    waiting = (await session.execute(select(Job).where(Job.event_id == ctx.event.id, Job.status == JobStatus.QUEUED.value, Job.last_error.is_not(None)).order_by(Job.run_at.asc().nulls_first()).limit(30))).scalars().all()
    return {
        "workers": [
            {"id": w.id, "hostname": w.hostname, "capabilities": w.capabilities, "info": w.info, "version": w.version, "running": w.running_jobs,
             "last_heartbeat_at": w.last_heartbeat_at, "online": ensure_aware(w.last_heartbeat_at) > now - timedelta(seconds=60)}
            for w in workers
        ],
        "jobs": [{"kind": k, "status": s, "count": c} for k, s, c in by_kind],
        "dead": [{"id": j.id, "kind": j.kind, "payload": j.payload, "attempts": j.attempts, "last_error": j.last_error, "finished_at": j.finished_at} for j in dead],
        "waiting": [{"id": j.id, "kind": j.kind, "requires": j.requires, "run_at": j.run_at, "last_error": j.last_error, "attempts": j.attempts} for j in waiting],
    }


@router.post("/jobs/{job_id}/retry")
async def retry_job(job_id: int, ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    job = await session.get(Job, job_id)
    if job is None or job.event_id != ctx.event.id or job.status != JobStatus.DEAD:
        raise NotFound("Dead job not found.")
    job.status = JobStatus.QUEUED.value
    job.attempts = 0
    job.run_at = None
    job.last_error = None
    if job.kind == "eval.run":
        evaluation = await session.get(Evaluation, uuid.UUID(job.payload.get("evaluation_id")))
        if evaluation is not None and evaluation.status == "failed":
            evaluation.status = "queued"
    await audit(session, actor_id=ctx.user.id, event_id=ctx.event.id, action="job.retry", entity_type="job", entity_id=job.id, summary=f"Retried {job.kind} job")
    await session.commit()
    return {"ok": True}


@router.get("/audit")
async def audit_log(before_id: int | None = Query(default=None), limit: int = Query(default=100, le=500), ctx: EventContext = Depends(organizer_access), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    stmt = select(AuditLog, User.full_name).outerjoin(User, User.id == AuditLog.actor_id).where(AuditLog.event_id == ctx.event.id)
    if before_id:
        stmt = stmt.where(AuditLog.id < before_id)
    rows = (await session.execute(stmt.order_by(AuditLog.id.desc()).limit(limit))).tuples().all()
    return {
        "entries": [
            {"id": a.id, "actor": name, "action": a.action, "entity_type": a.entity_type, "entity_id": a.entity_id, "summary": a.summary, "note": a.note, "data": a.data, "created_at": a.created_at}
            for a, name in rows
        ]
    }
