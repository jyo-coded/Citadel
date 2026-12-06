"""Job handlers. Every handler is idempotent: running it twice has the same effect as once."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.timeutil import db_now, ensure_aware, utcnow
from app.db import sessionmaker
from app.evaluation.activity import CommitFact
from app.evaluation.inventory import inventory
from app.evaluation.llm import LLMError, OllamaClient
from app.evaluation.pipeline import (
    PIPELINE_VERSION,
    CriterionSpec,
    EvalInput,
    FeatureSpec,
    ProblemSpec,
    evaluate,
)
from app.evaluation.practices import analyze_practices
from app.evaluation.security import analyze_security
from app.evaluation.similarity import TeamCode, compare_teams
from app.evaluation.snapshot import load_snapshot
from app.models import (
    Commit,
    Criterion,
    Evaluation,
    Event,
    LLMCache,
    ProblemStatement,
    PSFeature,
    RepoObservation,
    Round,
    Rubric,
    Submission,
    Team,
    TeamMember,
    User,
)
from app.models.enums import (
    EvaluationKind,
    EvaluationStatus,
    EventStatus,
    ObservationSource,
    RoundKind,
    TeamStatus,
)
from app.realtime.publisher import aud_staff, aud_team, publish
from app.services import evaluations as eval_service
from app.services import gitops, jobs
from app.services.integrity import raise_flag
from app.services.timeline import filled_slot_count, slots_expected
from app.worker.errors import PermanentFailure, RetryLater
from app.worker.queue import ClaimedJob

log = logging.getLogger("citadel.worker")

BULK_COMMIT_LINES = 3000
PREBUILT_CODE_LINES = 150
PREBUILT_WITH_OLD_COMMITS_LINES = 40


def _lock_key(*parts: Any) -> int:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def _advisory_xact_lock(session: AsyncSession, *parts: Any) -> bool:
    return bool((await session.execute(select(func.pg_try_advisory_xact_lock(_lock_key(*parts))))).scalar())


# ---------------------------------------------------------------------------------------------
# repository sync


async def handle_repo_sync(job: ClaimedJob, ctx: WorkerContext) -> dict[str, Any]:
    team_id = uuid.UUID(job.payload["team_id"])
    source = job.payload.get("source", ObservationSource.POLL.value)
    settings = get_settings()
    async with sessionmaker()() as session:
        if not await _advisory_xact_lock(session, "repo", team_id):
            raise RetryLater("another worker is syncing this repository", delay=15)
        team = await session.get(Team, team_id)
        if team is None or not team.repo_url or team.status != TeamStatus.ACTIVE:
            return {"skipped": "no repository"}
        event = await session.get(Event, team.event_id)
        assert event is not None
        if event.status not in (EventStatus.REGISTRATION, EventStatus.LIVE) and source != ObservationSource.MANUAL:
            return {"skipped": f"event is {event.status}"}
        now = await db_now(session)
        interval = settings.repo_poll_interval_seconds * (1 if event.status == EventStatus.LIVE else 5)
        team.repo_last_polled_at = now
        team.repo_next_poll_at = now + timedelta(seconds=interval * random.uniform(1.0, 1.25))
        ref = gitops.parse_repo_url(team.repo_url)
        try:
            head = await gitops.ls_remote(ref, team.repo_branch)
        except gitops.RepoAccessError as exc:
            team.repo_last_error = exc.message
            team.repo_next_poll_at = now + timedelta(seconds=interval * 3)
            if event.status == EventStatus.LIVE and team.repo_head_sha:
                await raise_flag(
                    session, event_id=event.id, team_id=team.id, kind="repo_unreachable", severity="info",
                    title="Repository became unreachable during the event", details={"error": exc.message}, key=now.date().isoformat(),
                )
            await publish(session, event_id=event.id, audiences=[aud_team(team.id), *aud_staff(event.id)], type="repo.error", payload={"team_id": str(team.id), "error": exc.message})
            await session.commit()
            return {"error": exc.message}
        team.repo_last_error = None
        if head.sha is None:
            await session.commit()
            return {"empty": True}
        is_baseline = source == ObservationSource.GOLIVE.value or (
            event.status == EventStatus.LIVE and team.repo_head_sha is None and event.went_live_at is not None
        )
        if head.sha == team.repo_head_sha and not is_baseline:
            await session.commit()
            return {"unchanged": True}

        mirror = await gitops.ensure_mirror(team.id, ref)
        try:
            await gitops.fetch_ref(mirror, team.repo_branch or head.branch or "main")
        except gitops.RepoAccessError as exc:
            team.repo_last_error = exc.message
            await session.commit()
            if getattr(exc, "code", "") == "repo_too_large":
                return {"error": exc.message}
            raise
        old = team.repo_head_sha
        forced = False
        exclude: list[str] = []
        if old and old != head.sha and await gitops.has_commit(mirror, old):
            if await gitops.is_ancestor(mirror, old, head.sha):
                exclude = [old]
            else:
                forced = True
        infos = await gitops.list_commits(mirror, head.sha, exclude) if old != head.sha or is_baseline else []
        known = set()
        if infos:
            known = {
                sha for (sha,) in (await session.execute(select(Commit.sha).where(Commit.team_id == team.id, Commit.sha.in_([i.sha for i in infos])))).all()
            }
        new = [i for i in infos if i.sha not in known]
        members = (
            await session.execute(select(User).join(TeamMember, TeamMember.user_id == User.id).where(TeamMember.team_id == team.id))
        ).scalars().all()
        email_map = {u.email.lower(): u.id for u in members}
        gh_map = {u.github_username.lower(): u.id for u in members if u.github_username}
        for info in reversed(new):  # oldest first: commit ids follow history order
            member_id = email_map.get(info.author_email)
            if member_id is None and info.author_email.endswith("@users.noreply.github.com"):
                login = info.author_email.split("@", 1)[0].split("+")[-1].lower()
                member_id = gh_map.get(login)
            await session.execute(
                pg_insert(Commit)
                .values(
                    team_id=team.id, sha=info.sha, parents=info.parents, author_name=info.author_name, author_email=info.author_email,
                    authored_at=info.authored_at, committed_at=info.committed_at, message=info.message, additions=info.additions,
                    deletions=info.deletions, files_changed=info.files_changed, counted_additions=info.counted_additions,
                    is_merge=len(info.parents) > 1, member_user_id=member_id, first_seen_at=now,
                )
                .on_conflict_do_nothing(index_elements=["team_id", "sha"])
            )
        session.add(RepoObservation(team_id=team.id, sha=head.sha, previous_sha=old, source=source, forced=forced, new_commits=len(new), observed_at=now))
        team.repo_head_sha = head.sha

        live_start = _event_start(event)
        if event.status == EventStatus.LIVE and live_start is not None:
            if forced:
                await raise_flag(
                    session, event_id=event.id, team_id=team.id, kind="force_push", severity="info",
                    title="Git history was rewritten (force-push)", details={"from": old, "to": head.sha}, key=head.sha,
                )
            if is_baseline:
                await _baseline_check(session, event, team, mirror, head.sha, infos, live_start)
            else:
                for info in new:
                    if info.counted_additions >= BULK_COMMIT_LINES and len(info.parents) <= 1:
                        await raise_flag(
                            session, event_id=event.id, team_id=team.id, kind="bulk_commit", severity="info",
                            title=f"Large single commit (+{info.counted_additions} lines of code)",
                            details={"sha": info.sha, "message": info.message[:200], "lines": info.counted_additions}, key=info.sha,
                        )
                backdated = [i for i in new if ensure_aware(i.authored_at) < live_start - timedelta(hours=1) and len(i.parents) <= 1]
                if backdated:
                    await raise_flag(
                        session, event_id=event.id, team_id=team.id, kind="backdated_commits", severity="warning",
                        title=f"{len(backdated)} new commit(s) dated before the event started",
                        details={"examples": [{"sha": i.sha, "authored_at": i.authored_at.isoformat(), "message": i.message[:120]} for i in backdated[:8]]},
                        key="backdated",
                    )
            if gh_map and len(gh_map) == len(members):
                outsiders = sorted({i.author_email for i in new if i.author_email not in email_map and not any(i.author_email.split("@")[0].split("+")[-1].lower() == g for g in gh_map)})
                for email in outsiders[:5]:
                    await raise_flag(
                        session, event_id=event.id, team_id=team.id, kind="outside_contributor", severity="info",
                        title="Commits from an author who is not a team member", details={"author_email": email}, key=email,
                    )

        # Health checks (and checkpoint evaluations once there is real code) run shortly after a push,
        # debounced so a burst of pushes costs one analysis.
        await jobs.enqueue(
            session, "repo.health", {"team_id": str(team.id), "sha": head.sha}, requires=jobs.CAP_REPO, priority=jobs.PRIO_LOW,
            unique_key=f"repo.health:{team.id}", run_at=now + timedelta(seconds=45), event_id=event.id,
        )
        await publish(
            session, event_id=event.id, audiences=[aud_team(team.id), *aud_staff(event.id)], type="repo.updated",
            payload={"team_id": str(team.id), "sha": head.sha, "new_commits": len(new), "forced": forced},
        )
        await session.commit()
        return {"sha": head.sha, "new_commits": len(new), "forced": forced}


def _event_start(event: Event) -> Any:
    """The earlier of the official start and the moment organizers went live (teams may start
    coding at the announced time even if the switch is flipped late)."""
    candidates = [ensure_aware(event.went_live_at), ensure_aware(event.hack_starts_at)]
    present = [c for c in candidates if c is not None]
    return min(present) if present else None


async def _baseline_check(session: AsyncSession, event: Event, team: Team, mirror: Any, sha: str, commits: list[Any], start: Any) -> None:
    """At go-live: how much of the team's own code already exists, and how old are its commits."""
    snapshot = await load_snapshot(mirror, sha)
    code_lines = snapshot.code_lines
    before = [c for c in commits if start is not None and ensure_aware(c.authored_at) < start - timedelta(hours=1)]
    if code_lines >= PREBUILT_CODE_LINES or (before and code_lines >= PREBUILT_WITH_OLD_COMMITS_LINES):
        await raise_flag(
            session, event_id=event.id, team_id=team.id, kind="prebuilt_code", severity="warning",
            title=f"{code_lines} lines of code already existed when the event went live",
            details={"code_lines": code_lines, "files": len(snapshot.code_files), "sha": sha, "commits_before_start": len(before),
                     "examples": [{"sha": c.sha, "authored_at": c.authored_at.isoformat(), "message": c.message[:120]} for c in before[:5]]},
            key="baseline",
        )


