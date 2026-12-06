"""Language-neutral code quality metrics.

Only metrics that apply equally to every language are scored (so a Python team is never penalized
by a linter a JavaScript team does not face): cyclomatic complexity and function length (lizard,
20+ languages), internal duplication (winnowing), comment density and oversized files.
"""

from __future__ import annotations

import statistics
from typing import Any

from app.evaluation.languages import LIZARD_LANGUAGES
from app.evaluation.scoring_util import clamp, curve, shrink
from app.evaluation.snapshot import Snapshot
from app.evaluation.winnow import internal_duplication

LIZARD_MAX_FILE_BYTES = 200_000
LIZARD_MAX_TOTAL_BYTES = 4_000_000


def _lizard_functions(snapshot: Snapshot) -> list[dict[str, Any]]:
    try:
        from lizard import analyze_file  # type: ignore[import-untyped]
    except ImportError:  # pragma: no cover - lizard is a hard dependency
        return []
    functions: list[dict[str, Any]] = []
    budget = LIZARD_MAX_TOTAL_BYTES
    for f in snapshot.code_files:
        if f.is_test or f.language not in LIZARD_LANGUAGES or f.size > LIZARD_MAX_FILE_BYTES:
            continue
        if budget - f.size < 0:
            break
        budget -= f.size
        try:
            info = analyze_file.analyze_source_code(f.path, f.text)
        except Exception:  # noqa: BLE001 - a parser failure must not fail the evaluation
            continue
        for fn in info.function_list:
            functions.append(
                {
                    "path": f.path,
                    "name": fn.name,
                    "line": fn.start_line,
                    "ccn": fn.cyclomatic_complexity,
                    "nloc": fn.nloc,
                    "params": fn.parameter_count,
                }
            )
    return functions


def analyze_quality(snapshot: Snapshot) -> dict[str, Any]:
    code_files = [f for f in snapshot.code_files if not f.is_test]
    code_lines = sum(f.code_lines for f in code_files)
    markup_lines = sum(f.code_lines for f in snapshot.files if f.language in {"HTML", "CSS", "SCSS", "LESS"} and not f.is_generated)
    evidence_lines = code_lines + 0.5 * markup_lines
    if evidence_lines < 30:
        return {
            "score": 0.0,
            "note": "Too little source code to assess.",
            "metrics": {"code_lines": code_lines},
            "components": {},
            "hotspots": [],
        }

    functions = _lizard_functions(snapshot)
    if functions:
        ccns = [fn["ccn"] for fn in functions]
        mean_ccn = statistics.fmean(ccns)
        high_ccn_share = sum(1 for c in ccns if c > 15) / len(ccns)
        long_share = sum(1 for fn in functions if fn["nloc"] > 60) / len(functions)
        complexity = curve(mean_ccn, [(1, 100), (3, 100), (5, 88), (8, 68), (12, 45), (20, 20), (30, 5)])
        complexity *= 1 - min(0.5, high_ccn_share * 2)
        function_size = curve(long_share, [(0, 100), (0.05, 88), (0.15, 62), (0.3, 32), (0.5, 10)])
    else:
        mean_ccn = high_ccn_share = long_share = 0.0
        complexity = function_size = 60.0  # neutral when no analyzable functions (e.g. markup-only)

    dup_ratio, dup_examples = internal_duplication({f.path: f.text for f in code_files if f.size <= LIZARD_MAX_FILE_BYTES})
    duplication = curve(dup_ratio, [(0, 100), (0.05, 92), (0.1, 76), (0.2, 52), (0.35, 26), (0.5, 10)])

    comment_lines = sum(f.comment_lines for f in code_files)
    comment_ratio = comment_lines / code_lines if code_lines else 0.0
    documentation = curve(comment_ratio, [(0, 40), (0.03, 70), (0.08, 100), (0.35, 100), (0.6, 80), (1.2, 55)])

    big_files = [f for f in code_files if f.code_lines > 600]
    big_share = len(big_files) / len(code_files) if code_files else 0.0
    organization = curve(big_share, [(0, 100), (0.1, 75), (0.25, 45), (0.5, 20)])

    components = {
        "complexity": round(complexity, 1),
        "function_size": round(function_size, 1),
        "duplication": round(duplication, 1),
        "documentation": round(documentation, 1),
        "organization": round(organization, 1),
    }
    raw = (
        0.35 * complexity + 0.20 * function_size + 0.25 * duplication + 0.10 * documentation + 0.10 * organization
    )
    confidence = min(1.0, evidence_lines / 300)
    score = clamp(shrink(raw, confidence))
    hotspots = sorted(functions, key=lambda fn: -fn["ccn"])[:8]
    return {
        "score": round(score, 2),
        "raw_score": round(raw, 2),
        "confidence": round(confidence, 2),
        "metrics": {
            "code_lines": code_lines,
            "functions": len(functions),
            "mean_ccn": round(mean_ccn, 2),
            "high_complexity_share": round(high_ccn_share, 3),
            "long_function_share": round(long_share, 3),
            "duplication_ratio": round(dup_ratio, 3),
            "comment_ratio": round(comment_ratio, 3),
            "oversized_files": [f.path for f in big_files[:10]],
        },
        "components": components,
        "hotspots": [
            {"path": h["path"], "line": h["line"], "function": h["name"], "ccn": h["ccn"], "nloc": h["nloc"]}
            for h in hotspots
            if h["ccn"] > 10
        ],
        "duplicates": dup_examples,
    }
