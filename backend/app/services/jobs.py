"""Durable job queue on PostgreSQL (enqueue side).

Jobs are inserted in the caller's transaction, so a job exists if and only if the change that
caused it committed. `unique_key` deduplicates queued jobs (a partial unique index covers only
`status = 'queued'`, so a new job can be queued while an older one with the same key runs).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Job

# Capabilities a worker can advertise.
CAP_GENERAL = "general"
CAP_REPO = "repo"
CAP_LLM = "llm"

# Priorities (higher runs first).
PRIO_URGENT = 100
PRIO_HIGH = 50
PRIO_NORMAL = 0
PRIO_LOW = -50


async def enqueue(
    session: AsyncSession,
    kind: str,
    payload: dict[str, Any],
    *,
    requires: str = CAP_GENERAL,
    priority: int = PRIO_NORMAL,
    unique_key: str | None = None,
    run_at: datetime | None = None,
    max_attempts: int = 5,
    event_id: uuid.UUID | None = None,
) -> int | None:
    """Queue a job. Returns its id, or None when an identical queued job already exists.

    Without `run_at` the job is due immediately (stored as NULL), so readiness never depends on a
    clock — neither the enqueuing machine's nor the database's.
    """
    values: dict[str, Any] = {
        "kind": kind,
        "payload": payload,
        "requires": requires,
        "priority": priority,
        "unique_key": unique_key,
        "max_attempts": max_attempts,
        "event_id": event_id,
    }
    if run_at is not None:
        values["run_at"] = run_at
    stmt = (
        pg_insert(Job)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["unique_key"], index_where=text("status = 'queued'"))
        .returning(Job.id)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()
