"""Engineering practices checklist (deterministic, explainable point system)."""

from __future__ import annotations

import re
from typing import Any

from app.evaluation.scoring_util import clamp
from app.evaluation.snapshot import Snapshot

_SECTION_PATTERNS = {
    "setup": re.compile(r"^#{1,4}\s*.*(install|setup|set up|getting started|run(ning)?|quick ?start|usage|how to)", re.I | re.M),
    "features": re.compile(r"^#{1,4}\s*.*(feature|what it does|overview|about|solution)", re.I | re.M),
    "stack": re.compile(r"^#{1,4}\s*.*(tech|stack|built with|architecture|tools)", re.I | re.M),
    "demo": re.compile(r"(demo|screenshot|video|youtube\.com|youtu\.be|loom\.com|drive\.google|\.gif|\.png|\.jpg|vercel\.app|netlify\.app|onrender\.com|herokuapp\.com)", re.I),
}


def analyze_practices(snapshot: Snapshot, inventory: dict[str, Any]) -> dict[str, Any]:
    checklist: list[dict[str, Any]] = []

    def item(key: str, label: str, earned: float, possible: float, detail: str = "") -> None:
        checklist.append({"key": key, "label": label, "earned": round(earned, 1), "possible": possible, "detail": detail})

    readme_path = inventory.get("readme_path")
    readme = next((f.text for f in snapshot.files if f.path == readme_path), "") if readme_path else ""
    readme_len = len(readme.strip())
    item("readme", "README present", 10 if readme_path else 0, 10, readme_path or "No README found")
    item("readme_substance", "README explains the project (300+ characters)", 5 if readme_len >= 300 else 0, 5, f"{readme_len} characters")
    for key, label, points in (
        ("setup", "Setup / run instructions", 10),
        ("features", "Features or overview section", 5),
        ("stack", "Tech stack or architecture", 5),
        ("demo", "Demo link or screenshots", 5),
    ):
        hit = bool(readme and _SECTION_PATTERNS[key].search(readme))
        item(f"readme_{key}", label, points if hit else 0, points)

    vendor = inventory.get("committed_vendor_dirs") or []
    gitignore_points = 10.0 if inventory.get("has_gitignore") else 0.0
    if vendor:
        gitignore_points = max(0.0, gitignore_points - 6)
    item(
        "gitignore",
        ".gitignore present and no dependencies/build output committed",
        gitignore_points,
        10,
        ("Committed: " + ", ".join(vendor)) if vendor else "",
    )

    test_files = inventory.get("test_files", 0)
    code_lines = max(1, inventory.get("code_lines", 0))
    test_ratio = inventory.get("test_lines", 0) / code_lines
    tests_points = (10 if test_files else 0) + (5 if test_ratio >= 0.05 else 0)
    item("tests", "Automated tests", tests_points, 15, f"{test_files} test files, {test_ratio:.0%} of code")

    manifests = inventory.get("manifests") or []
    pinned = _has_pinned_dependencies(snapshot)
    item(
        "dependencies",
        "Dependency manifest with pinned versions",
        (5 if manifests else 0) + (5 if pinned else 0),
        10,
        ", ".join(manifests) or "No dependency manifest",
    )

    sensitive = [p for p in inventory.get("sensitive_files") or [] if p.rsplit("/", 1)[-1].lower().startswith(".env")]
    env_points = (5 if inventory.get("has_env_example") else 0) + (5 if not sensitive else 0)
    item("environment", "Environment template and no committed .env", env_points, 10, ", ".join(sensitive))

    item("deployability", "CI or deployment configuration", 10 if (inventory.get("has_ci") or inventory.get("has_deploy_config")) else 0, 10)

    code_files = snapshot.code_files
    root_code = sum(1 for f in code_files if "/" not in f.path)
    organized = len(code_files) <= 6 or root_code / max(1, len(code_files)) <= 0.5
    item("structure", "Source organized into directories", 5 if organized else 0, 5, f"{root_code} of {len(code_files)} code files at the root")

    earned = sum(i["earned"] for i in checklist)
    possible = sum(i["possible"] for i in checklist)
    score = clamp(100 * earned / possible) if possible else 0.0
    if snapshot.code_lines < 30:
        score = min(score, 20.0)
    return {"score": round(score, 2), "checklist": checklist}


_PINNED = re.compile(r"(==|~=|\^|~|>=|<=|\d+\.\d+)")


def _has_pinned_dependencies(snapshot: Snapshot) -> bool:
    for f in snapshot.files:
        name = f.name.lower()
        if name in {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "cargo.lock", "go.sum", "composer.lock", "gemfile.lock"}:
            return True
        if name == "requirements.txt":
            lines = [ln for ln in f.text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            if lines and sum(1 for ln in lines if _PINNED.search(ln)) / len(lines) >= 0.6:
                return True
        if name in {"package.json", "pyproject.toml", "go.mod", "cargo.toml", "pom.xml", "build.gradle", "composer.json", "pubspec.yaml"}:
            if _PINNED.search(f.text):
                return True
    # Lock files are excluded from analysis but still visible in the tree.
    return any(p.rsplit("/", 1)[-1].lower() in {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "cargo.lock", "go.sum", "composer.lock", "gemfile.lock", "pipfile.lock"} for p in snapshot.tree_paths)
