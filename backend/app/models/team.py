from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, Timestamps, UUIDPk
from app.models.enums import TeamStatus


class Team(UUIDPk, Timestamps, Base):
    __tablename__ = "teams"
    __table_args__ = (
        UniqueConstraint("event_id", "name_key"),
        UniqueConstraint("event_id", "repo_full_name"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    name_key: Mapped[str] = mapped_column(String(60))
    leader_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    problem_statement_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("problem_statements.id", ondelete="SET NULL"), index=True
    )
    join_code: Mapped[str] = mapped_column(String(16), unique=True)
    join_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    desk: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default=TeamStatus.ACTIVE.value)
    status_reason: Mapped[str | None] = mapped_column(Text)
    eliminated_round_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("rounds.id", ondelete="SET NULL")
    )

    # repository
    repo_url: Mapped[str | None] = mapped_column(String(300))
    repo_full_name: Mapped[str | None] = mapped_column(String(200))
    repo_branch: Mapped[str | None] = mapped_column(String(200))
    repo_linked_at: Mapped[datetime | None]
    repo_head_sha: Mapped[str | None] = mapped_column(String(40))
    repo_last_polled_at: Mapped[datetime | None]
    repo_next_poll_at: Mapped[datetime | None] = mapped_column(index=True)
    repo_last_error: Mapped[str | None] = mapped_column(String(500))
    repo_meta: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    repo_health: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    last_checkpoint_at: Mapped[datetime | None]


class TeamMember(UUIDPk, Base):
    __tablename__ = "team_members"
    __table_args__ = (UniqueConstraint("event_id", "user_id"),)

    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    joined_at: Mapped[datetime]


class Commit(Base):
    __tablename__ = "commits"
    __table_args__ = (
        UniqueConstraint("team_id", "sha"),
        Index("ix_commits_team_seen", "team_id", "first_seen_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"))
    sha: Mapped[str] = mapped_column(String(40))
    parents: Mapped[list[str]] = mapped_column(JSON, default=list)
    author_name: Mapped[str] = mapped_column(String(200))
    author_email: Mapped[str] = mapped_column(String(320))
    authored_at: Mapped[datetime]
    committed_at: Mapped[datetime]
    message: Mapped[str] = mapped_column(String(2000))
    additions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)
    files_changed: Mapped[int] = mapped_column(Integer, default=0)
    counted_additions: Mapped[int] = mapped_column(Integer, default=0)
    is_merge: Mapped[bool] = mapped_column(Boolean, default=False)
    member_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    first_seen_at: Mapped[datetime]


class RepoObservation(Base):
    __tablename__ = "repo_observations"
    __table_args__ = (Index("ix_repo_obs_team_time", "team_id", "observed_at"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"))
    sha: Mapped[str] = mapped_column(String(40))
    previous_sha: Mapped[str | None] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(20))
    forced: Mapped[bool] = mapped_column(Boolean, default=False)
    new_commits: Mapped[int] = mapped_column(Integer, default=0)
    observed_at: Mapped[datetime]


class Submission(UUIDPk, CreatedAt, Base):
    __tablename__ = "submissions"

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), unique=True)
    sha: Mapped[str | None] = mapped_column(String(40))
    frozen_at: Mapped[datetime]
    source: Mapped[str] = mapped_column(String(20))  # ls_remote | last_known | manual | none
    first_seen_at: Mapped[datetime | None]
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(Text)
