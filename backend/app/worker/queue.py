"""Job queue (consumer side): SKIP LOCKED claims, leases, retries with backoff, dead letters.

Readiness and leases use clock_timestamp() (the real current time). now() is the start time of the
current transaction, which can make a job committed a moment ago look like it is in the future."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, update

from app.db import sessionmaker
from app.models import Job
from app.models.enums import JobStatus


@dataclass
class ClaimedJob:
    id: int
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    event_id: Any
    requires: str


async def claim(worker: str, capabilities: list[str], lease_seconds: int) -> ClaimedJob | None:
    if not capabilities:
        return None
    async with sessionmaker()() as session:
        candidate = (
            select(Job.id)
            .where(
                Job.status == JobStatus.QUEUED.value,
                or_(Job.run_at.is_(None), Job.run_at <= func.clock_timestamp()),
                Job.requires.in_(capabilities),
            )
            .order_by(Job.priority.desc(), Job.run_at.asc().nulls_first(), Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        stmt = (
            update(Job)
            .where(Job.id == candidate)
            .values(
                status=JobStatus.RUNNING.value,
                locked_by=worker,
                locked_until=func.clock_timestamp() + timedelta(seconds=lease_seconds),
                attempts=Job.attempts + 1,
                started_at=func.clock_timestamp(),
            )
            .returning(Job.id, Job.kind, Job.payload, Job.attempts, Job.max_attempts, Job.event_id, Job.requires)
        )
        row = (await session.execute(stmt)).first()
        await session.commit()
    if row is None:
        return None
    return ClaimedJob(id=row[0], kind=row[1], payload=row[2] or {}, attempts=row[3], max_attempts=row[4], event_id=row[5], requires=row[6])


async def extend_lease(job_id: int, worker: str, lease_seconds: int) -> bool:
    async with sessionmaker()() as session:
        result = await session.execute(
            update(Job)
            .where(Job.id == job_id, Job.locked_by == worker, Job.status == JobStatus.RUNNING.value)
            .values(locked_until=func.clock_timestamp() + timedelta(seconds=lease_seconds))
        )
        await session.commit()
        return (result.rowcount or 0) > 0


async def complete(job_id: int, worker: str, result: dict[str, Any] | None) -> None:
    async with sessionmaker()() as session:
        await session.execute(
            update(Job)
            .where(Job.id == job_id, Job.locked_by == worker)
            .values(status=JobStatus.DONE.value, result=result, finished_at=func.clock_timestamp(), locked_until=None, last_error=None)
        )
        await session.commit()


def backoff_seconds(attempt: int) -> float:
    base = min(600.0, 5.0 * (2 ** max(0, attempt - 1)))
    return base * random.uniform(0.8, 1.2)


async def fail(job: ClaimedJob, worker: str, error: str, *, permanent: bool = False) -> str:
    dead = permanent or job.attempts >= job.max_attempts
    async with sessionmaker()() as session:
        values: dict[str, Any] = {"last_error": error[-4000:], "locked_until": None, "locked_by": None}
        if dead:
            values.update(status=JobStatus.DEAD.value, finished_at=func.clock_timestamp())
        else:
            values.update(status=JobStatus.QUEUED.value, run_at=func.clock_timestamp() + timedelta(seconds=backoff_seconds(job.attempts)))
        await session.execute(update(Job).where(Job.id == job.id, Job.locked_by == worker).values(**values))
        await session.commit()
    return JobStatus.DEAD.value if dead else JobStatus.QUEUED.value


async def reschedule(job: ClaimedJob, worker: str, delay: float, reason: str, requires: str | None = None) -> None:
    """Requeue without consuming an attempt (e.g. waiting for a compatible worker)."""
    async with sessionmaker()() as session:
        values: dict[str, Any] = {
            "status": JobStatus.QUEUED.value,
            "run_at": func.clock_timestamp() + timedelta(seconds=delay),
            "attempts": Job.attempts - 1,
            "locked_until": None,
            "locked_by": None,
            "last_error": reason[-2000:],
        }
        if requires:
            values["requires"] = requires
        await session.execute(update(Job).where(Job.id == job.id, Job.locked_by == worker).values(**values))
        await session.commit()


async def recover_expired_leases() -> int:
    """Jobs whose worker died mid-run go back to the queue (or dead-letter if out of attempts)."""
    async with sessionmaker()() as session:
        now = func.clock_timestamp()
        requeued = await session.execute(
            update(Job)
            .where(Job.status == JobStatus.RUNNING.value, Job.locked_until < now, Job.attempts < Job.max_attempts)
            .values(status=JobStatus.QUEUED.value, locked_by=None, locked_until=None, last_error="lease expired (worker stopped?)", run_at=None)
        )
        dead = await session.execute(
            update(Job)
            .where(Job.status == JobStatus.RUNNING.value, Job.locked_until < now, Job.attempts >= Job.max_attempts)
            .values(status=JobStatus.DEAD.value, locked_by=None, locked_until=None, last_error="lease expired too many times", finished_at=now)
        )
        await session.commit()
        return (requeued.rowcount or 0) + (dead.rowcount or 0)


async def purge_finished(days: int = 3) -> int:
    async with sessionmaker()() as session:
        result = await session.execute(
            delete(Job).where(and_(Job.status == JobStatus.DONE.value, Job.finished_at < func.clock_timestamp() - timedelta(days=days)))
        )
        await session.commit()
        return result.rowcount or 0
