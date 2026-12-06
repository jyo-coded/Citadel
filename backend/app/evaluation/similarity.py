"""Cross-team code similarity with boilerplate suppression.

Fingerprints shared by many teams (framework scaffolding, tutorials) or present in organizer
baseline repositories are ignored, so only unusual overlap between specific teams is reported.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from typing import Any

from app.evaluation.winnow import file_fingerprints


@dataclass
class TeamCode:
    team_id: str
    files: dict[str, str]


def team_fingerprints(files: dict[str, str], k: int, w: int) -> dict[int, list[tuple[str, int]]]:
    index: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for path, text in files.items():
        for fp in file_fingerprints(text, k=k, w=w):
            index[fp.hash].append((path, fp.line))
    return index


def compare_teams(
    teams: list[TeamCode],
    baselines: list[dict[str, str]] | None = None,
    *,
    k: int = 20,
    w: int = 10,
    min_shared: int = 40,
    threshold: float = 0.3,
) -> list[dict[str, Any]]:
    per_team = {t.team_id: team_fingerprints(t.files, k, w) for t in teams}
    ignored: set[int] = set()
    for baseline in baselines or []:
        ignored.update(team_fingerprints(baseline, k, w).keys())
    holders: dict[int, list[str]] = defaultdict(list)
    for team_id, fps in per_team.items():
        for h in fps:
            if h not in ignored:
                holders[h].append(team_id)
    common_limit = max(3, int(0.1 * len(teams)))
    pair_shared: Counter[tuple[str, str]] = Counter()
    pair_hashes: dict[tuple[str, str], list[int]] = defaultdict(list)
    for h, owners in holders.items():
        if len(owners) < 2 or len(owners) > common_limit:
            continue
        for a, b in combinations(sorted(owners), 2):
            pair_shared[(a, b)] += 1
            if len(pair_hashes[(a, b)]) < 2000:
                pair_hashes[(a, b)].append(h)

    def usable(team_id: str) -> int:
        return sum(1 for h, owners in holders.items() if team_id in owners and len(owners) <= common_limit)

    sizes = {t: usable(t) for t in per_team}
    results = []
    for (a, b), shared in pair_shared.items():
        smaller = min(sizes[a], sizes[b]) or 1
        containment = shared / smaller
        if shared < min_shared or containment < threshold:
            continue
        file_pairs: Counter[tuple[str, str]] = Counter()
        for h in pair_hashes[(a, b)]:
            pa = per_team[a][h][0][0]
            pb = per_team[b][h][0][0]
            file_pairs[(pa, pb)] += 1
        results.append(
            {
                "team_a": a,
                "team_b": b,
                "shared_fingerprints": shared,
                "containment": round(containment, 3),
                "jaccard": round(shared / (sizes[a] + sizes[b] - shared or 1), 3),
                "file_pairs": [
                    {"file_a": fa, "file_b": fb, "shared": n} for (fa, fb), n in file_pairs.most_common(8)
                ],
            }
        )
    results.sort(key=lambda r: -r["containment"])
    return results
