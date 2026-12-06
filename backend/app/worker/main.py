"""Worker process: job slots, lease heartbeats, scheduler, capability detection.

Run with:  python -m app.worker.main
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import platform
import random
import shutil
import signal
import subprocess
import traceback
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import get_settings
from app.core.timeutil import utcnow
from app.db import dispose_engine, sessionmaker
from app.evaluation.llm import LLMError, OllamaClient
from app.models import Worker
from app.worker import queue, scheduler
from app.worker.errors import PermanentFailure, RetryLater
from app.worker.handlers import HANDLERS, WorkerContext

log = logging.getLogger("citadel.worker")
VERSION = "1.0.0"


def gpu_info() -> dict[str, Any]:
    if not shutil.which("nvidia-smi"):
        return {}
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.strip().splitlines()
    except (OSError, subprocess.SubprocessError):
        return {}
    if not out:
        return {}
    name, _, mem = out[0].partition(",")
    return {"gpu": name.strip(), "vram_mb": int(mem.strip()) if mem.strip().isdigit() else None}


class WorkerApp:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.name = self.settings.worker_name
        self.base_caps = list(dict.fromkeys(self.settings.worker_capabilities))
        self.llm: OllamaClient | None = None
        self.llm_caps: list[str] = []
        self.info: dict[str, Any] = {"python": platform.python_version(), **gpu_info()}
        self.stopping = asyncio.Event()
        self.running = 0
        self.llm_running = 0
        self.ctx: WorkerContext | None = None

    async def detect_llm(self) -> None:
        if "llm" not in self.base_caps:
            return
        client = OllamaClient.from_settings()
        try:
            model = await client.info()
        except LLMError as exc:
            if self.llm_caps:
                log.warning("LLM became unavailable: %s", exc)
            self.llm_caps = []
            self.info["llm_error"] = str(exc)[:200]
            await client.close()
            return
        if self.llm is not None:
            await self.llm.close()
        self.llm = client
        self.llm_caps = ["llm", f"llm:{model.digest[:12]}"]
        self.info.update({"model": model.name, "digest": model.digest[:12], "parameters": model.parameter_size, "quantization": model.quantization, "num_ctx": self.settings.llm_num_ctx})
        self.info.pop("llm_error", None)
        if self.ctx is not None:
            self.ctx.llm = client

    def capabilities(self) -> list[str]:
        caps = [c for c in self.base_caps if c != "llm"]
        if self.llm_caps and self.llm_running < self.settings.worker_llm_concurrency:
            caps += self.llm_caps
        return caps

    async def heartbeat(self) -> None:
        while not self.stopping.is_set():
            try:
                async with sessionmaker()() as session:
                    now = utcnow()
                    stmt = pg_insert(Worker).values(
                        id=self.name, hostname=platform.node(), capabilities=self.base_caps[:1] + [c for c in self.base_caps[1:] if c != "llm"] + self.llm_caps,
                        info=self.info, version=VERSION, started_at=now, last_heartbeat_at=now, running_jobs=self.running,
                    )
                    stmt = stmt.on_conflict_do_update(
                        index_elements=["id"],
                        set_={"capabilities": stmt.excluded.capabilities, "info": stmt.excluded.info, "version": stmt.excluded.version, "last_heartbeat_at": now, "running_jobs": self.running, "hostname": stmt.excluded.hostname},
                    )
                    await session.execute(stmt)
                    await session.commit()
            except Exception as exc:  # noqa: BLE001
                log.warning("heartbeat failed: %s", exc)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.stopping.wait(), timeout=10)

    async def llm_probe(self) -> None:
        while not self.stopping.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.stopping.wait(), timeout=60)
            if not self.stopping.is_set():
                await self.detect_llm()

    async def scheduler_loop(self) -> None:
        if not self.settings.scheduler_enabled:
            return
        last_cleanup = 0.0
        loop = asyncio.get_running_loop()
        while not self.stopping.is_set():
            try:
                stats = await scheduler.tick()
                if any(stats.values()):
                    log.info("scheduler: %s", stats)
                if loop.time() - last_cleanup > 600:
                    await scheduler.cleanup()
                    last_cleanup = loop.time()
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.stopping.wait(), timeout=5)

    async def slot(self, index: int) -> None:
        assert self.ctx is not None
        idle = 0.5
        while not self.stopping.is_set():
            caps = self.capabilities()
            try:
                job = await queue.claim(self.name, caps, self.settings.job_lease_seconds)
            except Exception as exc:  # noqa: BLE001
                log.warning("claim failed: %s", exc)
                job = None
            if job is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.stopping.wait(), timeout=idle * random.uniform(0.6, 1.4))
                idle = min(3.0, idle * 1.5)
                continue
            idle = 0.5
            await self.run_job(job)

    async def run_job(self, job: queue.ClaimedJob) -> None:
        assert self.ctx is not None
        handler = HANDLERS.get(job.kind)
        is_llm = job.requires.startswith("llm")
        self.running += 1
        if is_llm:
            self.llm_running += 1
        lease = asyncio.create_task(self._keep_lease(job))
        try:
            if handler is None:
                raise PermanentFailure(f"no handler for job kind {job.kind!r}")
            result = await handler(job, self.ctx)
            await queue.complete(job.id, self.name, result)
            log.info("job %s %s done: %s", job.id, job.kind, result)
        except RetryLater as exc:
            await queue.reschedule(job, self.name, exc.delay, str(exc), requires=exc.requires)
            log.info("job %s %s rescheduled: %s", job.id, job.kind, exc)
        except PermanentFailure as exc:
            await queue.fail(job, self.name, str(exc), permanent=True)
            log.warning("job %s %s failed permanently: %s", job.id, job.kind, exc)
        except Exception as exc:  # noqa: BLE001
            status = await queue.fail(job, self.name, f"{exc}\n{traceback.format_exc()[-3000:]}")
            log.warning("job %s %s failed (%s): %s", job.id, job.kind, status, exc)
        finally:
            lease.cancel()
            self.running -= 1
            if is_llm:
                self.llm_running -= 1

    async def _keep_lease(self, job: queue.ClaimedJob) -> None:
        interval = max(10, self.settings.job_lease_seconds // 3)
        while True:
            await asyncio.sleep(interval)
            with contextlib.suppress(Exception):
                await queue.extend_lease(job.id, self.name, self.settings.job_lease_seconds)

    async def run(self) -> None:
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        await self.detect_llm()
        self.ctx = WorkerContext(self.name, self.llm, self.settings.worker_llm_concurrency)
        log.info("worker %s starting: capabilities=%s info=%s", self.name, self.capabilities(), self.info)
        tasks = [
            asyncio.create_task(self.heartbeat()),
            asyncio.create_task(self.scheduler_loop()),
            asyncio.create_task(self.llm_probe()),
            *(asyncio.create_task(self.slot(i)) for i in range(max(1, self.settings.worker_concurrency))),
        ]
        await self.stopping.wait()
        log.info("worker %s stopping; waiting for running jobs", self.name)
        await asyncio.wait(tasks, timeout=60)
        for task in tasks:
            task.cancel()
        if self.llm:
            await self.llm.close()
        await dispose_engine()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app = WorkerApp()

    async def runner() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(sig, app.stopping.set)
        await app.run()

    try:
        asyncio.run(runner())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
