"""Accounts, sessions and password resets."""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError, Conflict, NotAuthenticated, NotFound
from app.core.security import (
    hash_password,
    needs_rehash,
    new_token,
    password_problem,
    token_digest,
    verify_password,
)
from app.core.timeutil import ensure_aware, utcnow
from app.models import AuthSession, PasswordReset, User

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
GITHUB_USERNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")


async def _hash(password: str) -> str:
    # Argon2 costs ~50 ms of CPU; running it in a thread keeps the event loop serving everyone else
    # during login storms (argon2-cffi releases the GIL, so threads run in parallel).
    return await asyncio.to_thread(hash_password, password)


async def _verify(password_hash: str | None, password: str) -> bool:
    return await asyncio.to_thread(verify_password, password_hash, password)


def normalize_email(email: str) -> str:
    value = email.strip().lower()
    if not _EMAIL_RE.match(value):
        raise AppError("Enter a valid email address.", code="invalid_email")
    return value


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    return (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()


async def register(session: AsyncSession, *, email: str, password: str, full_name: str) -> User:
    email = normalize_email(email)
    problem = password_problem(password, email)
    if problem:
        raise AppError(problem, code="weak_password")
    name = " ".join(full_name.split())
    if not 2 <= len(name) <= 120:
        raise AppError("Enter your full name.", code="invalid_name")
    if await get_user_by_email(session, email):
        raise Conflict("An account with this email already exists. Sign in instead.", code="email_taken")
    user = User(email=email, password_hash=await _hash(password), full_name=name)
    session.add(user)
    await session.flush()
    return user


async def authenticate(session: AsyncSession, *, email: str, password: str) -> User:
    """Verify credentials with per-account lockout. Commits failure counters before raising."""
    settings = get_settings()
    try:
        email = normalize_email(email)
    except AppError:
        await _verify(None, password)
        raise NotAuthenticated("Incorrect email or password.", code="invalid_credentials") from None
    user = await get_user_by_email(session, email)
    now = utcnow()
    if user is None or not user.is_active:
        await _verify(None, password)
        raise NotAuthenticated("Incorrect email or password.", code="invalid_credentials")
    locked_until = ensure_aware(user.locked_until)
    if locked_until and locked_until > now:
        minutes = max(1, int((locked_until - now).total_seconds() // 60) + 1)
        raise NotAuthenticated(
            f"Too many failed attempts. Try again in {minutes} minute(s), or ask an organizer to reset your password.",
            code="account_locked",
        )
    if not await _verify(user.password_hash, password):
        user.failed_login_count += 1
        if user.failed_login_count >= settings.login_max_failures:
            # Exponential lockout: 10, 20, 40 ... minutes (capped at 24h).
            exponent = min(user.failed_login_count - settings.login_max_failures, 7)
            user.locked_until = now + timedelta(minutes=settings.login_lock_minutes * (2**exponent))
        await session.commit()
        raise NotAuthenticated("Incorrect email or password.", code="invalid_credentials")
    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    if needs_rehash(user.password_hash):
        user.password_hash = await _hash(password)
    return user


async def create_session(session: AsyncSession, user: User, *, ip: str | None, user_agent: str | None) -> str:
    settings = get_settings()
    token = new_token(32)
    now = utcnow()
    session.add(
        AuthSession(
            id=token_digest(token),
            user_id=user.id,
            expires_at=now + timedelta(hours=settings.session_ttl_hours),
            last_seen_at=now,
            ip=ip,
            user_agent=(user_agent or "")[:300] or None,
        )
    )
    return token


async def resolve_session(session: AsyncSession, token: str | None) -> tuple[AuthSession, User] | None:
    if not token or len(token) > 200:
        return None
    settings = get_settings()
    row = (
        await session.execute(
            select(AuthSession, User)
            .join(User, User.id == AuthSession.user_id)
            .where(AuthSession.id == token_digest(token))
        )
    ).first()
    if row is None:
        return None
    auth_session, user = row
    now = utcnow()
    if auth_session.revoked_at is not None or not user.is_active:
        return None
    if ensure_aware(auth_session.expires_at) <= now:
        return None
    last_seen = ensure_aware(auth_session.last_seen_at)
    if last_seen + timedelta(hours=settings.session_idle_hours) <= now:
        return None
    if now - last_seen > timedelta(minutes=5):
        # Sliding activity timestamp, written at most every 5 minutes per session.
        await session.execute(
            update(AuthSession).where(AuthSession.id == auth_session.id).values(last_seen_at=now)
        )
        await session.commit()
    return auth_session, user


async def revoke_session(session: AsyncSession, token: str | None) -> None:
    if not token:
        return
    await session.execute(
        update(AuthSession).where(AuthSession.id == token_digest(token)).values(revoked_at=utcnow())
    )


async def revoke_all_sessions(session: AsyncSession, user_id: uuid.UUID, *, except_digest: str | None = None) -> None:
    stmt = update(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
    if except_digest:
        stmt = stmt.where(AuthSession.id != except_digest)
    await session.execute(stmt.values(revoked_at=utcnow()))


async def change_password(session: AsyncSession, user: User, *, current: str, new: str, keep_digest: str | None) -> None:
    if not await _verify(user.password_hash, current):
        raise AppError("Your current password is incorrect.", code="invalid_credentials")
    problem = password_problem(new, user.email)
    if problem:
        raise AppError(problem, code="weak_password")
    user.password_hash = await _hash(new)
    await revoke_all_sessions(session, user.id, except_digest=keep_digest)


async def create_reset(session: AsyncSession, *, user: User, created_by: uuid.UUID | None, hours: int = 2) -> str:
    token = new_token(24)
    session.add(
        PasswordReset(
            user_id=user.id,
            token_hash=token_digest(token),
            expires_at=utcnow() + timedelta(hours=hours),
            created_by=created_by,
        )
    )
    return token


async def consume_reset(session: AsyncSession, *, token: str, new_password: str) -> User:
    reset = (
        await session.execute(
            select(PasswordReset).where(PasswordReset.token_hash == token_digest(token)).with_for_update()
        )
    ).scalar_one_or_none()
    now = utcnow()
    if reset is None or reset.used_at is not None or ensure_aware(reset.expires_at) <= now:
        raise NotFound("This reset link is invalid or has expired. Ask an organizer for a new one.", code="invalid_reset")
    user = await session.get(User, reset.user_id)
    if user is None:
        raise NotFound("Account not found.")
    problem = password_problem(new_password, user.email)
    if problem:
        raise AppError(problem, code="weak_password")
    user.password_hash = await _hash(new_password)
    user.failed_login_count = 0
    user.locked_until = None
    reset.used_at = now
    await revoke_all_sessions(session, user.id)
    return user


PROFILE_FIELDS = ("full_name", "phone", "institution", "program", "graduation_year", "github_username")


def profile_missing(user: User, required: list[str]) -> list[str]:
    missing = []
    for field in required:
        if field not in PROFILE_FIELDS:
            continue
        value = getattr(user, field, None)
        if value is None or (isinstance(value, str) and not value.strip()):
            missing.append(field)
    return missing


def validate_profile_patch(data: dict[str, object]) -> dict[str, object]:
    clean: dict[str, object] = {}
    for key, value in data.items():
        if key not in PROFILE_FIELDS:
            continue
        if value is None:
            if key == "full_name":
                raise AppError("Full name cannot be empty.", code="invalid_profile")
            clean[key] = None
            continue
        if key == "graduation_year":
            year = int(value)  # type: ignore[arg-type]
            if not 1950 <= year <= 2100:
                raise AppError("Enter a valid graduation year.", code="invalid_profile")
            clean[key] = year
            continue
        text_value = " ".join(str(value).split())
        if key == "full_name" and not 2 <= len(text_value) <= 120:
            raise AppError("Enter your full name.", code="invalid_profile")
        if key == "phone":
            digits = re.sub(r"[^\d+]", "", text_value)
            if digits and not re.fullmatch(r"\+?\d{7,15}", digits):
                raise AppError("Enter a valid phone number.", code="invalid_profile")
            text_value = digits
        if key == "github_username":
            text_value = text_value.removeprefix("@").strip()
            if text_value.lower().startswith(("https://github.com/", "github.com/")):
                text_value = text_value.rstrip("/").rsplit("/", 1)[-1]
            if text_value and not GITHUB_USERNAME_RE.match(text_value):
                raise AppError("Enter a valid GitHub username.", code="invalid_profile")
        clean[key] = text_value[:160] or None
    return clean
