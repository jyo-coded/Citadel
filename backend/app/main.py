"""FastAPI application factory."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import auth, events, judge, organizer, participant, public, stream, system
from app.config import get_settings
from app.core.errors import AppError
from app.core.security import hash_password
from app.db import dispose_engine, sessionmaker
from app.models import User
from app.realtime.hub import hub
from app.services.auth import normalize_email

log = logging.getLogger("citadel.api")


async def bootstrap_admin() -> None:
    settings = get_settings()
    if not settings.bootstrap_admin_email or not settings.bootstrap_admin_password:
        return
    email = normalize_email(settings.bootstrap_admin_email)
    async with sessionmaker()() as session:
        user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user is None:
            session.add(User(email=email, password_hash=hash_password(settings.bootstrap_admin_password), full_name=settings.bootstrap_admin_name, is_platform_admin=True))
            log.info("created platform admin %s", email)
        elif not user.is_platform_admin:
            user.is_platform_admin = True
        await session.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await bootstrap_admin()
    await hub.start()
    try:
        yield
    finally:
        await hub.stop()
        await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=f"{settings.app_name} API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/api/docs" if not settings.is_production else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if not settings.is_production else None,
    )
    app.add_middleware(GZipMiddleware, minimum_size=2048)

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # noqa: ANN001, ANN202
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        elapsed = (time.perf_counter() - started) * 1000
        if elapsed > 1500 and not request.url.path.endswith("/stream"):
            log.warning("slow request %s %s %.0fms", request.method, request.url.path, elapsed)
        return response

    @app.exception_handler(AppError)
    async def app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(exc.to_dict(), status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        problems = []
        for err in exc.errors()[:10]:
            location = ".".join(str(p) for p in err.get("loc", []) if p not in ("body",))
            problems.append({"field": location, "message": err.get("msg", "Invalid value")})
        first = problems[0] if problems else {"field": "", "message": "Invalid request"}
        message = f"{first['field']}: {first['message']}" if first["field"] else first["message"]
        return JSONResponse({"error": {"code": "validation_error", "message": message, "details": problems}}, status_code=422)

    @app.exception_handler(IntegrityError)
    async def integrity_error(_request: Request, exc: IntegrityError) -> JSONResponse:
        log.warning("integrity error: %s", str(exc.orig)[:300])
        return JSONResponse({"error": {"code": "conflict", "message": "That change conflicts with existing data. Refresh and try again."}}, status_code=409)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse({"error": {"code": "http_error", "message": str(exc.detail)}}, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def unhandled(_request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error", exc_info=exc)
        return JSONResponse({"error": {"code": "internal_error", "message": "Something went wrong on our side. It has been logged."}}, status_code=500)

    for router in (
        system.router,
        auth.router,
        public.router,
        events.router,
        organizer.router,
        participant.router,
        participant.messages_router,
        judge.router,
        stream.router,
    ):
        app.include_router(router)
    return app


app = create_app()
