"""Read a repository at a commit into memory, without a working tree."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from app.config import get_settings
from app.evaluation.languages import (
    CODE_LANGUAGES,
    DOC_LANGUAGES,
    GENERATED_MARKERS,
    MARKUP_LANGUAGES,
    VENDORED_DIRS,
    comment_syntax,
    is_excluded_path,
    is_test_path,
    language_for,
)
from app.services import gitops

SENSITIVE_NAMES = {
    ".env", ".env.local", ".env.production", ".env.development", ".env.prod", ".env.dev", "credentials.json",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc", ".htpasswd", "secrets.json",
    "service-account.json", "serviceaccountkey.json", "firebase-adminsdk.json", "google-services.json",
    "keystore.jks", "wp-config.php",
}
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".ppk", ".ovpn", ".kdbx")
ENV_TEMPLATE_HINTS = ("example", "sample", "template", "dist", "defaults")


@dataclass
class SourceFile:
    path: str
    language: str | None
    blob: str
    size: int
    text: str
    is_code: bool
    is_test: bool
    is_doc: bool
    is_generated: bool
    total_lines: int = 0
    code_lines: int = 0
    comment_lines: int = 0
    blank_lines: int = 0

    @property
    def name(self) -> str:
        return PurePosixPath(self.path).name


@dataclass
class Snapshot:
    sha: str
    files: list[SourceFile]
    tree_paths: list[str]
    skipped: Counter[str] = field(default_factory=Counter)
    committed_vendor_dirs: list[str] = field(default_factory=list)
    sensitive_files: list[str] = field(default_factory=list)
    submodules: list[str] = field(default_factory=list)
    truncated: bool = False

    @property
    def code_files(self) -> list[SourceFile]:
        return [f for f in self.files if f.is_code and not f.is_generated]

    @property
    def code_lines(self) -> int:
        return sum(f.code_lines for f in self.code_files)

    def by_path(self) -> dict[str, SourceFile]:
        return {f.path: f for f in self.files}


def count_lines(text: str, language: str | None) -> tuple[int, int, int, int]:
    """Return (total, code, comment, blank) line counts."""
    lines = text.splitlines()
    if language is None or language in DOC_LANGUAGES:
        blank = sum(1 for line in lines if not line.strip())
        return len(lines), 0, 0, blank
    prefixes, blocks = comment_syntax(language)
    code = comment = blank = 0
    in_block: str | None = None
    for raw in lines:
        line = raw.strip()
        if not line:
            blank += 1
            continue
        if in_block is not None:
            comment += 1
            if in_block in line:
                in_block = None
            continue
        if prefixes and line.startswith(prefixes):
            comment += 1
            continue
        started = False
        for start, end in blocks:
            if line.startswith(start):
                comment += 1
                rest = line[len(start) :]
                if end not in rest:
                    in_block = end
                started = True
                break
        if not started:
            code += 1
    return len(lines), code, comment, blank


def _notebook_to_source(raw: str) -> str:
    try:
        notebook = json.loads(raw)
    except ValueError:
        return ""
    cells = notebook.get("cells", []) if isinstance(notebook, dict) else []
    chunks = []
    for cell in cells:
        if isinstance(cell, dict) and cell.get("cell_type") == "code":
            source = cell.get("source", "")
            chunks.append("".join(source) if isinstance(source, list) else str(source))
    return "\n\n".join(chunks)


def _is_sensitive(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    if name.startswith(".env") and any(hint in name for hint in ENV_TEMPLATE_HINTS):
        return False
    if name in SENSITIVE_NAMES or name.startswith(".env."):
        return True
    return name.endswith(SENSITIVE_SUFFIXES) and "example" not in name and "sample" not in name


async def load_snapshot(mirror: Path, sha: str) -> Snapshot:
    settings = get_settings()
    entries = await gitops.ls_tree(mirror, sha)
    tree_paths = [e.path for e in entries if e.type == "blob"]
    snapshot = Snapshot(sha=sha, files=[], tree_paths=tree_paths)
    vendor_dirs: set[str] = set()

    candidates: list[tuple[int, gitops.TreeEntry, str | None]] = []
    for entry in entries:
        if entry.type == "commit":
            snapshot.submodules.append(entry.path)
            continue
        if entry.type != "blob":
            continue
        if entry.mode == "120000":  # symlink: never follow
            snapshot.skipped["symlink"] += 1
            continue
        lowered_parts = entry.path.lower().split("/")
        for part in lowered_parts[:-1]:
            if part in VENDORED_DIRS:
                vendor_dirs.add(part)
                break
        if _is_sensitive(entry.path):
            snapshot.sensitive_files.append(entry.path)
        if is_excluded_path(entry.path):
            snapshot.skipped["excluded"] += 1
            continue
        size = entry.size or 0
        if size > settings.eval_max_file_bytes:
            snapshot.skipped["too_large"] += 1
            continue
        language = language_for(entry.path)
        if language is None and size > 64_000:
            snapshot.skipped["unknown_large"] += 1
            continue
        # Code first, then docs/config, then everything else.
        if language in CODE_LANGUAGES:
            priority = 0
        elif language in DOC_LANGUAGES or language in MARKUP_LANGUAGES:
            priority = 1
        else:
            priority = 2
        candidates.append((priority, entry, language))

    candidates.sort(key=lambda item: (item[0], item[1].path.count("/"), item[1].path))
    selected: list[tuple[gitops.TreeEntry, str | None]] = []
    budget = settings.eval_max_total_bytes
    for _priority, entry, language in candidates:
        if len(selected) >= settings.eval_max_files or budget - (entry.size or 0) < 0:
            snapshot.truncated = True
            snapshot.skipped["budget"] += 1
            continue
        budget -= entry.size or 0
        selected.append((entry, language))

    blobs = await gitops.read_blobs(mirror, [entry.sha for entry, _ in selected])
    for entry, language in selected:
        data = blobs.get(entry.sha)
        if data is None:
            snapshot.skipped["missing_blob"] += 1
            continue
        if b"\x00" in data[:8000]:
            snapshot.skipped["binary"] += 1
            continue
        text = data.decode("utf-8", "replace")
        if language == "Jupyter":
            text = _notebook_to_source(text)
            language = "Python"
        head = "\n".join(text.splitlines()[:6])
        generated = bool(GENERATED_MARKERS.search(head))
        if max((len(line) for line in text.splitlines()), default=0) > 3000 and text.count("\n") < 20:
            generated = True  # minified
        is_code = language in CODE_LANGUAGES or language in MARKUP_LANGUAGES
        source = SourceFile(
            path=entry.path,
            language=language,
            blob=entry.sha,
            size=len(data),
            text=text,
            is_code=bool(language in CODE_LANGUAGES),
            is_test=is_test_path(entry.path),
            is_doc=language in DOC_LANGUAGES,
            is_generated=generated,
        )
        if not is_code and language not in DOC_LANGUAGES:
            source.total_lines = text.count("\n") + 1
        else:
            source.total_lines, source.code_lines, source.comment_lines, source.blank_lines = count_lines(text, language)
        snapshot.files.append(source)
    snapshot.committed_vendor_dirs = sorted(vendor_dirs)
    return snapshot
