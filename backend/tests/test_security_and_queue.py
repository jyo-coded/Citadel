"""Security boundaries (auth, CSRF, RBAC, isolation, webhooks) and job-queue guarantees."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

from sqlalchemy import select, update

from app.config import get_settings
from app.core.security import hmac_sha256_hex
from app.core.timeutil import utcnow
from app.db import sessionmaker
from app.models import Job, User
from app.services import jobs
from app.worker import queue
from tests.conftest import PASSWORD, Client, ok, register


# --------------------------------------------------------------------------------------------- auth


async def test_csrf_is_required_for_mutations() -> None:
    async with Client() as client:
        no_header = await client.http.post("/api/auth/login", json={"email": "a@b.co", "password": "x" * 12})
        assert no_header.status_code == 403 and no_header.json()["error"]["code"] == "csrf"
        wrong = await client.http.post("/api/auth/login", json={"email": "a@b.co", "password": "x" * 12}, headers={"x-csrf-token": "forged"})
        assert wrong.status_code == 403


async def test_registration_validation_and_duplicates() -> None:
    async with Client() as client:
        weak = await client.post("/api/auth/register", {"email": "w@x.test", "password": "password123", "full_name": "Weak"})
        assert weak.status_code == 400 and weak.json()["error"]["code"] == "weak_password"
        bad_email = await client.post("/api/auth/register", {"email": "nope", "password": PASSWORD, "full_name": "X Y"})
        assert bad_email.status_code == 400
        ok(await client.post("/api/auth/register", {"email": "Dup@X.test", "password": PASSWORD, "full_name": "Dup One"}))
    async with Client() as other:
        dup = await other.post("/api/auth/register", {"email": "dup@x.test", "password": PASSWORD, "full_name": "Dup Two"})
        assert dup.status_code == 409


async def test_login_lockout_after_repeated_failures() -> None:
    await register("victim@x.test", "Victim Person")
    async with Client() as attacker:
        for _ in range(get_settings().login_max_failures):
            r = await attacker.post("/api/auth/login", {"email": "victim@x.test", "password": "wrong-password-123"})
            assert r.status_code == 401
        locked = await attacker.post("/api/auth/login", {"email": "victim@x.test", "password": PASSWORD})
        assert locked.status_code == 401 and locked.json()["error"]["code"] == "account_locked"
        unknown = await attacker.post("/api/auth/login", {"email": "ghost@x.test", "password": PASSWORD})
        assert unknown.json()["error"]["code"] == "invalid_credentials"  # no user enumeration


async def test_password_change_revokes_other_sessions() -> None:
    first = await register("multi@x.test", "Multi Device")
    async with Client() as second:
        ok(await second.post("/api/auth/login", {"email": "multi@x.test", "password": PASSWORD}))
        ok(await first.post("/api/auth/me/password", {"current_password": PASSWORD, "new_password": "a-brand-new-passphrase"}))
        assert ok(await second.get("/api/auth/me"))["user"] is None
        assert ok(await first.get("/api/auth/me"))["user"]["email"] == "multi@x.test"


async def test_logout_invalidates_session() -> None:
    client = await register("bye@x.test", "Bye Bye")
    ok(await client.post("/api/auth/logout"))
    assert ok(await client.get("/api/auth/me"))["user"] is None


# --------------------------------------------------------------------------------------------- authorization


async def test_role_and_event_isolation(admin: Client) -> None:
    eid = ok(await admin.post("/api/events", {"name": "Event One"}))["id"]
    other = ok(await admin.post("/api/events", {"name": "Event Two"}))["id"]
    ok(await admin.post(f"/api/events/{eid}/org/transition", {"to": "registration"}))
    token = next(i["token"] for i in ok(await admin.get(f"/api/events/{eid}/org/invites"))["invites"] if i["role"] == "participant")
    student = await register("student@x.test", "Student One")
    ok(await student.post(f"/api/invites/{token}/accept"))

    assert (await student.get(f"/api/events/{eid}/org/overview")).status_code == 403
    assert (await student.get(f"/api/events/{eid}/judge/assignments")).status_code == 403
    assert (await student.get(f"/api/events/{other}")).status_code == 404  # other events are invisible
    assert (await student.post("/api/events", {"name": "Rogue Event"})).status_code == 403
    async with Client() as anonymous:
        assert (await anonymous.get(f"/api/events/{eid}/p/dashboard")).status_code == 401

    # A participant cannot become a judge of the same event with another invite (one role per event).
    judge_invite = ok(await admin.post(f"/api/events/{eid}/org/invites", {"role": "judge"}))
    clash = await student.post(f"/api/invites/{judge_invite['token']}/accept")
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "role_conflict"

    # Volunteers may run the help desk but not change settings.
    volunteer_invite = ok(await admin.post(f"/api/events/{eid}/org/invites", {"role": "volunteer"}))
    volunteer = await register("vol@x.test", "Vol Unteer")
    ok(await volunteer.post(f"/api/invites/{volunteer_invite['token']}/accept"))
    ok(await volunteer.get(f"/api/events/{eid}/org/help"))
    assert (await volunteer.patch(f"/api/events/{eid}/org/settings", {"help_quota": 50})).status_code == 403


async def test_reset_link_issued_by_organizer(admin: Client) -> None:
    eid = ok(await admin.post("/api/events", {"name": "Reset Event"}))["id"]
    ok(await admin.post(f"/api/events/{eid}/org/transition", {"to": "registration"}))
    token = next(i["token"] for i in ok(await admin.get(f"/api/events/{eid}/org/invites"))["invites"] if i["role"] == "participant")
    forgetful = await register("forget@x.test", "Forget Ful")
    ok(await forgetful.post(f"/api/invites/{token}/accept"))
    member = next(m for m in ok(await admin.get(f"/api/events/{eid}/org/members"))["members"] if m["user"]["email"] == "forget@x.test")
    link = ok(await admin.post(f"/api/events/{eid}/org/members/{member['member_id']}/reset-link"))
    reset_token = link["url"].rsplit("/", 1)[-1]
    async with Client() as anon:
        ok(await anon.post("/api/auth/reset", {"token": reset_token, "new_password": "fresh-start-passphrase"}))
        reused = await anon.post("/api/auth/reset", {"token": reset_token, "new_password": "another-passphrase-x"})
        assert reused.status_code == 404  # single use
        ok(await anon.post("/api/auth/login", {"email": "forget@x.test", "password": "fresh-start-passphrase"}))


async def test_github_webhook_requires_valid_signature(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("CITADEL_GITHUB_WEBHOOK_SECRET", "s3cret")
    get_settings.cache_clear()
    try:
        body = json.dumps({"ref": "refs/heads/main", "repository": {"full_name": "a/b"}}).encode()
        async with Client() as client:
            forged = await client.http.post("/api/webhooks/github", content=body, headers={"x-github-event": "push", "x-hub-signature-256": "sha256=deadbeef"})
            assert forged.status_code == 403
            good = await client.http.post(
                "/api/webhooks/github", content=body,
                headers={"x-github-event": "push", "x-hub-signature-256": "sha256=" + hmac_sha256_hex("s3cret", body)},
            )
            assert good.status_code == 200 and good.json() == {"queued": 0}
    finally:
        monkeypatch.delenv("CITADEL_GITHUB_WEBHOOK_SECRET")
        get_settings.cache_clear()


# --------------------------------------------------------------------------------------------- queue


async def _enqueue(kind: str, **kw) -> int | None:  # noqa: ANN003
    async with sessionmaker()() as session:
        job_id = await jobs.enqueue(session, kind, {"n": 1}, **kw)
        await session.commit()
        return job_id


async def test_unique_key_deduplicates_only_while_queued() -> None:
    first = await _enqueue("repo.sync", unique_key="repo.sync:t1")
    assert first is not None
    assert await _enqueue("repo.sync", unique_key="repo.sync:t1") is None
    job = await queue.claim("w1", ["general"], 60)
    assert job is not None and job.id == first
    # While the first runs, a new one may be queued (a push arrived mid-sync).
    assert await _enqueue("repo.sync", unique_key="repo.sync:t1") is not None


async def test_claims_respect_capabilities_and_priority() -> None:
    await _enqueue("low", priority=-50)
    await _enqueue("llm-only", requires="llm")
    await _enqueue("urgent", priority=100)
    no_gpu = [await queue.claim("cpu", ["general", "repo"], 60) for _ in range(3)]
    assert [j.kind if j else None for j in no_gpu] == ["urgent", "low", None]
    gpu = await queue.claim("gpu", ["llm"], 60)
    assert gpu is not None and gpu.kind == "llm-only"


async def test_concurrent_claims_never_double_run() -> None:
    for i in range(5):
        await _enqueue(f"k{i}")
    claimed = await asyncio.gather(*(queue.claim(f"w{i}", ["general"], 60) for i in range(12)))
    ids = [j.id for j in claimed if j is not None]
    assert len(ids) == 5 and len(set(ids)) == 5


async def test_retry_backoff_and_dead_letter() -> None:
    await _enqueue("flaky", max_attempts=2)
    job = await queue.claim("w", ["general"], 60)
    assert job is not None
    assert await queue.fail(job, "w", "boom") == "queued"
    async with sessionmaker()() as session:
        row = await session.get(Job, job.id)
        assert row.run_at > utcnow() - timedelta(seconds=30)  # backed off into the future (db clock)
        await session.execute(update(Job).where(Job.id == job.id).values(run_at=utcnow() - timedelta(hours=1)))
        await session.commit()
    again = await queue.claim("w", ["general"], 60)
    assert again is not None and again.attempts == 2
    assert await queue.fail(again, "w", "boom again") == "dead"


async def test_expired_leases_are_recovered() -> None:
    await _enqueue("long")
    job = await queue.claim("dying-worker", ["general"], 60)
    assert job is not None
    async with sessionmaker()() as session:
        await session.execute(update(Job).where(Job.id == job.id).values(locked_until=utcnow() - timedelta(minutes=5)))
        await session.commit()
    assert await queue.recover_expired_leases() == 1
    rescued = await queue.claim("healthy-worker", ["general"], 60)
    assert rescued is not None and rescued.id == job.id
    # The dead worker can no longer complete it (fenced by locked_by).
    await queue.complete(job.id, "dying-worker", {"late": True})
    async with sessionmaker()() as session:
        assert (await session.get(Job, job.id)).status == "running"


async def test_reschedule_routes_job_to_compatible_worker() -> None:
    await _enqueue("eval.run", requires="llm")
    job = await queue.claim("wrong-model", ["llm"], 60)
    assert job is not None
    await queue.reschedule(job, "wrong-model", 0, "pinned elsewhere", requires="llm:abcdef123456")
    async with sessionmaker()() as session:
        await session.execute(update(Job).where(Job.id == job.id).values(run_at=utcnow() - timedelta(seconds=5)))
        await session.commit()
    assert await queue.claim("wrong-model", ["llm"], 60) is None
    right = await queue.claim("right-model", ["llm", "llm:abcdef123456"], 60)
    assert right is not None and right.attempts == 1  # rescheduling did not burn an attempt


async def test_users_table_never_exposes_password_hash(admin: Client) -> None:
    me = ok(await admin.get("/api/auth/me"))
    assert "password_hash" not in json.dumps(me)
    async with sessionmaker()() as session:
        user = (await session.execute(select(User))).scalars().first()
        assert user.password_hash.startswith("$argon2id$")
