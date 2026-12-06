"""All ORM models (imported here so Alembic and create_all see every table)."""

from app.models.base import Base
from app.models.evaluation import Evaluation, EvaluationOverride, IntegrityFlag, LLMCache
from app.models.event import (
    AllowlistEntry,
    Event,
    EventInvite,
    EventMember,
    ProblemStatement,
    PSFeature,
    PublishedResult,
)
from app.models.identity import AuthSession, PasswordReset, RateLimitHit, User
from app.models.live import HelpRequest, Message, MessageReceipt, MessageTarget, TimelineEntry
from app.models.platform import AuditLog, Job, StreamEvent, Worker
from app.models.scoring import (
    ConflictOfInterest,
    Criterion,
    JudgeAssignment,
    JudgeScore,
    Panel,
    PanelJudge,
    Round,
    RoundResult,
    Rubric,
)
from app.models.team import Commit, RepoObservation, Submission, Team, TeamMember

__all__ = [
    "AllowlistEntry",
    "AuditLog",
    "AuthSession",
    "Base",
    "Commit",
    "ConflictOfInterest",
    "Criterion",
    "Evaluation",
    "EvaluationOverride",
    "Event",
    "EventInvite",
    "EventMember",
    "HelpRequest",
    "IntegrityFlag",
    "Job",
    "JudgeAssignment",
    "JudgeScore",
    "LLMCache",
    "Message",
    "MessageReceipt",
    "MessageTarget",
    "PSFeature",
    "Panel",
    "PanelJudge",
    "PasswordReset",
    "ProblemStatement",
    "PublishedResult",
    "RateLimitHit",
    "RepoObservation",
    "Round",
    "RoundResult",
    "Rubric",
    "StreamEvent",
    "Submission",
    "Team",
    "TeamMember",
    "TimelineEntry",
    "User",
    "Worker",
]
