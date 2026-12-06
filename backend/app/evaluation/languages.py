"""Language detection and the rules that decide which files count as the team's own code."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

LANGUAGES: dict[str, str] = {
    ".py": "Python", ".pyw": "Python", ".ipynb": "Jupyter",
    ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript", ".jsx": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
    ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin", ".scala": "Scala", ".groovy": "Groovy",
    ".c": "C", ".h": "C", ".cc": "C++", ".cpp": "C++", ".cxx": "C++", ".hpp": "C++", ".hh": "C++",
    ".cs": "C#", ".go": "Go", ".rs": "Rust", ".swift": "Swift", ".m": "Objective-C", ".mm": "Objective-C",
    ".php": "PHP", ".rb": "Ruby", ".lua": "Lua", ".dart": "Dart", ".r": "R", ".jl": "Julia",
    ".sol": "Solidity", ".vue": "Vue", ".svelte": "Svelte", ".astro": "Astro",
    ".html": "HTML", ".htm": "HTML", ".css": "CSS", ".scss": "SCSS", ".sass": "SCSS", ".less": "LESS",
    ".sql": "SQL", ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell", ".ps1": "PowerShell",
    ".yml": "YAML", ".yaml": "YAML", ".toml": "TOML", ".json": "JSON", ".xml": "XML",
    ".md": "Markdown", ".mdx": "Markdown", ".rst": "reStructuredText", ".txt": "Text",
    ".gradle": "Gradle", ".tf": "Terraform", ".proto": "Protobuf", ".graphql": "GraphQL", ".gql": "GraphQL",
    ".ex": "Elixir", ".exs": "Elixir", ".erl": "Erlang", ".hs": "Haskell", ".clj": "Clojure", ".fs": "F#",
    ".zig": "Zig", ".nim": "Nim", ".v": "V", ".pl": "Perl", ".pm": "Perl",
}

SPECIAL_FILES: dict[str, str] = {
    "dockerfile": "Dockerfile", "makefile": "Makefile", "procfile": "Procfile", "jenkinsfile": "Groovy",
    "gemfile": "Ruby", "rakefile": "Ruby", "vagrantfile": "Ruby",
}

# Languages whose files are "source code" (count for quality/LOC metrics).
CODE_LANGUAGES = {
    "Python", "Jupyter", "JavaScript", "TypeScript", "Java", "Kotlin", "Scala", "Groovy", "C", "C++", "C#",
    "Go", "Rust", "Swift", "Objective-C", "PHP", "Ruby", "Lua", "Dart", "R", "Julia", "Solidity", "Vue",
    "Svelte", "Astro", "Shell", "PowerShell", "SQL", "Elixir", "Erlang", "Haskell", "Clojure", "F#", "Zig",
    "Nim", "V", "Perl",
}
MARKUP_LANGUAGES = {"HTML", "CSS", "SCSS", "LESS"}
DOC_LANGUAGES = {"Markdown", "reStructuredText", "Text"}

# Languages lizard can analyze for complexity.
LIZARD_LANGUAGES = {
    "Python", "JavaScript", "TypeScript", "Java", "Kotlin", "Scala", "C", "C++", "C#", "Go", "Rust", "Swift",
    "Objective-C", "PHP", "Ruby", "Lua", "Solidity", "Vue", "Erlang", "Perl", "R",
}

COMMENT_SYNTAX: dict[str, tuple[tuple[str, ...], tuple[tuple[str, str], ...]]] = {
    # language: (line comment prefixes, block comment delimiters)
    "Python": (("#",), (('"""', '"""'), ("'''", "'''"))),
    "Ruby": (("#",), (("=begin", "=end"),)),
    "Shell": (("#",), ()),
    "PowerShell": (("#",), (("<#", "#>"),)),
    "R": (("#",), ()),
    "Perl": (("#",), ()),
    "Elixir": (("#",), ()),
    "Julia": (("#",), (("#=", "=#"),)),
    "SQL": (("--",), (("/*", "*/"),)),
    "Lua": (("--",), (("--[[", "]]"),)),
    "Haskell": (("--",), (("{-", "-}"),)),
    "Erlang": (("%",), ()),
    "HTML": ((), (("<!--", "-->"),)),
    "CSS": ((), (("/*", "*/"),)),
}
C_STYLE = (("//",), (("/*", "*/"),))

VENDORED_DIRS = {
    "node_modules", "bower_components", "jspm_packages", "vendor", "vendors", "third_party", "thirdparty",
    "venv", ".venv", "env", ".env", "virtualenv", "site-packages", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".tox", ".nox", "dist", "build", "out", "target", "bin", "obj",
    ".next", ".nuxt", ".svelte-kit", ".output", ".vercel", ".netlify", ".expo", ".angular", ".parcel-cache",
    ".turbo", "coverage", "htmlcov", ".nyc_output", "Pods", "DerivedData", ".gradle", ".idea", ".vscode",
    ".vs", ".git", ".github-cache", "generated", "__generated__", "migrations_autogen", "storybook-static",
    "public/build", "static/dist", "assets/vendor", "wwwroot/lib", "platforms", "plugins/cordova",
    ".dart_tool", ".pub-cache", "flutter_build", "Carthage", ".terraform",
}

LOCK_FILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb", "bun.lock", "npm-shrinkwrap.json",
    "poetry.lock", "pipfile.lock", "pdm.lock", "uv.lock", "cargo.lock", "composer.lock", "gemfile.lock",
    "go.sum", "pubspec.lock", "packages.lock.json", "podfile.lock", "mix.lock", "flake.lock",
}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".icns", ".webp", ".avif", ".tif", ".tiff", ".psd",
    ".svgz", ".mp3", ".wav", ".ogg", ".flac", ".m4a", ".mp4", ".mov", ".avi", ".mkv", ".webm", ".pdf",
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".jar", ".war", ".ear", ".class", ".dex",
    ".apk", ".aab", ".ipa", ".exe", ".dll", ".so", ".dylib", ".a", ".lib", ".o", ".obj", ".pyc", ".pyo",
    ".whl", ".egg", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".db", ".sqlite", ".sqlite3", ".pkl",
    ".pickle", ".h5", ".hdf5", ".pt", ".pth", ".onnx", ".pb", ".tflite", ".ckpt", ".safetensors", ".bin",
    ".npy", ".npz", ".parquet", ".feather", ".avro", ".orc", ".xls", ".xlsx", ".doc", ".docx", ".ppt",
    ".pptx", ".keystore", ".jks", ".p12", ".pfx", ".der", ".mo", ".blend", ".fbx", ".unitypackage",
}

GENERATED_SUFFIXES = (".min.js", ".min.css", ".bundle.js", ".chunk.js", ".map", ".d.ts", ".pb.go", "_pb2.py", ".g.dart", ".freezed.dart")
GENERATED_MARKERS = re.compile(r"@generated|do not edit|auto-generated|autogenerated by|generated by the protocol buffer", re.I)

TEST_PATTERNS = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|test_?suite)(/|$)|(^|/)test_[^/]+\.py$|_test\.(py|go|rb|exs?)$|"
    r"\.(test|spec)\.(js|jsx|ts|tsx|mjs|cjs)$|Tests?\.(java|kt|cs|swift)$|(^|/)src/test/",
    re.I,
)


def language_for(path: str) -> str | None:
    p = PurePosixPath(path)
    name = p.name.lower()
    if name in SPECIAL_FILES:
        return SPECIAL_FILES[name]
    if name.startswith("dockerfile"):
        return "Dockerfile"
    return LANGUAGES.get(p.suffix.lower())


def is_excluded_path(path: str) -> bool:
    """True for paths that are not the team's own work (vendored, generated, lock files, binaries)."""
    lowered = path.lower()
    parts = lowered.split("/")
    for i, part in enumerate(parts[:-1]):
        if part in VENDORED_DIRS:
            return True
        if i + 1 < len(parts) - 1 and f"{part}/{parts[i + 1]}" in VENDORED_DIRS:
            return True
    name = parts[-1]
    if name in LOCK_FILES:
        return True
    if any(name.endswith(s) for s in GENERATED_SUFFIXES):
        return True
    suffix = PurePosixPath(name).suffix
    return suffix in BINARY_EXTENSIONS


def is_test_path(path: str) -> bool:
    return bool(TEST_PATTERNS.search(path))


def comment_syntax(language: str) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    return COMMENT_SYNTAX.get(language, C_STYLE)
