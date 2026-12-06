"""Development activity during the event (commit cadence, collaboration, progress reporting)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.evaluation.scoring_util import clamp

_GENERIC_MESSAGES = re.compile(
    r"^(update|updates|updated|fix|fixes|fixed|commit|changes|change|wip|test|testing|asdf|done|final|"
    r"first commit|initial commit|init|add files via upload|minor|stuff|misc|\.+|-+|[a-z])$",
    re.I,
)


@dataclass
class CommitFact:
    sha: str
    first_seen_at: datetime
    authored_at: datetime
    author_email: str
    member_user_id: str | None
    message: str
    counted_additions: int
    is_merge: bool


def analyze_activity(
    commits: list[CommitFact],
    *,
    window_start: datetime | None,
    window_end: datetime,
    team_size: int,
    timeline_slots_expected: int,
    timeline_slots_filled: int,
) -> dict[str, Any]:
    if not commits or window_start is None:
        return {
            "score": 0.0,
            "components": {},
            "note": "No commits observed during the event." if window_start else "The event has not started.",
        }
    in_window = [c for c in commits if window_start <= c.first_seen_at <= window_end and not c.is_merge]
    hours_total = max(1, math.ceil((window_end - window_start).total_seconds() / 3600))
    active_hours = {int((c.first_seen_at - window_start).total_seconds() // 3600) for c in in_window}
    cadence = clamp(100 * min(1.0, len(active_hours) / max(1, hours_total * 0.5)))

    members_committing = {c.member_user_id for c in in_window if c.member_user_id}
    identities = {c.author_email for c in in_window}
    if members_committing:
        collaboration = clamp(100 * len(members_committing) / max(1, team_size))
    else:
        collaboration = clamp(100 * min(len(identities), team_size) / max(1, team_size))

    meaningful = [c for c in in_window if len(c.message.split()) >= 3 and not _GENERIC_MESSAGES.match(c.message.strip())]
    messages = clamp(100 * len(meaningful) / max(1, len(in_window))) if in_window else 0.0

    total_added = sum(c.counted_additions for c in in_window)
    largest = max((c.counted_additions for c in in_window), default=0)
    largest_share = largest / total_added if total_added else 1.0
    incremental = clamp(100 * (1 - max(0.0, largest_share - 0.3) / 0.7))

    components = {
        "cadence": round(cadence, 1),
        "collaboration": round(collaboration, 1),
        "commit_messages": round(messages, 1),
        "incremental_progress": round(incremental, 1),
    }
    weights = {"cadence": 0.35, "collaboration": 0.25, "commit_messages": 0.15, "incremental_progress": 0.25}
    if timeline_slots_expected > 0:
        components["progress_updates"] = round(clamp(100 * timeline_slots_filled / timeline_slots_expected), 1)
        weights = {"cadence": 0.30, "collaboration": 0.20, "commit_messages": 0.10, "incremental_progress": 0.20, "progress_updates": 0.20}
    score = sum(components[k] * w for k, w in weights.items())
    return {
        "score": round(score, 2),
        "components": components,
        "metrics": {
            "commits": len(in_window),
            "active_hours": len(active_hours),
            "hours_total": hours_total,
            "authors": len(identities),
            "members_committing": len(members_committing),
            "largest_commit_share": round(largest_share, 3),
            "counted_additions": total_added,
        },
    }
