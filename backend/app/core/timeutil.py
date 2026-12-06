"""Time helpers.

The database clock is the single source of truth for every time-critical decision (deadlines,
job readiness, commit observation order, cooldowns). Worker laptops and API hosts can drift by
seconds or minutes; the database cannot disagree with itself.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


def utcnow() -> datetime:
    """Local wall clock. Use only for logging and non-authoritative display values."""
    return datetime.now(UTC)


async def db_now(session: AsyncSession) -> datetime:
    """Authoritative current time (transaction-stable: the same value within one transaction)."""
    value = (await session.execute(select(func.now()))).scalar_one()
    return ensure_aware(value) or utcnow()


def ensure_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value
