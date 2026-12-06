"""Repository inventory: languages, frameworks, structure and project hygiene facts."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import PurePosixPath
from typing import Any

from app.evaluation.languages import MARKUP_LANGUAGES
from app.evaluation.snapshot import Snapshot

FRAMEWORK_MARKERS: dict[str, list[tuple[str, str]]] = {
    "package.json": [
        ("react", "React"), ("next", "Next.js"), ("vue", "Vue"), ("nuxt", "Nuxt"), ("@angular/core", "Angular"),
        ("svelte", "Svelte"), ("@sveltejs/kit", "SvelteKit"), ("express", "Express"), ("@nestjs/core", "NestJS"),
        ("fastify", "Fastify"), ("koa", "Koa"), ("electron", "Electron"), ("react-native", "React Native"),
        ("expo", "Expo"), ("socket.io", "Socket.IO"), ("mongoose", "Mongoose"), ("prisma", "Prisma"),
        ("sequelize", "Sequelize"), ("typeorm", "TypeORM"), ("firebase", "Firebase"), ("@supabase/supabase-js", "Supabase"),
        ("three", "Three.js"), ("tailwindcss", "Tailwind CSS"), ("vite", "Vite"), ("jest", "Jest"),
        ("vitest", "Vitest"), ("mocha", "Mocha"), ("cypress", "Cypress"), ("@playwright/test", "Playwright"),
        ("ethers", "ethers.js"), ("web3", "web3.js"), ("hardhat", "Hardhat"), ("langchain", "LangChain"),
        ("openai", "OpenAI SDK"), ("@google/generative-ai", "Gemini SDK"), ("tensorflow", "TensorFlow.js"),
    ],
    "python": [
        ("django", "Django"), ("flask", "Flask"), ("fastapi", "FastAPI"), ("streamlit", "Streamlit"),
        ("gradio", "Gradio"), ("torch", "PyTorch"), ("tensorflow", "TensorFlow"), ("keras", "Keras"),
        ("scikit-learn", "scikit-learn"), ("sklearn", "scikit-learn"), ("pandas", "pandas"), ("numpy", "NumPy"),
        ("langchain", "LangChain"), ("llama-index", "LlamaIndex"), ("openai", "OpenAI SDK"), ("transformers", "Transformers"),
        ("opencv", "OpenCV"), ("sqlalchemy", "SQLAlchemy"), ("pytest", "pytest"), ("celery", "Celery"),
        ("selenium", "Selenium"), ("scrapy", "Scrapy"), ("pygame", "Pygame"), ("web3", "web3.py"),
    ],
    "pom.xml": [("spring-boot", "Spring Boot"), ("junit", "JUnit"), ("hibernate", "Hibernate")],
    "build.gradle": [("spring-boot", "Spring Boot"), ("junit", "JUnit"), ("com.android", "Android")],
    "go.mod": [("gin-gonic", "Gin"), ("labstack/echo", "Echo"), ("gofiber", "Fiber"), ("gorm", "GORM")],
    "cargo.toml": [("actix", "Actix"), ("axum", "Axum"), ("rocket", "Rocket"), ("tokio", "Tokio"), ("bevy", "Bevy")],
    "composer.json": [("laravel", "Laravel"), ("symfony", "Symfony")],
    "gemfile": [("rails", "Rails"), ("sinatra", "Sinatra"), ("rspec", "RSpec")],
    "pubspec.yaml": [("flutter", "Flutter"), ("firebase", "Firebase")],
}
MANIFESTS = {
    "package.json", "requirements.txt", "pyproject.toml", "setup.py", "pipfile", "environment.yml", "pom.xml",
    "build.gradle", "build.gradle.kts", "go.mod", "cargo.toml", "composer.json", "gemfile", "pubspec.yaml",
    "mix.exs", "deno.json", "project.clj", "package.swift", "cmakelists.txt", "makefile",
}
CI_PATTERNS = re.compile(r"^(\.github/workflows/.+\.ya?ml|\.gitlab-ci\.yml|\.circleci/config\.yml|azure-pipelines\.yml|jenkinsfile|\.travis\.yml|bitbucket-pipelines\.yml)$", re.I)
DEPLOY_PATTERNS = re.compile(r"(^|/)(dockerfile[^/]*|docker-compose\.ya?ml|compose\.ya?ml|vercel\.json|netlify\.toml|procfile|app\.yaml|render\.yaml|fly\.toml|railway\.json|k8s/.+|helm/.+|serverless\.ya?ml)$", re.I)


def find_readme(snapshot: Snapshot) -> str | None:
    candidates = [p for p in snapshot.tree_paths if PurePosixPath(p).name.lower() in {"readme.md", "readme", "readme.rst", "readme.txt", "readme.markdown"}]
    if not candidates:
        return None
    return min(candidates, key=lambda p: (p.count("/"), len(p)))


def inventory(snapshot: Snapshot) -> dict[str, Any]:
    languages: Counter[str] = Counter()
    markup_lines = 0
    test_files = test_lines = 0
    for f in snapshot.files:
        if f.is_generated:
            continue
        if f.is_code:
            languages[f.language or "Other"] += f.code_lines
            if f.is_test:
                test_files += 1
                test_lines += f.code_lines
        elif f.language in MARKUP_LANGUAGES:
            markup_lines += f.code_lines
            languages[f.language] += f.code_lines

    lowered = {p.lower(): p for p in snapshot.tree_paths}
    names = {PurePosixPath(p).name.lower() for p in snapshot.tree_paths}
    manifests = sorted({PurePosixPath(p).name for p in snapshot.tree_paths if PurePosixPath(p).name.lower() in MANIFESTS})

    frameworks: set[str] = set()
    by_path = snapshot.by_path()
    for f in snapshot.files:
        name = f.name.lower()
        text = f.text.lower()
        if name == "package.json":
            try:
                data = json.loads(f.text)
                deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
                dep_names = {d.lower() for d in deps}
            except (ValueError, AttributeError):
                dep_names = set()
            for marker, label in FRAMEWORK_MARKERS["package.json"]:
                if marker in dep_names:
                    frameworks.add(label)
        elif name in {"requirements.txt", "pyproject.toml", "pipfile", "setup.py", "environment.yml"}:
            for marker, label in FRAMEWORK_MARKERS["python"]:
                if re.search(rf"(^|[\s\"'=\[,]){re.escape(marker)}([\s\"'=<>~!\[\],;]|$)", text, re.M):
                    frameworks.add(label)
        else:
            for manifest in ("pom.xml", "build.gradle", "go.mod", "cargo.toml", "composer.json", "gemfile", "pubspec.yaml"):
                if name == manifest or (manifest == "build.gradle" and name == "build.gradle.kts"):
                    for marker, label in FRAMEWORK_MARKERS[manifest]:
                        if marker in text:
                            frameworks.add(label)

    readme_path = find_readme(snapshot)
    readme_text = by_path[readme_path].text if readme_path and readme_path in by_path else ""
    top_dirs: Counter[str] = Counter()
    for p in snapshot.tree_paths:
        if "/" in p:
            top_dirs[p.split("/", 1)[0]] += 1

    code_lines = sum(languages[lang] for lang in languages if lang not in MARKUP_LANGUAGES)
    return {
        "languages": dict(languages.most_common()),
        "primary_language": next((lang for lang, _ in languages.most_common() if lang not in MARKUP_LANGUAGES), None),
        "code_lines": code_lines,
        "markup_lines": markup_lines,
        "files_total": len(snapshot.tree_paths),
        "files_analyzed": len(snapshot.files),
        "code_files": len(snapshot.code_files),
        "test_files": test_files,
        "test_lines": test_lines,
        "frameworks": sorted(frameworks),
        "manifests": manifests,
        "readme_path": readme_path,
        "readme_chars": len(readme_text),
        "has_license": any(n.startswith(("license", "licence", "copying")) for n in names),
        "has_gitignore": ".gitignore" in lowered,
        "has_ci": any(CI_PATTERNS.match(p) for p in snapshot.tree_paths),
        "has_deploy_config": any(DEPLOY_PATTERNS.search(p) for p in snapshot.tree_paths),
        "has_env_example": any(
            n.startswith(".env") and any(h in n for h in ("example", "sample", "template")) for n in names
        ),
        "top_dirs": dict(top_dirs.most_common(12)),
        "committed_vendor_dirs": snapshot.committed_vendor_dirs,
        "sensitive_files": snapshot.sensitive_files[:20],
        "submodules": snapshot.submodules[:10],
        "skipped": dict(snapshot.skipped),
        "truncated": snapshot.truncated,
    }


def tree_outline(snapshot: Snapshot, limit: int = 70) -> list[str]:
    """Compact outline of the repository for the LLM: directories (depth ≤ 2) and notable files."""
    dirs: Counter[str] = Counter()
    for f in snapshot.files:
        parts = f.path.split("/")
        if len(parts) > 1:
            dirs["/".join(parts[: min(2, len(parts) - 1)]) + "/"] += 1
    lines = [f"{d} ({n} files)" for d, n in sorted(dirs.items())[: limit // 2]]
    root_files = sorted(f.path for f in snapshot.files if "/" not in f.path)
    lines.extend(root_files[: limit - len(lines)])
    return lines[:limit]


def required_paths_check(snapshot: Snapshot, patterns: list[str]) -> dict[str, Any]:
    present, missing = [], []
    for pattern in patterns:
        pat = pattern.strip()
        if not pat:
            continue
        if any(PurePosixPath(p).match(pat) or p.lower() == pat.lower() for p in snapshot.tree_paths):
            present.append(pat)
        else:
            missing.append(pat)
    return {"present": present, "missing": missing}
