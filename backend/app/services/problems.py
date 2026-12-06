"""Problem statements and their evaluation standard (required features, paths, expected stack)."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, Conflict, InvalidState, NotFound
from app.models import Event, ProblemStatement, PSFeature, Team
from app.models.enums import EventStatus
from app.realtime.publisher import aud_event, publish
from app.services.audit import audit

_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,15}$")


def _clean_list(values: Any, *, limit: int, item_len: int) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise AppError("Expected a list.", code="invalid_problem")
    out = []
    for value in values[:limit]:
        text = " ".join(str(value).split())[:item_len]
        if text and text not in out:
            out.append(text)
    return out


async def upsert_problem(
    session: AsyncSession, event: Event, data: dict[str, Any], *, actor_id: uuid.UUID, problem_id: uuid.UUID | None = None
) -> ProblemStatement:
    code = str(data.get("code", "")).strip()
    title = " ".join(str(data.get("title", "")).split())
    if not _CODE_RE.match(code):
        raise AppError("Use a short code such as PS-01 (letters, numbers, - _ .).", code="invalid_problem")
    if not 3 <= len(title) <= 200:
        raise AppError("Give the problem statement a title (3–200 characters).", code="invalid_problem")
    max_teams = data.get("max_teams")
    if max_teams is not None and not 1 <= int(max_teams) <= 10000:
        raise AppError("Max teams must be at least 1.", code="invalid_problem")

    clash_stmt = select(ProblemStatement.id).where(
        ProblemStatement.event_id == event.id, func.lower(ProblemStatement.code) == code.lower()
    )
    if problem_id is not None:
        clash_stmt = clash_stmt.where(ProblemStatement.id != problem_id)
    if (await session.execute(clash_stmt)).first():
        raise Conflict(f"Code {code} is already used by another problem statement.", code="problem_code_taken")
    if problem_id is None:
        ps = ProblemStatement(event_id=event.id)
        session.add(ps)
    else:
        ps = await session.get(ProblemStatement, problem_id)
        if ps is None or ps.event_id != event.id:
            raise NotFound("Problem statement not found.")
    ps.code = code
    ps.title = title
    ps.description = str(data.get("description") or "")[:20000]
    ps.track = (str(data.get("track") or "").strip()[:80]) or None
    ps.max_teams = int(max_teams) if max_teams is not None else None
    ps.is_active = bool(data.get("is_active", True))
    ps.required_paths = _clean_list(data.get("required_paths"), limit=30, item_len=120)
    ps.expected_stack = _clean_list(data.get("expected_stack"), limit=20, item_len=40)
    ps.evaluator_notes = (str(data.get("evaluator_notes") or "").strip()[:4000]) or None
    await session.flush()

    if "features" in data and data["features"] is not None:
        await _replace_features(session, event, ps, data["features"])
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="problem.save",
        entity_type="problem",
        entity_id=ps.id,
        summary=f"Saved problem statement {code}",
    )
    await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="problems.updated", payload={})
    return ps


async def _replace_features(session: AsyncSession, event: Event, ps: ProblemStatement, features: list[dict[str, Any]]) -> None:
    if event.eval_model_digest is not None:
        raise InvalidState("Required features are locked once final evaluations have started.", code="features_locked")
    if len(features) > 25:
        raise AppError("Define at most 25 required features per problem statement.", code="invalid_problem")
    await session.execute(delete(PSFeature).where(PSFeature.problem_statement_id == ps.id))
    for position, feature in enumerate(features):
        title = " ".join(str(feature.get("title", "")).split())
        if not 3 <= len(title) <= 160:
            raise AppError("Each feature needs a title (3–160 characters).", code="invalid_problem")
        weight = int(feature.get("weight") or 1)
        if not 1 <= weight <= 5:
            raise AppError("Feature weights range from 1 to 5.", code="invalid_problem")
        session.add(
            PSFeature(
                problem_statement_id=ps.id,
                title=title,
                description=str(feature.get("description") or "")[:2000],
                weight=weight,
                hints=_clean_list(feature.get("hints"), limit=15, item_len=40),
                position=position,
            )
        )


async def delete_problem(session: AsyncSession, event: Event, problem_id: uuid.UUID, *, actor_id: uuid.UUID) -> None:
    ps = await session.get(ProblemStatement, problem_id)
    if ps is None or ps.event_id != event.id:
        raise NotFound("Problem statement not found.")
    used = (await session.execute(select(func.count()).select_from(Team).where(Team.problem_statement_id == ps.id))).scalar_one()
    if used:
        if event.status in (EventStatus.DRAFT, EventStatus.REGISTRATION):
            raise InvalidState(f"{used} team(s) selected this problem statement. Deactivate it instead.", code="problem_in_use")
        raise InvalidState("Problem statements in use cannot be deleted.", code="problem_in_use")
    await session.delete(ps)
    await audit(session, actor_id=actor_id, event_id=event.id, action="problem.delete", entity_type="problem", entity_id=ps.id, summary=f"Deleted problem statement {ps.code}")
    await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="problems.updated", payload={})


async def list_problems(session: AsyncSession, event_id: uuid.UUID, *, include_inactive: bool) -> list[tuple[ProblemStatement, list[PSFeature], int]]:
    stmt = select(ProblemStatement).where(ProblemStatement.event_id == event_id).order_by(ProblemStatement.code)
    if not include_inactive:
        stmt = stmt.where(ProblemStatement.is_active.is_(True))
    problems = (await session.execute(stmt)).scalars().all()
    if not problems:
        return []
    ids = [p.id for p in problems]
    features = (
        await session.execute(select(PSFeature).where(PSFeature.problem_statement_id.in_(ids)).order_by(PSFeature.position))
    ).scalars().all()
    counts = dict(
        (await session.execute(select(Team.problem_statement_id, func.count()).where(Team.problem_statement_id.in_(ids)).group_by(Team.problem_statement_id))).all()
    )
    by_ps: dict[uuid.UUID, list[PSFeature]] = {}
    for f in features:
        by_ps.setdefault(f.problem_statement_id, []).append(f)
    return [(p, by_ps.get(p.id, []), counts.get(p.id, 0)) for p in problems]
