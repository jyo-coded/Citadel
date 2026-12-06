"""Pure-function tests: normalization, outliers, assignment solver, scheduling."""

from __future__ import annotations

import random
from collections import Counter

import pytest

from app.services.assignment import (
    JudgeInfo,
    PanelInfo,
    TeamInfo,
    _greedy_per_team,
    edge_coloring_schedule,
    judges_connected,
    solve_panels,
    solve_per_team,
)
from app.services.normalize import Observation, normalize, outliers


def test_bias_model_removes_judge_leniency() -> None:
    """Judge B is 20 points harsher; with overlapping assignments the true order must survive."""
    truth = {"t1": 80.0, "t2": 70.0, "t3": 60.0, "t4": 50.0}
    obs = []
    plan = {"A": ["t1", "t2", "t3"], "B": ["t2", "t3", "t4"], "C": ["t1", "t4", "t3"]}
    bias = {"A": 0.0, "B": -20.0, "C": +5.0}
    for judge, teams in plan.items():
        for team in teams:
            obs.append(Observation(judge, team, truth[team] + bias[judge]))
    raw, _ = normalize(obs, "none")
    corrected, stats = normalize(obs, "bias")
    assert sorted(corrected, key=corrected.get, reverse=True) == ["t1", "t2", "t3", "t4"]
    # The absolute level is only defined up to the judges' average bias (Σ bias = 0), so compare
    # the gaps between teams: corrected gaps track the truth, raw gaps do not.
    def centered(scores: dict[str, float]) -> dict[str, float]:
        mean = sum(scores.values()) / len(scores)
        return {t: v - mean for t, v in scores.items()}

    truth_c, corrected_c, raw_c = centered(truth), centered(corrected), centered(raw)
    corrected_error = max(abs(corrected_c[t] - truth_c[t]) for t in truth)
    raw_error = max(abs(raw_c[t] - truth_c[t]) for t in truth)
    assert corrected_error < 2.5, corrected_c
    assert raw_error > 2 * corrected_error
    assert stats["judges"]["B"]["bias"] < stats["judges"]["A"]["bias"] < stats["judges"]["C"]["bias"]


def test_bias_model_with_single_judge_is_plain_mean() -> None:
    obs = [Observation("A", "t1", 70), Observation("A", "t2", 50)]
    scores, _ = normalize(obs, "bias")
    assert scores == {"t1": 70, "t2": 50}


def test_zscore_preserves_order_and_scale() -> None:
    rng = random.Random(3)
    truth = {f"t{i}": 40 + 5 * i for i in range(8)}
    obs = []
    for judge, shift, spread in (("J1", 0, 1.0), ("J2", -15, 0.5), ("J3", 10, 1.5)):
        for team, quality in truth.items():
            obs.append(Observation(judge, team, 50 + shift + spread * (quality - 57.5) + rng.uniform(-1, 1)))
    scores, stats = normalize(obs, "zscore")
    ranked = sorted(scores, key=scores.get)
    assert ranked == sorted(truth, key=truth.get)
    assert set(stats["judges"]) == {"J1", "J2", "J3"}
    assert all(0 <= v <= 100 for v in scores.values())


def test_outlier_detection_flags_extreme_judge() -> None:
    obs = [Observation("A", "t1", 70), Observation("B", "t1", 72), Observation("C", "t1", 20), Observation("D", "t1", 71)]
    found = outliers(obs)
    assert [f["judge"] for f in found] == ["C"]
    assert outliers([Observation("A", "t1", 70), Observation("B", "t1", 10)]) == []  # too few judges to call it


@pytest.mark.parametrize("solver", ["cp-sat", "greedy"])
def test_per_team_assignment_constraints(solver: str) -> None:
    teams = [TeamInfo(f"t{i}", {"web" if i % 2 else "ml"}) for i in range(40)]
    judges = [JudgeInfo(f"j{i}", {"web"} if i < 4 else {"ml"}) for i in range(9)]
    conflicts = {("j0", "t0"), ("j0", "t1"), ("j1", "t0"), ("j5", "t7")}
    if solver == "greedy":
        result = _greedy_per_team(teams, judges, 3, conflicts, seed=1)
    else:
        result = solve_per_team(teams, judges, 3, conflicts, seed=1, time_limit=5)
        assert result.method.startswith("cp-sat")
    assert not result.shortfall
    for team, assigned in result.assignments.items():
        assert len(assigned) == 3 and len(set(assigned)) == 3
        for judge in assigned:
            assert (judge, team) not in conflicts
    loads = Counter(j for js in result.assignments.values() for j in js)
    assert max(loads.values()) - min(loads.values()) <= 1, loads
    assert judges_connected(result.assignments)
    if solver == "cp-sat":
        matched = result.stats["expertise_matches"]
        assert matched >= 0.6 * 120, matched  # expertise is strongly preferred


def test_per_team_reports_shortfall_when_impossible() -> None:
    teams = [TeamInfo("t1"), TeamInfo("t2")]
    judges = [JudgeInfo("j1"), JudgeInfo("j2")]
    conflicts = {("j1", "t1")}
    result = solve_per_team(teams, judges, 2, conflicts, seed=3, time_limit=3)
    assert result.shortfall == {"t1": 1}
    assert result.assignments["t1"] == ["j2"]


def test_max_load_is_respected() -> None:
    teams = [TeamInfo(f"t{i}") for i in range(10)]
    judges = [JudgeInfo("j1", max_load=2), JudgeInfo("j2"), JudgeInfo("j3")]
    result = solve_per_team(teams, judges, 1, set(), seed=5, time_limit=3)
    loads = Counter(j for js in result.assignments.values() for j in js)
    assert loads["j1"] <= 2 and sum(loads.values()) == 10


def test_panel_assignment_balances_and_respects_conflicts() -> None:
    teams = [TeamInfo(f"t{i}") for i in range(11)]
    panels = [PanelInfo("p1", ["a", "b"]), PanelInfo("p2", ["c", "d"]), PanelInfo("p3", ["e"])]
    conflicts = {("a", "t0"), ("c", "t0")}
    result = solve_panels(teams, panels, conflicts, seed=2)
    assert result.assignments["t0"] == ["p3"]
    loads = Counter(p for ps in result.assignments.values() for p in ps)
    assert max(loads.values()) - min(loads.values()) <= 1


def test_edge_coloring_never_double_books() -> None:
    rng = random.Random(11)
    judges = [f"j{i}" for i in range(7)]
    teams = [f"t{i}" for i in range(30)]
    edges = sorted({(rng.choice(judges), t) for t in teams for _ in range(3)})
    slots = edge_coloring_schedule(edges)
    assert set(slots) == set(edges)
    by_judge: dict[str, set[int]] = {}
    by_team: dict[str, set[int]] = {}
    for (j, t), slot in slots.items():
        assert slot not in by_judge.setdefault(j, set()), "judge double-booked"
        assert slot not in by_team.setdefault(t, set()), "team double-booked"
        by_judge[j].add(slot)
        by_team[t].add(slot)
    degree = Counter([j for j, _ in edges] + [t for _, t in edges])
    assert max(slots.values()) + 1 == max(degree.values())  # König: exactly Δ slots
