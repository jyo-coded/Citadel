"""Request-scoped dependencies: session, current user, CSRF and event-role authorization."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import Forbidden, NotAuthenticated, NotFound
from app.core.security import constant_time_equals
from app.db import get_session
from app.models import Event, EventMember, Team, TeamMember, User
from app.models.enums import EventRole
from app.services import auth as auth_service

SESSION_COOKIE = "citadel_session"
CSRF_COOKIE = "citadel_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def client_ip(request: Request) -> str | None:
    if get_settings().trust_proxy_headers:
        real = request.headers.get("x-real-ip")
        if real:
            return real.strip()[:64]
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


async def csrf_protect(request: Request) -> None:
    if request.method in SAFE_METHODS:
        return
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    if not cookie or not header or not constant_time_equals(cookie, header):
        raise Forbidden("Your session security token is missing or stale. Reload the page and try again.", code="csrf")


@dataclass
class Principal:
    user: User
    session_digest: str


async def current_principal_optional(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Principal | None:
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        return cached
    token = request.cookies.get(SESSION_COOKIE)
    resolved = await auth_service.resolve_session(session, token)
    if resolved is None:
        return None
    auth_session, user = resolved
    principal = Principal(user=user, session_digest=auth_session.id)
    request.state.principal = principal
    return principal


async def current_principal(principal: Principal | None = Depends(current_principal_optional)) -> Principal:
    if principal is None:
        raise NotAuthenticated("Sign in to continue.")
    return principal


async def current_user(principal: Principal = Depends(current_principal)) -> User:
    return principal.user


async def platform_admin(user: User = Depends(current_user)) -> User:
    if not user.is_platform_admin:
        raise Forbidden("Only platform administrators can do this.")
    return user


@dataclass
class EventContext:
    event: Event
    user: User
    member: EventMember | None
    role: str  # effective role; platform admins act as organizers

    @property
    def is_staff(self) -> bool:
        return self.role in (EventRole.ORGANIZER, EventRole.VOLUNTEER)

    @property
    def is_organizer(self) -> bool:
        return self.role == EventRole.ORGANIZER


async def load_event_context(
    session: AsyncSession, event_id: uuid.UUID, user: User, roles: set[str] | None
) -> EventContext:
    event = await session.get(Event, event_id)
    if event is None:
        raise NotFound("Event not found.")
    member = (
        await session.execute(
            select(EventMember).where(EventMember.event_id == event_id, EventMember.user_id == user.id)
        )
    ).scalar_one_or_none()
    if member is not None:
        role = member.role
    elif user.is_platform_admin:
        role = EventRole.ORGANIZER.value
    else:
        raise NotFound("Event not found.")  # do not reveal events the user is not part of
    if roles is not None and role not in roles:
        raise Forbidden("Your role in this event cannot do this.")
    return EventContext(event=event, user=user, member=member, role=role)


def event_access(*roles: EventRole):
    allowed = {r.value for r in roles} if roles else None

    async def dependency(
        event_id: uuid.UUID,
        user: User = Depends(current_user),
        session: AsyncSession = Depends(get_session),
    ) -> EventContext:
        return await load_event_context(session, event_id, user, allowed)

    return dependency


organizer_access = event_access(EventRole.ORGANIZER)
staff_access = event_access(EventRole.ORGANIZER, EventRole.VOLUNTEER)
judge_access = event_access(EventRole.JUDGE)
participant_access = event_access(EventRole.PARTICIPANT)
member_access = event_access()


async def my_team(session: AsyncSession, event_id: uuid.UUID, user_id: uuid.UUID, *, lock: bool = False) -> Team | None:
    stmt = (
        select(Team)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(TeamMember.event_id == event_id, TeamMember.user_id == user_id)
    )
    if lock:
        stmt = stmt.with_for_update(of=Team)
    return (await session.execute(stmt)).scalar_one_or_none()
