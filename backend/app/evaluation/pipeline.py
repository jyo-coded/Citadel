"""The evaluation pipeline.

    snapshot ──► deterministic signals (inventory, quality, security, practices, activity)
            └─► sanitize (prompt-injection / Trojan Source) ──► LLM stages:
                  1. understand: summarize the most important files (cached by blob + model + prompt)
                  2. verify features: BM25 retrieval → model verdict → evidence must exist → downgrade if not
                  3. rubric: anchored 0-4 levels, N samples with fixed seeds, median, disagreement surfaced

The function is pure with respect to the database: callers pass the snapshot, inputs, an LLM
backend and a cache, which keeps the pipeline fully testable with a fake model.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import re
import statistics
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from app.evaluation.activity import CommitFact, analyze_activity
from app.evaluation.injection import scan_and_sanitize
from app.evaluation.inventory import find_readme, inventory, required_paths_check, tree_outline
from app.evaluation.llm import LLMBackend, LLMError, ModelInfo, Usage
from app.evaluation.practices import analyze_practices
from app.evaluation.prompts import (
    FEATURE_SCHEMA,
    PROMPT_VERSION,
    SUMMARY_SCHEMA,
    SYSTEM,
    feature_prompt,
    numbered,
    rubric_prompt,
    rubric_schema,
    summary_prompt,
)
from app.evaluation.quality import analyze_quality
from app.evaluation.retrieval import BM25, chunk_text, expand_query, terms
from app.evaluation.security import analyze_security
from app.evaluation.snapshot import Snapshot, SourceFile

PIPELINE_VERSION = "1.0.0"

DEPTH_PROFILES: dict[str, dict[str, int]] = {
    "quick": {"summaries": 6, "rubric_samples": 1, "feature_samples": 1, "chunks_per_feature": 3},
    "standard": {"summaries": 10, "rubric_samples": 3, "feature_samples": 1, "chunks_per_feature": 4},
    "deep": {"summaries": 16, "rubric_samples": 5, "feature_samples": 3, "chunks_per_feature": 5},
}
STATUS_VALUE = {"implemented": 1.0, "partial": 0.5, "missing": 0.0}
STATUS_ORDER = ["missing", "partial", "implemented"]
LLM_METHODS = {"llm", "features"}


@dataclass
class CriterionSpec:
    key: str
    title: str
    description: str
    weight: float
    method: str
    anchors: list[str] = field(default_factory=list)


@dataclass
class FeatureSpec:
    id: str
    title: str
    description: str
    weight: int
    hints: list[str] = field(default_factory=list)


@dataclass
class ProblemSpec:
    code: str
    title: str
    description: str
    evaluator_notes: str | None
    required_paths: list[str]
    expected_stack: list[str]
    features: list[FeatureSpec]


@dataclass
class EvalInput:
    sha: str
    kind: str
    depth: str
    criteria: list[CriterionSpec]
    problem: ProblemSpec | None
    event_has_problems: bool
    commits: list[CommitFact]
    window_start: datetime | None
    window_end: datetime
    team_size: int
    timeline_expected: int
    timeline_filled: int
    num_ctx: int = 8192


@dataclass
class EvalOutput:
    score: float | None
    criteria: dict[str, Any]
    signals: dict[str, Any]
    features: list[dict[str, Any]]
    llm: dict[str, Any]
    flags: list[dict[str, Any]]
    needs_review: bool
    usage: Usage
    model: ModelInfo | None


CacheGet = Callable[[str], Awaitable[dict[str, Any] | None]]
CachePut = Callable[[str, str, dict[str, Any]], Awaitable[None]]


class _CachedLLM:
    """Wraps an LLM backend with a content-addressed cache."""

    def __init__(self, llm: LLMBackend, model: ModelInfo, get: CacheGet | None, put: CachePut | None):
        self.llm, self.model, self.get, self.put = llm, model, get, put
        self.cache_hits = 0

    async def call(self, purpose: str, user: str, schema: dict[str, Any], *, seed: int, temperature: float, num_predict: int) -> dict[str, Any]:
        key = hashlib.sha256(
            json.dumps([self.model.digest, PROMPT_VERSION, purpose, seed, temperature, num_predict, user], ensure_ascii=False).encode()
        ).hexdigest()
        if self.get is not None:
            cached = await self.get(key)
            if cached is not None:
                self.cache_hits += 1
                return cached
        result = await self.llm.chat_json(
            system=SYSTEM, user=user, schema=schema, seed=seed, temperature=temperature, num_predict=num_predict
        )
        if self.put is not None:
            await self.put(key, purpose, result)
        return result


# --------------------------------------------------------------------------------------------
# file selection


_KEY_STEMS = {
    "main", "app", "index", "server", "api", "routes", "router", "views", "view", "controller", "controllers",
    "models", "model", "schema", "schemas", "service", "services", "handler", "handlers", "urls", "store",
    "core", "engine", "bot", "agent", "pipeline", "predict", "train", "game", "contract", "auth",
}
_KEY_DIRS = re.compile(r"(^|/)(src|app|api|routes|controllers|services|handlers|views|pages|screens|components|models|lib|core|server|backend|contracts)(/|$)", re.I)
_CONFIG_NAMES = re.compile(r"(config|settings|setup|webpack|vite\.config|babel|eslint|prettier|tailwind\.config|postcss|jest\.config|tsconfig|next\.config|karma|gulpfile|gruntfile)", re.I)


def select_files(snapshot: Snapshot, sanitized: dict[str, str], query: list[str], limit: int) -> list[SourceFile]:
    candidates = [f for f in snapshot.code_files if not f.is_test and f.code_lines >= 10]
    if not candidates:
        return []
    bm25 = BM25([c for f in candidates for c in chunk_text(f.path, sanitized.get(f.path, f.text), size=80, overlap=0)])
    relevance: dict[str, float] = {}
    for chunk, score in bm25.search(query, k=40, per_file=1) if query else []:
        relevance[chunk.path] = max(relevance.get(chunk.path, 0.0), score)
    top_rel = max(relevance.values(), default=1.0) or 1.0

    def score(f: SourceFile) -> float:
        stem = PurePosixPath(f.path).stem.lower()
        s = math.log1p(f.code_lines)
        if stem in _KEY_STEMS:
            s += 3
        if _KEY_DIRS.search(f.path):
            s += 1.5
        if _CONFIG_NAMES.search(PurePosixPath(f.path).name):
            s -= 3
        s -= 0.4 * max(0, f.path.count("/") - 2)
        s += 3 * relevance.get(f.path, 0.0) / top_rel
        return s

    ranked = sorted(candidates, key=lambda f: (-score(f), f.path))
    chosen: list[SourceFile] = []
    per_dir: dict[str, int] = {}
    for f in ranked:
        directory = f.path.rsplit("/", 1)[0] if "/" in f.path else ""
        if per_dir.get(directory, 0) >= 3:
            continue
        per_dir[directory] = per_dir.get(directory, 0) + 1
        chosen.append(f)
        if len(chosen) >= limit:
            break
    return chosen


def _truncate_middle(text: str, max_chars: int) -> tuple[str, int]:
    """Keep the head (75%) and tail (25%) of long files, returning text and first line number of tail."""
    if len(text) <= max_chars:
        return numbered(text), 0
    lines = text.splitlines()
    head_budget, tail_budget = int(max_chars * 0.75), int(max_chars * 0.25)
    head, used = [], 0
    for line in lines:
        if used + len(line) + 8 > head_budget:
            break
        head.append(line)
        used += len(line) + 8
    tail, used = [], 0
    for line in reversed(lines[len(head):]):
        if used + len(line) + 8 > tail_budget:
            break
        tail.insert(0, line)
        used += len(line) + 8
    tail_start = len(lines) - len(tail) + 1
    body = numbered("\n".join(head)) + f"\n     | … {len(lines) - len(head) - len(tail)} lines omitted …\n" + numbered("\n".join(tail), start=tail_start)
    return body, tail_start


def _clean_path(raw: str) -> str:
    value = raw.strip().strip("`'\"").removeprefix("./").removeprefix("/")
    return re.sub(r"(:\d+(-\d+)?|#L\d+(-L?\d+)?)$", "", value)


# --------------------------------------------------------------------------------------------


async def evaluate(
    snapshot: Snapshot,
    inp: EvalInput,
    llm: LLMBackend | None,
    *,
    cache_get: CacheGet | None = None,
    cache_put: CachePut | None = None,
    progress: Callable[[str], Awaitable[None]] | None = None,
) -> EvalOutput:
    profile = dict(DEPTH_PROFILES.get(inp.depth, DEPTH_PROFILES["standard"]))
    if inp.kind == "checkpoint":
        profile["rubric_samples"] = 1
        profile["feature_samples"] = 1
    flags: list[dict[str, Any]] = []

    async def step(name: str) -> None:
        if progress is not None:
            await progress(name)

    # ---- deterministic signals -----------------------------------------------------------------
    await step("analyzing")
    inv = inventory(snapshot)
    quality, security = await asyncio.gather(
        asyncio.to_thread(analyze_quality, snapshot), asyncio.to_thread(analyze_security, snapshot)
    )
    practices = analyze_practices(snapshot, inv)
    problem = inp.problem
    req = required_paths_check(snapshot, problem.required_paths) if problem else {"present": [], "missing": []}
    if req["missing"]:
        deduction = min(20, 5 * len(req["missing"]))
        practices["score"] = max(0.0, practices["score"] - deduction)
        practices["required_paths_deduction"] = deduction
    activity = analyze_activity(
        inp.commits,
        window_start=inp.window_start,
        window_end=inp.window_end,
        team_size=inp.team_size,
        timeline_slots_expected=inp.timeline_expected,
        timeline_slots_filled=inp.timeline_filled,
    )
    stack_check = None
    if problem and problem.expected_stack:
        have = {s.lower() for s in list(inv["languages"]) + inv["frameworks"]}
        stack_check = {
            "expected": problem.expected_stack,
            "missing": [s for s in problem.expected_stack if s.lower() not in have],
        }

    # ---- sanitize untrusted text ---------------------------------------------------------------
    sanitized: dict[str, str] = {}
    injection_hits = []
    for f in snapshot.files:
        clean, hits = scan_and_sanitize(f.path, f.text, is_code=f.is_code)
        sanitized[f.path] = clean
        injection_hits.extend(hits)
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for hit in injection_hits:
        by_kind.setdefault(hit.kind, []).append({"path": hit.path, "line": hit.line, "text": hit.text})
    if by_kind.get("prompt_injection"):
        flags.append({
            "kind": "prompt_injection",
            "severity": "critical",
            "title": "Instructions aimed at the AI evaluator found in the repository",
            "details": {"examples": by_kind["prompt_injection"][:10], "count": len(by_kind["prompt_injection"])},
        })
    if by_kind.get("trojan_source"):
        flags.append({
            "kind": "trojan_source",
            "severity": "warning",
            "title": "Bidirectional control characters in source code (Trojan Source)",
            "details": {"examples": by_kind["trojan_source"][:10], "count": len(by_kind["trojan_source"])},
        })

    signals: dict[str, Any] = {
        "inventory": inv,
        "quality": quality,
        "security": security,
        "practices": practices,
        "activity": activity,
        "required_paths": req,
        "stack": stack_check,
        "injection": {k: len(v) for k, v in by_kind.items()},
    }

    methods = {c.method for c in inp.criteria}
    llm_criteria = [c for c in inp.criteria if c.method == "llm"]
    feature_specs = problem.features if (problem and "features" in methods) else []
    need_llm = bool(llm_criteria or feature_specs)
    usage = Usage()
    model: ModelInfo | None = None
    llm_out: dict[str, Any] = {"prompt_version": PROMPT_VERSION}
    features_out: list[dict[str, Any]] = []
    needs_review = bool(by_kind.get("prompt_injection"))
    llm_levels: dict[str, dict[str, Any]] = {}

    enough_code = snapshot.code_lines + 0.5 * inv["markup_lines"] >= 30
    if need_llm and enough_code:
        if llm is None:
            raise LLMError("No language model is available on this worker.")
        model = await llm.info()
        before = getattr(llm, "usage", None) or Usage()
        before = Usage(calls=before.calls, tokens_in=before.tokens_in, tokens_out=before.tokens_out, seconds=before.seconds)
        cached = _CachedLLM(llm, model, cache_get, cache_put)
        budget_chars = max(6000, (inp.num_ctx - 1600) * 3)
        ps_text = f"{problem.title} {problem.description}" if problem else ""
        query = terms(ps_text)[:60]

        # 1. understand the code base
        await step("understanding")
        summaries: list[dict[str, Any]] = []
        for f in select_files(snapshot, sanitized, query, profile["summaries"]):
            code, _ = _truncate_middle(sanitized.get(f.path, f.text), min(12000, budget_chars - 1500))
            out = await cached.call(
                "summary", summary_prompt(f.path, f.language, code, f.total_lines), SUMMARY_SCHEMA,
                seed=7, temperature=0.0, num_predict=260,
            )
            summaries.append({
                "path": f.path,
                "purpose": str(out.get("purpose", ""))[:300],
                "key_elements": [str(x)[:80] for x in (out.get("key_elements") or [])][:5],
                "quality_notes": str(out.get("quality_notes", ""))[:200],
            })
        llm_out["summaries"] = summaries

        # 2. verify required features against the code
        if feature_specs:
            await step("verifying features")
            corpus = [
                chunk
                for f in snapshot.code_files
                if not f.is_test
                for chunk in chunk_text(f.path, sanitized.get(f.path, f.text))
            ]
            index = BM25(corpus)
            for spec in feature_specs:
                features_out.append(await _verify_feature(cached, index, spec, problem, profile, sanitized))  # type: ignore[arg-type]

        # 3. anchored rubric levels
        if llm_criteria:
            await step("scoring")
            llm_levels = await _score_rubric(
                cached, snapshot, inv, problem, summaries, features_out, sanitized, llm_criteria, profile, budget_chars
            )
            llm_out["criteria"] = llm_levels
            if any(v["spread"] >= 2 for v in llm_levels.values()):
                needs_review = True
        after = getattr(llm, "usage", None) or Usage()
        usage = Usage(
            calls=after.calls - before.calls,
            tokens_in=after.tokens_in - before.tokens_in,
            tokens_out=after.tokens_out - before.tokens_out,
            seconds=round(after.seconds - before.seconds, 2),
            cache_hits=cached.cache_hits,
        )
        llm_out["model"] = {"name": model.name, "digest": model.digest, "parameters": model.parameter_size, "quantization": model.quantization}
    elif need_llm:
        llm_out["skipped"] = "Too little source code to assess."
        for spec in feature_specs:
            features_out.append({"id": spec.id, "title": spec.title, "weight": spec.weight, "status": "missing", "evidence": [], "reason": "No meaningful source code in the repository.", "samples": []})

    # ---- criterion scores ---------------------------------------------------------------------
    criteria_out: dict[str, Any] = {}
    for c in inp.criteria:
        detail: str | None = None
        crit_review = False
        score: float | None
        if c.method == "features":
            if problem is None:
                score = 0.0 if inp.event_has_problems else None
                detail = "No problem statement selected." if inp.event_has_problems else "Not applicable: the event has no problem statements."
            elif not problem.features:
                score, detail = None, "Not applicable: no required features were defined for this problem statement."
            else:
                total_w = sum(max(1, s.weight) for s in problem.features) or 1
                earned = sum(max(1, f["weight"]) * STATUS_VALUE[f["status"]] for f in features_out)
                score = 100.0 * earned / total_w
                done = sum(1 for f in features_out if f["status"] == "implemented")
                part = sum(1 for f in features_out if f["status"] == "partial")
                detail = f"{done} implemented, {part} partial, {len(features_out) - done - part} missing."
        elif c.method == "llm":
            result = llm_levels.get(c.key)
            if result is None:
                score = 0.0 if not enough_code else None
                detail = "Too little source code to assess." if not enough_code else "Not scored."
            else:
                score = result["level"] * 25.0
                detail = result["justification"]
                crit_review = result["spread"] >= 2
        else:
            block = signals.get({"quality": "quality", "security": "security", "practices": "practices", "activity": "activity"}.get(c.method, ""), {})
            score = float(block.get("score", 0.0)) if block else None
            detail = block.get("note") if block else "Unknown method."
        criteria_out[c.key] = {
            "title": c.title,
            "method": c.method,
            "weight": c.weight,
            "score": None if score is None else round(score, 2),
            "detail": detail,
            "needs_review": crit_review,
        }

    applicable = {k: v for k, v in criteria_out.items() if v["score"] is not None}
    total_weight = sum(v["weight"] for v in applicable.values())
    for key, value in criteria_out.items():
        value["effective_weight"] = round(100 * value["weight"] / total_weight, 2) if key in applicable and total_weight else 0.0
    total = round(sum(v["weight"] * v["score"] for v in applicable.values()) / total_weight, 3) if total_weight else None

    return EvalOutput(
        score=total,
        criteria=criteria_out,
        signals=signals,
        features=features_out,
        llm=llm_out,
        flags=flags,
        needs_review=needs_review,
        usage=usage,
        model=model,
    )


def _hint_stems(spec: FeatureSpec) -> list[str]:
    """Organizer code hints, reduced to prefixes so `schedule` also matches `scheduler`."""
    stems = []
    for hint in spec.hints:
        word = re.sub(r"[^a-z0-9_]", "", hint.lower())
        if len(word) >= 3:
            stems.append(word[: max(4, len(word) - 2)] if len(word) > 5 else word)
    return stems


def _mentions(text: str, stems: list[str]) -> bool:
    lowered = text.lower()
    return any(stem in lowered for stem in stems)


async def _verify_feature(cached: _CachedLLM, index: BM25, spec: FeatureSpec, problem: ProblemSpec, profile: dict[str, int], sanitized: dict[str, str]) -> dict[str, Any]:
    query = expand_query(terms(f"{spec.title} {spec.description}"), spec.hints)
    hits = index.search(query, k=profile["chunks_per_feature"])
    base = {"id": spec.id, "title": spec.title, "weight": spec.weight}
    if not hits:
        return {**base, "status": "missing", "evidence": [], "reason": "No code related to this feature was found.", "samples": []}
    stems = _hint_stems(spec)
    if stems and not any(_mentions(chunk.text, stems) for chunk, _ in hits):
        # Deterministic gate: none of the code the search found mentions the organizer's hint words.
        return {**base, "status": "missing", "evidence": [], "reason": "No code mentions " + ", ".join(spec.hints[:5]) + ".", "samples": []}
    excerpts = "\n\n".join(f"### {c.path} (lines {c.start}-{c.end})\n{numbered(c.text, c.start)}" for c, _ in hits)
    ranges = [(c.path, c.start, c.end) for c, _ in hits]
    samples = []
    for s in range(profile["feature_samples"]):
        out = await cached.call(
            "feature",
            feature_prompt(problem.title, spec.title, spec.description, excerpts),
            FEATURE_SCHEMA,
            seed=101 + 13 * s,
            temperature=0.0 if profile["feature_samples"] == 1 else 0.3,
            num_predict=320,
        )
        status = out.get("status") if out.get("status") in STATUS_VALUE else "missing"
        evidence = []
        for item in (out.get("evidence") or [])[:3]:
            if not isinstance(item, dict):
                continue
            path = _clean_path(str(item.get("path", "")))
            try:
                start, end = int(item.get("start_line", 0)), int(item.get("end_line", 0))
            except (TypeError, ValueError):
                continue
            if end < start:
                start, end = end, start
            verified = any(p == path and not (end < a or start > b) for p, a, b in ranges)
            if verified and stems:
                # The cited lines themselves must touch the feature's vocabulary, not just exist.
                lines = sanitized.get(path, "").splitlines()[max(0, start - 1) : end]
                verified = _mentions("\n".join(lines), stems)
            evidence.append({"path": path, "start_line": start, "end_line": end, "verified": verified})
        verified_any = any(e["verified"] for e in evidence)
        downgraded = False
        if not verified_any and status != "missing":
            status = "partial" if status == "implemented" else "missing"
            downgraded = True
        samples.append({"status": status, "evidence": evidence, "reason": str(out.get("reason", ""))[:300], "downgraded": downgraded})
    ordinals = sorted(STATUS_ORDER.index(s["status"]) for s in samples)
    final = STATUS_ORDER[ordinals[(len(ordinals) - 1) // 2]]
    chosen = next((s for s in samples if s["status"] == final), samples[0])
    return {
        **base,
        "status": final,
        "evidence": [e for e in chosen["evidence"] if e["verified"]],
        "reason": chosen["reason"] + (" (evidence could not be verified, so the verdict was lowered)" if chosen["downgraded"] else ""),
        "samples": [s["status"] for s in samples],
    }


async def _score_rubric(
    cached: _CachedLLM,
    snapshot: Snapshot,
    inv: dict[str, Any],
    problem: ProblemSpec | None,
    summaries: list[dict[str, Any]],
    features: list[dict[str, Any]],
    sanitized: dict[str, str],
    criteria: list[CriterionSpec],
    profile: dict[str, int],
    budget_chars: int,
) -> dict[str, dict[str, Any]]:
    if problem:
        ps_block = f"Problem statement {problem.code}: {problem.title}\n{problem.description[:1500]}"
        if problem.evaluator_notes:
            ps_block += f"\nWhat organizers expect from a strong solution: {problem.evaluator_notes[:800]}"
    else:
        ps_block = "The team did not select a problem statement. Judge the solution against its own stated goal."
    langs = ", ".join(f"{k} ({v} lines)" for k, v in list(inv["languages"].items())[:6]) or "none detected"
    overview = (
        f"- Languages: {langs}\n- Frameworks: {', '.join(inv['frameworks']) or 'none detected'}\n"
        f"- Size: {inv['code_lines']} lines of code in {inv['code_files']} files; {inv['test_files']} test files\n"
        f"- Structure:\n" + "\n".join("  " + line for line in tree_outline(snapshot, 45))
    )
    if features:
        features_block = "\n".join(
            f"- [{f['status']}] {f['title']}" + (f" — {f['evidence'][0]['path']}" if f.get("evidence") else "") for f in features
        )
    else:
        features_block = "(no required features defined)"
    readme_path = find_readme(snapshot)
    readme = sanitized.get(readme_path, "")[:1500] if readme_path else ""
    keys = [c.key for c in criteria]
    criteria_spec = [{"key": c.key, "title": c.title, "description": c.description, "anchors": c.anchors[:5]} for c in criteria]
    valid_paths = {p.lower() for p in snapshot.tree_paths}

    samples: list[dict[str, Any]] = []
    for s in range(profile["rubric_samples"]):
        seed = 211 + 17 * s
        order = list(summaries)
        random.Random(seed).shuffle(order)
        summary_lines = [f"- {x['path']}: {x['purpose']}" + (f" ({'; '.join(x['key_elements'][:4])})" if x["key_elements"] else "") for x in order]
        while True:
            prompt = rubric_prompt(
                ps_block=ps_block,
                overview_block=overview,
                summaries_block="\n".join(summary_lines) or "(no summaries)",
                features_block=features_block,
                readme_excerpt=readme,
                criteria=criteria_spec,
            )
            if len(prompt) <= budget_chars or not summary_lines:
                break
            summary_lines.pop()
        out = await cached.call(
            "rubric",
            prompt,
            rubric_schema(keys),
            seed=seed,
            temperature=0.0 if profile["rubric_samples"] == 1 else 0.35,
            num_predict=180 * len(keys) + 120,
        )
        parsed: dict[str, Any] = {}
        for key in keys:
            item = out.get(key) or {}
            try:
                level = int(item.get("level", 0))
            except (TypeError, ValueError):
                level = 0
            level = max(0, min(4, level))
            cited = [_clean_path(str(p)) for p in (item.get("evidence") or [])][:3]
            valid = [p for p in cited if p.lower() in valid_paths]
            capped = False
            if not valid and level > 2:
                level, capped = 2, True
            parsed[key] = {"level": level, "justification": str(item.get("justification", ""))[:400], "evidence": valid, "capped": capped}
        samples.append(parsed)

    results: dict[str, dict[str, Any]] = {}
    for key in keys:
        levels = [sample[key]["level"] for sample in samples]
        ordered = sorted(levels)
        median = ordered[(len(ordered) - 1) // 2]  # lower median: conservative on ties
        representative = next(sample[key] for sample in samples if sample[key]["level"] == median)
        results[key] = {
            "level": median,
            "samples": levels,
            "spread": max(levels) - min(levels),
            "mean": round(statistics.fmean(levels), 2),
            "justification": representative["justification"],
            "evidence": representative["evidence"],
            "capped": any(sample[key]["capped"] for sample in samples),
        }
    return results
