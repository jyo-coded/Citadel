"""Regressions found while running the system against a realistic demo event."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from app.db import sessionmaker
from app.evaluation.pipeline import FeatureSpec, ProblemSpec, evaluate
from app.models import Evaluation, IntegrityFlag, Team
from tests.conftest import Client, FakeLLM, commit_files, git, make_repo, ok, register
from tests.test_evaluation import TODO_APP, _input, _snapshot_of
from tests.test_event_lifecycle import drain


async def test_feature_hints_gate_lenient_model(tmp_path: Path) -> None:
    """A small model that says 'implemented' for anything must not pass a feature whose hint words
    appear nowhere in the code, and evidence must mention the hint words to count."""
    repo = make_repo(TODO_APP, root=tmp_path)
    sha, snap = await _snapshot_of(repo)
    problem = ProblemSpec(
        code="PS-02", title="Scheduler", description="", evaluator_notes=None, required_paths=[], expected_stack=[],
        features=[
            FeatureSpec(id="f1", title="Scan scheduling", description="Repeat scans on a schedule", weight=1, hints=["schedule", "cron", "interval"]),
            FeatureSpec(id="f2", title="Task creation", description="Users create tasks", weight=1, hints=["create_task"]),
        ],
    )

    class YesMan(FakeLLM):
        async def chat_json(self, **kw):  # type: ignore[override]
            if "status" in kw["schema"].get("properties", {}):
                import re

                header = re.search(r"### (\S+) \(lines (\d+)-(\d+)\)", kw["user"])
                assert header is not None
                self.calls.append("feature")
                return {"status": "implemented", "evidence": [{"path": header.group(1), "start_line": int(header.group(2)), "end_line": int(header.group(2)) + 1}], "reason": "yes"}
            return await super().chat_json(**kw)

    llm = YesMan()
    out = await evaluate(snap, _input(sha, problem), llm)
    statuses = {f["title"]: f["status"] for f in out.features}
    assert statuses["Scan scheduling"] == "missing"  # gated before the model was asked
    assert llm.calls.count("feature") == 1  # only Task creation reached the model
    assert statuses["Task creation"] in ("implemented", "partial")


async def test_baseline_flags_prebuilt_code_without_backdating_noise(admin: Client, tmp_path: Path) -> None:
    """Official start 3h before go-live: normal commits in between are not 'backdated', but a repo
    full of month-old code at go-live is flagged as pre-built."""
    start = datetime.now(UTC) - timedelta(hours=3)
    eid = ok(await admin.post("/api/events", {"name": "Baseline Check", "hack_starts_at": start.isoformat(), "hack_ends_at": (start + timedelta(hours=24)).isoformat()}))["id"]
    org = f"/api/events/{eid}/org"
    ok(await admin.post(f"{org}/transition", {"to": "registration"}))
    token = next(i["token"] for i in ok(await admin.get(f"{org}/invites"))["invites"] if i["role"] == "participant")

    honest_repo = make_repo({"README.md": "# honest\n"}, root=tmp_path)
    old_repo = make_repo({"README.md": "# old\n"}, root=tmp_path)
    git(old_repo, "commit", "--amend", "-q", "--no-edit", "--date", (start - timedelta(days=30)).isoformat())
    commit_files(old_repo, {f"module_{i}.py": "\n".join(f"def f{i}_{j}(x):\n    return x * {j} + {i}\n" for j in range(30)) for i in range(4)}, "port last semester's project", date=(start - timedelta(days=29)).isoformat())

    for name, repo in (("Honest", honest_repo), ("Oldtimers", old_repo)):
        leader = await register(f"{name.lower()}@x.test", f"{name} Lead")
        ok(await leader.post(f"/api/invites/{token}/accept"))
        ok(await leader.post(f"/api/events/{eid}/p/teams", {"name": name}))
        ok(await leader.post(f"/api/events/{eid}/p/team/repo", {"url": str(repo)}))
    await drain()
    ok(await admin.post(f"{org}/transition", {"to": "live"}))
    commit_files(honest_repo, {"app.py": "def main():\n    return 1\n"}, "first feature", date=(start + timedelta(hours=1)).isoformat())
    await drain()  # baseline snapshots at go-live
    teams = ok(await admin.get(f"{org}/teams"))["teams"]
    honest_id = next(t["id"] for t in teams if t["name"] == "Honest")
    ok(await admin.post(f"{org}/teams/{honest_id}/sync"))
    await drain()

    async with sessionmaker()() as session:
        flags = (await session.execute(select(IntegrityFlag))).scalars().all()
    kinds = {(f.kind, str(f.team_id)) for f in flags}
    old_id = next(t["id"] for t in teams if t["name"] == "Oldtimers")
    assert ("prebuilt_code", old_id) in kinds
    assert not any(kind == "backdated_commits" and team == honest_id for kind, team in kinds), kinds
    honest_kinds = {kind for kind, team in kinds if team == honest_id}
    assert honest_kinds <= {"outside_contributor"}, honest_kinds  # test commits use a non-member identity


async def test_debounced_health_check_uses_latest_push(admin: Client, tmp_path: Path) -> None:
    """Two pushes inside the 45-second debounce window share one queued health job. It must check
    the newest commit, not the one that created the job; otherwise repo health stays stale and the
    checkpoint evaluation never starts (seen with every team of the demo event)."""
    start = datetime.now(UTC) - timedelta(hours=1)
    eid = ok(await admin.post("/api/events", {"name": "Debounce Check", "hack_starts_at": start.isoformat(), "hack_ends_at": (start + timedelta(hours=24)).isoformat()}))["id"]
    org = f"/api/events/{eid}/org"
    ok(await admin.post(f"{org}/transition", {"to": "registration"}))
    token = next(i["token"] for i in ok(await admin.get(f"{org}/invites"))["invites"] if i["role"] == "participant")
    repo = make_repo({"README.md": "# burst\n"}, root=tmp_path)
    leader = await register("burst@x.test", "Burst Lead")
    ok(await leader.post(f"/api/invites/{token}/accept"))
    ok(await leader.post(f"/api/events/{eid}/p/teams", {"name": "Burst"}))
    ok(await leader.post(f"/api/events/{eid}/p/team/repo", {"url": str(repo)}))
    ok(await admin.post(f"{org}/transition", {"to": "live"}))
    await drain()  # first sync queues the debounced health job for the README-only commit

    commit_files(repo, {"app.py": "\n".join(f"def handler_{i}(request):\n    return {{'ok': {i}}}\n" for i in range(20))}, "real code")
    team_id = ok(await admin.get(f"{org}/teams"))["teams"][0]["id"]
    ok(await admin.post(f"{org}/teams/{team_id}/sync"))
    await drain()  # second push inside the window: the queued job is reused
    await drain(fast_forward=True)

    async with sessionmaker()() as session:
        team = await session.get(Team, uuid.UUID(team_id))
        assert team is not None
        checkpoints = (await session.execute(select(Evaluation).where(Evaluation.team_id == team.id, Evaluation.kind == "checkpoint"))).scalars().all()
    assert team.repo_health is not None
    assert team.repo_health["sha"] == team.repo_head_sha
    assert team.repo_health["code_lines"] >= 30
    assert [c.sha for c in checkpoints] == [team.repo_head_sha]
