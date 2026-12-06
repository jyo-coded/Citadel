"""Judge assignment and scheduling (pure functions, no database access).

* per-team mode: every team gets exactly k judges (or as many as constraints allow), no conflicts of
  interest, balanced judge load, expertise matched to the team's track, randomized tie-breaks so the
  judge–team graph stays connected (needed for leniency correction). Solved with OR-Tools CP-SAT;
  a greedy algorithm is the fallback.
* panel mode: every team meets exactly one panel; panel loads balanced; conflicts at panel level.
* schedules: panels get sequential slots; individual assignments are scheduled with bipartite edge
  colouring (König's theorem), which needs exactly Δ slots and never double-books a judge or a team.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any


@dataclass
class TeamInfo:
    id: str
    tags: set[str] = field(default_factory=set)


@dataclass
class JudgeInfo:
    id: str
    expertise: set[str] = field(default_factory=set)
    max_load: int | None = None


@dataclass
class PanelInfo:
    id: str
    judges: list[str]


@dataclass
class AssignmentResult:
    assignments: dict[str, list[str]]  # team -> judges (per_team) or [panel_id] (panel mode)
    shortfall: dict[str, int]
    method: str
    stats: dict[str, Any]


def _match(judge: JudgeInfo, team: TeamInfo) -> int:
    return 1 if judge.expertise & team.tags else 0


def solve_per_team(
    teams: list[TeamInfo],
    judges: list[JudgeInfo],
    k: int,
    conflicts: set[tuple[str, str]],
    *,
    seed: int = 7,
    time_limit: float = 10.0,
) -> AssignmentResult:
    if not teams or not judges or k <= 0:
        return AssignmentResult({t.id: [] for t in teams}, {t.id: k for t in teams}, "empty", {})
    k = min(k, len(judges))
    try:
        result = _cp_sat_per_team(teams, judges, k, conflicts, seed=seed, time_limit=time_limit)
        if result is not None:
            return result
    except ImportError:
        pass
    return _greedy_per_team(teams, judges, k, conflicts, seed=seed)


def _cp_sat_per_team(
    teams: list[TeamInfo], judges: list[JudgeInfo], k: int, conflicts: set[tuple[str, str]], *, seed: int, time_limit: float
) -> AssignmentResult | None:
    from ortools.sat.python import cp_model

    rng = random.Random(seed)
    model = cp_model.CpModel()
    n_t, n_j = len(teams), len(judges)
    ideal_cap = math.ceil(n_t * k / n_j)
    x: dict[tuple[int, int], Any] = {}
    for j, judge in enumerate(judges):
        for t, team in enumerate(teams):
            if (judge.id, team.id) not in conflicts:
                x[j, t] = model.new_bool_var(f"x_{j}_{t}")
    short = []
    for t in range(n_t):
        vars_t = [x[j, t] for j in range(n_j) if (j, t) in x]
        s = model.new_int_var(0, k, f"short_{t}")
        model.add(sum(vars_t) + s == k)
        short.append(s)
    loads = []
    for j, judge in enumerate(judges):
        cap = min(judge.max_load, n_t) if judge.max_load else n_t
        load = model.new_int_var(0, cap, f"load_{j}")
        model.add(load == sum(x[j, t] for t in range(n_t) if (j, t) in x))
        loads.append(load)
    max_load = model.new_int_var(0, n_t, "max_load")
    min_load = model.new_int_var(0, n_t, "min_load")
    model.add_max_equality(max_load, loads)
    model.add_min_equality(min_load, loads)
    over = model.new_int_var(0, n_t, "over")
    model.add(over >= max_load - ideal_cap)

    reward = []
    for (j, t), var in x.items():
        weight = 40 * _match(judges[j], teams[t]) + rng.randint(0, 9)
        if weight:
            reward.append(weight * var)
    model.maximize(sum(reward) - 10_000 * sum(short) - 400 * (max_load - min_load) - 2_000 * over)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.random_seed = seed
    solver.parameters.num_workers = 8
    status = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    assignments: dict[str, list[str]] = {team.id: [] for team in teams}
    for (j, t), var in x.items():
        if solver.value(var):
            assignments[teams[t].id].append(judges[j].id)
    shortfall = {team.id: k - len(assignments[team.id]) for team in teams if len(assignments[team.id]) < k}
    return AssignmentResult(
        assignments,
        shortfall,
        "cp-sat" + ("-optimal" if status == cp_model.OPTIMAL else ""),
        _stats(assignments, judges, teams),
    )


def _greedy_per_team(
    teams: list[TeamInfo], judges: list[JudgeInfo], k: int, conflicts: set[tuple[str, str]], *, seed: int
) -> AssignmentResult:
    rng = random.Random(seed)
    load: dict[str, int] = {j.id: 0 for j in judges}
    order = list(teams)
    rng.shuffle(order)
    # Teams with the fewest eligible judges go first.
    order.sort(key=lambda t: sum(1 for j in judges if (j.id, t.id) not in conflicts))
    assignments: dict[str, list[str]] = {t.id: [] for t in teams}
    shortfall: dict[str, int] = {}
    for team in order:
        eligible = [
            j for j in judges
            if (j.id, team.id) not in conflicts and (j.max_load is None or load[j.id] < j.max_load)
        ]
        eligible.sort(key=lambda j: (load[j.id], -_match(j, team), rng.random()))
        chosen = eligible[:k]
        for j in chosen:
            load[j.id] += 1
        assignments[team.id] = [j.id for j in chosen]
        if len(chosen) < k:
            shortfall[team.id] = k - len(chosen)
    return AssignmentResult(assignments, shortfall, "greedy", _stats(assignments, judges, teams))


def solve_panels(
    teams: list[TeamInfo],
    panels: list[PanelInfo],
    conflicts: set[tuple[str, str]],
    judge_expertise: dict[str, set[str]] | None = None,
    *,
    seed: int = 7,
) -> AssignmentResult:
    rng = random.Random(seed)
    if not panels:
        return AssignmentResult({t.id: [] for t in teams}, {t.id: 1 for t in teams}, "empty", {})
    expertise = judge_expertise or {}
    panel_tags = {p.id: set().union(*(expertise.get(j, set()) for j in p.judges)) if p.judges else set() for p in panels}
    load = {p.id: 0 for p in panels}
    order = list(teams)
    rng.shuffle(order)
    allowed = {
        t.id: [p for p in panels if not any((j, t.id) in conflicts for j in p.judges)] for t in teams
    }
    order.sort(key=lambda t: len(allowed[t.id]))
    assignments: dict[str, list[str]] = {}
    shortfall: dict[str, int] = {}
    for team in order:
        options = allowed[team.id]
        if not options:
            assignments[team.id] = []
            shortfall[team.id] = 1
            continue
        options = sorted(options, key=lambda p: (load[p.id], -(1 if panel_tags[p.id] & team.tags else 0), rng.random()))
        chosen = options[0]
        load[chosen.id] += 1
        assignments[team.id] = [chosen.id]
    loads = list(load.values())
    return AssignmentResult(assignments, shortfall, "balanced-panels", {"panel_loads": load, "spread": max(loads) - min(loads)})


def _stats(assignments: dict[str, list[str]], judges: list[JudgeInfo], teams: list[TeamInfo]) -> dict[str, Any]:
    load: dict[str, int] = {j.id: 0 for j in judges}
    for judge_ids in assignments.values():
        for j in judge_ids:
            load[j] += 1
    loads = list(load.values()) or [0]
    expertise = {j.id: j.expertise for j in judges}
    tags = {t.id: t.tags for t in teams}
    matched = sum(1 for t, js in assignments.items() for j in js if expertise.get(j, set()) & tags.get(t, set()))
    total = sum(len(js) for js in assignments.values())
    return {
        "judge_loads": load,
        "min_load": min(loads),
        "max_load": max(loads),
        "expertise_matches": matched,
        "assignments": total,
        "connected": judges_connected(assignments),
    }


def judges_connected(assignments: dict[str, list[str]]) -> bool:
    """Whether every judge is linked to every other through shared teams (union-find)."""
    parent: dict[str, str] = {}

    def find(a: str) -> str:
        while parent.setdefault(a, a) != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    judges: set[str] = set()
    for js in assignments.values():
        judges.update(js)
        for a, b in zip(js, js[1:], strict=False):
            parent[find(a)] = find(b)
    roots = {find(j) for j in judges}
    return len(roots) <= 1


def edge_coloring_schedule(edges: list[tuple[str, str]]) -> dict[tuple[str, str], int]:
    """Assign each (judge, team) meeting a slot so nobody is double-booked, using Δ slots.

    Classic bipartite edge colouring: for edge (u, v) pick colour a free at u and b free at v; if a is
    not free at v, swap colours a/b along the alternating path starting at v (it cannot reach u in a
    bipartite graph), after which a is free at both ends.
    """
    color_at: dict[tuple[str, str], dict[int, str]] = defaultdict(dict)  # node -> color -> neighbour
    degree: dict[tuple[str, str], int] = defaultdict(int)
    for judge, team in edges:
        degree[("j", judge)] += 1
        degree[("t", team)] += 1
    delta = max(degree.values(), default=0)
    result: dict[tuple[str, str], int] = {}

    def free(node: tuple[str, str]) -> int:
        used = color_at[node]
        return next(c for c in range(delta) if c not in used)

    for judge, team in edges:
        u, v = ("j", judge), ("t", team)
        a = free(u)
        b = free(v)
        if a in color_at[v]:
            # Walk the a/b alternating path from v and swap its colours.
            path_nodes = [v]
            node, color = v, a
            while color in color_at[node]:
                nxt = color_at[node][color]
                path_nodes.append(nxt)
                node = nxt
                color = b if color == a else a
            # Collect edges along the path, then recolour.
            edges_on_path = []
            for i in range(len(path_nodes) - 1):
                n1, n2 = path_nodes[i], path_nodes[i + 1]
                c = next(cc for cc, nb in color_at[n1].items() if nb == n2)
                edges_on_path.append((n1, n2, c))
            for n1, n2, c in edges_on_path:
                del color_at[n1][c]
                del color_at[n2][c]
            for n1, n2, c in edges_on_path:
                nc = b if c == a else a
                color_at[n1][nc] = n2
                color_at[n2][nc] = n1
        color_at[u][a] = v
        color_at[v][a] = u
    for node, colors in color_at.items():
        if node[0] == "j":
            for c, other in colors.items():
                result[(node[1], other[1])] = c
    return result