async def handle_repo_health(job: ClaimedJob, ctx: WorkerContext) -> dict[str, Any]:
    team_id = uuid.UUID(job.payload["team_id"])
    # The job is debounced: pushes that arrive while it is queued reuse it, so the payload holds the
    # first push of the burst. Always check the newest head.
    async with sessionmaker()() as session:
        head = (await session.execute(select(Team.repo_head_sha).where(Team.id == team_id))).scalar_one_or_none()
    sha = gitops.validate_sha(head or job.payload["sha"])
    mirror = gitops.mirror_path(team_id)
    if not (mirror / "HEAD").exists() or not await gitops.has_commit(mirror, sha):
        return {"skipped": "commit not available locally"}
    snapshot = await load_snapshot(mirror, sha)
    inv = inventory(snapshot)
    security = await asyncio.to_thread(analyze_security, snapshot)
    practices = analyze_practices(snapshot, inv)
    health = {
        "sha": sha,
        "checked_at": utcnow().isoformat(),
        "languages": dict(list(inv["languages"].items())[:5]),
        "code_lines": inv["code_lines"],
        "frameworks": inv["frameworks"][:8],
        "checklist": [{"label": c["label"], "ok": c["earned"] >= c["possible"]} for c in practices["checklist"]],
        "security": {"counts": security["counts"], "top": [{"title": f["title"], "path": f["path"], "line": f["line"], "severity": f["severity"]} for f in security["findings"][:5]]},
        "committed_vendor_dirs": inv["committed_vendor_dirs"],
    }
    checkpoint = False
    async with sessionmaker()() as session:
        team = (await session.execute(select(Team).where(Team.id == team_id).with_for_update())).scalar_one_or_none()
        if team is None:
            return {"skipped": "team gone"}
        team.repo_health = health
        event = await session.get(Event, team.event_id)
        if (
            event is not None
            and event.status == EventStatus.LIVE
            and event.checkpoint_evals
            and team.repo_head_sha == sha
            and inv["code_lines"] + 0.5 * inv["markup_lines"] >= 30
        ):
            now = await db_now(session)
            last = ensure_aware(team.last_checkpoint_at)
            if last is None or now - last >= timedelta(minutes=event.checkpoint_interval_minutes):
                team.last_checkpoint_at = now
                await eval_service.queue_evaluation(session, event, team, kind=EvaluationKind.CHECKPOINT.value, sha=sha, priority=jobs.PRIO_LOW)
                checkpoint = True
        await publish(session, event_id=team.event_id, audiences=[aud_team(team.id), *aud_staff(team.event_id)], type="repo.health", payload={"team_id": str(team.id)})
        await session.commit()
    return {"code_lines": inv["code_lines"], "checkpoint": checkpoint}


