"""The whole event, end to end, through the HTTP API and the real worker code."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text

from app.db import sessionmaker
from app.models import Commit, Evaluation, Job, Submission
from app.worker import queue
from app.worker.handlers import WorkerContext
from app.worker.main import WorkerApp
from tests.conftest import Client, FakeLLM, commit_files, make_repo, ok, register
from tests.test_evaluation import TODO_APP


async def drain(llm: Any = None, *, limit: int = 200, fast_forward: bool = False) -> list[str]:
    """Run every runnable job with the real worker code until the queue is empty.

    `fast_forward` makes debounced jobs (repo.health) runnable now instead of in 45 seconds."""
    if fast_forward:
        async with sessionmaker()() as session:
            await session.execute(text("UPDATE jobs SET run_at = NULL WHERE status = 'queued' AND kind = 'repo.health'"))
            await session.commit()
    worker = WorkerApp()
    worker.name = "test-worker"
    worker.ctx = WorkerContext(worker.name, llm, 1)
    if llm is not None:
        info = await llm.info()
        worker.llm_caps = ["llm", f"llm:{info.digest[:12]}"]
    done: list[str] = []
    for _ in range(limit):
        job = await queue.claim(worker.name, worker.capabilities(), 120)
        if job is None:
            break
        await worker.run_job(job)
        done.append(job.kind)
    return done


async def join_event(client: Client, token: str) -> dict[str, Any]:
    return ok(await client.post(f"/api/invites/{token}/accept"))


@pytest.fixture
async def event(admin: Client) -> dict[str, Any]:
    created = ok(await admin.post("/api/events", {"name": "CyberShield 26 Hackathon"}))
    eid = created["id"]
    ok(await admin.patch(f"/api/events/{eid}/org/settings", {"team_min_size": 1, "team_max_size": 2, "help_quota": 2, "help_cooldown_minutes": 0, "timeline_interval_minutes": 60, "leaderboard_enabled": True, "share_judge_feedback": True, "share_ai_report": True}))
    return created


async def test_full_event_lifecycle(admin: Client, event: dict[str, Any], tmp_path: Path) -> None:
    eid = event["id"]
    org = f"/api/events/{eid}/org"

    # ---- defaults seeded on creation --------------------------------------------------------
    rubrics = ok(await admin.get(f"{org}/rubrics"))["rubrics"]
    assert {r["kind"] for r in rubrics} == {"ai", "judge"}
    assert all(abs(sum(c["weight"] for c in r["criteria"]) - 100) < 0.01 for r in rubrics)
    rounds = ok(await admin.get(f"{org}/rounds"))
    assert [r["kind"] for r in rounds["rounds"]] == ["ai", "judge"] and rounds["total_weight"] == 100
    invites = ok(await admin.get(f"{org}/invites"))["invites"]
    participant_token = next(i["token"] for i in invites if i["role"] == "participant")

    # ---- problem statements with an evaluation standard ---------------------------------
    ps1 = ok(await admin.post(f"{org}/problems", {
        "code": "PS-01", "title": "Secure task manager", "description": "Task manager with accounts", "max_teams": 1,
        "required_paths": ["README.md"], "features": [
            {"title": "User login", "description": "Email and password authentication", "weight": 2, "hints": ["login", "password"]},
            {"title": "Task creation", "description": "Users create tasks", "weight": 1, "hints": ["task", "create"]},
        ],
    }))
    ps2 = ok(await admin.post(f"{org}/problems", {"code": "PS-02", "title": "Open track", "description": "Anything"}))
    dup = await admin.post(f"{org}/problems", {"code": "ps-01", "title": "Duplicate code"})
    assert dup.status_code == 409

    # participants cannot join a draft event
    early = await register("early@x.test", "Early Bird")
    assert (await early.post(f"/api/invites/{participant_token}/accept")).status_code == 409
    ok(await admin.post(f"{org}/transition", {"to": "registration"}))
    await join_event(early, participant_token)

    # ---- participants and teams ---------------------------------------------------------
    p = {name: await register(f"{name}@x.test", name.title()) for name in ("asha", "bala", "chen", "devi", "eshan")}
    for client in p.values():
        await join_event(client, participant_token)
    nexus = ok(await p["asha"].post(f"/api/events/{eid}/p/teams", {"name": "Nexus"}))
    taken = await p["chen"].post(f"/api/events/{eid}/p/teams", {"name": "  nexus "})
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "team_name_taken"
    orbit = ok(await p["chen"].post(f"/api/events/{eid}/p/teams", {"name": "Orbit"}))

    # Two people race for the last seat in Nexus (max size 2): exactly one wins.
    results = await asyncio.gather(
        p["bala"].post(f"/api/events/{eid}/p/teams/join", {"code": nexus["join_code"]}),
        p["eshan"].post(f"/api/events/{eid}/p/teams/join", {"code": nexus["join_code"]}),
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    loser = "bala" if results[0].status_code != 200 else "eshan"
    winner = "eshan" if loser == "bala" else "bala"
    ok(await p["devi"].post(f"/api/events/{eid}/p/teams/join", {"code": orbit["join_code"]}))

    # Only the leader chooses the problem statement; capacity is enforced.
    assert (await p[winner].post(f"/api/events/{eid}/p/team/problem", {"problem_statement_id": ps1["id"]})).status_code == 403
    ok(await p["asha"].post(f"/api/events/{eid}/p/team/problem", {"problem_statement_id": ps1["id"]}))
    full = await p["chen"].post(f"/api/events/{eid}/p/team/problem", {"problem_statement_id": ps1["id"]})
    assert full.status_code == 409 and full.json()["error"]["code"] == "ps_full"
    ok(await p["chen"].post(f"/api/events/{eid}/p/team/problem", {"problem_statement_id": ps2["id"]}))

    # ---- repositories --------------------------------------------------------------------
    repo_nexus = make_repo(TODO_APP, root=tmp_path)
    repo_orbit = make_repo({"README.md": "# Orbit\nSpace tracker\n", "main.py": "def orbit(x):\n    return x * 2\n" * 30}, root=tmp_path)
    ok(await p["asha"].post(f"/api/events/{eid}/p/team/repo", {"url": str(repo_nexus)}))
    ok(await p["chen"].post(f"/api/events/{eid}/p/team/repo", {"url": str(repo_orbit)}))
    clash = await p["chen"].post(f"/api/events/{eid}/p/team/repo", {"url": str(repo_nexus)})
    assert clash.status_code == 409
    assert "repo.sync" in await drain()

    dash = ok(await p["asha"].get(f"/api/events/{eid}/p/dashboard"))
    assert dash["team"]["name"] == "Nexus" and dash["team"]["is_leader"] and dash["team"]["readiness"]["ready"]
    assert dash["team"]["repo_head_sha"] is not None

    # ---- go live ---------------------------------------------------------------------------
    preflight = ok(await admin.get(f"{org}/preflight"))
    assert preflight["participants_without_team"] == 2  # early bird + the race loser
    ok(await admin.post(f"{org}/transition", {"to": "live"}))
    locked = await p[loser].post(f"/api/events/{eid}/p/teams", {"name": "Late Team"})
    assert locked.status_code == 409 and locked.json()["error"]["code"] == "teams_locked"
    await drain()  # baseline snapshot

    commit_files(repo_nexus, {"tasks_api.py": "def update_task(task_id, title):\n    return {'id': task_id, 'title': title}\n"}, "Add task update endpoint")
    ok(await admin.post(f"{org}/teams/{nexus['id']}/sync"))
    await drain()
    await drain(fast_forward=True)  # health check runs and queues a checkpoint evaluation (no model here, so it waits)
    entry = ok(await p["asha"].post(f"/api/events/{eid}/p/team/timeline", {"title": "Hour 1: auth done", "body": "Login and task APIs work."}))
    assert entry["commit_count"] >= 1
    again = await p["asha"].post(f"/api/events/{eid}/p/team/timeline", {"title": "Spam update"})
    assert again.status_code == 429

    # ---- help desk -------------------------------------------------------------------------
    race = await asyncio.gather(
        p["asha"].post(f"/api/events/{eid}/p/help", {"category": "technical", "message": "WiFi down"}),
        p[winner].post(f"/api/events/{eid}/p/help", {"category": "technical", "message": "WiFi down"}),
    )
    assert sorted(r.status_code for r in race) == [200, 409]
    help_id = next(r.json()["id"] for r in race if r.status_code == 200)
    queue_view = ok(await admin.get(f"{org}/help"))["requests"]
    assert queue_view[0]["team_name"] == "Nexus"
    ok(await admin.post(f"{org}/help/{help_id}/claim"))
    ok(await admin.post(f"{org}/help/{help_id}/resolve", {"note": "Switched to wired network", "refund": True}))
    status = ok(await p["asha"].get(f"/api/events/{eid}/p/help"))["status"]
    assert status["used"] == 0 and status["remaining"] == 2  # refunded
    for _ in range(2):
        hid = ok(await p["asha"].post(f"/api/events/{eid}/p/help", {"category": "mentor"}))["id"]
        ok(await admin.post(f"{org}/help/{hid}/resolve", {"note": "done"}))
    exhausted = await p["asha"].post(f"/api/events/{eid}/p/help", {"category": "mentor"})
    assert exhausted.status_code == 409 and exhausted.json()["error"]["code"] == "help_quota_exhausted"

    # ---- targeted messages with acknowledgement ------------------------------------------
    ok(await admin.post(f"{org}/messages", {"kind": "review_call", "priority": "urgent", "audience": "teams", "team_ids": [nexus["id"]], "title": "Team Nexus: review at Hall B", "requires_ack": True}))
    nexus_inbox = ok(await p[winner].get(f"/api/events/{eid}/messages"))["messages"]
    orbit_inbox = ok(await p["chen"].get(f"/api/events/{eid}/messages"))["messages"]
    assert [m["title"] for m in nexus_inbox] == ["Team Nexus: review at Hall B"] and orbit_inbox == []
    ok(await p[winner].post(f"/api/events/{eid}/messages/{nexus_inbox[0]['id']}/ack", {"note": "On our way"}))
    assert ok(await p["asha"].get(f"/api/events/{eid}/messages"))["messages"][0]["acked"]  # team-level ack
    overview = ok(await admin.get(f"{org}/messages"))["messages"][0]
    assert overview["acked_teams"] == 1 and overview["expected_teams"] == 1

    # ---- judges ----------------------------------------------------------------------------
    judge_invite = ok(await admin.post(f"{org}/invites", {"role": "judge", "max_uses": 5}))
    judges = {name: await register(f"{name}@judges.test", name.title(), complete_profile=False) for name in ("jaya", "kiran", "lata")}
    for client in judges.values():
        await join_event(client, judge_invite["token"])
    judge_round = next(r for r in rounds["rounds"] if r["kind"] == "judge")
    ok(await judges["lata"].post(f"/api/events/{eid}/judge/conflicts", {"team_id": nexus["id"], "reason": "My cousin is on Nexus"}))
    assignment = ok(await admin.post(f"{org}/rounds/{judge_round['id']}/assign", {"seed": 4}))
    assert assignment["shortfall"] == {} and assignment["pairs"] == 4
    listing = ok(await admin.get(f"{org}/rounds/{judge_round['id']}/assignments"))["assignments"]
    assert not any(a["team_name"] == "Nexus" and a["judge_name"] == "Lata" for a in listing)

    # ---- freeze and AI evaluation ------------------------------------------------------------
    commit_files(repo_nexus, {"late.py": "x = 1\n"}, "pushed before deadline")
    ok(await admin.post(f"{org}/transition", {"to": "submission_closed"}))
    late_sha = commit_files(repo_nexus, {"after.py": "y = 2\n"}, "pushed AFTER the deadline")
    llm = FakeLLM(levels={"solution_fit": [3], "technical_depth": [2]})
    ran = await drain(llm)
    assert ran[0] == "event.freeze" and "repo.archive" in ran, ran  # the freeze outranks everything
    async with sessionmaker()() as session:
        subs = {s.team_id.hex: s for s in (await session.execute(select(Submission))).scalars()}
        evaluations = (await session.execute(select(Evaluation).where(Evaluation.kind == "final"))).scalars().all()
        checkpoints = (await session.execute(select(Evaluation).where(Evaluation.kind == "checkpoint"))).scalars().all()
    assert subs[nexus["id"].replace("-", "")].sha != late_sha  # the post-deadline push is excluded
    assert len(evaluations) == 2
    assert {e.status for e in evaluations} <= {"succeeded", "needs_review"} and all(e.score is not None for e in evaluations)
    assert {c.status for c in checkpoints} == {"superseded"}  # stale checkpoints never used the GPU
    evals = ok(await admin.get(f"{org}/evaluations"))
    assert evals["pinned_digest"] == "f" * 64
    nexus_eval = next(e for e in evals["evaluations"] if e["team_name"] == "Nexus")
    detail = ok(await admin.get(f"{org}/evaluations/{nexus_eval['id']}"))
    assert {f["title"]: f["status"] for f in detail["features"]}["User login"] == "implemented"

    # Override with a reason (audited), then compute the AI round.
    bad = await admin.post(f"{org}/evaluations/{nexus_eval['id']}/override", {"criterion_key": "technical_depth", "score": 80, "reason": "meh"})
    assert bad.status_code == 400
    ok(await admin.post(f"{org}/evaluations/{nexus_eval['id']}/override", {"criterion_key": "technical_depth", "score": 80, "reason": "Demo showed a custom scheduler the model missed"}))
    ai_round = next(r for r in rounds["rounds"] if r["kind"] == "ai")
    ok(await admin.post(f"{org}/rounds/{ai_round['id']}/action", {"action": "open"}))
    closed = ok(await admin.post(f"{org}/rounds/{ai_round['id']}/action", {"action": "close"}))
    assert closed["result"]["missing"] == 0
    ok(await admin.post(f"{org}/rounds/{ai_round['id']}/action", {"action": "finalize"}))

    # ---- judging -------------------------------------------------------------------------------
    ok(await admin.post(f"{org}/rounds/{judge_round['id']}/action", {"action": "open"}))
    judge_ids = {}
    for name, client in judges.items():
        mine = ok(await client.get(f"/api/events/{eid}/judge/assignments"))["rounds"]
        judge_ids[name] = [a["id"] for r in mine for a in r["assignments"]]
    other = judge_ids["jaya"][0]
    detail_other = await judges["kiran"].get(f"/api/events/{eid}/judge/assignments/{other}")
    assert detail_other.status_code == 404  # cannot peek at another judge's assignment
    generous = {"jaya": 9, "kiran": 6, "lata": 7}
    for name, client in judges.items():
        for assignment_id in judge_ids[name]:
            info = ok(await client.get(f"/api/events/{eid}/judge/assignments/{assignment_id}"))
            assert info["ai_score"] is None  # blind to AI by default
            team_bonus = 1 if info["team"]["name"] == "Nexus" else 0
            scores = [{"criterion_id": c["id"], "score": min(10, generous[name] + team_bonus)} for c in info["rubric"]["criteria"]]
            partial = await client.put(f"/api/events/{eid}/judge/assignments/{assignment_id}/scores", {"scores": scores[:2], "submit": True})
            assert partial.status_code == 400 and partial.json()["error"]["code"] == "incomplete_scores"
            out_of_range = await client.put(f"/api/events/{eid}/judge/assignments/{assignment_id}/scores", {"scores": [{"criterion_id": scores[0]["criterion_id"], "score": 11}]})
            assert out_of_range.status_code == 400
            ok(await client.put(f"/api/events/{eid}/judge/assignments/{assignment_id}/scores", {"scores": scores, "overall_comment": f"Feedback from {name}", "submit": True}))
    closed = ok(await admin.post(f"{org}/rounds/{judge_round['id']}/action", {"action": "close"}))
    assert closed["result"]["missing"] == 0
    results = ok(await admin.get(f"{org}/rounds/{judge_round['id']}/results"))["results"]
    assert results[0]["team_name"] == "Nexus" and all(r["judge_count"] == 2 for r in results)
    ok(await admin.post(f"{org}/rounds/{judge_round['id']}/action", {"action": "finalize"}))

    # ---- standings and publication ---------------------------------------------------------
    staff_view = ok(await admin.get(f"{org}/standings"))["standings"]
    ranked = [(row["rank"], row["team_name"]) for row in staff_view["rows"]]
    assert ranked[0] == (1, "Nexus")
    provisional = ok(await p["chen"].get(f"/api/events/{eid}/p/leaderboard"))["standings"]
    assert provisional is None  # nothing published yet
    ok(await admin.post(f"{org}/transition", {"to": "results_published", "reason": "Final results"}))
    final = ok(await p["chen"].get(f"/api/events/{eid}/p/leaderboard"))["standings"]
    assert final["provisional"] is False and final["version"] == 1
    assert [row["team_name"] for row in final["rows"]] == ["Nexus", "Orbit"]
    feedback = ok(await p["asha"].get(f"/api/events/{eid}/p/feedback"))
    assert feedback["ai"]["criteria"]["technical_depth"]["score"] == 80
    assert any("Feedback from" in c for c in feedback["judges"][0]["comments"])
    assert "Lata" not in str(feedback)  # judge identities never reach teams

    # ---- audit trail is complete and append-only -------------------------------------------
    audit = ok(await admin.get(f"{org}/audit?limit=500"))["entries"]
    actions = {a["action"] for a in audit}
    assert {"event.transition", "evaluation.override", "help.refund", "message.send", "round.finalize", "results.publish", "score.submit"} <= actions
    async with sessionmaker()() as session:
        with pytest.raises(Exception, match="append-only"):
            await session.execute(text("UPDATE audit_log SET summary = 'tampered'"))
            await session.commit()


async def test_allowlist_blocks_unregistered_participants(admin: Client) -> None:
    eid = ok(await admin.post("/api/events", {"name": "Allowlisted Event"}))["id"]
    org = f"/api/events/{eid}/org"
    ok(await admin.patch(f"{org}/settings", {"require_allowlist": True}))
    result = ok(await admin.post(f"{org}/allowlist", {"csv": "Name,Email Address,Registration ID\nAsha K,asha@x.test,U-1\nBad,not-an-email,U-2\n"}))
    assert result == {"added": 1, "invalid": 1, "duplicates": 0}
    ok(await admin.post(f"{org}/transition", {"to": "registration"}))
    token = next(i["token"] for i in ok(await admin.get(f"{org}/invites"))["invites"] if i["role"] == "participant")
    stranger = await register("stranger@x.test", "Stranger")
    denied = await stranger.post(f"/api/invites/{token}/accept")
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "not_allowlisted"
    asha = await register("ASHA@x.test", "Asha K")
    ok(await asha.post(f"/api/invites/{token}/accept"))
    entries = ok(await admin.get(f"{org}/allowlist"))
    assert entries["claimed"] == 1


async def test_reopen_window_and_elimination(admin: Client, tmp_path: Path) -> None:
    eid = ok(await admin.post("/api/events", {"name": "Elimination Cup"}))["id"]
    org = f"/api/events/{eid}/org"
    ok(await admin.post(f"{org}/transition", {"to": "registration"}))
    ok(await admin.post(f"{org}/transition", {"to": "live"}))
    ok(await admin.post(f"{org}/transition", {"to": "submission_closed"}))
    no_reason = await admin.post(f"{org}/transition", {"to": "live"})
    assert no_reason.status_code == 400
    ok(await admin.post(f"{org}/transition", {"to": "live", "reason": "GitHub outage at the deadline"}))
    async with sessionmaker()() as session:
        jobs = (await session.execute(select(Job).where(Job.kind == "event.freeze"))).scalars().all()
    assert all(j.status == "dead" for j in jobs)
