"""Request bodies. Unknown fields are rejected; sizes are bounded before business validation."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=20000)


class RegisterIn(Body):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)
    full_name: str = Field(max_length=120)


class LoginIn(Body):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)


class ProfileIn(Body):
    full_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    institution: str | None = Field(default=None, max_length=160)
    program: str | None = Field(default=None, max_length=120)
    graduation_year: int | None = None
    github_username: str | None = Field(default=None, max_length=80)


class PasswordChangeIn(Body):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class ResetIn(Body):
    token: str = Field(max_length=200)
    new_password: str = Field(max_length=256)


class EventCreateIn(Body):
    name: str = Field(max_length=140)
    slug: str | None = Field(default=None, max_length=64)
    tagline: str | None = Field(default=None, max_length=240)
    description: str | None = Field(default=None, max_length=20000)
    external_url: str | None = Field(default=None, max_length=500)
    venue: str | None = Field(default=None, max_length=200)
    timezone: str | None = Field(default=None, max_length=64)
    hack_starts_at: datetime | None = None
    hack_ends_at: datetime | None = None


class EventUpdateIn(Body):
    name: str | None = Field(default=None, max_length=140)
    tagline: str | None = Field(default=None, max_length=240)
    description: str | None = Field(default=None, max_length=20000)
    external_url: str | None = Field(default=None, max_length=500)
    venue: str | None = Field(default=None, max_length=200)
    timezone: str | None = Field(default=None, max_length=64)
    hack_starts_at: datetime | None = None
    hack_ends_at: datetime | None = None
    team_min_size: int | None = None
    team_max_size: int | None = None
    lock_teams_on_live: bool | None = None
    lock_ps_on_live: bool | None = None
    require_allowlist: bool | None = None
    required_profile_fields: list[str] | None = None
    help_quota: int | None = None
    help_cooldown_minutes: int | None = None
    help_escalate_minutes: int | None = None
    timeline_interval_minutes: int | None = None
    freeze_grace_seconds: int | None = None
    auto_freeze: bool | None = None
    leaderboard_enabled: bool | None = None
    public_leaderboard: bool | None = None
    share_judge_feedback: bool | None = None
    share_ai_report: bool | None = None
    show_repo_health: bool | None = None
    judges_see_ai_scores: bool | None = None
    tie_breakers: list[str] | None = None
    eval_depth: Literal["quick", "standard", "deep"] | None = None
    checkpoint_evals: bool | None = None
    checkpoint_interval_minutes: int | None = None
    baseline_repo_urls: list[str] | None = None


class TransitionIn(Body):
    to: Literal["draft", "registration", "live", "submission_closed", "results_published", "archived"]
    reason: str | None = Field(default=None, max_length=1000)


class InviteIn(Body):
    role: Literal["participant", "judge", "volunteer", "organizer"]
    label: str | None = Field(default=None, max_length=80)
    max_uses: int | None = None
    expires_at: datetime | None = None


class AllowlistEntryIn(Body):
    email: str = Field(max_length=320)
    name: str | None = Field(default=None, max_length=160)
    external_ref: str | None = Field(default=None, max_length=120)


class AllowlistIn(Body):
    entries: list[AllowlistEntryIn] | None = Field(default=None, max_length=20000)
    csv: str | None = Field(default=None, max_length=5_000_000)


class MemberPatchIn(Body):
    expertise: list[str] | None = None
    affiliation: str | None = Field(default=None, max_length=160)
    max_load: int | None = None


class FeatureIn(Body):
    title: str = Field(max_length=160)
    description: str | None = Field(default="", max_length=2000)
    weight: int = 1
    hints: list[str] = Field(default_factory=list, max_length=15)


class ProblemIn(Body):
    code: str = Field(max_length=16)
    title: str = Field(max_length=200)
    description: str | None = Field(default="", max_length=20000)
    track: str | None = Field(default=None, max_length=80)
    max_teams: int | None = None
    is_active: bool = True
    required_paths: list[str] = Field(default_factory=list, max_length=30)
    expected_stack: list[str] = Field(default_factory=list, max_length=20)
    evaluator_notes: str | None = Field(default=None, max_length=4000)
    features: list[FeatureIn] | None = Field(default=None, max_length=25)


class TeamCreateIn(Body):
    name: str = Field(max_length=60)


class TeamJoinIn(Body):
    code: str = Field(max_length=16)


class TeamPatchIn(Body):
    name: str | None = Field(default=None, max_length=60)
    join_enabled: bool | None = None


class UserRefIn(Body):
    user_id: uuid.UUID


class ChooseProblemIn(Body):
    problem_statement_id: uuid.UUID


class RepoIn(Body):
    url: str = Field(max_length=300)
    branch: str | None = Field(default=None, max_length=200)


class TimelineIn(Body):
    title: str = Field(max_length=140)
    body: str = Field(default="", max_length=4000)


class HelpIn(Body):
    category: Literal["technical", "mentor", "logistics", "infrastructure", "other"]
    message: str | None = Field(default=None, max_length=500)


class HelpResolveIn(Body):
    note: str | None = Field(default=None, max_length=500)
    refund: bool = False


class AckIn(Body):
    note: str | None = Field(default=None, max_length=280)


class MessageIn(Body):
    kind: Literal["announcement", "review_call", "direct"] = "announcement"
    priority: Literal["info", "important", "urgent"] = "info"
    audience: Literal["everyone", "participants", "teams", "judges", "staff"] = "everyone"
    title: str = Field(max_length=160)
    body: str = Field(default="", max_length=5000)
    team_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)
    requires_ack: bool = False


class StaffTeamPatchIn(Body):
    desk: str | None = Field(default=None, max_length=40)
    status: Literal["active", "disqualified", "withdrawn"] | None = None
    status_reason: str | None = Field(default=None, max_length=2000)
    problem_statement_id: uuid.UUID | None = None
    repo_url: str | None = Field(default=None, max_length=300)
    repo_branch: str | None = Field(default=None, max_length=200)


class DesksIn(Body):
    desks: dict[uuid.UUID, str | None] = Field(max_length=2000)


class CriterionIn(Body):
    key: str | None = Field(default=None, max_length=40)
    title: str = Field(max_length=120)
    description: str | None = Field(default="", max_length=2000)
    weight: float
    method: str | None = Field(default=None, max_length=20)
    anchors: list[str] = Field(default_factory=list, max_length=10)
    config: dict[str, Any] = Field(default_factory=dict)


class RubricIn(Body):
    name: str = Field(max_length=120)
    kind: Literal["ai", "judge"]
    description: str | None = Field(default=None, max_length=4000)
    scale_min: int | None = None
    scale_max: int | None = None
    criteria: list[CriterionIn] | None = Field(default=None, max_length=20)


class RubricPatchIn(Body):
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    scale_min: int | None = None
    scale_max: int | None = None
    criteria: list[CriterionIn] | None = Field(default=None, max_length=20)


class RoundIn(Body):
    name: str = Field(max_length=120)
    kind: Literal["ai", "judge"]
    weight: float = 0
    rubric_id: uuid.UUID | None = None
    position: int | None = None
    opens_at: datetime | None = None
    closes_at: datetime | None = None
    assignment_mode: Literal["all", "per_team", "panel"] | None = None
    judges_per_team: int | None = None
    slot_minutes: int | None = None
    schedule_start_at: datetime | None = None
    normalization: Literal["none", "zscore", "bias"] | None = None
    advance_count: int | None = None
    advance_basis: Literal["round", "cumulative"] | None = None


class RoundPatchIn(Body):
    name: str | None = Field(default=None, max_length=120)
    weight: float | None = None
    rubric_id: uuid.UUID | None = None
    position: int | None = None
    opens_at: datetime | None = None
    closes_at: datetime | None = None
    assignment_mode: Literal["all", "per_team", "panel"] | None = None
    judges_per_team: int | None = None
    slot_minutes: int | None = None
    schedule_start_at: datetime | None = None
    normalization: Literal["none", "zscore", "bias"] | None = None
    advance_count: int | None = None
    advance_basis: Literal["round", "cumulative"] | None = None


class RoundActionIn(Body):
    action: Literal["open", "close", "reopen", "finalize", "publish", "unpublish", "compute"]


class PanelIn(Body):
    name: str = Field(max_length=60)
    location: str | None = Field(default=None, max_length=120)
    judge_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class PanelsIn(Body):
    panels: list[PanelIn] = Field(max_length=100)


class AssignIn(Body):
    seed: int | None = None


class AssignmentEditIn(Body):
    team_id: uuid.UUID
    judge_id: uuid.UUID
    remove: bool = False


class ConflictIn(Body):
    judge_id: uuid.UUID | None = None
    team_id: uuid.UUID
    reason: str = Field(max_length=300)


class ScoreItemIn(Body):
    criterion_id: uuid.UUID
    score: float | None = None
    comment: str | None = Field(default=None, max_length=1000)


class ScoresIn(Body):
    scores: list[ScoreItemIn] = Field(max_length=20)
    overall_comment: str | None = Field(default=None, max_length=3000)
    submit: bool = False


class RecuseIn(Body):
    reason: str = Field(max_length=300)


class OverrideIn(Body):
    criterion_key: str = Field(max_length=40)
    score: float
    reason: str = Field(max_length=2000)


class ReviewIn(Body):
    note: str | None = Field(default=None, max_length=2000)


class EvalRunIn(Body):
    kind: Literal["checkpoint", "final"] = "final"
    team_ids: list[uuid.UUID] | None = Field(default=None, max_length=2000)


class FlagReviewIn(Body):
    status: Literal["open", "dismissed", "confirmed"]
    note: str | None = Field(default=None, max_length=2000)


class PublishIn(Body):
    note: str | None = Field(default=None, max_length=2000)