# ---------------------------------------------------------------------------------------------
# freeze


async def handle_event_freeze(job: ClaimedJob, ctx: WorkerContext) -> dict[str, Any]:
    """Resolve submissions the deadline snapshot could not read, then queue final evaluations."""
    from app.services import freeze

    event_id = uuid.UUID(job.payload["event_id"])
    settings = get_settings()
    async with sessionmaker()() as session:
        event = await session.get(Event, event_id)
        if event is None or event.status != EventStatus.SUBMISSION_CLOSED:
            return {"skipped": "event is not closed"}
        now = await db_now(session)
        frozen_at = ensure_aware(event.frozen_at) or now
        teams = (await session.execute(select(Team).where(Team.event_id == event.id, Team.status == TeamStatus.ACTIVE.value))).scalars().all()
        existing = {tid for (tid,) in (await session.execute(select(Submission.team_id).where(Submission.event_id == event.id))).all()}
    pending = [t for t in teams if t.id not in existing]
    lag = (now - frozen_at).total_seconds()
    probes = await freeze.probe_heads(pending, concurrency=settings.freeze_concurrency, budget_seconds=180)
    async with sessionmaker()() as session:
        event = await session.get(Event, event_id)
        assert event is not None
        counters = await freeze.record_submissions(session, event, probes, frozen_at=frozen_at, lag_seconds=lag, include_unprobed=True)
        created, fallbacks = counters["created"], counters["fallbacks"]
        await session.flush()
        # Checkpoint evaluations still waiting are stale now; free the GPU for final evaluations.
        await session.execute(
            update(Evaluation)
            .where(Evaluation.event_id == event.id, Evaluation.kind == EvaluationKind.CHECKPOINT.value, Evaluation.status == EvaluationStatus.QUEUED.value)
            .values(status=EvaluationStatus.SUPERSEDED.value, error="superseded by the submission freeze")
        )
        queued = 0
        if await eval_service.ai_round(session, event.id):
            queued = await eval_service.queue_final_evaluations(session, event, None, actor_id=None)
        await jobs.enqueue(
            session, "integrity.similarity", {"event_id": str(event.id)}, requires=jobs.CAP_REPO, priority=jobs.PRIO_LOW,
            unique_key=f"integrity.similarity:{event.id}", run_at=await db_now(session) + timedelta(minutes=3), event_id=event.id,
        )
        await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="event.frozen", payload={"submissions": created, "fallbacks": fallbacks, "evaluations": queued})
        await session.commit()
    return {"submissions": created, "fallbacks": fallbacks, "evaluations": queued}


