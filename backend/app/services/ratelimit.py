"""Fixed-window rate limiting stored in PostgreSQL (shared by every API replica).

Each hit runs in its own short transaction so counts persist even when the surrounding request
fails (for example, a rejected login).
"""

from __future__ import annotations

from sqlalchemy import text

from app.core.errors import RateLimited
from app.db import sessionmaker

_UPSERT = text(
    """
    INSERT INTO rate_limits (key, window_start, count) VALUES (:key, now(), 1)
    ON CONFLICT (key) DO UPDATE SET
      count = CASE WHEN rate_limits.window_start < now() - make_interval(secs => :window)
                   THEN 1 ELSE rate_limits.count + 1 END,
      window_start = CASE WHEN rate_limits.window_start < now() - make_interval(secs => :window)
                   THEN now() ELSE rate_limits.window_start END
    RETURNING count
    """
)


async def hit(key: str, *, limit: int, window_seconds: int) -> bool:
    """Record one hit; return True if still within the limit."""
    async with sessionmaker()() as session:
        count = (await session.execute(_UPSERT, {"key": key[:200], "window": window_seconds})).scalar_one()
        await session.commit()
    return count <= limit


async def enforce(key: str, *, limit: int, window_seconds: int, message: str = "Too many attempts. Try again shortly.") -> None:
    if not await hit(key, limit=limit, window_seconds=window_seconds):
        raise RateLimited(message, details={"retry_after_seconds": window_seconds})
