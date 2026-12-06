"""Explicit ORM → JSON shapes. Nothing leaves the API unless it is listed here."""

from __future__ import annotations

from typing import Any

from app.models import (
    Commit,
    Criterion,
    Evaluation,
    Event,
    EventInvite,
    HelpRequest,
    IntegrityFlag,
    Round,
    Rubric,
    Team,
    TimelineEntry,
    User,
)
from app.services.auth import profile_missing


def user_self(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "phone": user.phone,
        "institution": user.institution,
        "program": user.program,
        "graduation_year": user.graduation_year,
        "github_username": user.github_username,
        "is_platform_admin": user.is_platform_admin,
        "created_at": user.created_at,
    }


def user_brief(user: User) -> dict[str, Any]:
    return {"id": user.id, "full_name": user.full_name, "github_username": user.github_username}


def user_for_staff(user: User, required: list[str] | None = None) -> dict[str, Any]:
    return {
        **user_brief(user),
        "email": user.email,
        "phone": user.phone,
        "institution": user.institution,
        "program": user.program,
        "graduation_year": user.graduation_year,
        "profile_missing": profile_missing(user, required or []),
    }


EVENT_SETTINGS = (
    "team_min_size", "team_max_size", "lock_teams_on_live", "lock_ps_on_live", "require_allowlist", "required_profile_fields",
    "help_quota", "help_cooldown_minutes", "help_escalate_minutes", "timeline_interval_minutes", "freeze_grace_seconds",
    "auto_freeze", "leaderboard_enabled", "public_leaderboard", "share_judge_feedback", "share_ai_report", "show_repo_health",
    "judges_see_ai_scores", "tie_breakers", "eval_depth", "checkpoint_evals", "checkpoint_interval_minutes", "baseline_repo_urls",
)


def event_public(event: Event) -> dict[str, Any]:
    return {
        "id": event.id,
        "slug": event.slug,
        "name": event.name,
        "tagline": event.tagline,
        "description": event.description,
        "external_url": event.external_url,
        "venue": event.venue,
        "timezone": event.timezone,
        "status": event.status,
        "hack_starts_at": event.hack_starts_at,
        "hack_ends_at": event.hack_ends_at,
        "went_live_at": event.went_live_at,
        "frozen_at": event.frozen_at,
        "published_at": event.published_at,
        "team_min_size": event.team_min_size,
        "team_max_size": event.team_max_size,
        "help_quota": event.help_quota,
        "help_cooldown_minutes": event.help_cooldown_minutes,
        "timeline_interval_minutes": event.timeline_interval_minutes,
        "required_profile_fields": event.required_profile_fields,
        "leaderboard_enabled": event.leaderboard_enabled,
        "public_leaderboard": event.public_leaderboard,
        "lock_teams_on_live": event.lock_teams_on_live,
        "lock_ps_on_live": event.lock_ps_on_live,
        "freeze_grace_seconds": event.freeze_grace_seconds,
    }


def event_full(event: Event) -> dict[str, Any]:
    return {
        **event_public(event),
        **{key: getattr(event, key) for key in EVENT_SETTINGS},
        "eval_model": event.eval_model,
        "eval_model_digest": event.eval_model_digest,
        "created_at": event.created_at,
    }


def invite(inv: EventInvite, public_url: str) -> dict[str, Any]:
    return {
        "id": inv.id,
        "role": inv.role,
        "label": inv.label,
        "token": inv.token,
        "url": f"{public_url.rstrip('/')}/join/{inv.token}",
        "max_uses": inv.max_uses,
        "uses": inv.uses,
        "expires_at": inv.expires_at,
        "revoked_at": inv.revoked_at,
        "created_at": inv.created_at,
    }


def team_brief(team: Team) -> dict[str, Any]:
    return {
        "id": team.id,
        "name": team.name,
        "desk": team.desk,
        "status": team.status,
        "problem_statement_id": team.problem_statement_id,
        "repo_url": team.repo_url,
        "repo_branch": team.repo_branch,
        "repo_head_sha": team.repo_head_sha,
        "repo_last_polled_at": team.repo_last_polled_at,
        "repo_last_error": team.repo_last_error,
        "leader_id": team.leader_id,
        "created_at": team.created_at,
    }


def team_for_member(team: Team) -> dict[str, Any]:
    return {**team_brief(team), "join_code": team.join_code, "join_enabled": team.join_enabled, "repo_health": team.repo_health}


