"""Submission freeze: which commit counts for each team.

The snapshot is taken *at the deadline* (inside the transition that closes submissions): every
repository's branch head is read in parallel with `git ls-remote`. Repositories that cannot be read
in that window are resolved later by the freeze job, which only trusts a fresh read if it happens
within LAG_TOLERANCE_SECONDS of the deadline; otherwise it uses the last commit observed before the
deadline and flags the discrepancy, so a push after the deadline can never slip in.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Commit, Event, RepoObservation, Submission, Team
from app.models.enums import TeamStatus
from app.services import gitops, jobs
from app.services.integrity import raise_flag

LAG_TOLERANCE_SECONDS = 30


async def probe_heads(teams: list[Team], *, concurrency: int, budget_seconds: float) -> dict[uuid.UUID, tuple[str | None, str | None]]:
    """Read branch heads in parallel. Teams that do not answer within the budget are omitted."""
    semaphore = asyncio.Semaphore(concurrency)
    results: dict[uuid.UUID, tuple[str | None, str | None]] = {}

    async def probe(team: Team) -> None:
        async with semaphore:
            try:
                head = await gitops.ls_remote(gitops.parse_repo_url(team.repo_url or ""), team.repo_branch, timeout=15)
                results[team.id] = (head.sha, None if head.sha else "repository is empty")
            except Exception as exc:  # noqa: BLE001 - recorded per team
                results[team.id] = (None, str(getattr(exc, "message", exc))[:300])

    tasks = [asyncio.create_task(probe(t)) for t in teams if t.repo_url]
    if tasks:
        _done, pending = await asyncio.wait(tasks, timeout=budget_seconds)
        for task in pending:
            task.cancel()
    return results


async def _last_observed(session: AsyncSession, team: Team, frozen_at: datetime) -> str | None:
    sha = (
        await session.execute(
            select(RepoObservation.sha)
            .where(RepoObservation.team_id == team.id, RepoObservation.observed_at <= frozen_at)
            .order_by(RepoObservation.observed_at.desc(), RepoObservation.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return sha


async def record_submissions(
    session: AsyncSession,
    event: Event,
    probes: dict[uuid.UUID, tuple[str | None, str | None]],
    *,
    frozen_at: datetime,
    lag_seconds: float,
    include_unprobed: bool,
) -> dict[str, int]:
    """Create a Submission per team (idempotent). Returns counters."""
    teams = (
        await session.execute(select(Team).where(Team.event_id == event.id, Team.status == TeamStatus.ACTIVE.value))
    ).scalars().all()
    existing = {tid for (tid,) in (await session.execute(select(Submission.team_id).where(Submission.event_id == event.id))).all()}
    counters = {"created": 0, "fallbacks": 0, "late": 0}
    late = lag_seconds > LAG_TOLERANCE_SECONDS
    for team in teams:
        if team.id in existing:
            continue
        if not team.repo_url:
            sha, source, note = None, "none", "no repository linked"
        elif team.id in probes:
            probed, error = probes[team.id]
            observed = await _last_observed(session, team, frozen_at)
            if probed is None:
                if observed and error and "empty" not in error:
                    sha, source, note = observed, "last_known", error
                    counters["fallbacks"] += 1
                    await raise_flag(
                        session, event_id=event.id, team_id=team.id, kind="freeze_fallback", severity="warning",
                        title="Repository unreachable at the deadline; the last commit observed before it was used",
                        details={"error": error, "sha": observed}, key="freeze",
                    )
                else:
                    sha, source, note = None, "none", error
            elif late and observed and probed != observed:
                sha, source, note = observed, "observed_before_deadline", f"head at snapshot time was {probed}"
                counters["late"] += 1
                await raise_flag(
                    session, event_id=event.id, team_id=team.id, kind="post_deadline_push", severity="warning",
                    title="Commits pushed after the deadline were excluded",
                    details={"used": observed, "head_after_deadline": probed, "snapshot_lag_seconds": round(lag_seconds)}, key="freeze",
                )
            elif late and not observed:
                sha, source, note = probed, "late_snapshot", f"snapshot taken {round(lag_seconds)}s after the deadline"
                counters["late"] += 1
                await raise_flag(
                    session, event_id=event.id, team_id=team.id, kind="late_snapshot", severity="warning",
                    title="Submission snapshot was taken after the deadline with no earlier observation to compare",
                    details={"sha": probed, "snapshot_lag_seconds": round(lag_seconds)}, key="freeze",
                )
            else:
                sha, source, note = probed, "ls_remote", None
        elif include_unprobed:
            observed = await _last_observed(session, team, frozen_at)
            sha, source, note = observed, "last_known" if observed else "none", "repository did not answer in time"
            if observed:
                counters["fallbacks"] += 1
        else:
            continue  # resolved later by the freeze job
        first_seen = None
        if sha:
            first_seen = (
                await session.execute(select(func.min(RepoObservation.observed_at)).where(RepoObservation.team_id == team.id, RepoObservation.sha == sha))
            ).scalar_one() or (
                await session.execute(select(Commit.first_seen_at).where(Commit.team_id == team.id, Commit.sha == sha))
            ).scalar_one_or_none() or frozen_at
        result = await session.execute(
            pg_insert(Submission)
            .values(id=uuid.uuid4(), event_id=event.id, team_id=team.id, sha=sha, frozen_at=frozen_at, source=source, first_seen_at=first_seen, note=note)
            .on_conflict_do_nothing(index_elements=["team_id"])
            .returning(Submission.id)
        )
        if result.scalar_one_or_none() is None:
            continue
        counters["created"] += 1
        if sha:
            await jobs.enqueue(
                session, "repo.archive", {"team_id": str(team.id), "sha": sha}, requires=jobs.CAP_REPO, priority=jobs.PRIO_HIGH,
                unique_key=f"repo.archive:{team.id}", event_id=event.id, max_attempts=8,
            )
    return counters


def summarize(counters: dict[str, Any]) -> str:
    parts = [f"{counters.get('created', 0)} submissions recorded"]
    if counters.get("fallbacks"):
        parts.append(f"{counters['fallbacks']} used the last observed commit")
    if counters.get("late"):
        parts.append(f"{counters['late']} flagged for late changes")
    return ", ".join(parts)