async def _ensure_commit(team_id: uuid.UUID, repo_url: str, sha: str) -> Any:
    ref = gitops.parse_repo_url(repo_url)
    mirror = await gitops.ensure_mirror(team_id, ref)
    if not await gitops.has_commit(mirror, sha):
        await gitops.fetch_ref(mirror, sha)
    if not await gitops.has_commit(mirror, sha):
        raise PermanentFailure(f"commit {sha[:12]} is not available from the remote")
    return mirror


async def handle_repo_archive(job: ClaimedJob, ctx: WorkerContext) -> dict[str, Any]:
    team_id = uuid.UUID(job.payload["team_id"])
    sha = gitops.validate_sha(job.payload["sha"])
    async with sessionmaker()() as session:
        team = await session.get(Team, team_id)
        if team is None or not team.repo_url:
            return {"skipped": "no repository"}
        repo_url = team.repo_url
    mirror = await _ensure_commit(team_id, repo_url, sha)
    bundle = get_settings().bundles_dir / f"{team_id}.bundle"
    await gitops.create_bundle(mirror, sha, bundle)
    async with sessionmaker()() as session:
        submission = (await session.execute(select(Submission).where(Submission.team_id == team_id))).scalar_one_or_none()
        if submission is not None:
            submission.archived = True
        await session.commit()
    return {"bundle": bundle.name}


