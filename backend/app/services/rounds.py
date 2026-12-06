"""Rounds: configuration, judge assignment, progress, result computation and elimination."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, Conflict, InvalidState, NotFound
from app.core.timeutil import ensure_aware, utcnow
from app.models import (
    ConflictOfInterest,
    Criterion,
    Event,
    EventMember,
    JudgeAssignment,
    JudgeScore,
    Panel,
    PanelJudge,
    ProblemStatement,
    Round,
    RoundResult,
    Rubric,
    Submission,
    Team,
)
from app.models.enums import (
    AdvanceBasis,
    AssignmentMode,
    AssignmentStatus,
    EvaluationStatus,
    EventRole,
    Normalization,
    RoundKind,
    RoundStatus,
    TeamStatus,
)
from app.realtime.publisher import aud_event, aud_role, aud_staff, aud_team, publish
from app.services import assignment as solver
from app.services import evaluations as eval_service
from app.services.audit import audit
from app.services.normalize import Observation, normalize, outliers

ROUND_FIELDS = {
    "name", "weight", "rubric_id", "opens_at", "closes_at", "assignment_mode", "judges_per_team", "slot_minutes",
    "schedule_start_at", "normalization", "advance_count", "advance_basis", "position",
}


async def get_round(session: AsyncSession, event: Event, round_id: uuid.UUID, *, lock: bool = False) -> Round:
    stmt = select(Round).where(Round.id == round_id)
    if lock:
        stmt = stmt.with_for_update()
    rnd = (await session.execute(stmt)).scalar_one_or_none()
    if rnd is None or rnd.event_id != event.id:
        raise NotFound("Round not found.")
    return rnd


async def ordered_rounds(session: AsyncSession, event_id: uuid.UUID) -> list[Round]:
    return list((await session.execute(select(Round).where(Round.event_id == event_id).order_by(Round.position, Round.created_at))).scalars().all())


def _validate_round(data: dict[str, Any], kind: str) -> None:
    weight = Decimal(str(data.get("weight", 0)))
    if not Decimal(0) <= weight <= Decimal(100):
        raise AppError("Round weight must be between 0 and 100.", code="invalid_round")
    if data.get("assignment_mode") and data["assignment_mode"] not in {m.value for m in AssignmentMode}:
        raise AppError("Unknown assignment mode.", code="invalid_round")
    if data.get("normalization") and data["normalization"] not in {n.value for n in Normalization}:
        raise AppError("Unknown normalization method.", code="invalid_round")
    if data.get("advance_basis") and data["advance_basis"] not in {b.value for b in AdvanceBasis}:
        raise AppError("Unknown advancement basis.", code="invalid_round")
    jpt = data.get("judges_per_team")
    if jpt is not None and not 1 <= int(jpt) <= 20:
        raise AppError("Judges per team must be between 1 and 20.", code="invalid_round")
    adv = data.get("advance_count")
    if adv is not None and int(adv) < 1:
        raise AppError("Advance count must be at least 1.", code="invalid_round")
    slot = data.get("slot_minutes")
    if slot is not None and not 2 <= int(slot) <= 240:
        raise AppError("Slots must be between 2 and 240 minutes.", code="invalid_round")
    opens, closes = ensure_aware(data.get("opens_at")), ensure_aware(data.get("closes_at"))
    if opens and closes and closes <= opens:
        raise AppError("A round must close after it opens.", code="invalid_round")


async def create_round(session: AsyncSession, event: Event, data: dict[str, Any], *, actor_id: uuid.UUID) -> Round:
    kind = data.get("kind")
    if kind not in (RoundKind.AI, RoundKind.JUDGE):
        raise AppError("Round kind must be 'ai' or 'judge'.", code="invalid_round")
    name = " ".join(str(data.get("name", "")).split())
    if not 2 <= len(name) <= 120:
        raise AppError("Give the round a name.", code="invalid_round")
    _validate_round(data, kind)
    if kind == RoundKind.AI and await eval_service.ai_round(session, event.id):
        raise Conflict("An event has exactly one AI evaluation round.", code="ai_round_exists")
    rubric_id = data.get("rubric_id")
    if rubric_id:
        await _check_rubric(session, event, rubric_id, kind)
    position = data.get("position")
    if position is None:
        position = (await session.execute(select(func.coalesce(func.max(Round.position), -1)).where(Round.event_id == event.id))).scalar_one() + 1
    rnd = Round(
        event_id=event.id,
        name=name,
        kind=kind,
        position=int(position),
        weight=Decimal(str(data.get("weight", 0))),
        rubric_id=rubric_id,
        opens_at=data.get("opens_at"),
        closes_at=data.get("closes_at"),
        assignment_mode=data.get("assignment_mode") or AssignmentMode.PER_TEAM.value,
        judges_per_team=int(data.get("judges_per_team") or 2),
        slot_minutes=data.get("slot_minutes"),
        schedule_start_at=data.get("schedule_start_at"),
        normalization=data.get("normalization") or Normalization.BIAS.value,
        advance_count=data.get("advance_count"),
        advance_basis=data.get("advance_basis") or AdvanceBasis.CUMULATIVE.value,
    )
    session.add(rnd)
    await session.flush()
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.create", entity_type="round", entity_id=rnd.id, summary=f"Created {kind} round {name}")
    return rnd


async def _check_rubric(session: AsyncSession, event: Event, rubric_id: Any, kind: str) -> Rubric:
    rubric = await session.get(Rubric, uuid.UUID(str(rubric_id)))
    if rubric is None or rubric.event_id != event.id:
        raise NotFound("Rubric not found.")
    if rubric.kind != kind:
        raise AppError(f"A {kind} round needs a {kind} rubric.", code="invalid_round")
    return rubric


async def update_round(session: AsyncSession, event: Event, rnd: Round, data: dict[str, Any], *, actor_id: uuid.UUID) -> Round:
    changes = {k: v for k, v in data.items() if k in ROUND_FIELDS}
    _validate_round({**{k: getattr(rnd, k) for k in ROUND_FIELDS}, **changes}, rnd.kind)
    if rnd.status != RoundStatus.DRAFT:
        locked = {"rubric_id", "assignment_mode", "normalization"} & changes.keys()
        locked = {k for k in locked if changes[k] != getattr(rnd, k)}
        if rnd.status == RoundStatus.FINALIZED:
            locked |= {k for k in changes if k not in {"name", "weight", "position"} and changes[k] != getattr(rnd, k)}
        if locked:
            raise InvalidState(f"These settings cannot change after the round opens: {', '.join(sorted(locked))}.", code="round_locked")
    if "rubric_id" in changes and changes["rubric_id"]:
        await _check_rubric(session, event, changes["rubric_id"], rnd.kind)
    for key, value in changes.items():
        if key == "weight":
            value = Decimal(str(value))
        setattr(rnd, key, value)
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.update", entity_type="round", entity_id=rnd.id, summary=f"Updated round {rnd.name}", data={"changes": changes})
    await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="round.updated", payload={"round_id": str(rnd.id)})
    return rnd


async def delete_round(session: AsyncSession, event: Event, rnd: Round, *, actor_id: uuid.UUID) -> None:
    if rnd.status != RoundStatus.DRAFT:
        raise InvalidState("Only draft rounds can be deleted.")
    scored = (
        await session.execute(
            select(func.count()).select_from(JudgeScore).join(JudgeAssignment, JudgeAssignment.id == JudgeScore.assignment_id).where(JudgeAssignment.round_id == rnd.id)
        )
    ).scalar_one()
    if scored:
        raise InvalidState("This round already has scores.")
    await session.delete(rnd)
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.delete", entity_type="round", entity_id=rnd.id, summary=f"Deleted round {rnd.name}")


# ---------------------------------------------------------------------------------------------
# scope, panels, assignment


async def teams_in_scope(session: AsyncSession, event: Event, rnd: Round) -> list[Team]:
    """Active teams still in the competition at this round (after earlier eliminations)."""
    teams = (
        await session.execute(select(Team).where(Team.event_id == event.id, Team.status == TeamStatus.ACTIVE.value).order_by(Team.name))
    ).scalars().all()
    earlier = [r for r in await ordered_rounds(session, event.id) if r.position < rnd.position and r.advance_count and r.status == RoundStatus.FINALIZED]
    if not earlier:
        return list(teams)
    eliminated: set[uuid.UUID] = set()
    for r in earlier:
        rows = (await session.execute(select(RoundResult.team_id).where(RoundResult.round_id == r.id, RoundResult.advanced.is_(False)))).all()
        eliminated.update(t for (t,) in rows)
    return [t for t in teams if t.id not in eliminated]


async def save_panels(session: AsyncSession, event: Event, rnd: Round, panels: list[dict[str, Any]], *, actor_id: uuid.UUID) -> list[Panel]:
    if rnd.kind != RoundKind.JUDGE:
        raise InvalidState("Panels only apply to judge rounds.")
    has_scores = (
        await session.execute(select(func.count()).select_from(JudgeAssignment).where(JudgeAssignment.round_id == rnd.id, JudgeAssignment.status != AssignmentStatus.PENDING.value))
    ).scalar_one()
    if has_scores:
        raise InvalidState("Panels cannot change after judges have submitted scores.")
    judges = {m.user_id for m in (await session.execute(select(EventMember).where(EventMember.event_id == event.id, EventMember.role == EventRole.JUDGE.value))).scalars()}
    await session.execute(delete(Panel).where(Panel.round_id == rnd.id))
    created = []
    seen: set[uuid.UUID] = set()
    for spec in panels[:100]:
        name = " ".join(str(spec.get("name", "")).split())[:60]
        if not name:
            raise AppError("Every panel needs a name.", code="invalid_panel")
        panel = Panel(round_id=rnd.id, name=name, location=(spec.get("location") or "").strip()[:120] or None)
        session.add(panel)
        await session.flush()
        for raw in spec.get("judge_ids") or []:
            judge_id = uuid.UUID(str(raw))
            if judge_id not in judges:
                raise AppError("Panels can only contain judges of this event.", code="invalid_panel")
            if judge_id in seen:
                raise AppError("A judge can sit on only one panel per round.", code="invalid_panel")
            seen.add(judge_id)
            session.add(PanelJudge(panel_id=panel.id, user_id=judge_id))
        created.append(panel)
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.panels", entity_type="round", entity_id=rnd.id, summary=f"Saved {len(created)} panel(s) for {rnd.name}")
    return created


async def generate_assignments(session: AsyncSession, event: Event, rnd: Round, *, actor_id: uuid.UUID, seed: int | None = None) -> dict[str, Any]:
    if rnd.kind != RoundKind.JUDGE:
        raise InvalidState("Only judge rounds have assignments.")
    if rnd.status in (RoundStatus.CLOSED, RoundStatus.FINALIZED):
        raise InvalidState("This round is closed.")
    started = (
        await session.execute(select(func.count()).select_from(JudgeAssignment).where(JudgeAssignment.round_id == rnd.id, JudgeAssignment.status != AssignmentStatus.PENDING.value))
    ).scalar_one()
    draft_scores = (
        await session.execute(select(func.count()).select_from(JudgeScore).join(JudgeAssignment, JudgeAssignment.id == JudgeScore.assignment_id).where(JudgeAssignment.round_id == rnd.id))
    ).scalar_one()
    if started or draft_scores:
        raise InvalidState("Judges have started scoring; adjust assignments individually instead of regenerating.", code="assignments_started")

    teams = await teams_in_scope(session, event, rnd)
    members = (
        await session.execute(select(EventMember).where(EventMember.event_id == event.id, EventMember.role == EventRole.JUDGE.value))
    ).scalars().all()
    if not teams:
        raise InvalidState("There are no teams to assign.")
    if not members:
        raise InvalidState("Invite judges before generating assignments.")
    conflicts = {
        (c.judge_id.hex, c.team_id.hex)
        for c in (await session.execute(select(ConflictOfInterest).where(ConflictOfInterest.event_id == event.id))).scalars()
    }
    ps_tags = {
        ps.id: {t for t in (ps.track, ps.code) if t}
        for ps in (await session.execute(select(ProblemStatement).where(ProblemStatement.event_id == event.id))).scalars()
    }
    team_infos = [
        solver.TeamInfo(id=t.id.hex, tags={x.lower() for x in ps_tags.get(t.problem_statement_id, set())} if t.problem_statement_id else set())
        for t in teams
    ]
    judge_infos = [solver.JudgeInfo(id=m.user_id.hex, expertise={e.lower() for e in (m.expertise or [])}, max_load=m.max_load) for m in members]
    seed = seed if seed is not None else int(utcnow().timestamp()) % 100000

    pairs: list[tuple[str, str, uuid.UUID | None]] = []  # (judge_hex, team_hex, panel)
    result_meta: dict[str, Any]
    if rnd.assignment_mode == AssignmentMode.ALL:
        for t in team_infos:
            for j in judge_infos:
                if (j.id, t.id) not in conflicts:
                    pairs.append((j.id, t.id, None))
        result_meta = {"method": "all", "shortfall": {}}
    elif rnd.assignment_mode == AssignmentMode.PANEL:
        panels = (await session.execute(select(Panel).where(Panel.round_id == rnd.id))).scalars().all()
        if not panels:
            raise InvalidState("Create panels for this round first.")
        panel_judges: dict[uuid.UUID, list[str]] = defaultdict(list)
        for pj in (await session.execute(select(PanelJudge).where(PanelJudge.panel_id.in_([p.id for p in panels])))).scalars():
            panel_judges[pj.panel_id].append(pj.user_id.hex)
        infos = [solver.PanelInfo(id=p.id.hex, judges=panel_judges[p.id]) for p in panels if panel_judges[p.id]]
        if not infos:
            raise InvalidState("Add judges to the panels first.")
        res = solver.solve_panels(team_infos, infos, conflicts, {j.id: j.expertise for j in judge_infos}, seed=seed)
        panel_map = {p.id.hex: p.id for p in panels}
        for team_hex, panel_ids in res.assignments.items():
            for pid in panel_ids:
                for judge_hex in panel_judges[panel_map[pid]]:
                    pairs.append((judge_hex, team_hex, panel_map[pid]))
        result_meta = {"method": res.method, "shortfall": res.shortfall, **res.stats}
    else:
        res = solver.solve_per_team(team_infos, judge_infos, rnd.judges_per_team, conflicts, seed=seed)
        for team_hex, judge_hexes in res.assignments.items():
            for judge_hex in judge_hexes:
                pairs.append((judge_hex, team_hex, None))
        result_meta = {"method": res.method, "shortfall": res.shortfall, **res.stats}

    # schedule
    slots: dict[tuple[str, str], int] = {}
    if rnd.slot_minutes and rnd.schedule_start_at:
        if rnd.assignment_mode == AssignmentMode.PANEL:
            by_panel: dict[uuid.UUID | None, list[str]] = defaultdict(list)
            for _j, t, p in pairs:
                if t not in by_panel[p]:
                    by_panel[p].append(t)
            for j, t, p in pairs:
                slots[(j, t)] = by_panel[p].index(t)
        else:
            slots = solver.edge_coloring_schedule([(j, t) for j, t, _ in pairs])

    await session.execute(delete(JudgeAssignment).where(JudgeAssignment.round_id == rnd.id))
    start = ensure_aware(rnd.schedule_start_at)
    sequence: dict[str, int] = defaultdict(int)
    for judge_hex, team_hex, panel_id in sorted(pairs, key=lambda p: (slots.get((p[0], p[1]), 0), p[1])):
        slot = slots.get((judge_hex, team_hex))
        slot_start = start + timedelta(minutes=rnd.slot_minutes * slot) if (start and rnd.slot_minutes and slot is not None) else None
        session.add(
            JudgeAssignment(
                round_id=rnd.id,
                judge_id=uuid.UUID(judge_hex),
                team_id=uuid.UUID(team_hex),
                panel_id=panel_id,
                slot_start=slot_start,
                slot_end=slot_start + timedelta(minutes=rnd.slot_minutes) if slot_start and rnd.slot_minutes else None,
                sequence=sequence[judge_hex],
            )
        )
        sequence[judge_hex] += 1
    rnd.stats = {"assignment": {k: v for k, v in result_meta.items() if k != "judge_loads"} | {"judge_loads": result_meta.get("judge_loads"), "pairs": len(pairs), "seed": seed}}
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="round.assign",
        entity_type="round",
        entity_id=rnd.id,
        summary=f"Generated {len(pairs)} assignments for {rnd.name} ({result_meta.get('method')})",
        data={"shortfall": result_meta.get("shortfall"), "seed": seed},
    )
    await publish(
        session,
        event_id=event.id,
        audiences=[*aud_staff(event.id), aud_role(event.id, EventRole.JUDGE.value), aud_role(event.id, EventRole.PARTICIPANT.value)],
        type="round.assignments",
        payload={"round_id": str(rnd.id)},
    )
    return {"pairs": len(pairs), **result_meta}


async def set_assignment(session: AsyncSession, event: Event, rnd: Round, *, team_id: uuid.UUID, judge_id: uuid.UUID, remove: bool, actor_id: uuid.UUID) -> None:
    if rnd.kind != RoundKind.JUDGE or rnd.status in (RoundStatus.CLOSED, RoundStatus.FINALIZED):
        raise InvalidState("Assignments can only change while a judge round is in draft or open.")
    existing = (
        await session.execute(select(JudgeAssignment).where(JudgeAssignment.round_id == rnd.id, JudgeAssignment.team_id == team_id, JudgeAssignment.judge_id == judge_id))
    ).scalar_one_or_none()
    if remove:
        if existing is None:
            raise NotFound("Assignment not found.")
        if existing.status == AssignmentStatus.SUBMITTED:
            raise InvalidState("This judge already submitted scores for the team.")
        await session.delete(existing)
    else:
        if existing is not None:
            return
        is_judge = (await session.execute(select(EventMember.id).where(EventMember.event_id == event.id, EventMember.user_id == judge_id, EventMember.role == EventRole.JUDGE.value))).first()
        team = await session.get(Team, team_id)
        if not is_judge or team is None or team.event_id != event.id:
            raise NotFound("Judge or team not found.")
        conflict = (await session.execute(select(ConflictOfInterest.id).where(ConflictOfInterest.event_id == event.id, ConflictOfInterest.judge_id == judge_id, ConflictOfInterest.team_id == team_id))).first()
        if conflict:
            raise InvalidState("This judge declared a conflict of interest with the team.", code="conflict_of_interest")
        session.add(JudgeAssignment(round_id=rnd.id, judge_id=judge_id, team_id=team_id))
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.assignment", entity_type="round", entity_id=rnd.id, summary=("Removed" if remove else "Added") + " a judge assignment", data={"team_id": team_id, "judge_id": judge_id})
    await publish(session, event_id=event.id, audiences=[*aud_staff(event.id), aud_role(event.id, EventRole.JUDGE.value)], type="round.assignments", payload={"round_id": str(rnd.id)})


# ---------------------------------------------------------------------------------------------
# lifecycle


async def open_round(session: AsyncSession, event: Event, rnd: Round, *, actor_id: uuid.UUID | None) -> Round:
    if rnd.status != RoundStatus.DRAFT:
        raise InvalidState("Only draft rounds can be opened.")
    if rnd.rubric_id is None:
        raise InvalidState("Attach a rubric before opening the round.")
    criteria = (await session.execute(select(func.count()).select_from(Criterion).where(Criterion.rubric_id == rnd.rubric_id))).scalar_one()
    if not criteria:
        raise InvalidState("The rubric has no criteria.")
    if rnd.kind == RoundKind.JUDGE:
        count = (await session.execute(select(func.count()).select_from(JudgeAssignment).where(JudgeAssignment.round_id == rnd.id))).scalar_one()
        if not count:
            raise InvalidState("Generate judge assignments before opening the round.", code="no_assignments")
    rnd.status = RoundStatus.OPEN.value
    rubric = await session.get(Rubric, rnd.rubric_id)
    if rubric:
        rubric.locked = True
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.open", entity_type="round", entity_id=rnd.id, summary=f"Opened round {rnd.name}")
    await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="round.status", payload={"round_id": str(rnd.id), "status": rnd.status})
    return rnd


async def close_round(session: AsyncSession, event: Event, rnd: Round, *, actor_id: uuid.UUID | None) -> dict[str, Any]:
    if rnd.status != RoundStatus.OPEN:
        raise InvalidState("Only open rounds can be closed.")
    rnd.status = RoundStatus.CLOSED.value
    summary = await compute_round(session, event, rnd)
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.close", entity_type="round", entity_id=rnd.id, summary=f"Closed round {rnd.name}", data=summary)
    await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="round.status", payload={"round_id": str(rnd.id), "status": rnd.status})
    return summary


async def reopen_round(session: AsyncSession, event: Event, rnd: Round, *, actor_id: uuid.UUID) -> Round:
    if rnd.status != RoundStatus.CLOSED:
        raise InvalidState("Only closed (not finalized) rounds can be reopened.")
    rnd.status = RoundStatus.OPEN.value
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.reopen", entity_type="round", entity_id=rnd.id, summary=f"Reopened round {rnd.name}")
    await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="round.status", payload={"round_id": str(rnd.id), "status": rnd.status})
    return rnd


async def finalize_round(session: AsyncSession, event: Event, rnd: Round, *, actor_id: uuid.UUID) -> Round:
    if rnd.status != RoundStatus.CLOSED:
        raise InvalidState("Close the round before finalizing it.")
    missing = (
        await session.execute(select(func.count()).select_from(RoundResult).where(RoundResult.round_id == rnd.id, RoundResult.score.is_(None)))
    ).scalar_one()
    if missing:
        raise InvalidState(f"{missing} team(s) have no score in this round. Resolve them (or recompute) before finalizing.", code="missing_scores")
    rnd.status = RoundStatus.FINALIZED.value
    if rnd.advance_count:
        eliminated = (await session.execute(select(RoundResult.team_id).where(RoundResult.round_id == rnd.id, RoundResult.advanced.is_(False)))).all()
        for (team_id,) in eliminated:
            team = await session.get(Team, team_id)
            if team and team.eliminated_round_id is None:
                team.eliminated_round_id = rnd.id
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.finalize", entity_type="round", entity_id=rnd.id, summary=f"Finalized round {rnd.name}")
    await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="round.status", payload={"round_id": str(rnd.id), "status": rnd.status})
    return rnd


async def set_published(session: AsyncSession, event: Event, rnd: Round, published: bool, *, actor_id: uuid.UUID) -> Round:
    if published and rnd.status not in (RoundStatus.CLOSED, RoundStatus.FINALIZED):
        raise InvalidState("Close the round before publishing its results.")
    rnd.results_published = published
    rnd.published_at = utcnow() if published else None
    await audit(session, actor_id=actor_id, event_id=event.id, action="round.publish" if published else "round.unpublish", entity_type="round", entity_id=rnd.id, summary=("Published" if published else "Unpublished") + f" results of {rnd.name}")
    await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="standings.updated", payload={"round_id": str(rnd.id)})
    return rnd


# ---------------------------------------------------------------------------------------------
# computation


async def progress(session: AsyncSession, event: Event, rnd: Round) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(JudgeAssignment.judge_id, JudgeAssignment.team_id, JudgeAssignment.status).where(JudgeAssignment.round_id == rnd.id)
        )
    ).all()
    by_judge: dict[uuid.UUID, dict[str, int]] = defaultdict(lambda: {"assigned": 0, "submitted": 0, "recused": 0})
    by_team: dict[uuid.UUID, dict[str, int]] = defaultdict(lambda: {"assigned": 0, "submitted": 0, "recused": 0})
    for judge_id, team_id, status in rows:
        for bucket in (by_judge[judge_id], by_team[team_id]):
            bucket["assigned"] += 1
            if status == AssignmentStatus.SUBMITTED:
                bucket["submitted"] += 1
            elif status == AssignmentStatus.RECUSED:
                bucket["recused"] += 1
    total = len(rows)
    submitted = sum(1 for *_, s in rows if s == AssignmentStatus.SUBMITTED)
    return {
        "total": total,
        "submitted": submitted,
        "by_judge": {str(k): v for k, v in by_judge.items()},
        "by_team": {str(k): v for k, v in by_team.items()},
    }


def judge_total(scores: dict[uuid.UUID, float], criteria: list[Criterion], scale_min: int, scale_max: int) -> float | None:
    if not criteria or any(c.id not in scores for c in criteria):
        return None
    span = (scale_max - scale_min) or 1
    total_w = sum(float(c.weight) for c in criteria)
    return sum(float(c.weight) * 100.0 * (scores[c.id] - scale_min) / span for c in criteria) / total_w


async def compute_round(session: AsyncSession, event: Event, rnd: Round) -> dict[str, Any]:
    teams = await teams_in_scope(session, event, rnd)
    now = utcnow()
    results: dict[uuid.UUID, dict[str, Any]] = {t.id: {"raw": None, "score": None, "judges": 0, "breakdown": {}, "flags": []} for t in teams}
    stats: dict[str, Any] = {}

    if rnd.kind == RoundKind.JUDGE:
        rubric = await session.get(Rubric, rnd.rubric_id) if rnd.rubric_id else None
        criteria = list((await session.execute(select(Criterion).where(Criterion.rubric_id == rnd.rubric_id).order_by(Criterion.position))).scalars()) if rubric else []
        assignments = (
            await session.execute(select(JudgeAssignment).where(JudgeAssignment.round_id == rnd.id, JudgeAssignment.status == AssignmentStatus.SUBMITTED.value))
        ).scalars().all()
        score_rows = (
            await session.execute(select(JudgeScore).where(JudgeScore.assignment_id.in_([a.id for a in assignments])))
        ).scalars().all() if assignments else []
        by_assignment: dict[uuid.UUID, dict[uuid.UUID, float]] = defaultdict(dict)
        for s in score_rows:
            by_assignment[s.assignment_id][s.criterion_id] = float(s.score)
        observations: list[Observation] = []
        per_criterion: dict[uuid.UUID, dict[uuid.UUID, list[float]]] = defaultdict(lambda: defaultdict(list))
        for a in assignments:
            if a.team_id not in results or rubric is None:
                continue
            total = judge_total(by_assignment[a.id], criteria, rubric.scale_min, rubric.scale_max)
            if total is None:
                continue
            observations.append(Observation(judge=a.judge_id.hex, team=a.team_id.hex, score=total))
            for c in criteria:
                per_criterion[a.team_id][c.id].append(by_assignment[a.id][c.id])
        normalized, norm_stats = normalize(observations, rnd.normalization)
        raw = normalize(observations, Normalization.NONE.value)[0]
        counts: dict[str, int] = defaultdict(int)
        for o in observations:
            counts[o.team] += 1
        for team in teams:
            key = team.id.hex
            entry = results[team.id]
            entry["judges"] = counts.get(key, 0)
            entry["raw"] = raw.get(key)
            entry["score"] = normalized.get(key)
            entry["breakdown"] = {
                c.key: round(sum(per_criterion[team.id][c.id]) / len(per_criterion[team.id][c.id]), 2)
                for c in criteria
                if per_criterion[team.id][c.id]
            }
            if entry["judges"] == 0:
                entry["flags"].append("no_scores")
            elif rnd.assignment_mode != AssignmentMode.ALL and entry["judges"] < rnd.judges_per_team:
                entry["flags"].append("fewer_judges_than_planned")
        found = outliers(observations)
        for item in found:
            team_id = uuid.UUID(item["team"])
            if team_id in results:
                results[team_id]["flags"].append("outlier_score")
        stats = {"normalization": rnd.normalization, "judges": norm_stats.get("judges", {}), "outliers": found, "observations": len(observations)}
    else:
        finals = await eval_service.final_for_submission(session, event.id)
        overrides = await eval_service.overrides_for(session, [e.id for e in finals.values()])
        submissions = {s.team_id: s for s in (await session.execute(select(Submission).where(Submission.event_id == event.id))).scalars()}
        for team in teams:
            entry = results[team.id]
            submission = submissions.get(team.id)
            evaluation = finals.get(team.id)
            if submission is None or submission.sha is None:
                entry["raw"] = entry["score"] = 0.0
                entry["flags"].append("no_submission")
                continue
            if evaluation is None:
                entry["flags"].append("evaluation_missing")
                continue
            total, criteria = eval_service.effective(evaluation, overrides.get(evaluation.id))
            entry["raw"] = evaluation.score
            entry["score"] = total
            entry["breakdown"] = {k: v.get("score") for k, v in criteria.items()}
            if evaluation.status == EvaluationStatus.NEEDS_REVIEW:
                entry["flags"].append("needs_review")
            if overrides.get(evaluation.id):
                entry["flags"].append("overridden")
        stats = {"evaluated": sum(1 for r in results.values() if r["score"] is not None)}

    # elimination
    if rnd.advance_count:
        if rnd.advance_basis == AdvanceBasis.ROUND:
            basis = {tid: r["score"] for tid, r in results.items()}
        else:
            from app.services.standings import cumulative_through

            basis = await cumulative_through(session, event, rnd, {tid: r["score"] for tid, r in results.items()})
        ranked = sorted((s, tid) for tid, s in basis.items() if s is not None)
        ranked.reverse()
        cutoff_score = ranked[rnd.advance_count - 1][0] if len(ranked) >= rnd.advance_count else None
        for tid, r in results.items():
            score = basis.get(tid)
            r["advanced"] = score is not None and (cutoff_score is None or score >= cutoff_score - 1e-9)
        stats["advance_cutoff"] = cutoff_score
        stats["advancing"] = sum(1 for r in results.values() if r.get("advanced"))

    await session.execute(delete(RoundResult).where(RoundResult.round_id == rnd.id))
    for team_id, r in results.items():
        session.add(
            RoundResult(
                round_id=rnd.id,
                team_id=team_id,
                raw_score=Decimal(str(round(r["raw"], 3))) if r["raw"] is not None else None,
                score=Decimal(str(round(r["score"], 3))) if r["score"] is not None else None,
                judge_count=r["judges"],
                breakdown=r["breakdown"],
                flags=r["flags"],
                advanced=r.get("advanced"),
                computed_at=now,
            )
        )
    rnd.computed_at = now
    rnd.stats = {**(rnd.stats or {}), "results": stats}
    await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="round.computed", payload={"round_id": str(rnd.id)})
    if rnd.results_published:
        await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="standings.updated", payload={})
    missing = sum(1 for r in results.values() if r["score"] is None)
    return {"teams": len(results), "missing": missing, **{k: v for k, v in stats.items() if k in ("advance_cutoff", "advancing", "observations", "evaluated")}}


async def team_schedule(session: AsyncSession, team_id: uuid.UUID) -> list[dict[str, Any]]:
    """Presentation slots for a team (shown on the participant dashboard)."""
    rows = (
        await session.execute(
            select(JudgeAssignment, Round, Panel)
            .join(Round, Round.id == JudgeAssignment.round_id)
            .outerjoin(Panel, Panel.id == JudgeAssignment.panel_id)
            .where(JudgeAssignment.team_id == team_id, Round.status.in_([RoundStatus.DRAFT.value, RoundStatus.OPEN.value]))
            .order_by(JudgeAssignment.slot_start)
        )
    ).tuples().all()
    seen: set[tuple[uuid.UUID, Any, Any]] = set()
    out = []
    for assignment, rnd, panel in rows:
        key = (rnd.id, assignment.slot_start, assignment.panel_id)
        if key in seen:
            continue
        seen.add(key)
        if assignment.slot_start is None and panel is None:
            continue
        out.append({"round": rnd.name, "round_status": rnd.status, "slot_start": assignment.slot_start, "slot_end": assignment.slot_end, "panel": panel.name if panel else None, "location": panel.location if panel else None})
    return out


async def notify_team_schedule(session: AsyncSession, event: Event, team_ids: list[uuid.UUID]) -> None:
    for tid in team_ids:
        await publish(session, event_id=event.id, audiences=[aud_team(tid)], type="schedule.updated", payload={})
