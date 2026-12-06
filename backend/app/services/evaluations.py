"""AI evaluations: queueing, effective scores with audited overrides, review workflow."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, InvalidState, NotFound
from app.core.timeutil import utcnow
from app.models import Evaluation, EvaluationOverride, Event, Round, Submission, Team
from app.models.enums import EvaluationKind, EvaluationStatus, EventStatus, RoundKind, TeamStatus
from app.realtime.publisher import aud_staff, publish
from app.services import jobs
from app.services.audit import audit

ACTIVE_EVAL = (EvaluationStatus.QUEUED.value, EvaluationStatus.RUNNING.value)
DONE_EVAL = (EvaluationStatus.SUCCEEDED.value, EvaluationStatus.NEEDS_REVIEW.value)


async def ai_round(session: AsyncSession, event_id: uuid.UUID) -> Round | None:
    return (
        await session.execute(select(Round).where(Round.event_id == event_id, Round.kind == RoundKind.AI.value))
    ).scalar_one_or_none()


async def queue_evaluation(
    session: AsyncSession,
    event: Event,
    team: Team,
    *,
    kind: str,
    sha: str,
    priority: int = jobs.PRIO_NORMAL,
) -> Evaluation | None:
    """Create an evaluation row and its job unless an identical one is already pending."""
    from app.evaluation.pipeline import PIPELINE_VERSION

    pending = (
        await session.execute(
            select(Evaluation).where(
                Evaluation.team_id == team.id, Evaluation.kind == kind, Evaluation.status.in_(ACTIVE_EVAL)
            )
        )
    ).scalars().all()
    for existing in pending:
        if existing.sha == sha:
            return existing
        existing.status = EvaluationStatus.SUPERSEDED.value
    rnd = await ai_round(session, event.id)
    evaluation = Evaluation(
        event_id=event.id,
        team_id=team.id,
        round_id=rnd.id if (rnd and kind == EvaluationKind.FINAL) else None,
        kind=kind,
        sha=sha,
        status=EvaluationStatus.QUEUED.value,
        pipeline_version=PIPELINE_VERSION,
        depth=event.eval_depth,
    )
    session.add(evaluation)
    await session.flush()
    requires = jobs.CAP_LLM
    if kind == EvaluationKind.FINAL and event.eval_model_digest:
        requires = f"llm:{event.eval_model_digest[:12]}"
    await jobs.enqueue(
        session,
        "eval.run",
        {"evaluation_id": str(evaluation.id)},
        requires=requires,
        priority=priority,
        unique_key=f"eval.run:{evaluation.id}",
        event_id=event.id,
        max_attempts=6,
    )
    return evaluation


async def queue_final_evaluations(session: AsyncSession, event: Event, team_ids: list[uuid.UUID] | None = None, *, actor_id: uuid.UUID | None) -> int:
    if event.status not in (EventStatus.SUBMISSION_CLOSED, EventStatus.RESULTS_PUBLISHED):
        raise InvalidState("Final evaluations run after submissions close.")
    stmt = (
        select(Team, Submission)
        .join(Submission, Submission.team_id == Team.id)
        .where(Team.event_id == event.id, Team.status == TeamStatus.ACTIVE.value, Submission.sha.is_not(None))
    )
    if team_ids:
        stmt = stmt.where(Team.id.in_(team_ids))
    count = 0
    for team, submission in (await session.execute(stmt)).tuples().all():
        if await queue_evaluation(session, event, team, kind=EvaluationKind.FINAL.value, sha=submission.sha, priority=jobs.PRIO_HIGH):  # type: ignore[arg-type]
            count += 1
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="evaluation.queue_final",
        entity_type="event",
        entity_id=event.id,
        summary=f"Queued {count} final evaluation(s)",
    )
    await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="evaluation.queued", payload={"count": count})
    return count


async def overrides_for(session: AsyncSession, evaluation_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, EvaluationOverride]]:
    if not evaluation_ids:
        return {}
    rows = (
        await session.execute(
            select(EvaluationOverride)
            .where(EvaluationOverride.evaluation_id.in_(evaluation_ids))
            .order_by(EvaluationOverride.created_at)
        )
    ).scalars().all()
    out: dict[uuid.UUID, dict[str, EvaluationOverride]] = {}
    for row in rows:
        out.setdefault(row.evaluation_id, {})[row.criterion_key] = row  # latest wins
    return out


def effective(evaluation: Evaluation, overrides: dict[str, EvaluationOverride] | None) -> tuple[float | None, dict[str, Any]]:
    criteria = {k: dict(v) for k, v in (evaluation.criteria or {}).items()}
    for key, override in (overrides or {}).items():
        if key in criteria:
            criteria[key]["original_score"] = criteria[key].get("score")
            criteria[key]["score"] = float(override.new_score)
            criteria[key]["overridden"] = True
            criteria[key]["override_reason"] = override.reason
    applicable = {k: v for k, v in criteria.items() if v.get("score") is not None}
    total_weight = sum(float(v["weight"]) for v in applicable.values())
    if not total_weight:
        return None, criteria
    total = sum(float(v["weight"]) * float(v["score"]) for v in applicable.values()) / total_weight
    return round(total, 3), criteria


async def override(
    session: AsyncSession, event: Event, evaluation_id: uuid.UUID, *, criterion_key: str, score: float, reason: str, actor_id: uuid.UUID
) -> Evaluation:
    evaluation = await session.get(Evaluation, evaluation_id)
    if evaluation is None or evaluation.event_id != event.id:
        raise NotFound("Evaluation not found.")
    if evaluation.status not in DONE_EVAL:
        raise InvalidState("Only completed evaluations can be overridden.")
    if criterion_key not in (evaluation.criteria or {}):
        raise AppError("Unknown criterion for this evaluation.", code="invalid_override")
    if not 0 <= score <= 100:
        raise AppError("Scores range from 0 to 100.", code="invalid_override")
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise AppError("Explain the override in at least 10 characters; it is shown in the audit log.", code="reason_required")
    original = (evaluation.criteria or {})[criterion_key].get("score")
    session.add(
        EvaluationOverride(
            evaluation_id=evaluation.id,
            criterion_key=criterion_key,
            original_score=Decimal(str(original)) if original is not None else None,
            new_score=Decimal(str(round(score, 3))),
            reason=reason,
            created_by=actor_id,
        )
    )
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="evaluation.override",
        entity_type="evaluation",
        entity_id=evaluation.id,
        summary=f"Overrode {criterion_key}: {original} → {score}",
        note=reason,
        data={"team_id": evaluation.team_id},
    )
    await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="evaluation.updated", payload={"evaluation_id": str(evaluation.id)})
    return evaluation


async def mark_reviewed(session: AsyncSession, event: Event, evaluation_id: uuid.UUID, *, actor_id: uuid.UUID, note: str | None) -> Evaluation:
    evaluation = await session.get(Evaluation, evaluation_id)
    if evaluation is None or evaluation.event_id != event.id:
        raise NotFound("Evaluation not found.")
    if evaluation.status != EvaluationStatus.NEEDS_REVIEW:
        raise InvalidState("This evaluation is not waiting for review.")
    evaluation.status = EvaluationStatus.SUCCEEDED.value
    await audit(session, actor_id=actor_id, event_id=event.id, action="evaluation.reviewed", entity_type="evaluation", entity_id=evaluation.id, summary="Marked evaluation as reviewed", note=note)
    await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="evaluation.updated", payload={"evaluation_id": str(evaluation.id)})
    return evaluation


async def latest_by_team(session: AsyncSession, event_id: uuid.UUID, kind: str | None = None) -> dict[uuid.UUID, Evaluation]:
    stmt = select(Evaluation).where(Evaluation.event_id == event_id, Evaluation.status != EvaluationStatus.SUPERSEDED.value)
    if kind:
        stmt = stmt.where(Evaluation.kind == kind)
    rows = (await session.execute(stmt.order_by(Evaluation.created_at))).scalars().all()
    out: dict[uuid.UUID, Evaluation] = {}
    for evaluation in rows:
        current = out.get(evaluation.team_id)
        # Prefer finals over checkpoints, and later over earlier.
        if current is None or (evaluation.kind == EvaluationKind.FINAL or current.kind != EvaluationKind.FINAL):
            out[evaluation.team_id] = evaluation
    return out


async def final_for_submission(session: AsyncSession, event_id: uuid.UUID) -> dict[uuid.UUID, Evaluation]:
    """Latest completed final evaluation per team whose SHA matches the frozen submission."""
    rows = (
        await session.execute(
            select(Evaluation)
            .join(Submission, (Submission.team_id == Evaluation.team_id) & (Submission.sha == Evaluation.sha))
            .where(
                Evaluation.event_id == event_id,
                Evaluation.kind == EvaluationKind.FINAL.value,
                Evaluation.status.in_(DONE_EVAL),
            )
            .order_by(Evaluation.finished_at)
        )
    ).scalars().all()
    return {e.team_id: e for e in rows}


async def queue_stats(session: AsyncSession, event_id: uuid.UUID) -> dict[str, int]:
    rows = await session.execute(
        select(Evaluation.kind, Evaluation.status, func.count())
        .where(Evaluation.event_id == event_id)
        .group_by(Evaluation.kind, Evaluation.status)
    )
    out: dict[str, int] = {}
    for kind, status, count in rows.all():
        out[f"{kind}.{status}"] = count
    return out


async def reset_pin(session: AsyncSession, event: Event, *, actor_id: uuid.UUID) -> None:
    done = (
        await session.execute(
            select(func.count()).select_from(Evaluation).where(
                Evaluation.event_id == event.id, Evaluation.kind == EvaluationKind.FINAL.value, Evaluation.status.in_(DONE_EVAL)
            )
        )
    ).scalar_one()
    if done:
        raise InvalidState("Final evaluations already completed with the pinned model; resetting would make scores inconsistent.")
    event.eval_model = None
    event.eval_model_digest = None
    await audit(session, actor_id=actor_id, event_id=event.id, action="evaluation.reset_pin", entity_type="event", entity_id=event.id, summary="Reset the pinned evaluation model")
    _ = utcnow
