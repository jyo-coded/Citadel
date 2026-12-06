"""Judge score normalization and outlier detection (pure functions).

Observations are (judge, team, score) with scores already on a 0–100 scale.

* none   — mean of the judges' scores per team.
* zscore — each judge's scores are standardized (mean/SD shrunk toward the global values when the
           judge scored few teams), then mapped back to the global scale and averaged per team.
* bias   — additive leniency model s(j,t) = q(t) + b(j) solved by ridge-regularized least squares with
           Σb = 0. Accounts for *which* teams each judge saw, so a judge who happened to get strong
           teams is not mistaken for a lenient one. Requires a connected judge–team graph.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class Observation:
    judge: str
    team: str
    score: float


def normalize(observations: list[Observation], method: str) -> tuple[dict[str, float], dict[str, Any]]:
    if not observations:
        return {}, {}
    if method == "zscore":
        return _zscore(observations)
    if method == "bias":
        return _bias(observations)
    return _plain(observations), {}


def _plain(obs: list[Observation]) -> dict[str, float]:
    by_team: dict[str, list[float]] = defaultdict(list)
    for o in obs:
        by_team[o.team].append(o.score)
    return {t: statistics.fmean(v) for t, v in by_team.items()}


def _zscore(obs: list[Observation], prior: float = 3.0) -> tuple[dict[str, float], dict[str, Any]]:
    scores = [o.score for o in obs]
    g_mean = statistics.fmean(scores)
    g_sd = statistics.pstdev(scores) or 1.0
    by_judge: dict[str, list[float]] = defaultdict(list)
    for o in obs:
        by_judge[o.judge].append(o.score)
    params: dict[str, tuple[float, float]] = {}
    for judge, values in by_judge.items():
        n = len(values)
        mean = statistics.fmean(values)
        var = statistics.pvariance(values) if n > 1 else 0.0
        mean_s = (n * mean + prior * g_mean) / (n + prior)
        sd_s = ((n * var + prior * g_sd**2) / (n + prior)) ** 0.5 or 1.0
        params[judge] = (mean_s, sd_s)
    by_team: dict[str, list[float]] = defaultdict(list)
    for o in obs:
        mean_s, sd_s = params[o.judge]
        by_team[o.team].append(g_mean + g_sd * (o.score - mean_s) / sd_s)
    result = {t: _clip(statistics.fmean(v)) for t, v in by_team.items()}
    stats = {"judges": {j: {"mean": round(m, 2), "sd": round(s, 2), "n": len(by_judge[j])} for j, (m, s) in params.items()}}
    return result, stats


def _bias(obs: list[Observation], ridge: float = 0.5) -> tuple[dict[str, float], dict[str, Any]]:
    teams = sorted({o.team for o in obs})
    judges = sorted({o.judge for o in obs})
    if len(judges) == 1:
        return _plain(obs), {"judges": {judges[0]: {"bias": 0.0, "n": len(obs)}}}
    t_idx = {t: i for i, t in enumerate(teams)}
    j_idx = {j: len(teams) + i for i, j in enumerate(judges)}
    n_vars = len(teams) + len(judges)
    rows = len(obs) + len(judges) + 1
    a = np.zeros((rows, n_vars))
    y = np.zeros(rows)
    for r, o in enumerate(obs):
        a[r, t_idx[o.team]] = 1.0
        a[r, j_idx[o.judge]] = 1.0
        y[r] = o.score
    r = len(obs)
    lam = ridge**0.5
    for j in judges:
        a[r, j_idx[j]] = lam
        r += 1
    a[r, len(teams):] = 10.0  # Σ bias = 0, weighted strongly
    solution, *_ = np.linalg.lstsq(a, y, rcond=None)
    result = {t: _clip(float(solution[t_idx[t]])) for t in teams}
    counts: dict[str, int] = defaultdict(int)
    for o in obs:
        counts[o.judge] += 1
    stats = {"judges": {j: {"bias": round(float(solution[j_idx[j]]), 2), "n": counts[j]} for j in judges}}
    return result, stats


def _clip(value: float) -> float:
    return max(0.0, min(100.0, value))


def outliers(observations: list[Observation], *, min_points: float = 15.0, mad_factor: float = 2.5) -> list[dict[str, Any]]:
    by_team: dict[str, list[Observation]] = defaultdict(list)
    for o in observations:
        by_team[o.team].append(o)
    found = []
    for team, items in by_team.items():
        if len(items) < 3:
            continue
        values = [o.score for o in items]
        med = statistics.median(values)
        mad = statistics.median([abs(v - med) for v in values]) or 1.0
        for o in items:
            deviation = abs(o.score - med)
            if deviation >= min_points and deviation > mad_factor * mad:
                found.append({"team": team, "judge": o.judge, "score": round(o.score, 2), "median": round(med, 2)})
    return found