def timeline_entry(entry: TimelineEntry, author_name: str | None = None) -> dict[str, Any]:
    return {
        "id": entry.id,
        "kind": entry.kind,
        "title": entry.title,
        "body": entry.body,
        "author_name": author_name,
        "slot_index": entry.slot_index,
        "commit_from": entry.commit_from,
        "commit_to": entry.commit_to,
        "commit_count": entry.commit_count,
        "additions": entry.additions,
        "deletions": entry.deletions,
        "created_at": entry.created_at,
    }


def commit(c: Commit) -> dict[str, Any]:
    return {
        "sha": c.sha,
        "author_name": c.author_name,
        "message": c.message.splitlines()[0][:200] if c.message else "",
        "authored_at": c.authored_at,
        "first_seen_at": c.first_seen_at,
        "additions": c.additions,
        "deletions": c.deletions,
        "counted_additions": c.counted_additions,
        "files_changed": c.files_changed,
        "is_merge": c.is_merge,
        "is_member": c.member_user_id is not None,
    }


def help_request(h: HelpRequest, *, team_name: str | None = None, desk: str | None = None, claimed_by_name: str | None = None, created_by_name: str | None = None) -> dict[str, Any]:
    return {
        "id": h.id,
        "team_id": h.team_id,
        "team_name": team_name,
        "desk": desk,
        "category": h.category,
        "message": h.message,
        "status": h.status,
        "created_at": h.created_at,
        "created_by_name": created_by_name,
        "claimed_by": h.claimed_by,
        "claimed_by_name": claimed_by_name,
        "claimed_at": h.claimed_at,
        "resolved_at": h.resolved_at,
        "resolution": h.resolution,
        "counts_against_quota": h.counts_against_quota,
        "escalated_at": h.escalated_at,
    }


def criterion(c: Criterion) -> dict[str, Any]:
    return {
        "id": c.id,
        "key": c.key,
        "title": c.title,
        "description": c.description,
        "weight": float(c.weight),
        "position": c.position,
        "method": c.method,
        "anchors": c.anchors,
        "config": c.config,
    }


def rubric(r: Rubric, criteria: list[Criterion], locked: bool) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "kind": r.kind,
        "description": r.description,
        "scale_min": r.scale_min,
        "scale_max": r.scale_max,
        "locked": locked,
        "criteria": [criterion(c) for c in criteria],
    }


def round_(r: Round) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "kind": r.kind,
        "position": r.position,
        "weight": float(r.weight),
        "rubric_id": r.rubric_id,
        "status": r.status,
        "opens_at": r.opens_at,
        "closes_at": r.closes_at,
        "assignment_mode": r.assignment_mode,
        "judges_per_team": r.judges_per_team,
        "slot_minutes": r.slot_minutes,
        "schedule_start_at": r.schedule_start_at,
        "normalization": r.normalization,
        "advance_count": r.advance_count,
        "advance_basis": r.advance_basis,
        "results_published": r.results_published,
        "published_at": r.published_at,
        "computed_at": r.computed_at,
        "stats": r.stats,
    }


def evaluation_summary(e: Evaluation, effective_score: float | None = None) -> dict[str, Any]:
    return {
        "id": e.id,
        "team_id": e.team_id,
        "kind": e.kind,
        "sha": e.sha,
        "status": e.status,
        "score": float(e.score) if e.score is not None else None,
        "effective_score": effective_score,
        "model": e.model,
        "depth": e.depth,
        "error": e.error,
        "created_at": e.created_at,
        "started_at": e.started_at,
        "finished_at": e.finished_at,
        "duration_ms": e.duration_ms,
        "llm_calls": e.llm_calls,
        "worker": e.worker,
        "needs_review": e.status == "needs_review",
    }


def evaluation_full(e: Evaluation, effective_score: float | None, effective_criteria: dict[str, Any], overrides: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        **evaluation_summary(e, effective_score),
        "criteria": effective_criteria,
        "signals": e.signals,
        "features": e.features,
        "llm": e.llm,
        "flags": e.flags,
        "pipeline_version": e.pipeline_version,
        "model_digest": e.model_digest,
        "tokens_in": e.tokens_in,
        "tokens_out": e.tokens_out,
        "overrides": overrides,
    }


def flag(f: IntegrityFlag, names: dict[Any, str]) -> dict[str, Any]:
    return {
        "id": f.id,
        "team_id": f.team_id,
        "team_name": names.get(f.team_id),
        "other_team_id": f.other_team_id,
        "other_team_name": names.get(f.other_team_id),
        "kind": f.kind,
        "severity": f.severity,
        "title": f.title,
        "details": f.details,
        "status": f.status,
        "review_note": f.review_note,
        "reviewed_at": f.reviewed_at,
        "created_at": f.created_at,
    }
