"""Test fixtures: a real PostgreSQL database built by the real migrations, an HTTP client that
handles cookies and CSRF like the browser app, and a deterministic fake LLM."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

TEST_DB = os.environ.get("CITADEL_TEST_DATABASE_URL", "postgresql+asyncpg://citadel:citadel@127.0.0.1:5432/citadel_test")
DATA_DIR = Path(tempfile.mkdtemp(prefix="citadel-test-"))
os.environ.update(
    {
        "CITADEL_ENV": "test",
        "CITADEL_DATABASE_URL": TEST_DB,
        "CITADEL_ALLOW_LOCAL_REPOS": "true",
        "CITADEL_DATA_DIR": str(DATA_DIR),
        "CITADEL_COOKIE_SECURE": "false",
        "CITADEL_SCHEDULER_ENABLED": "false",
        "CITADEL_DB_POOL_SIZE": "5",
        "CITADEL_DB_MAX_OVERFLOW": "20",
    }
)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db import dispose_engine, sessionmaker  # noqa: E402
from app.evaluation.llm import ModelInfo, Usage  # noqa: E402
from app.models import Base, User  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
PASSWORD = "correct-horse-battery-staple"


def _migrate() -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session", autouse=True)
async def database() -> AsyncIterator[None]:
    get_settings.cache_clear()
    async with sessionmaker()() as session:
        await session.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await session.execute(text("CREATE SCHEMA public"))
        await session.commit()
    await dispose_engine()
    await asyncio.to_thread(_migrate)
    from app.realtime.hub import hub

    await hub.start()
    await asyncio.wait_for(hub.connected.wait(), timeout=10)
    yield
    await hub.stop()
    await dispose_engine()


@pytest.fixture(autouse=True)
async def clean_tables() -> AsyncIterator[None]:
    yield
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    async with sessionmaker()() as session:
        await session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        await session.commit()


class Client:
    """Browser-like API client: keeps cookies and sends the CSRF header on mutating requests."""

    def __init__(self) -> None:
        from app.main import app

        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")

    async def __aenter__(self) -> Client:
        await self.http.get("/api/auth/csrf")
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.http.aclose()

    def _headers(self) -> dict[str, str]:
        token = self.http.cookies.get("citadel_csrf")
        return {"x-csrf-token": token} if token else {}

    async def get(self, path: str, **kw: Any) -> httpx.Response:
        return await self.http.get(path, **kw)

    async def post(self, path: str, json: Any = None, **kw: Any) -> httpx.Response:
        return await self.http.post(path, json=json, headers=self._headers(), **kw)

    async def put(self, path: str, json: Any = None, **kw: Any) -> httpx.Response:
        return await self.http.put(path, json=json, headers=self._headers(), **kw)

    async def patch(self, path: str, json: Any = None, **kw: Any) -> httpx.Response:
        return await self.http.patch(path, json=json, headers=self._headers(), **kw)

    async def delete(self, path: str, **kw: Any) -> httpx.Response:
        return await self.http.delete(path, headers=self._headers(), **kw)


def ok(response: httpx.Response, status: int = 200) -> Any:
    assert response.status_code == status, f"{response.request.method} {response.request.url} -> {response.status_code}: {response.text[:600]}"
    return response.json()


async def make_admin(email: str = "admin@citadel.test") -> None:
    async with sessionmaker()() as session:
        session.add(User(email=email, full_name="Admin Person", password_hash=hash_password(PASSWORD), is_platform_admin=True))
        await session.commit()


async def login(email: str) -> Client:
    client = Client()
    await client.__aenter__()
    ok(await client.post("/api/auth/login", {"email": email, "password": PASSWORD}))
    return client


async def register(email: str, name: str, *, complete_profile: bool = True) -> Client:
    client = Client()
    await client.__aenter__()
    ok(await client.post("/api/auth/register", {"email": email, "password": PASSWORD, "full_name": name}))
    if complete_profile:
        handle = re.sub(r"[^a-z0-9]", "", name.lower())[:30] or "user"
        ok(await client.patch("/api/auth/me", {"phone": "+919876543210", "institution": "Test College", "github_username": handle}))
    return client


@pytest.fixture
async def admin() -> AsyncIterator[Client]:
    await make_admin()
    client = await login("admin@citadel.test")
    yield client
    await client.__aexit__()


# --------------------------------------------------------------------------------------------
# git helpers


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "Dev One", "GIT_AUTHOR_EMAIL": "dev1@example.com", "GIT_COMMITTER_NAME": "Dev One", "GIT_COMMITTER_EMAIL": "dev1@example.com"}
    result = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def make_repo(files: dict[str, str], *, message: str = "Initial commit", root: Path | None = None) -> Path:
    path = Path(tempfile.mkdtemp(prefix="citadel-repo-", dir=root))
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "commit.gpgsign", "false")
    commit_files(path, files, message)
    return path


def commit_files(path: Path, files: dict[str, str], message: str, *, date: str | None = None) -> str:
    for rel, content in files.items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    git(path, "add", "-A")
    args = ["commit", "-q", "-m", message]
    if date:
        args += ["--date", date]
    git(path, *args)
    return git(path, "rev-parse", "HEAD")


# --------------------------------------------------------------------------------------------
# fake LLM


class FakeLLM:
    """Deterministic stand-in for Ollama.

    * summaries: echo the file name.
    * features: 'implemented' with the first excerpt as evidence when any hint word appears in the
      excerpts; set `hallucinate=True` to cite a file that was never shown (tests the verifier).
    * rubric: level from `levels` (per key) or 3.
    """

    def __init__(self, levels: dict[str, list[int]] | None = None, *, hallucinate: bool = False, fail: bool = False):
        self.levels = levels or {}
        self.hallucinate = hallucinate
        self.fail = fail
        self.usage = Usage()
        self.calls: list[str] = []
        self._rubric_calls = 0

    async def info(self) -> ModelInfo:
        return ModelInfo(name="fake-coder:1b", digest="f" * 64, family="fake", parameter_size="1B", quantization="Q4")

    async def chat_json(self, *, system: str, user: str, schema: dict[str, Any], seed: int, temperature: float, num_predict: int) -> dict[str, Any]:
        from app.evaluation.llm import LLMError

        if self.fail:
            raise LLMError("fake outage")
        self.usage.calls += 1
        self.usage.tokens_in += len(user) // 4
        self.usage.tokens_out += 40
        props = schema.get("properties", {})
        if "purpose" in props:
            self.calls.append("summary")
            match = re.search(r"File: (\S+)", user)
            return {"purpose": f"Implements {match.group(1) if match else 'code'}", "key_elements": ["main"], "quality_notes": ""}
        if "status" in props:
            self.calls.append("feature")
            header = re.search(r"### (\S+) \(lines (\d+)-(\d+)\)", user)
            feature = re.search(r"Feature to verify: (.+)", user)
            words = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", feature.group(1) if feature else "")]
            excerpt = user.split("<repo_content", 1)[-1].lower()
            hit = header is not None and any(w in excerpt for w in words)
            if self.hallucinate:
                return {"status": "implemented", "evidence": [{"path": "does/not/exist.py", "start_line": 1, "end_line": 5}], "reason": "Looks done."}
            if hit:
                return {"status": "implemented", "evidence": [{"path": header.group(1), "start_line": int(header.group(2)), "end_line": int(header.group(3))}], "reason": "Found in code."}
            return {"status": "missing", "evidence": [], "reason": "Not found."}
        self.calls.append("rubric")
        index = self._rubric_calls
        self._rubric_calls += 1
        paths = re.findall(r"^- ([\w./-]+\.\w+):", user, re.M)
        out = {}
        for key in schema.get("required", []):
            series = self.levels.get(key, [3])
            out[key] = {"level": series[index % len(series)], "justification": f"{key} looks reasonable.", "evidence": paths[:1]}
        return out