# ---------------------------------------------------------------------------------------------
# evaluation


async def _cache_get(key: str) -> dict[str, Any] | None:
    async with sessionmaker()() as session:
        row = await session.get(LLMCache, key)
        return row.output if row else None


async def _cache_put(key: str, purpose: str, output: dict[str, Any]) -> None:
    async with sessionmaker()() as session:
        await session.execute(pg_insert(LLMCache).values(key=key, purpose=purpose, output=output).on_conflict_do_nothing(index_elements=["key"]))
        await session.commit()


async def handle_eval_run(job: ClaimedJob, ctx: WorkerContext) -> dict[str, Any]:
    evaluation_id = uuid.UUID(job.payload["evaluation_id"])
    async with sessionmaker()() as session:
        evaluation = await session.get(Evaluation, evaluation_id)
        if evaluation is None or evaluation.status not in (EvaluationStatus.QUEUED.value, EvaluationStatus.RUNNING.value):
            return {"skipped": "evaluation is no longer pending"}
        team = await session.get(Team, evaluation.team_id)
        event = await session.get(Event, evaluation.event_id)
        if team is None or event is None or not team.repo_url:
            evaluation.status = EvaluationStatus.FAILED.value
            evaluation.error = "The team has no repository."
            await session.commit()
            return {"failed": "no repository"}
        llm = ctx.llm
        if llm is None:
            raise RetryLater("no LLM on this worker", delay=60)
        try:
            info = await llm.info()
        except LLMError as exc:
            raise RetryLater(str(exc), delay=60) from exc
        if evaluation.kind == EvaluationKind.FINAL:
            locked_event = (await session.execute(select(Event).where(Event.id == event.id).with_for_update())).scalar_one()
            if locked_event.eval_model_digest is None:
                locked_event.eval_model = info.name
                locked_event.eval_model_digest = info.digest
            elif locked_event.eval_model_digest != info.digest:
                await session.commit()
                raise RetryLater(
                    f"final evaluations are pinned to {locked_event.eval_model} ({locked_event.eval_model_digest[:12]}); this worker runs {info.name}",
                    delay=20,
                    requires=f"llm:{locked_event.eval_model_digest[:12]}",
                )
        evaluation.status = EvaluationStatus.RUNNING.value
        evaluation.started_at = await db_now(session)
        evaluation.worker = ctx.name
        evaluation.model = info.name
        evaluation.model_digest = info.digest
        evaluation.error = None
        await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="evaluation.started", payload={"evaluation_id": str(evaluation.id), "team_id": str(team.id)})
        await session.commit()

        inp = await _build_input(session, event, team, evaluation)
        repo_url = team.repo_url
        sha = evaluation.sha

    started = time.monotonic()
    try:
        mirror = await _ensure_commit(team.id, repo_url, sha)
        snapshot = await load_snapshot(mirror, sha)

        async def progress(step: str) -> None:
            async with sessionmaker()() as s:
                await publish(s, event_id=event.id, audiences=aud_staff(event.id), type="evaluation.progress", payload={"evaluation_id": str(evaluation_id), "step": step})
                await s.commit()

        async with ctx.llm_slot:
            output = await evaluate(snapshot, inp, llm, cache_get=_cache_get, cache_put=_cache_put, progress=progress)
    except (LLMError, gitops.RepoAccessError, gitops.GitError, RetryLater) as exc:
        last = job.attempts >= job.max_attempts
        async with sessionmaker()() as session:
            evaluation = await session.get(Evaluation, evaluation_id)
            if evaluation is not None:
                evaluation.status = EvaluationStatus.FAILED.value if last else EvaluationStatus.QUEUED.value
                evaluation.error = str(exc)[:2000]
                await session.commit()
        if isinstance(exc, RetryLater):
            raise
        raise RetryLater(str(exc), delay=45 * job.attempts) if not last else PermanentFailure(str(exc)) from exc
    except PermanentFailure as exc:
        async with sessionmaker()() as session:
            evaluation = await session.get(Evaluation, evaluation_id)
            if evaluation is not None:
                evaluation.status = EvaluationStatus.FAILED.value
                evaluation.error = str(exc)[:2000]
                await session.commit()
        raise

    async with sessionmaker()() as session:
        evaluation = await session.get(Evaluation, evaluation_id)
        if evaluation is None:
            return {"skipped": "evaluation deleted"}
        if evaluation.status == EvaluationStatus.SUPERSEDED:
            return {"skipped": "superseded while running"}
        from decimal import Decimal

        evaluation.status = EvaluationStatus.NEEDS_REVIEW.value if output.needs_review else EvaluationStatus.SUCCEEDED.value
        evaluation.score = Decimal(str(output.score)) if output.score is not None else None
        evaluation.criteria = output.criteria
        evaluation.signals = output.signals
        evaluation.features = output.features
        evaluation.llm = output.llm
        evaluation.flags = output.flags
        evaluation.finished_at = await db_now(session)
        evaluation.duration_ms = int((time.monotonic() - started) * 1000)
        evaluation.llm_calls = output.usage.calls
        evaluation.tokens_in = output.usage.tokens_in
        evaluation.tokens_out = output.usage.tokens_out
        evaluation.pipeline_version = PIPELINE_VERSION
        for flag in output.flags:
            await raise_flag(
                session, event_id=evaluation.event_id, team_id=evaluation.team_id, kind=flag["kind"], severity=flag["severity"],
                title=flag["title"], details={**flag["details"], "sha": evaluation.sha}, key=evaluation.sha,
            )
        await publish(
            session, event_id=evaluation.event_id, audiences=aud_staff(evaluation.event_id), type="evaluation.completed",
            payload={"evaluation_id": str(evaluation.id), "team_id": str(evaluation.team_id), "kind": evaluation.kind, "score": output.score, "status": evaluation.status},
        )
        await session.commit()
    return {"score": output.score, "llm_calls": output.usage.calls, "seconds": round(time.monotonic() - started, 1), "cache_hits": output.usage.cache_hits}


