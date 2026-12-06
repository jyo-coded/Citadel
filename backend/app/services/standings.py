"""Final standings: staged ranking (elimination), weighted cumulative scores, tie-breakers.

Ranking key, in order:
  1. stage reached (teams that advanced further always rank above teams eliminated earlier),
  2. cumulative weighted score over the rounds the team took part in,
  3. organizer-ordered tie-breakers (judge_total, ai_total, earliest_submission),
  4. otherwise a shared (competition-style) rank: 1, 2, 2, 4.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import utcnow
from app.models import Event, PublishedResult, Round, RoundResult, Submission, Team
from app.models.enums import RoundKind, RoundStatus, TeamStatus
from app.realtime.publisher import aud_event, publish
from app.services.audit import audit

COMPLETE = (RoundStatus.CLOSED.value, RoundStatus.FINALIZED.value)


async def _rounds(session: AsyncSession, event_id: uuid.UUID) -> list[Round]:
    return list(
        (await session.execute(select(Round).where(Round.event_id == event_id).order_by(Round.position, Round.created_at))).scalars().all()
    )


async def cumulative_through(
    session: AsyncSession, event: Event, rnd: Round, current: dict[uuid.UUID, float | None]
) -> dict[uuid.UUID, float | None]:
    prior = [r for r in await _rounds(session, event.id) if r.position < rnd.position and r.status in COMPLETE]
    results: dict[uuid.UUID, dict[uuid.UUID, float]] = {}
    for r in prior:
        rows = (await session.execute(select(RoundResult.team_id, RoundResult.score).where(RoundResult.round_id == r.id))).all()
        results[r.id] = {t: float(s) for t, s in rows if s is not None}
    out: dict[uuid.UUID, float | None] = {}
    for team_id, score in current.items():
        num = den = 0.0
        for r in prior:
            if team_id in results[r.id]:
                num += float(r.weight) * results[r.id][team_id]
                den += float(r.weight)
        if score is not None:
            num += float(rnd.weight) * score
            den += float(rnd.weight)
        out[team_id] = (num / den) if den else score
    return out


async def compute_standings(session: AsyncSession, event: Event, *, audience: str) -> dict[str, Any]:
    staff = audience == "staff"
    rounds = [r for r in await _rounds(session, event.id) if r.status in COMPLETE]
    if not staff:
        rounds = [r for r in rounds if r.results_published]
    results: dict[uuid.UUID, dict[uuid.UUID, RoundResult]] = {}
    for r in rounds:
        rows = (await session.execute(select(RoundResult).where(RoundResult.round_id == r.id))).scalars().all()
        results[r.id] = {row.team_id: row for row in rows}
    teams = (await session.execute(select(Team).where(Team.event_id == event.id))).scalars().all()
    submissions = {
        s.team_id: s for s in (await session.execute(select(Submission).where(Submission.event_id == event.id))).scalars()
    }

    stage: dict[uuid.UUID, int] = {t.id: len(rounds) for t in teams}
    eliminated_at: dict[uuid.UUID, str] = {}
    for index, r in enumerate(rounds):
        if not r.advance_count:
            continue
        for team_id, row in results[r.id].items():
            if row.advanced is False and stage.get(team_id, 0) > index:
                stage[team_id] = index
                eliminated_at[team_id] = r.name

    rows: list[dict[str, Any]] = []
    for team in teams:
        if team.status != TeamStatus.ACTIVE and not staff:
            continue
        eligible = rounds[: stage[team.id] + 1] if team.id in eliminated_at else rounds
        by_round: dict[str, float | None] = {}
        num = den = 0.0
        judge_num = judge_den = 0.0
        ai_total: float | None = None
        for r in rounds:
            row = results[r.id].get(team.id)
            score = float(row.score) if (row is not None and row.score is not None) else None
            by_round[str(r.id)] = round(score, 2) if score is not None else None
            if r not in eligible or score is None:
                continue
            num += float(r.weight) * score
            den += float(r.weight)
            if r.kind == RoundKind.JUDGE:
                judge_num += float(r.weight) * score
                judge_den += float(r.weight)
            else:
                ai_total = score
        cumulative = (num / den) if den else None
        submission = submissions.get(team.id)
        rows.append(
            {
                "team_id": str(team.id),
                "team_name": team.name,
                "status": team.status,
                "score": round(cumulative, 3) if cumulative is not None else None,
                "stage": stage[team.id],
                "eliminated_in": eliminated_at.get(team.id),
                "by_round": by_round,
                "judge_total": round(judge_num / judge_den, 3) if judge_den else None,
                "ai_total": round(ai_total, 3) if ai_total is not None else None,
                "earliest_submission": submission.first_seen_at.isoformat() if submission and submission.first_seen_at else None,
            }
        )

    tie_breakers = [t for t in (event.tie_breakers or []) if t in {"judge_total", "ai_total", "earliest_submission"}]

    def key(row: dict[str, Any]) -> tuple[Any, ...]:
        inactive = row["status"] != TeamStatus.ACTIVE
        parts: list[Any] = [inactive, -row["stage"], row["score"] is None, -(row["score"] or 0.0)]
        for tb in tie_breakers:
            value = row[tb]
            if tb == "earliest_submission":
                parts.extend([value is None, value or ""])
            else:
                parts.extend([value is None, -(value or 0.0)])
        return tuple(parts)

    rows.sort(key=lambda r: (key(r), r["team_name"].casefold()))
    previous_key: tuple[Any, ...] | None = None
    rank = 0
    for position, row in enumerate(rows, start=1):
        k = key(row)
        if row["status"] != TeamStatus.ACTIVE or row["score"] is None:
            row["rank"] = None
            continue
        if k != previous_key:
            rank = position
            previous_key = k
        row["rank"] = rank
    return {
        "rounds": [
            {"id": str(r.id), "name": r.name, "kind": r.kind, "weight": float(r.weight), "status": r.status, "published": r.results_published, "advance_count": r.advance_count}
            for r in rounds
        ],
        "rows": rows,
        "tie_breakers": tie_breakers,
        "computed_at": utcnow().isoformat(),
        "provisional": True,
    }


async def latest_published(session: AsyncSession, event_id: uuid.UUID) -> PublishedResult | None:
    return (
        await session.execute(
            select(PublishedResult).where(PublishedResult.event_id == event_id).order_by(PublishedResult.version.desc()).limit(1)
        )
    ).scalar_one_or_none()


async def participant_view(session: AsyncSession, event: Event) -> dict[str, Any] | None:
    """What participants (and the public board) see: the frozen snapshot once results are published,
    otherwise provisional standings from published rounds only."""
    from app.models.enums import EventStatus

    if event.status in (EventStatus.RESULTS_PUBLISHED, EventStatus.ARCHIVED):
        snapshot = await latest_published(session, event.id)
        if snapshot is not None:
            return {**snapshot.standings, "provisional": False, "version": snapshot.version, "published_at": snapshot.published_at.isoformat()}
    if not event.leaderboard_enabled:
        return None
    standings = await compute_standings(session, event, audience="participant")
    if not standings["rounds"]:
        return None
    return standings


async def publish_results(session: AsyncSession, event: Event, *, actor_id: uuid.UUID | None, note: str | None) -> PublishedResult:
    rounds = [r for r in await _rounds(session, event.id) if r.status in COMPLETE]
    for r in rounds:
        r.results_published = True
        r.published_at = r.published_at or utcnow()
    await session.flush()
    standings = await compute_standings(session, event, audience="participant")
    standings["provisional"] = False
    version = (
        await session.execute(select(func.coalesce(func.max(PublishedResult.version), 0)).where(PublishedResult.event_id == event.id))
    ).scalar_one() + 1
    published_at: datetime = utcnow()
    snapshot = PublishedResult(event_id=event.id, version=version, standings=standings, note=note, published_by=actor_id, published_at=published_at)
    session.add(snapshot)
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="results.publish",
        entity_type="event",
        entity_id=event.id,
        summary=f"Published final standings (version {version})",
        data={"top": [(r["rank"], r["team_name"], r["score"]) for r in standings["rows"][:10]]},
        note=note,
    )
    await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="standings.published", payload={"version": version})
    return snapshot
