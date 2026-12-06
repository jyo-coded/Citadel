"""In-process fan-out of Postgres notifications to connected SSE clients.

Each API process holds exactly one LISTEN connection. Subscribers have bounded queues: a client
that cannot keep up is told to resync (it reconnects and replays from the outbox), so a slow
browser can never stall the hub or silently lose events.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

import asyncpg

from app.db import asyncpg_dsn
from app.realtime.publisher import CHANNEL

log = logging.getLogger("citadel.realtime")

RESYNC: dict[str, Any] = {"type": "resync"}


class Subscriber:
    __slots__ = ("keys", "queue", "closed")

    def __init__(self, keys: set[str]):
        self.keys = keys
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self.closed = False

    def offer(self, item: dict[str, Any]) -> None:
        if self.closed:
            return
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            # Drop the backlog and ask the client to resync from the outbox.
            while not self.queue.empty():
                self.queue.get_nowait()
            self.queue.put_nowait(RESYNC)


class Hub:
    def __init__(self) -> None:
        self._subscribers: set[Subscriber] = set()
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self.connected = asyncio.Event()
        self._ever_connected = False

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def subscribe(self, keys: set[str]) -> Subscriber:
        sub = Subscriber(keys)
        self._subscribers.add(sub)
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        sub.closed = True
        self._subscribers.discard(sub)

    def dispatch(self, data: dict[str, Any]) -> None:
        audiences = set(data.get("aud") or [])
        for sub in list(self._subscribers):
            if sub.keys & audiences:
                sub.offer(data)

    async def start(self) -> None:
        self._stopping = False
        self._task = asyncio.create_task(self._run(), name="realtime-hub")

    async def stop(self) -> None:
        self._stopping = True
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        for sub in list(self._subscribers):
            sub.offer(RESYNC)

    def _on_notify(self, _conn: Any, _pid: int, _channel: str, payload: str) -> None:
        try:
            data = json.loads(payload)
        except ValueError:
            log.warning("ignoring malformed notification")
            return
        self.dispatch(data)

    async def _run(self) -> None:
        backoff = 1.0
        while not self._stopping:
            conn: asyncpg.Connection | None = None
            try:
                conn = await asyncpg.connect(asyncpg_dsn())
                await conn.add_listener(CHANNEL, self._on_notify)
                if self._ever_connected:
                    # We may have missed notifications while disconnected.
                    for sub in list(self._subscribers):
                        sub.offer(RESYNC)
                self._ever_connected = True
                self.connected.set()
                backoff = 1.0
                while not self._stopping and not conn.is_closed():
                    await asyncio.sleep(10)
                    await conn.execute("SELECT 1")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - reconnect on any failure
                log.warning("realtime listener error: %s", exc)
            finally:
                self.connected.clear()
                if conn is not None and not conn.is_closed():
                    with contextlib.suppress(Exception):
                        await conn.close()
            if self._stopping:
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)


hub = Hub()