async def _build_input(session: AsyncSession, event: Event, team: Team, evaluation: Evaluation) -> EvalInput:
    settings = get_settings()
    rnd = (await session.execute(select(Round).where(Round.event_id == event.id, Round.kind == RoundKind.AI.value))).scalar_one_or_none()
    criteria: list[CriterionSpec] = []
    if rnd and rnd.rubric_id:
        rubric = await session.get(Rubric, rnd.rubric_id)
        if rubric:
            for c in (await session.execute(select(Criterion).where(Criterion.rubric_id == rubric.id).order_by(Criterion.position))).scalars():
                criteria.append(CriterionSpec(key=c.key, title=c.title, description=c.description, weight=float(c.weight), method=c.method, anchors=list(c.anchors or [])))
    if not criteria:
        from app.services.templates import DEFAULT_AI_CRITERIA

        criteria = [CriterionSpec(key=c["key"], title=c["title"], description=c["description"], weight=float(c["weight"]), method=c["method"], anchors=list(c["anchors"])) for c in DEFAULT_AI_CRITERIA]
    problem = None
    if team.problem_statement_id:
        ps = await session.get(ProblemStatement, team.problem_statement_id)
        if ps:
            features = (await session.execute(select(PSFeature).where(PSFeature.problem_statement_id == ps.id).order_by(PSFeature.position))).scalars().all()
            problem = ProblemSpec(
                code=ps.code, title=ps.title, description=ps.description or "", evaluator_notes=ps.evaluator_notes,
                required_paths=list(ps.required_paths or []), expected_stack=list(ps.expected_stack or []),
                features=[FeatureSpec(id=str(f.id), title=f.title, description=f.description, weight=f.weight, hints=list(f.hints or [])) for f in features],
            )
    has_problems = (await session.execute(select(func.count()).select_from(ProblemStatement).where(ProblemStatement.event_id == event.id))).scalar_one() > 0
    commits = (await session.execute(select(Commit).where(Commit.team_id == team.id))).scalars().all()
    team_size = (await session.execute(select(func.count()).select_from(TeamMember).where(TeamMember.team_id == team.id))).scalar_one()
    window_end = ensure_aware(event.frozen_at) or await db_now(session)
    return EvalInput(
        sha=evaluation.sha,
        kind=evaluation.kind,
        depth=event.eval_depth,
        criteria=criteria,
        problem=problem,
        event_has_problems=has_problems,
        commits=[
            CommitFact(
                sha=c.sha, first_seen_at=ensure_aware(c.first_seen_at), authored_at=ensure_aware(c.authored_at), author_email=c.author_email,
                member_user_id=str(c.member_user_id) if c.member_user_id else None, message=c.message, counted_additions=c.counted_additions, is_merge=c.is_merge,
            )
            for c in commits
        ],
        window_start=ensure_aware(event.went_live_at),
        window_end=window_end,
        team_size=max(1, team_size),
        timeline_expected=slots_expected(event, window_end),
        timeline_filled=await filled_slot_count(session, event, team.id),
        num_ctx=settings.llm_num_ctx,
    )


