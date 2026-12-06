from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


async def audit(
    session: AsyncSession,
    *,
    actor_id: uuid.UUID | None,
    event_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: Any = None,
    summary: str,
    data: dict[str, Any] | None = None,
    ip: str | None = None,
    note: str | None = None,
) -> None:
    session.add(
        AuditLog(
            event_id=event_id,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            summary=summary[:300],
            data=_jsonable(data or {}),
            ip=ip,
            note=note,
        )
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [_jsonable(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)
