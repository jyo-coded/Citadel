from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, Timestamps, UUIDPk
from app.models.enums import EvalDepth, EventStatus


class Event(UUIDPk, Timestamps, Base):
    __tablename__ = "events"

    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(140))
    tagline: Mapped[str | None] = mapped_column(String(240))
    description: Mapped[str | None] = mapped_column(Text)
    external_url: Mapped[str | None] = mapped_column(String(500))
    venue: Mapped[str | None] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    status: Mapped[str] = mapped_column(String(32), default=EventStatus.DRAFT.value, index=True)

    hack_starts_at: Mapped[datetime | None]
    hack_ends_at: Mapped[datetime | None]
    went_live_at: Mapped[datetime | None]
    frozen_at: Mapped[datetime | None]
    published_at: Mapped[datetime | None]

    # team rules
    team_min_size: Mapped[int] = mapped_column(Integer, default=1)
    team_max_size: Mapped[int] = mapped_column(Integer, default=4)
    lock_teams_on_live: Mapped[bool] = mapped_column(Boolean, default=True)
    lock_ps_on_live: Mapped[bool] = mapped_column(Boolean, default=True)
    require_allowlist: Mapped[bool] = mapped_column(Boolean, default=False)
    required_profile_fields: Mapped[list[str]] = mapped_column(
        JSON, default=lambda: ["full_name", "phone", "institution", "github_username"]
    )

    # live operations
    help_quota: Mapped[int] = mapped_column(Integer, default=5)
    help_cooldown_minutes: Mapped[int] = mapped_column(Integer, default=10)
    help_escalate_minutes: Mapped[int] = mapped_column(Integer, default=5)
    timeline_interval_minutes: Mapped[int] = mapped_column(Integer, default=60)
    freeze_grace_seconds: Mapped[int] = mapped_column(Integer, default=0)
    auto_freeze: Mapped[bool] = mapped_column(Boolean, default=True)

    # visibility
    leaderboard_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    public_leaderboard: Mapped[bool] = mapped_column(Boolean, default=False)
    share_judge_feedback: Mapped[bool] = mapped_column(Boolean, default=False)
    share_ai_report: Mapped[bool] = mapped_column(Boolean, default=False)
    show_repo_health: Mapped[bool] = mapped_column(Boolean, default=True)
    judges_see_ai_scores: Mapped[bool] = mapped_column(Boolean, default=False)

    tie_breakers: Mapped[list[str]] = mapped_column(
        JSON, default=lambda: ["judge_total", "ai_total", "earliest_submission"]
    )

    # evaluation profile (model is pinned on the first final evaluation)
    eval_depth: Mapped[str] = mapped_column(String(16), default=EvalDepth.STANDARD.value)
    eval_model: Mapped[str | None] = mapped_column(String(120))
    eval_model_digest: Mapped[str | None] = mapped_column(String(100))
    checkpoint_evals: Mapped[bool] = mapped_column(Boolean, default=True)
    checkpoint_interval_minutes: Mapped[int] = mapped_column(Integer, default=45)
    baseline_repo_urls: Mapped[list[str]] = mapped_column(JSON, default=list)

    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class EventMember(UUIDPk, CreatedAt, Base):
    __tablename__ = "event_members"
    __table_args__ = (UniqueConstraint("event_id", "user_id"),)

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    expertise: Mapped[list[str]] = mapped_column(JSON, default=list)
    affiliation: Mapped[str | None] = mapped_column(String(160))
    max_load: Mapped[int | None] = mapped_column(Integer)


class EventInvite(UUIDPk, CreatedAt, Base):
    __tablename__ = "event_invites"

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    token: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str | None] = mapped_column(String(80))
    max_uses: Mapped[int | None] = mapped_column(Integer)
    uses: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class AllowlistEntry(UUIDPk, CreatedAt, Base):
    __tablename__ = "allowlist_entries"
    __table_args__ = (UniqueConstraint("event_id", "email"),)

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320))
    name: Mapped[str | None] = mapped_column(String(160))
    external_ref: Mapped[str | None] = mapped_column(String(120))
    claimed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    claimed_at: Mapped[datetime | None]


class ProblemStatement(UUIDPk, Timestamps, Base):
    __tablename__ = "problem_statements"
    __table_args__ = (UniqueConstraint("event_id", "code"),)

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    track: Mapped[str | None] = mapped_column(String(80))
    max_teams: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # evaluation standard
    required_paths: Mapped[list[str]] = mapped_column(JSON, default=list)
    expected_stack: Mapped[list[str]] = mapped_column(JSON, default=list)
    evaluator_notes: Mapped[str | None] = mapped_column(Text)


class PSFeature(UUIDPk, CreatedAt, Base):
    __tablename__ = "ps_features"

    problem_statement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("problem_statements.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    weight: Mapped[int] = mapped_column(Integer, default=1)
    hints: Mapped[list[str]] = mapped_column(JSON, default=list)
    position: Mapped[int] = mapped_column(Integer, default=0)


class PublishedResult(UUIDPk, Base):
    __tablename__ = "published_results"

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    standings: Mapped[dict[str, Any]] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(Text)
    published_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    published_at: Mapped[datetime]