# ---------------------------------------------------------------------------------------------
# cross-team similarity


async def handle_similarity(job: ClaimedJob, ctx: WorkerContext) -> dict[str, Any]:
    event_id = uuid.UUID(job.payload["event_id"])
    async with sessionmaker()() as session:
        event = await session.get(Event, event_id)
        if event is None:
            return {"skipped": "event gone"}
        rows = (
            await session.execute(
                select(Team, Submission).join(Submission, Submission.team_id == Team.id).where(Team.event_id == event_id, Submission.sha.is_not(None))
            )
        ).tuples().all()
        baselines_urls = list(event.baseline_repo_urls or [])
    codes: list[TeamCode] = []
    names: dict[str, str] = {}
    for team, submission in rows:
        try:
            mirror = await _ensure_commit(team.id, team.repo_url or "", submission.sha or "")
            snapshot = await load_snapshot(mirror, submission.sha or "")
        except Exception as exc:  # noqa: BLE001 - one unreadable repo must not block the rest
            log.warning("similarity: skipping team %s: %s", team.id, exc)
            continue
        codes.append(TeamCode(team_id=str(team.id), files={f.path: f.text for f in snapshot.code_files if not f.is_test}))
        names[str(team.id)] = team.name
    baselines: list[dict[str, str]] = []
    for index, url in enumerate(baselines_urls):
        try:
            ref = gitops.parse_repo_url(url)
            head = await gitops.ls_remote(ref, ref.branch)
            if not head.sha:
                continue
            key = f"baseline-{event_id}-{index}"
            mirror = await gitops.ensure_mirror(key, ref)
            await gitops.fetch_ref(mirror, head.branch or ref.branch or "main")
            snapshot = await load_snapshot(mirror, head.sha)
            baselines.append({f.path: f.text for f in snapshot.code_files})
        except Exception as exc:  # noqa: BLE001
            log.warning("similarity: baseline %s unavailable: %s", url, exc)
    pairs = await asyncio.to_thread(compare_teams, codes, baselines)
    async with sessionmaker()() as session:
        for pair in pairs[:200]:
            a, b = uuid.UUID(pair["team_a"]), uuid.UUID(pair["team_b"])
            severity = "critical" if pair["containment"] >= 0.6 else "warning"
            await raise_flag(
                session, event_id=event_id, team_id=a, other_team_id=b, kind="similarity", severity=severity,
                title=f"{names.get(pair['team_a'])} and {names.get(pair['team_b'])} share {pair['containment']:.0%} of their code",
                details={**pair, "team_a_name": names.get(pair["team_a"]), "team_b_name": names.get(pair["team_b"])}, key="pair",
            )
        await session.commit()
    return {"teams": len(codes), "pairs": len(pairs)}


# ---------------------------------------------------------------------------------------------


class WorkerContext:
    def __init__(self, name: str, llm: OllamaClient | None, llm_slots: int):
        self.name = name
        self.llm = llm
        self.llm_slot = asyncio.Semaphore(max(1, llm_slots))


Handler = Callable[[ClaimedJob, WorkerContext], Awaitable[dict[str, Any]]]

HANDLERS: dict[str, Handler] = {
    "repo.sync": handle_repo_sync,
    "repo.health": handle_repo_health,
    "repo.archive": handle_repo_archive,
    "event.freeze": handle_event_freeze,
    "eval.run": handle_eval_run,
    "integrity.similarity": handle_similarity,
}
