"""Safe git operations on untrusted repositories.

Hardening:
* Only https URLs on allow-listed hosts (github.com by default); owner/name strictly validated.
* Bare mirrors only: no working tree, so no checkout-time attacks (symlinks, case folding, hooks).
* No submodules, no credential helpers, no interactive prompts, no `file://`/`ext::` transports.
* Partial clone (`blob:limit`), so oversized binaries are never downloaded; total size capped.
* Every invocation has a timeout; arguments are passed as a list (no shell).
* Repository content is read with `git cat-file` and never executed.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from app.config import get_settings
from app.core.errors import AppError

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
BRANCH_RE = re.compile(r"^(?!/)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]{1,200}(?<![./])$")


class GitError(Exception):
    pass


class RepoAccessError(AppError):
    code = "repo_unreachable"


@dataclass(frozen=True)
class RepoRef:
    host: str
    owner: str
    name: str
    branch: str | None = None
    local_path: str | None = None  # tests only

    @property
    def full_name(self) -> str:
        if self.local_path:
            return "local/" + hashlib.sha1(self.local_path.encode()).hexdigest()[:12]  # noqa: S324
        return f"{self.owner}/{self.name}".lower()

    @property
    def clone_url(self) -> str:
        if self.local_path:
            return Path(self.local_path).resolve().as_uri()
        return f"https://{self.host}/{self.owner}/{self.name}.git"

    @property
    def web_url(self) -> str:
        if self.local_path:
            return self.clone_url
        return f"https://{self.host}/{self.owner}/{self.name}"


def parse_repo_url(raw: str) -> RepoRef:
    settings = get_settings()
    value = (raw or "").strip()
    if not value or len(value) > 300:
        raise AppError("Enter your repository URL, for example https://github.com/team/project.", code="invalid_repo_url")
    if settings.allow_local_repos:
        if value.startswith("file://"):
            local = value[len("file://") :]
            if os.name == "nt" and local.startswith("/") and len(local) > 2 and local[2] == ":":
                local = local[1:]
            return RepoRef(host="local", owner="local", name=Path(local).name, local_path=local)
        if Path(value).is_absolute() and Path(value).exists():
            return RepoRef(host="local", owner="local", name=Path(value).name, local_path=value)
    ssh = re.match(r"^git@([A-Za-z0-9.-]+):([^/]+)/([^/]+?)/?$", value)
    if ssh:
        value = f"https://{ssh.group(1)}/{ssh.group(2)}/{ssh.group(3)}"
    if "://" not in value:
        value = "https://" + value
    parts = urlsplit(value)
    if parts.scheme not in ("https", "http"):
        raise AppError("Only https repository URLs are supported.", code="invalid_repo_url")
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host not in [h.lower() for h in settings.git_allowed_hosts]:
        raise AppError(
            f"Repositories must be hosted on {', '.join(settings.git_allowed_hosts)}.", code="invalid_repo_url"
        )
    if parts.username or parts.password or parts.port:
        raise AppError("Remove credentials or ports from the repository URL.", code="invalid_repo_url")
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) < 2:
        raise AppError("The URL must point to a repository: https://github.com/<owner>/<repo>.", code="invalid_repo_url")
    owner, name = segments[0], segments[1]
    if name.endswith(".git"):
        name = name[:-4]
    branch = None
    if len(segments) >= 4 and segments[2] == "tree":
        branch = "/".join(segments[3:])
    if not OWNER_RE.match(owner) or not NAME_RE.match(name) or name in {".", ".."}:
        raise AppError("That does not look like a valid GitHub repository URL.", code="invalid_repo_url")
    if branch is not None and not BRANCH_RE.match(branch):
        raise AppError("The branch name in the URL is not valid.", code="invalid_repo_url")
    return RepoRef(host=host, owner=owner, name=name, branch=branch)


def validate_branch(branch: str) -> str:
    branch = branch.strip()
    if not BRANCH_RE.match(branch):
        raise AppError("Enter a valid branch name.", code="invalid_branch")
    return branch


def validate_sha(sha: str) -> str:
    if not SHA_RE.match(sha or ""):
        raise GitError(f"invalid sha: {sha!r}")
    return sha


def _git_env() -> dict[str, str]:
    settings = get_settings()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
            "GIT_ASKPASS": "",
            "SSH_ASKPASS": "",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
            "LC_ALL": "C",
        }
    )
    config: list[tuple[str, str]] = [
        ("credential.helper", ""),
        ("core.symlinks", "false"),
        ("core.hooksPath", str(settings.data_dir / "no-hooks")),
        ("protocol.ext.allow", "never"),
        ("protocol.file.allow", "always" if settings.allow_local_repos else "never"),
        ("submodule.recurse", "false"),
        ("fetch.recurseSubmodules", "false"),
        ("gc.auto", "0"),
        ("maintenance.auto", "false"),
        ("advice.detachedHead", "false"),
        ("safe.directory", "*"),
    ]
    if settings.github_token:
        auth = base64.b64encode(f"x-access-token:{settings.github_token}".encode()).decode()
        config.append(("http.https://github.com/.extraheader", f"AUTHORIZATION: basic {auth}"))
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for i, (key, value) in enumerate(config):
        env[f"GIT_CONFIG_KEY_{i}"] = key
        env[f"GIT_CONFIG_VALUE_{i}"] = value
    return env


def _run_sync(args: list[str], *, cwd: Path | None = None, timeout: int | None = None, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    settings = get_settings()
    try:
        return subprocess.run(
            [settings.git_binary, *args],
            cwd=str(cwd) if cwd else None,
            env=_git_env(),
            input=stdin,
            capture_output=True,
            timeout=timeout or settings.git_timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {args[0]} timed out") from exc
    except FileNotFoundError as exc:
        raise GitError("git is not installed on this worker") from exc


async def run_git(args: list[str], *, cwd: Path | None = None, timeout: int | None = None, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    return await asyncio.to_thread(_run_sync, args, cwd=cwd, timeout=timeout, stdin=stdin)


def _stderr(result: subprocess.CompletedProcess[bytes]) -> str:
    return result.stderr.decode("utf-8", "replace").strip()[-500:]


def _classify_remote_error(message: str) -> str:
    lowered = message.lower()
    if any(s in lowered for s in ("repository not found", "could not read username", "authentication failed", "terminal prompts disabled", "403")):
        return "The repository was not found or is private. Make it public (or add the organizers' GitHub account) and try again."
    if "could not resolve host" in lowered or "unable to access" in lowered:
        return "Could not reach the git host. Check the network and try again."
    return "Could not read the repository: " + message[:200]


@dataclass
class RemoteHead:
    branch: str | None
    sha: str | None


async def ls_remote(ref: RepoRef, branch: str | None, *, timeout: int = 30) -> RemoteHead:
    if branch:
        result = await run_git(["ls-remote", "--", ref.clone_url, f"refs/heads/{branch}"], timeout=timeout)
        if result.returncode != 0:
            raise RepoAccessError(_classify_remote_error(_stderr(result)))
        for line in result.stdout.decode("utf-8", "replace").splitlines():
            sha, _, name = line.partition("\t")
            if name.strip() == f"refs/heads/{branch}" and SHA_RE.match(sha):
                return RemoteHead(branch=branch, sha=sha)
        return RemoteHead(branch=branch, sha=None)
    result = await run_git(["ls-remote", "--symref", "--", ref.clone_url, "HEAD"], timeout=timeout)
    if result.returncode != 0:
        raise RepoAccessError(_classify_remote_error(_stderr(result)))
    head_branch, sha = None, None
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("ref: "):
            target, _, _ = line[5:].partition("\t")
            head_branch = target.removeprefix("refs/heads/").strip() or None
        else:
            candidate, _, name = line.partition("\t")
            if name.strip() == "HEAD" and SHA_RE.match(candidate):
                sha = candidate
    return RemoteHead(branch=head_branch, sha=sha)


def mirror_path(team_id: object) -> Path:
    return get_settings().repos_dir / f"{team_id}.git"


async def ensure_mirror(team_id: object, ref: RepoRef) -> Path:
    settings = get_settings()
    path = mirror_path(team_id)
    (settings.data_dir / "no-hooks").mkdir(parents=True, exist_ok=True)
    if not (path / "HEAD").exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        result = await run_git(["init", "--bare", "--quiet", str(path)])
        if result.returncode != 0:
            raise GitError("git init failed: " + _stderr(result))
    for key, value in (
        ("remote.origin.url", ref.clone_url),
        ("remote.origin.promisor", "true"),
        ("remote.origin.partialclonefilter", f"blob:limit={settings.repo_blob_limit}"),
        ("core.logAllRefUpdates", "false"),
    ):
        result = await run_git(["config", key, value], cwd=path)
        if result.returncode != 0:
            raise GitError("git config failed: " + _stderr(result))
    return path


async def fetch_ref(mirror: Path, what: str, *, into: str | None = None) -> None:
    """Fetch a branch (`what` = branch name) or a commit sha into the mirror."""
    settings = get_settings()
    if SHA_RE.match(what):
        refspec = what
    else:
        validate_branch(what)
        refspec = f"+refs/heads/{what}:refs/heads/{into or what}"
    result = await run_git(
        [
            "fetch",
            "--quiet",
            "--no-tags",
            "--no-write-fetch-head",
            f"--filter=blob:limit={settings.repo_blob_limit}",
            "origin",
            refspec,
        ],
        cwd=mirror,
    )
    if result.returncode != 0:
        raise RepoAccessError(_classify_remote_error(_stderr(result)))
    size_mb = directory_size(mirror) / (1024 * 1024)
    if size_mb > settings.max_repo_size_mb:
        raise RepoAccessError(
            f"The repository is too large ({size_mb:.0f} MB > {settings.max_repo_size_mb} MB). "
            "Remove large build artifacts or datasets from git history.",
            code="repo_too_large",
        )


def directory_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


async def has_commit(mirror: Path, sha: str) -> bool:
    validate_sha(sha)
    result = await run_git(["cat-file", "-e", f"{sha}^{{commit}}"], cwd=mirror, timeout=30)
    return result.returncode == 0


async def is_ancestor(mirror: Path, ancestor: str, descendant: str) -> bool:
    validate_sha(ancestor)
    validate_sha(descendant)
    result = await run_git(["merge-base", "--is-ancestor", ancestor, descendant], cwd=mirror, timeout=60)
    return result.returncode == 0


async def update_ref(mirror: Path, ref_name: str, sha: str) -> None:
    validate_sha(sha)
    result = await run_git(["update-ref", ref_name, sha], cwd=mirror, timeout=30)
    if result.returncode != 0:
        raise GitError("update-ref failed: " + _stderr(result))


@dataclass
class CommitInfo:
    sha: str
    parents: list[str]
    author_name: str
    author_email: str
    authored_at: datetime
    committed_at: datetime
    message: str
    additions: int
    deletions: int
    files_changed: int
    counted_additions: int


async def list_commits(mirror: Path, head: str, exclude: list[str], *, limit: int = 3000) -> list[CommitInfo]:
    from app.evaluation.languages import is_excluded_path  # local import: evaluation depends on settings only

    validate_sha(head)
    args = [
        "log",
        "--no-color",
        "--no-renames",
        "--numstat",
        f"--max-count={limit}",
        "--format=%x1e%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%cI%x1f%B%x1f",
        head,
    ]
    for sha in exclude:
        validate_sha(sha)
        args.append(f"^{sha}")
    result = await run_git(args, cwd=mirror)
    if result.returncode != 0:
        raise GitError("git log failed: " + _stderr(result))
    commits: list[CommitInfo] = []
    for chunk in result.stdout.decode("utf-8", "replace").split("\x1e"):
        if not chunk.strip():
            continue
        fields = chunk.split("\x1f")
        if len(fields) < 8:
            continue
        sha, parents, an, ae, ad, cd, body, rest = fields[0], fields[1], fields[2], fields[3], fields[4], fields[5], fields[6], fields[7]
        additions = deletions = files = counted = 0
        for line in rest.splitlines():
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            add_s, del_s, path = parts
            files += 1
            if add_s == "-":  # binary
                continue
            add, rem = int(add_s), int(del_s)
            additions += add
            deletions += rem
            if not is_excluded_path(path):
                counted += add
        commits.append(
            CommitInfo(
                sha=sha.strip(),
                parents=[p for p in parents.split() if p],
                author_name=an.strip()[:200],
                author_email=ae.strip().lower()[:320],
                authored_at=datetime.fromisoformat(ad.strip()),
                committed_at=datetime.fromisoformat(cd.strip()),
                message=body.strip()[:2000],
                additions=additions,
                deletions=deletions,
                files_changed=files,
                counted_additions=counted,
            )
        )
    return commits


@dataclass
class TreeEntry:
    mode: str
    type: str
    sha: str
    size: int | None
    path: str


async def ls_tree(mirror: Path, sha: str) -> list[TreeEntry]:
    validate_sha(sha)
    result = await run_git(["ls-tree", "-r", "-l", "-z", "--full-tree", sha], cwd=mirror)
    if result.returncode != 0:
        raise GitError("git ls-tree failed: " + _stderr(result))
    entries: list[TreeEntry] = []
    for record in result.stdout.split(b"\x00"):
        if not record:
            continue
        meta, _, path = record.partition(b"\t")
        parts = meta.decode("ascii", "replace").split()
        if len(parts) < 4:
            continue
        mode, typ, obj, size = parts[0], parts[1], parts[2], parts[3]
        entries.append(
            TreeEntry(
                mode=mode,
                type=typ,
                sha=obj,
                size=int(size) if size.isdigit() else None,
                path=path.decode("utf-8", "replace"),
            )
        )
    return entries


async def read_blobs(mirror: Path, shas: list[str]) -> dict[str, bytes]:
    """Read many blobs in one `git cat-file --batch` call."""
    if not shas:
        return {}
    unique = list(dict.fromkeys(shas))
    for sha in unique:
        validate_sha(sha)
    result = await run_git(["cat-file", "--batch"], cwd=mirror, stdin=("\n".join(unique) + "\n").encode())
    if result.returncode != 0:
        raise GitError("git cat-file failed: " + _stderr(result))
    out: dict[str, bytes] = {}
    data = result.stdout
    pos = 0
    while pos < len(data):
        newline = data.find(b"\n", pos)
        if newline < 0:
            break
        header = data[pos:newline].decode("ascii", "replace").split()
        pos = newline + 1
        if len(header) == 2 and header[1] == "missing":
            continue
        if len(header) != 3:
            break
        sha, _typ, size = header[0], header[1], int(header[2])
        out[sha] = data[pos : pos + size]
        pos += size + 1
    return out


async def create_bundle(mirror: Path, sha: str, out_path: Path) -> None:
    await update_ref(mirror, "refs/citadel/frozen", sha)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    result = await run_git(["bundle", "create", str(out_path), "refs/citadel/frozen"], cwd=mirror)
    if result.returncode != 0:
        raise GitError("git bundle failed: " + _stderr(result))


def remove_mirror(team_id: object) -> None:
    shutil.rmtree(mirror_path(team_id), ignore_errors=True)
