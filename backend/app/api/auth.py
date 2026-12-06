from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import serializers as ser
from app.api.deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    Principal,
    client_ip,
    csrf_protect,
    current_principal,
    current_principal_optional,
)
from app.config import get_settings
from app.core.security import new_token
from app.db import get_session
from app.models import Event, EventMember, TeamMember, User
from app.schemas.requests import LoginIn, PasswordChangeIn, ProfileIn, RegisterIn, ResetIn
from app.services import auth as auth_service
from app.services import ratelimit

router = APIRouter(prefix="/api/auth", tags=["auth"], dependencies=[Depends(csrf_protect)])


def _set_session_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
        domain=settings.cookie_domain,
    )


def ensure_csrf_cookie(request: Request, response: Response) -> str:
    settings = get_settings()
    token = request.cookies.get(CSRF_COOKIE)
    if not token:
        token = new_token(24)
        response.set_cookie(
            CSRF_COOKIE, token, max_age=30 * 24 * 3600, httponly=False, secure=settings.cookie_secure, samesite="lax", path="/", domain=settings.cookie_domain
        )
    return token


async def memberships(session: AsyncSession, user: User) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(EventMember, Event).join(Event, Event.id == EventMember.event_id).where(EventMember.user_id == user.id).order_by(Event.created_at.desc())
        )
    ).tuples().all()
    teams = dict(
        (await session.execute(select(TeamMember.event_id, TeamMember.team_id).where(TeamMember.user_id == user.id))).tuples().all()
    )
    out = [
        {
            "event_id": event.id,
            "slug": event.slug,
            "name": event.name,
            "status": event.status,
            "role": member.role,
            "is_owner": member.is_owner,
            "team_id": teams.get(event.id),
            "hack_starts_at": event.hack_starts_at,
            "hack_ends_at": event.hack_ends_at,
        }
        for member, event in rows
    ]
    if user.is_platform_admin:
        seen = {m["event_id"] for m in out}
        for event in (await session.execute(select(Event).order_by(Event.created_at.desc()))).scalars():
            if event.id not in seen:
                out.append({"event_id": event.id, "slug": event.slug, "name": event.name, "status": event.status, "role": "organizer", "is_owner": False, "team_id": None, "hack_starts_at": event.hack_starts_at, "hack_ends_at": event.hack_ends_at, "via_admin": True})
    return out


@router.get("/csrf")
async def csrf(request: Request, response: Response) -> dict[str, str]:
    return {"csrf": ensure_csrf_cookie(request, response)}


@router.post("/register")
async def register(body: RegisterIn, request: Request, response: Response, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    settings = get_settings()
    ip = client_ip(request) or "unknown"
    await ratelimit.enforce(f"register:ip:{ip}", limit=settings.ip_register_limit_per_10min, window_seconds=600)
    user = await auth_service.register(session, email=body.email, password=body.password, full_name=body.full_name)
    token = await auth_service.create_session(session, user, ip=ip, user_agent=request.headers.get("user-agent"))
    await session.commit()
    _set_session_cookie(response, token)
    return {"user": ser.user_self(user), "memberships": []}


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    settings = get_settings()
    ip = client_ip(request) or "unknown"
    await ratelimit.enforce(f"login:ip:{ip}", limit=settings.ip_login_limit_per_10min, window_seconds=600)
    user = await auth_service.authenticate(session, email=body.email, password=body.password)
    token = await auth_service.create_session(session, user, ip=ip, user_agent=request.headers.get("user-agent"))
    await session.commit()
    _set_session_cookie(response, token)
    return {"user": ser.user_self(user), "memberships": await memberships(session, user)}


@router.post("/logout")
async def logout(request: Request, response: Response, session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    await auth_service.revoke_session(session, request.cookies.get(SESSION_COOKIE))
    await session.commit()
    response.delete_cookie(SESSION_COOKIE, path="/", domain=get_settings().cookie_domain)
    return {"ok": True}


@router.get("/me")
async def me(
    request: Request,
    response: Response,
    principal: Principal | None = Depends(current_principal_optional),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    ensure_csrf_cookie(request, response)
    if principal is None:
        return {"user": None, "memberships": []}
    return {"user": ser.user_self(principal.user), "memberships": await memberships(session, principal.user)}


@router.patch("/me")
async def update_me(body: ProfileIn, principal: Principal = Depends(current_principal), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    user = await session.merge(principal.user)
    clean = auth_service.validate_profile_patch(body.model_dump(exclude_unset=True))
    for key, value in clean.items():
        setattr(user, key, value)
    await session.commit()
    return {"user": ser.user_self(user)}


@router.post("/me/password")
async def change_password(body: PasswordChangeIn, principal: Principal = Depends(current_principal), session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    user = await session.merge(principal.user)
    await auth_service.change_password(session, user, current=body.current_password, new=body.new_password, keep_digest=principal.session_digest)
    await session.commit()
    return {"ok": True}


@router.post("/reset")
async def reset(body: ResetIn, request: Request, session: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    ip = client_ip(request) or "unknown"
    await ratelimit.enforce(f"reset:ip:{ip}", limit=60, window_seconds=600)
    await auth_service.consume_reset(session, token=body.token, new_password=body.new_password)
    await session.commit()
    return {"ok": True}
