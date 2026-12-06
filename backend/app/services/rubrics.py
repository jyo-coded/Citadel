"""Rubrics and criteria. Weights must total 100; a rubric locks once a round using it opens."""

from __future__ import annotations

import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, InvalidState, NotFound
from app.models import Criterion, Event, Round, Rubric
from app.models.enums import AI_METHODS, CriterionMethod, RoundStatus, RubricKind
from app.services.audit import audit

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    if not slug or not slug[0].isalpha():
        slug = "c_" + slug
    return slug[:40]


async def create_rubric(session: AsyncSession, event: Event, data: dict[str, Any], *, actor_id: uuid.UUID) -> Rubric:
    kind = data.get("kind")
    if kind not in (RubricKind.AI, RubricKind.JUDGE):
        raise AppError("Rubric kind must be 'ai' or 'judge'.", code="invalid_rubric")
    name = " ".join(str(data.get("name", "")).split())
    if not 2 <= len(name) <= 120:
        raise AppError("Give the rubric a name.", code="invalid_rubric")
    scale_min, scale_max = int(data.get("scale_min", 0)), int(data.get("scale_max", 10 if kind == RubricKind.JUDGE else 100))
    if kind == RubricKind.JUDGE and not (0 <= scale_min < scale_max <= 100):
        raise AppError("Judge scales must satisfy 0 ≤ min < max ≤ 100.", code="invalid_rubric")
    rubric = Rubric(event_id=event.id, name=name, kind=kind, description=data.get("description"), scale_min=scale_min, scale_max=scale_max)
    session.add(rubric)
    await session.flush()
    if data.get("criteria"):
        await replace_criteria(session, event, rubric, data["criteria"], actor_id=actor_id)
    await audit(session, actor_id=actor_id, event_id=event.id, action="rubric.create", entity_type="rubric", entity_id=rubric.id, summary=f"Created {kind} rubric {name}")
    return rubric


async def get_rubric(session: AsyncSession, event: Event, rubric_id: uuid.UUID) -> Rubric:
    rubric = await session.get(Rubric, rubric_id)
    if rubric is None or rubric.event_id != event.id:
        raise NotFound("Rubric not found.")
    return rubric


async def is_rubric_locked(session: AsyncSession, rubric: Rubric) -> bool:
    if rubric.locked:
        return True
    in_use = (
        await session.execute(
            select(Round.id).where(Round.rubric_id == rubric.id, Round.status != RoundStatus.DRAFT.value)
        )
    ).first()
    return in_use is not None


async def update_rubric(session: AsyncSession, event: Event, rubric: Rubric, data: dict[str, Any], *, actor_id: uuid.UUID) -> Rubric:
    locked = await is_rubric_locked(session, rubric)
    if "name" in data and data["name"]:
        rubric.name = " ".join(str(data["name"]).split())[:120]
    if "description" in data:
        rubric.description = data["description"]
    if ("scale_min" in data or "scale_max" in data) and rubric.kind == RubricKind.JUDGE:
        if locked:
            raise InvalidState("The scale cannot change after judging has started.", code="rubric_locked")
        smin = int(data.get("scale_min", rubric.scale_min))
        smax = int(data.get("scale_max", rubric.scale_max))
        if not 0 <= smin < smax <= 100:
            raise AppError("Judge scales must satisfy 0 ≤ min < max ≤ 100.", code="invalid_rubric")
        rubric.scale_min, rubric.scale_max = smin, smax
    if data.get("criteria") is not None:
        await replace_criteria(session, event, rubric, data["criteria"], actor_id=actor_id)
    return rubric


async def replace_criteria(session: AsyncSession, event: Event, rubric: Rubric, criteria: list[dict[str, Any]], *, actor_id: uuid.UUID) -> list[Criterion]:
    if await is_rubric_locked(session, rubric):
        raise InvalidState("This rubric is in use by an open round and can no longer be edited.", code="rubric_locked")
    if rubric.kind == RubricKind.AI and event.eval_model_digest:
        raise InvalidState("The AI rubric is locked once final evaluations have started.", code="rubric_locked")
    if not 1 <= len(criteria) <= 20:
        raise AppError("A rubric needs between 1 and 20 criteria.", code="invalid_rubric")
    keys: set[str] = set()
    total = Decimal(0)
    cleaned = []
    for position, raw in enumerate(criteria):
        title = " ".join(str(raw.get("title", "")).split())
        if not 2 <= len(title) <= 120:
            raise AppError("Every criterion needs a title.", code="invalid_rubric")
        key = str(raw.get("key") or _slug(title))
        if not _KEY_RE.match(key):
            key = _slug(key)
        if key in keys:
            raise AppError(f"Duplicate criterion key '{key}'.", code="invalid_rubric")
        keys.add(key)
        try:
            weight = Decimal(str(raw.get("weight"))).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError) as exc:
            raise AppError(f"Weight for '{title}' must be a number.", code="invalid_rubric") from exc
        if not Decimal(0) < weight <= Decimal(100):
            raise AppError(f"Weight for '{title}' must be between 0 and 100.", code="invalid_rubric")
        total += weight
        method = str(raw.get("method") or (CriterionMethod.JUDGE.value if rubric.kind == RubricKind.JUDGE else CriterionMethod.LLM.value))
        if rubric.kind == RubricKind.JUDGE and method != CriterionMethod.JUDGE:
            raise AppError("Judge rubrics only contain judge-scored criteria.", code="invalid_rubric")
        if rubric.kind == RubricKind.AI and method not in {m.value for m in AI_METHODS}:
            raise AppError(f"Unknown AI method '{method}'.", code="invalid_rubric")
        anchors = [" ".join(str(a).split())[:300] for a in (raw.get("anchors") or [])]
        if method == CriterionMethod.LLM:
            if len(anchors) != 5 or any(not a for a in anchors):
                raise AppError(f"'{title}' needs five level descriptions (levels 0 to 4).", code="invalid_rubric")
        cleaned.append(
            Criterion(
                rubric_id=rubric.id,
                key=key,
                title=title,
                description=str(raw.get("description") or "")[:2000],
                weight=weight,
                position=position,
                method=method,
                anchors=anchors,
                config=raw.get("config") or {},
            )
        )
    if abs(total - Decimal(100)) > Decimal("0.01"):
        raise AppError(f"Criterion weights must add up to 100 (currently {total}).", code="weights_must_total_100")
    await session.execute(delete(Criterion).where(Criterion.rubric_id == rubric.id))
    session.add_all(cleaned)
    await session.flush()
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="rubric.criteria",
        entity_type="rubric",
        entity_id=rubric.id,
        summary=f"Updated criteria of {rubric.name}",
        data={"criteria": [{"key": c.key, "weight": str(c.weight), "method": c.method} for c in cleaned]},
    )
    return cleaned


async def criteria_for(session: AsyncSession, rubric_id: uuid.UUID) -> list[Criterion]:
    return list(
        (await session.execute(select(Criterion).where(Criterion.rubric_id == rubric_id).order_by(Criterion.position))).scalars().all()
    )


async def delete_rubric(session: AsyncSession, event: Event, rubric: Rubric, *, actor_id: uuid.UUID) -> None:
    used = (await session.execute(select(Round.id).where(Round.rubric_id == rubric.id))).first()
    if used:
        raise InvalidState("This rubric is attached to a round. Detach it first.", code="rubric_in_use")
    await session.delete(rubric)
    await audit(session, actor_id=actor_id, event_id=event.id, action="rubric.delete", entity_type="rubric", entity_id=rubric.id, summary=f"Deleted rubric {rubric.name}")
