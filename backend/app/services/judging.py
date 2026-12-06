"""Judge portal: assignments, blind scoring, recusal and conflicts of interest."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, Forbidden, InvalidState, NotFound
from app.core.timeutil import utcnow
from app.models import (
    ConflictOfInterest,
    Criterion,
    Event,
    JudgeAssignment,
    JudgeScore,
    Panel,
    ProblemStatement,
    PSFeature,
    Round,
    Rubric,
    Team,
    TimelineEntry,
    User,
)
from app.models.enums import AssignmentStatus, RoundStatus, TimelineKind
from app.realtime.publisher import aud_staff, publish
from app.services import evaluations as eval_service
from app.services.audit import audit
from app.services.teams import team_members


async def my_assignments(session: AsyncSession, event: Event, judge: User) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(JudgeAssignment, Round, Team, Panel, ProblemStatement)
            .join(Round, Round.id == JudgeAssignment.round_id)
            .join(Team, Team.id == JudgeAssignment.team_id)
            .outerjoin(Panel, Panel.id == JudgeAssignment.panel_id)
            .outerjoin(ProblemStatement, ProblemStatement.id == Team.problem_statement_id)
            .where(Round.event_id == event.id, JudgeAssignment.judge_id == judge.id, Round.status != RoundStatus.DRAFT.value)
            .order_by(Round.position, JudgeAssignment.slot_start.nulls_last(), JudgeAssignment.sequence)
        )
    ).tuples().all()
    rounds: dict[uuid.UUID, dict[str, Any]] = {}
    for assignment, rnd, team, panel, ps in rows:
        bucket = rounds.setdefault(
            rnd.id,
            {"round_id": rnd.id, "name": rnd.name, "status": rnd.status, "closes_at": rnd.closes_at, "assignments": []},
        )
        bucket["assignments"].append(
            {
                "id": assignment.id,
                "team_id": team.id,
                "team_name": team.name,
                "desk": team.desk,
                "problem": f"{ps.code} · {ps.title}" if ps else None,
                "status": assignment.status,
                "slot_start": assignment.slot_start,
                "slot_end": assignment.slot_end,
                "panel": panel.name if panel else None,
                "location": panel.location if panel else None,
                "submitted_at": assignment.submitted_at,
            }
        )
    return list(rounds.values())


async def _own_assignment(session: AsyncSession, event: Event, judge: User, assignment_id: uuid.UUID, *, lock: bool = False) -> tuple[JudgeAssignment, Round]:
    stmt = select(JudgeAssignment, Round).join(Round, Round.id == JudgeAssignment.round_id).where(JudgeAssignment.id == assignment_id)
    if lock:
        stmt = stmt.with_for_update(of=JudgeAssignment)
    row = (await session.execute(stmt)).first()
    if row is None:
        raise NotFound("Assignment not found.")
    assignment, rnd = row
    if rnd.event_id != event.id or assignment.judge_id != judge.id:
        raise NotFound("Assignment not found.")
    return assignment, rnd


async def assignment_detail(session: AsyncSession, event: Event, judge: User, assignment_id: uuid.UUID) -> dict[str, Any]:
    assignment, rnd = await _own_assignment(session, event, judge, assignment_id)
    team = await session.get(Team, assignment.team_id)
    assert team is not None
    rubric = await session.get(Rubric, rnd.rubric_id) if rnd.rubric_id else None
    criteria = (
        await session.execute(select(Criterion).where(Criterion.rubric_id == rnd.rubric_id).order_by(Criterion.position))
    ).scalars().all() if rubric else []
    scores = {
        s.criterion_id: s for s in (await session.execute(select(JudgeScore).where(JudgeScore.assignment_id == assignment.id))).scalars()
    }
    ps = await session.get(ProblemStatement, team.problem_statement_id) if team.problem_statement_id else None
    features = (
        await session.execute(select(PSFeature).where(PSFeature.problem_statement_id == ps.id).order_by(PSFeature.position))
    ).scalars().all() if ps else []
    updates = (
        await session.execute(
            select(TimelineEntry)
            .where(TimelineEntry.team_id == team.id, TimelineEntry.kind == TimelineKind.UPDATE.value)
            .order_by(TimelineEntry.created_at.desc())
            .limit(12)
        )
    ).scalars().all()
    members = await team_members(session, team.id)
    ai_score = None
    if event.judges_see_ai_scores:
        finals = await eval_service.final_for_submission(session, event.id)
        evaluation = finals.get(team.id)
        if evaluation is not None:
            overrides = await eval_service.overrides_for(session, [evaluation.id])
            ai_score, _ = eval_service.effective(evaluation, overrides.get(evaluation.id))
    return {
        "assignment": {
            "id": assignment.id,
            "status": assignment.status,
            "overall_comment": assignment.overall_comment,
            "slot_start": assignment.slot_start,
            "slot_end": assignment.slot_end,
            "submitted_at": assignment.submitted_at,
        },
        "round": {"id": rnd.id, "name": rnd.name, "status": rnd.status, "closes_at": rnd.closes_at},
        "team": {
            "id": team.id,
            "name": team.name,
            "desk": team.desk,
            "repo_url": team.repo_url,
            "members": [user.full_name for _, user in members],
        },
        "problem": {"code": ps.code, "title": ps.title, "description": ps.description, "features": [f.title for f in features]} if ps else None,
        "updates": [{"title": u.title, "body": u.body, "created_at": u.created_at, "commit_count": u.commit_count} for u in updates],
        "rubric": {
            "name": rubric.name if rubric else None,
            "scale_min": rubric.scale_min if rubric else 0,
            "scale_max": rubric.scale_max if rubric else 10,
            "criteria": [
                {"id": c.id, "key": c.key, "title": c.title, "description": c.description, "weight": float(c.weight), "anchors": c.anchors}
                for c in criteria
            ],
        },
        "scores": {str(cid): {"score": float(s.score), "comment": s.comment} for cid, s in scores.items()},
        "ai_score": ai_score,
    }


async def save_scores(
    session: AsyncSession,
    event: Event,
    judge: User,
    assignment_id: uuid.UUID,
    *,
    scores: list[dict[str, Any]],
    overall_comment: str | None,
    submit: bool,
) -> JudgeAssignment:
    assignment, rnd = await _own_assignment(session, event, judge, assignment_id, lock=True)
    if rnd.status != RoundStatus.OPEN:
        raise InvalidState("Scoring is closed for this round.", code="round_not_open")
    if assignment.status == AssignmentStatus.RECUSED:
        raise InvalidState("You recused yourself from this team.")
    rubric = await session.get(Rubric, rnd.rubric_id) if rnd.rubric_id else None
    if rubric is None:
        raise InvalidState("This round has no rubric.")
    criteria = {c.id: c for c in (await session.execute(select(Criterion).where(Criterion.rubric_id == rubric.id))).scalars()}
    existing = {s.criterion_id: s for s in (await session.execute(select(JudgeScore).where(JudgeScore.assignment_id == assignment.id))).scalars()}
    now = utcnow()
    changed: dict[str, Any] = {}
    for item in scores:
        try:
            criterion_id = uuid.UUID(str(item.get("criterion_id")))
        except ValueError as exc:
            raise AppError("Unknown criterion.", code="invalid_score") from exc
        criterion = criteria.get(criterion_id)
        if criterion is None:
            raise AppError("Unknown criterion.", code="invalid_score")
        value = item.get("score")
        if value is None:
            if criterion_id in existing:
                await session.delete(existing.pop(criterion_id))
            continue
        number = Decimal(str(value))
        if not Decimal(rubric.scale_min) <= number <= Decimal(rubric.scale_max) or (number * 2) % 1 != 0:
            raise AppError(
                f"Scores for '{criterion.title}' must be between {rubric.scale_min} and {rubric.scale_max} in steps of 0.5.",
                code="invalid_score",
            )
        comment = (str(item.get("comment") or "").strip()[:1000]) or None
        row = existing.get(criterion_id)
        if row is None:
            row = JudgeScore(assignment_id=assignment.id, criterion_id=criterion_id, score=number, comment=comment, updated_at=now)
            session.add(row)
            existing[criterion_id] = row
            changed[criterion.key] = str(number)
        elif row.score != number or row.comment != comment:
            if row.score != number:
                changed[criterion.key] = f"{row.score}→{number}"
            row.score, row.comment, row.updated_at = number, comment, now
    if overall_comment is not None:
        assignment.overall_comment = overall_comment.strip()[:3000] or None
    was_submitted = assignment.status == AssignmentStatus.SUBMITTED
    if submit or was_submitted:
        missing = [c.title for cid, c in criteria.items() if cid not in existing]
        if missing:
            raise AppError("Score every criterion before submitting: " + ", ".join(missing), code="incomplete_scores")
        if not was_submitted:
            assignment.status = AssignmentStatus.SUBMITTED.value
            assignment.submitted_at = now
    if changed or submit:
        await audit(
            session,
            actor_id=judge.id,
            event_id=event.id,
            action="score.revise" if was_submitted else ("score.submit" if submit else "score.draft"),
            entity_type="assignment",
            entity_id=assignment.id,
            summary=f"{'Revised' if was_submitted else ('Submitted' if submit else 'Saved draft')} scores for a team in {rnd.name}",
            data={"team_id": assignment.team_id, "changes": changed},
        )
        await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="round.progress", payload={"round_id": str(rnd.id)})
    return assignment


async def recuse(session: AsyncSession, event: Event, judge: User, assignment_id: uuid.UUID, reason: str) -> JudgeAssignment:
    assignment, rnd = await _own_assignment(session, event, judge, assignment_id, lock=True)
    if rnd.status in (RoundStatus.CLOSED, RoundStatus.FINALIZED):
        raise InvalidState("This round is closed.")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise AppError("Briefly explain the conflict of interest.", code="reason_required")
    assignment.status = AssignmentStatus.RECUSED.value
    assignment.recuse_reason = reason[:300]
    await declare_conflict(session, event, judge, assignment.team_id, reason, declared_by=judge.id, cascade=False)
    await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="round.recusal", payload={"round_id": str(rnd.id), "team_id": str(assignment.team_id)})
    return assignment


async def declare_conflict(
    session: AsyncSession, event: Event, judge: User, team_id: uuid.UUID, reason: str, *, declared_by: uuid.UUID, cascade: bool = True
) -> ConflictOfInterest:
    team = await session.get(Team, team_id)
    if team is None or team.event_id != event.id:
        raise NotFound("Team not found.")
    existing = (
        await session.execute(
            select(ConflictOfInterest).where(ConflictOfInterest.event_id == event.id, ConflictOfInterest.judge_id == judge.id, ConflictOfInterest.team_id == team_id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    conflict = ConflictOfInterest(event_id=event.id, judge_id=judge.id, team_id=team_id, reason=(reason or "Declared")[:300], declared_by=declared_by)
    session.add(conflict)
    if cascade:
        pending = (
            await session.execute(
                select(JudgeAssignment)
                .join(Round, Round.id == JudgeAssignment.round_id)
                .where(
                    Round.event_id == event.id,
                    JudgeAssignment.judge_id == judge.id,
                    JudgeAssignment.team_id == team_id,
                    JudgeAssignment.status == AssignmentStatus.PENDING.value,
                    Round.status.in_([RoundStatus.DRAFT.value, RoundStatus.OPEN.value]),
                )
            )
        ).scalars().all()
        for assignment in pending:
            assignment.status = AssignmentStatus.RECUSED.value
            assignment.recuse_reason = "Conflict of interest declared"
    await audit(
        session,
        actor_id=declared_by,
        event_id=event.id,
        action="conflict.declare",
        entity_type="conflict",
        entity_id=None,
        summary=f"Conflict of interest recorded between a judge and {team.name}",
        data={"judge_id": judge.id, "team_id": team_id},
    )
    return conflict


async def ensure_judge_for_team(session: AsyncSession, event: Event, judge: User, team_id: uuid.UUID) -> None:
    assigned = (
        await session.execute(
            select(JudgeAssignment.id)
            .join(Round, Round.id == JudgeAssignment.round_id)
            .where(Round.event_id == event.id, JudgeAssignment.judge_id == judge.id, JudgeAssignment.team_id == team_id)
        )
    ).first()
    if not assigned:
        raise Forbidden("You are not assigned to this team.")
