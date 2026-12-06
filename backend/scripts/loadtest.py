"""Venue-scale load test against a running Citadel.

Simulates N concurrent participants (each with an open realtime stream, a dashboard refresh every
few seconds and periodic inbox reads) plus organizers polling the command center, and reports
latency percentiles and errors.

    python scripts/loadtest.py --base http://127.0.0.1:8017 --users 400 --seconds 60 \
        --accounts emails.txt --password <shared demo password> --admin-email ... --admin-password ...

Accounts are reused round-robin when there are fewer accounts than simulated users (each
simulated user still gets its own connection, stream and session).
"""

from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import time
from collections import defaultdict

import httpx

LATENCY: dict[str, list[float]] = defaultdict(list)
ERRORS: dict[str, int] = defaultdict(int)
FAILURES: list[str] = []


async def timed(name: str, coro) -> httpx.Response | None:  # noqa: ANN001
    started = time.perf_counter()
    try:
        response = await coro
    except Exception:  # noqa: BLE001
        ERRORS[name] += 1
        return None
    LATENCY[name].append((time.perf_counter() - started) * 1000)
    if response.status_code >= 400:
        ERRORS[name] += 1
    return response


async def session(client: httpx.AsyncClient, email: str, password: str) -> None:
    await client.get("/api/auth/csrf")
    token = client.cookies.get("citadel_csrf") or ""
    r = await client.post("/api/auth/login", json={"email": email, "password": password}, headers={"x-csrf-token": token})
    r.raise_for_status()


async def stream(client: httpx.AsyncClient, event_id: str, stop: asyncio.Event, counter: list[int]) -> None:
    try:
        async with client.stream("GET", f"/api/events/{event_id}/stream", timeout=None) as response:
            async for line in response.aiter_lines():
                if line.startswith("data:"):
                    counter[0] += 1
                if stop.is_set():
                    break
    except Exception:  # noqa: BLE001
        ERRORS["stream"] += 1


async def participant(base: str, email: str, password: str, event_id: str, stop: asyncio.Event, counter: list[int], ramp: float, interval: float) -> None:
    await asyncio.sleep(random.uniform(0, ramp))  # people arrive over time, not in the same millisecond
    limits = httpx.Limits(max_connections=4)
    async with httpx.AsyncClient(base_url=base, timeout=60, limits=limits) as client:
        started = time.perf_counter()
        try:
            await session(client, email, password)
        except Exception as exc:  # noqa: BLE001
            ERRORS["login"] += 1
            FAILURES.append(f"{type(exc).__name__}: {str(exc)[:160]}")
            return
        LATENCY["login"].append((time.perf_counter() - started) * 1000)
        stream_task = asyncio.create_task(stream(client, event_id, stop, counter))
        await asyncio.sleep(random.uniform(0, 3))
        while not stop.is_set():
            await timed("dashboard", client.get(f"/api/events/{event_id}/p/dashboard"))
            if random.random() < 0.3:
                await timed("messages", client.get(f"/api/events/{event_id}/messages"))
            if random.random() < 0.1:
                await timed("timeline", client.get(f"/api/events/{event_id}/p/team/timeline"))
            if random.random() < 0.05:
                await timed("leaderboard", client.get(f"/api/events/{event_id}/p/leaderboard"))
            await asyncio.sleep(random.uniform(0.5 * interval, 1.5 * interval))
        stream_task.cancel()


async def organizer(base: str, email: str, password: str, event_id: str, stop: asyncio.Event) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=30) as client:
        await session(client, email, password)
        while not stop.is_set():
            await timed("org.overview", client.get(f"/api/events/{event_id}/org/overview"))
            await timed("org.teams", client.get(f"/api/events/{event_id}/org/teams"))
            await timed("org.help", client.get(f"/api/events/{event_id}/org/help?scope=active"))
            await asyncio.sleep(random.uniform(2.0, 4.0))


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8017")
    parser.add_argument("--users", type=int, default=300)
    parser.add_argument("--organizers", type=int, default=5)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--interval", type=float, default=15, help="average seconds between a participant's page refreshes (the real app: 60 plus realtime-triggered refreshes)")
    parser.add_argument("--ramp", type=float, default=30, help="seconds over which participants sign in")
    parser.add_argument("--accounts", required=True, help="file with one participant email per line")
    parser.add_argument("--password", required=True)
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--admin-password", required=True)
    parser.add_argument("--event", help="event id (defaults to the admin's first event)")
    args = parser.parse_args()

    emails = [line.strip() for line in open(args.accounts, encoding="utf-8") if line.strip()]
    async with httpx.AsyncClient(base_url=args.base, timeout=30) as admin:
        await session(admin, args.admin_email, args.admin_password)
        event_id = args.event or (await admin.get("/api/events")).json()["events"][0]["event_id"]

    stop = asyncio.Event()
    counter = [0]
    print(f"Starting {args.users} participants and {args.organizers} organizers for {args.seconds}s against {args.base}")
    tasks = [asyncio.create_task(participant(args.base, emails[i % len(emails)], args.password, event_id, stop, counter, args.ramp, args.interval)) for i in range(args.users)]
    tasks += [asyncio.create_task(organizer(args.base, args.admin_email, args.admin_password, event_id, stop)) for _ in range(args.organizers)]
    started = time.perf_counter()
    await asyncio.sleep(args.seconds)
    stop.set()
    await asyncio.wait(tasks, timeout=30)
    elapsed = time.perf_counter() - started

    total = sum(len(v) for v in LATENCY.values())
    print(f"\n{total} requests in {elapsed:.0f}s ({total / elapsed:.0f} req/s), {counter[0]} realtime events delivered")
    print(f"{'endpoint':<14}{'count':>8}{'p50 ms':>10}{'p95 ms':>10}{'p99 ms':>10}{'errors':>8}")
    for name, values in sorted(LATENCY.items()):
        print(f"{name:<14}{len(values):>8}{statistics.median(values):>10.0f}{pct(values, 0.95):>10.0f}{pct(values, 0.99):>10.0f}{ERRORS.get(name, 0):>8}")
    if FAILURES:
        print(f"{len(FAILURES)} participants could not start, for example: {FAILURES[0]}")
    if ERRORS.get("stream"):
        print(f"stream errors: {ERRORS['stream']}")


if __name__ == "__main__":
    asyncio.run(main())
