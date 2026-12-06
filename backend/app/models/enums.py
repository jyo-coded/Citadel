"""Domain enumerations. Stored as VARCHAR; validated in the application layer."""

from __future__ import annotations

from enum import StrEnum


class EventStatus(StrEnum):
    DRAFT = "draft"
    REGISTRATION = "registration"
    LIVE = "live"
    SUBMISSION_CLOSED = "submission_closed"
    RESULTS_PUBLISHED = "results_published"
    ARCHIVED = "archived"


class EventRole(StrEnum):
    ORGANIZER = "organizer"
    VOLUNTEER = "volunteer"
    JUDGE = "judge"
    PARTICIPANT = "participant"


class TeamStatus(StrEnum):
    ACTIVE = "active"
    DISQUALIFIED = "disqualified"
    WITHDRAWN = "withdrawn"


class ObservationSource(StrEnum):
    LINK = "link"
    POLL = "poll"
    WEBHOOK = "webhook"
    GOLIVE = "golive"
    FREEZE = "freeze"
    MANUAL = "manual"


class TimelineKind(StrEnum):
    UPDATE = "update"
    SYSTEM = "system"


class HelpCategory(StrEnum):
    TECHNICAL = "technical"
    MENTOR = "mentor"
    LOGISTICS = "logistics"
    INFRASTRUCTURE = "infrastructure"
    OTHER = "other"


class HelpStatus(StrEnum):
    OPEN = "open"
    CLAIMED = "claimed"
    RESOLVED = "resolved"
    CANCELLED = "cancelled"


ACTIVE_HELP_STATUSES = (HelpStatus.OPEN.value, HelpStatus.CLAIMED.value)


class MessageKind(StrEnum):
    ANNOUNCEMENT = "announcement"
    REVIEW_CALL = "review_call"
    DIRECT = "direct"


class MessagePriority(StrEnum):
    INFO = "info"
    IMPORTANT = "important"
    URGENT = "urgent"


class MessageAudience(StrEnum):
    EVERYONE = "everyone"  # every member of the event
    PARTICIPANTS = "participants"
    TEAMS = "teams"  # selected teams
    JUDGES = "judges"
    STAFF = "staff"  # organizers + volunteers


class RubricKind(StrEnum):
    AI = "ai"
    JUDGE = "judge"


class CriterionMethod(StrEnum):
    JUDGE = "judge"
    LLM = "llm"
    FEATURES = "features"
    QUALITY = "quality"
    SECURITY = "security"
    PRACTICES = "practices"
    ACTIVITY = "activity"


AI_METHODS = {
    CriterionMethod.LLM,
    CriterionMethod.FEATURES,
    CriterionMethod.QUALITY,
    CriterionMethod.SECURITY,
    CriterionMethod.PRACTICES,
    CriterionMethod.ACTIVITY,
}


class RoundKind(StrEnum):
    AI = "ai"
    JUDGE = "judge"


class RoundStatus(StrEnum):
    DRAFT = "draft"
    OPEN = "open"
    CLOSED = "closed"
    FINALIZED = "finalized"


class AssignmentMode(StrEnum):
    ALL = "all"
    PER_TEAM = "per_team"
    PANEL = "panel"


class Normalization(StrEnum):
    NONE = "none"
    ZSCORE = "zscore"
    BIAS = "bias"


class AdvanceBasis(StrEnum):
    ROUND = "round"
    CUMULATIVE = "cumulative"


class AssignmentStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    RECUSED = "recused"


class EvaluationKind(StrEnum):
    CHECKPOINT = "checkpoint"
    FINAL = "final"


class EvaluationStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"
    SUPERSEDED = "superseded"


class EvalDepth(StrEnum):
    QUICK = "quick"
    STANDARD = "standard"
    DEEP = "deep"


class FlagSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class FlagStatus(StrEnum):
    OPEN = "open"
    DISMISSED = "dismissed"
    CONFIRMED = "confirmed"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    DEAD = "dead"
