from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, Timestamps, UUIDPk
from app.models.enums import (
    AdvanceBasis,
    AssignmentMode,
    AssignmentStatus,
    Normalization,
    RoundStatus,
)


class Rubric(UUIDPk, Timestamps, Base):
    __tablename__ = "rubrics"

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(10))
    description: Mapped[str | None] = mapped_column(Text)
    scale_min: Mapped[int] = mapped_column(Integer, default=0)
    scale_max: Mapped[int] = mapped_column(Integer, default=10)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)


class Criterion(UUIDPk, CreatedAt, Base):
    __tablename__ = "criteria"
    __table_args__ = (UniqueConstraint("rubric_id", "key"),)

    rubric_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rubrics.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    weight: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    position: Mapped[int] = mapped_column(Integer, default=0)
    method: Mapped[str] = mapped_column(String(20))
    anchors: Mapped[list[str]] = mapped_column(JSON, default=list)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class Round(UUIDPk, Timestamps, Base):
    __tablename__ = "rounds"
    __table_args__ = (
        Index("uq_rounds_one_ai_per_event", "event_id", unique=True, postgresql_where=text("kind = 'ai'")),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(10))
    position: Mapped[int] = mapped_column(Integer, default=0)
    weight: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("0"))
    rubric_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("rubrics.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default=RoundStatus.DRAFT.value)
    opens_at: Mapped[datetime | None]
    closes_at: Mapped[datetime | None]
    assignment_mode: Mapped[str] = mapped_column(String(20), default=AssignmentMode.PER_TEAM.value)
    judges_per_team: Mapped[int] = mapped_column(Integer, default=2)
    slot_minutes: Mapped[int | None] = mapped_column(Integer)
    schedule_start_at: Mapped[datetime | None]
    normalization: Mapped[str] = mapped_column(String(10), default=Normalization.BIAS.value)
    advance_count: Mapped[int | None] = mapped_column(Integer)
    advance_basis: Mapped[str] = mapped_column(String(12), default=AdvanceBasis.CUMULATIVE.value)
    results_published: Mapped[bool] = mapped_column(Boolean, default=False)
    published_at: Mapped[datetime | None]
    computed_at: Mapped[datetime | None]
    stats: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class Panel(UUIDPk, CreatedAt, Base):
    __tablename__ = "panels"

    round_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rounds.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    location: Mapped[str | None] = mapped_column(String(120))


class PanelJudge(Base):
    __tablename__ = "panel_judges"

    panel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("panels.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class JudgeAssignment(UUIDPk, Timestamps, Base):
    __tablename__ = "judge_assignments"
    __table_args__ = (
        UniqueConstraint("round_id", "judge_id", "team_id"),
        Index("ix_assign_round_judge", "round_id", "judge_id"),
        Index("ix_assign_round_team", "round_id", "team_id"),
    )

    round_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rounds.id", ondelete="CASCADE"))
    judge_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"))
    panel_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("panels.id", ondelete="SET NULL"))
    slot_start: Mapped[datetime | None]
    slot_end: Mapped[datetime | None]
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default=AssignmentStatus.PENDING.value)
    submitted_at: Mapped[datetime | None]
    overall_comment: Mapped[str | None] = mapped_column(Text)
    recuse_reason: Mapped[str | None] = mapped_column(String(300))


class JudgeScore(UUIDPk, Base):
    __tablename__ = "judge_scores"
    __table_args__ = (UniqueConstraint("assignment_id", "criterion_id"),)

    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("judge_assignments.id", ondelete="CASCADE"), index=True
    )
    criterion_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("criteria.id", ondelete="CASCADE"))
    score: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    comment: Mapped[str | None] = mapped_column(String(1000))
    updated_at: Mapped[datetime]


class ConflictOfInterest(UUIDPk, CreatedAt, Base):
    __tablename__ = "conflicts"
    __table_args__ = (UniqueConstraint("event_id", "judge_id", "team_id"),)

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    judge_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"))
    reason: Mapped[str] = mapped_column(String(300))
    declared_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class RoundResult(UUIDPk, Base):
    __tablename__ = "round_results"
    __table_args__ = (UniqueConstraint("round_id", "team_id"),)

    round_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rounds.id", ondelete="CASCADE"), index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    raw_score: Mapped[Decimal | None] = mapped_column(Numeric(7, 3))
    score: Mapped[Decimal | None] = mapped_column(Numeric(7, 3))
    judge_count: Mapped[int] = mapped_column(Integer, default=0)
    breakdown: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    flags: Mapped[list[str]] = mapped_column(JSON, default=list)
    advanced: Mapped[bool | None] = mapped_column(Boolean)
    computed_at: Mapped[datetime]
