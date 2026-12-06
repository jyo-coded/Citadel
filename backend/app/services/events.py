"""Events: creation with sensible defaults, settings, and the lifecycle state machine."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, InvalidState
from app.core.security import new_token
from app.core.timeutil import db_now, ensure_aware
from app.models import (
    Criterion,
    Evaluation,
    Event,
    EventInvite,
    EventMember,
    Job,
    Round,
    Rubric,
    Submission,
    Team,
    TeamMember,
)
from app.models.enums import (
    EvaluationKind,
    EvaluationStatus,
    EventRole,
    EventStatus,
    JobStatus,
    RoundKind,
    RubricKind,
    TeamStatus,
)
from app.realtime.publisher import aud_event, publish
from app.services import jobs
from app.services.audit import audit
from app.services.templates import DEFAULT_AI_CRITERIA, DEFAULT_JUDGE_CRITERIA

S = EventStatus

TRANSITIONS: dict[str, set[str]] = {
    S.DRAFT: {S.REGISTRATION},
    S.REGISTRATION: {S.DRAFT, S.LIVE},
    S.LIVE: {S.SUBMISSION_CLOSED},
    S.SUBMISSION_CLOSED: {S.LIVE, S.RESULTS_PUBLISHED},
    S.RESULTS_PUBLISHED: {S.SUBMISSION_CLOSED, S.ARCHIVED},
    S.ARCHIVED: set(),
}

REOPEN_WINDOW = timedelta(minutes=15)

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(value: str) -> str:
    slug = _SLUG_RE.sub("-", value.lower()).strip("-")
    return slug[:48] or "event"


async def unique_slug(session: AsyncSession, base: str) -> str:
    slug = slugify(base)
    candidate = slug
    n = 2
    while (await session.execute(select(Event.id).where(Event.slug == candidate))).first():
        candidate = f"{slug}-{n}"
        n += 1
    return candidate


async def create_event(session: AsyncSession, *, creator_id: uuid.UUID, data: dict[str, Any]) -> Event:
    name = " ".join(str(data.get("name", "")).split())
    if not 3 <= len(name) <= 140:
        raise AppError("Give the event a name between 3 and 140 characters.", code="invalid_event")
    event = Event(
        name=name,
        slug=await unique_slug(session, data.get("slug") or name),
        tagline=data.get("tagline"),
        description=data.get("description"),
        external_url=data.get("external_url"),
        venue=data.get("venue"),
        timezone=data.get("timezone") or "Asia/Kolkata",
        hack_starts_at=data.get("hack_starts_at"),
        hack_ends_at=data.get("hack_ends_at"),
        created_by=creator_id,
    )
    session.add(event)
    await session.flush()
    session.add(EventMember(event_id=event.id, user_id=creator_id, role=EventRole.ORGANIZER.value, is_owner=True))
    session.add(EventInvite(event_id=event.id, role=EventRole.PARTICIPANT.value, token=new_token(18), label="Participant join link"))

    ai_rubric = Rubric(event_id=event.id, name="AI evaluation standard", kind=RubricKind.AI.value, scale_min=0, scale_max=100)
    judge_rubric = Rubric(
        event_id=event.id, name="Final presentation", kind=RubricKind.JUDGE.value, scale_min=0, scale_max=10
    )
    session.add_all([ai_rubric, judge_rubric])
    await session.flush()
    for position, spec in enumerate(DEFAULT_AI_CRITERIA):
        session.add(Criterion(rubric_id=ai_rubric.id, position=position, **{**spec, "weight": Decimal(spec["weight"])}))
    for position, spec in enumerate(DEFAULT_JUDGE_CRITERIA):
        session.add(Criterion(rubric_id=judge_rubric.id, position=position, **{**spec, "weight": Decimal(spec["weight"])}))
    session.add_all(
        [
            Round(event_id=event.id, name="AI evaluation", kind=RoundKind.AI.value, position=0, weight=Decimal(60), rubric_id=ai_rubric.id),
            Round(
                event_id=event.id,
                name="Final judging",
                kind=RoundKind.JUDGE.value,
                position=1,
                weight=Decimal(40),
                rubric_id=judge_rubric.id,
                judges_per_team=2,
            ),
        ]
    )
    await audit(
        session,
        actor_id=creator_id,
        event_id=event.id,
        action="event.create",
        entity_type="event",
        entity_id=event.id,
        summary=f"Created event {event.name}",
    )
    return event


EDITABLE_FIELDS = {
    "name", "tagline", "description", "external_url", "venue", "timezone", "hack_starts_at", "hack_ends_at",
    "team_min_size", "team_max_size", "lock_teams_on_live", "lock_ps_on_live", "require_allowlist",
    "required_profile_fields", "help_quota", "help_cooldown_minutes", "help_escalate_minutes",
    "timeline_interval_minutes", "freeze_grace_seconds", "auto_freeze", "leaderboard_enabled",
    "public_leaderboard", "share_judge_feedback", "share_ai_report", "show_repo_health",
    "judges_see_ai_scores", "tie_breakers", "eval_depth", "checkpoint_evals", "checkpoint_interval_minutes",
    "baseline_repo_urls",
}

TIE_BREAKERS = {"judge_total", "ai_total", "earliest_submission"}


async def update_event(session: AsyncSession, event: Event, patch: dict[str, Any], *, actor_id: uuid.UUID) -> Event:
    changes: dict[str, Any] = {}
    for key, value in patch.items():
        if key not in EDITABLE_FIELDS:
            continue
        if getattr(event, key) != value:
            changes[key] = value
    if not changes:
        return event
    merged = {k: getattr(event, k) for k in EDITABLE_FIELDS} | changes
    _validate_settings(event, merged, changes, await db_now(session))
    if event.status in (S.SUBMISSION_CLOSED, S.RESULTS_PUBLISHED, S.ARCHIVED):
        locked = {"hack_starts_at", "hack_ends_at", "eval_depth", "team_min_size", "team_max_size"}
        blocked = locked & changes.keys()
        if blocked:
            raise InvalidState(f"These settings are locked after submissions close: {', '.join(sorted(blocked))}.")
    if event.eval_model_digest and "eval_depth" in changes:
        raise InvalidState("The evaluation depth is pinned once final evaluations have started.")
    for key, value in changes.items():
        setattr(event, key, value)
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="event.update",
        entity_type="event",
        entity_id=event.id,
        summary=f"Updated settings: {', '.join(sorted(changes))}",
        data={"changes": changes},
    )
    await publish(session, event_id=event.id, audiences=[aud_event(event.id)], type="event.updated", payload={})
    return event


def _validate_settings(event: Event, merged: dict[str, Any], changes: dict[str, Any], now: datetime) -> None:
    if not 1 <= merged["team_min_size"] <= merged["team_max_size"] <= 10:
        raise AppError("Team size must satisfy 1 ≤ minimum ≤ maximum ≤ 10.", code="invalid_settings")
    starts, ends = ensure_aware(merged["hack_starts_at"]), ensure_aware(merged["hack_ends_at"])
    if starts and ends and ends <= starts:
        raise AppError("The hacking deadline must be after the start time.", code="invalid_settings")
    if "hack_ends_at" in changes and ends and event.status == S.LIVE and ends <= now:
        raise AppError("The new deadline is already in the past. Close submissions instead.", code="invalid_settings")
    ranges = {
        "help_quota": (0, 50),
        "help_cooldown_minutes": (0, 240),
        "help_escalate_minutes": (1, 120),
        "timeline_interval_minutes": (0, 720),
        "freeze_grace_seconds": (0, 900),
        "checkpoint_interval_minutes": (10, 720),
    }
    for key, (low, high) in ranges.items():
        if not low <= int(merged[key]) <= high:
            raise AppError(f"{key.replace('_', ' ')} must be between {low} and {high}.", code="invalid_settings")
    if merged["eval_depth"] not in ("quick", "standard", "deep"):
        raise AppError("Evaluation depth must be quick, standard or deep.", code="invalid_settings")
    tie = merged["tie_breakers"]
    if not isinstance(tie, list) or len(set(tie)) != len(tie) or not set(tie) <= TIE_BREAKERS:
        raise AppError("Tie-breakers must be distinct values from: " + ", ".join(sorted(TIE_BREAKERS)), code="invalid_settings")
    fields = merged["required_profile_fields"]
    allowed = {"full_name", "phone", "institution", "program", "graduation_year", "github_username"}
    if not isinstance(fields, list) or not set(fields) <= allowed:
        raise AppError("Unknown profile field in required fields.", code="invalid_settings")
    urls = merged["baseline_repo_urls"]
    if not isinstance(urls, list) or len(urls) > 20:
        raise AppError("Provide at most 20 baseline repositories.", code="invalid_settings")


async def transition(
    session: AsyncSession,
    event: Event,
    to: str,
    *,
    actor_id: uuid.UUID | None,
    reason: str | None = None,
    automatic: bool = False,
) -> list[str]:
    """Move the event to a new state. Returns human-readable notes about side effects."""
    current = event.status
    if to not in TRANSITIONS.get(current, set()):
        raise InvalidState(f"Cannot move from {current.replace('_', ' ')} to {to.replace('_', ' ')}.")
    now = await db_now(session)
    notes: list[str] = []

    if to == S.LIVE and current == S.REGISTRATION:
        event.went_live_at = now
        if event.hack_starts_at is None or ensure_aware(event.hack_starts_at) > now:
            event.hack_starts_at = now
        teams = (
            await session.execute(
                select(Team).where(Team.event_id == event.id, Team.status == TeamStatus.ACTIVE.value)
            )
        ).scalars().all()
        for team in teams:
            if team.repo_url:
                team.repo_next_poll_at = now
                await jobs.enqueue(
                    session,
                    "repo.sync",
                    {"team_id": str(team.id), "source": "golive"},
                    requires=jobs.CAP_REPO,
                    priority=jobs.PRIO_HIGH,
                    unique_key=f"repo.sync:{team.id}",
                    event_id=event.id,
                )
        notes.append(f"Baseline snapshots queued for {sum(1 for t in teams if t.repo_url)} linked repositories.")
    elif to == S.LIVE and current == S.SUBMISSION_CLOSED:
        frozen_at = ensure_aware(event.frozen_at)
        if frozen_at is None or now - frozen_at > REOPEN_WINDOW:
            raise InvalidState("Submissions can only be reopened within 15 minutes of closing.")
        if not reason or len(reason.strip()) < 5:
            raise AppError("Give a reason for reopening submissions (it is recorded in the audit log).", code="reason_required")
        finals = (
            await session.execute(
                select(func.count()).select_from(Evaluation).where(
                    Evaluation.event_id == event.id,
                    Evaluation.kind == EvaluationKind.FINAL.value,
                    Evaluation.status.in_([EvaluationStatus.SUCCEEDED.value, EvaluationStatus.NEEDS_REVIEW.value]),
                )
            )
        ).scalar_one()
        if finals:
            raise InvalidState("Final evaluations have already completed; submissions can no longer be reopened.")
        await session.execute(delete(Submission).where(Submission.event_id == event.id))
        await session.execute(
            update(Evaluation)
            .where(Evaluation.event_id == event.id, Evaluation.kind == EvaluationKind.FINAL.value)
            .values(status=EvaluationStatus.SUPERSEDED.value)
        )
        await session.execute(
            update(Job)
            .where(Job.event_id == event.id, Job.status == JobStatus.QUEUED.value, Job.kind.in_(["event.freeze", "eval.run"]))
            .values(status=JobStatus.DEAD.value, last_error="cancelled: submissions reopened")
        )
        event.frozen_at = None
        if event.hack_ends_at and ensure_aware(event.hack_ends_at) <= now:
            event.auto_freeze = False
            notes.append("Auto-close was turned off because the deadline has passed; close submissions manually.")
    elif to == S.SUBMISSION_CLOSED and current == S.LIVE:
        from app.config import get_settings
        from app.services import freeze

        event.frozen_at = now
        # Snapshot every repository head now, at the deadline, not whenever a worker gets to it.
        teams = (
            await session.execute(
                select(Team).where(Team.event_id == event.id, Team.status == TeamStatus.ACTIVE.value, Team.repo_url.is_not(None))
            )
        ).scalars().all()
        probes = await freeze.probe_heads(list(teams), concurrency=max(8, get_settings().freeze_concurrency * 2), budget_seconds=20)
        counters = await freeze.record_submissions(session, event, probes, frozen_at=now, lag_seconds=0, include_unprobed=False)
        await jobs.enqueue(
            session,
            "event.freeze",
            {"event_id": str(event.id)},
            requires=jobs.CAP_REPO,
            priority=jobs.PRIO_URGENT,
            unique_key=f"event.freeze:{event.id}",
            event_id=event.id,
            max_attempts=10,
        )
        notes.append(freeze.summarize(counters) + " at the deadline; any remaining repositories are resolved in the background.")
    elif to == S.RESULTS_PUBLISHED:
        from app.services.standings import publish_results  # local import avoids a cycle

        await publish_results(session, event, actor_id=actor_id, note=reason)
        event.published_at = now
        notes.append("Final standings published.")
    elif to == S.SUBMISSION_CLOSED and current == S.RESULTS_PUBLISHED:
        event.published_at = None
        notes.append("Results unpublished; participants see provisional results only.")

    event.status = to
    await audit(
        session,
        actor_id=actor_id,
        event_id=event.id,
        action="event.transition",
        entity_type="event",
        entity_id=event.id,
        summary=f"{'Automatically moved' if automatic else 'Moved'} event from {current} to {to}",
        data={"from": current, "to": to, "notes": notes},
        note=reason,
    )
    await publish(
        session,
        event_id=event.id,
        audiences=[aud_event(event.id)],
        type="event.status",
        payload={"status": to, "from": current},
    )
    return notes


async def readiness_summary(session: AsyncSession, event: Event) -> dict[str, Any]:
    """Pre-flight checks shown before going live (warnings, never blockers)."""
    from app.services.teams import team_readiness  # local import avoids a cycle

    teams = (
        await session.execute(select(Team).where(Team.event_id == event.id, Team.status == TeamStatus.ACTIVE.value))
    ).scalars().all()
    not_ready = []
    for team in teams:
        readiness = await team_readiness(session, event, team)
        if not readiness["ready"]:
            not_ready.append({"team_id": str(team.id), "name": team.name, "missing": readiness["missing"]})
    solo = (
        await session.execute(
            select(func.count())
            .select_from(EventMember)
            .where(
                EventMember.event_id == event.id,
                EventMember.role == EventRole.PARTICIPANT.value,
                ~EventMember.user_id.in_(select(TeamMember.user_id).where(TeamMember.event_id == event.id)),
            )
        )
    ).scalar_one()
    return {"teams": len(teams), "teams_not_ready": not_ready, "participants_without_team": solo}
