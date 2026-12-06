"""Winnowing fingerprints (Schleimer, Wilkerson & Aiken, SIGMOD 2003 — the algorithm behind MOSS).

Code is tokenized and normalized (identifiers, literals and comments erased) so renaming variables
or reformatting does not hide copying. k-gram hashes are winnowed with window w, which guarantees
that any shared run of at least w + k - 1 tokens is detected.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

_BLOCK_COMMENT = re.compile(r"/\*.*?\*/|<!--.*?-->|\"\"\".*?\"\"\"|'''.*?'''", re.S)
_LINE_COMMENT = re.compile(r"(?<![:\"'])//.*$|^\s*#(?!include|define|if|endif|pragma|!).*$|\s--\s.*$", re.M)
_TOKEN = re.compile(
    r"[A-Za-z_$][A-Za-z0-9_$]*|\d+(?:\.\d+)?|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`[^`]*`|"
    r"===|!==|==|!=|<=|>=|&&|\|\||=>|->|::|\+\+|--|\*\*|<<|>>|[^\s\w]"
)
KEYWORDS = frozenset(
    """if else elif for while do return def function func fn class struct enum interface trait impl
    import from export default const let var val static public private protected internal final
    void int long float double bool boolean char string str new delete try catch except finally raise
    throw throws async await yield lambda switch case break continue in of not and or is none null nil
    true false this self super extends implements package go defer mut pub use mod match with as pass
    select where insert update into values type typeof instanceof sizeof goto unsafe override virtual
    abstract sealed readonly get set print println echo require include module end begin then elsif
    unless until loop where""".split()
)

_MOD = (1 << 61) - 1
_BASE = 1_000_003


@dataclass(frozen=True)
class Fingerprint:
    hash: int
    line: int


def tokenize(text: str) -> list[tuple[str, int]]:
    """Normalized tokens with their 1-based line numbers."""
    def _blank(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    text = _BLOCK_COMMENT.sub(_blank, text)
    text = _LINE_COMMENT.sub("", text)
    tokens: list[tuple[str, int]] = []
    line = 1
    pos = 0
    for match in _TOKEN.finditer(text):
        line += text.count("\n", pos, match.start())
        pos = match.start()
        tok = match.group(0)
        first = tok[0]
        if first.isalpha() or first in "_$":
            norm = tok if tok.lower() in KEYWORDS else "V"
        elif first.isdigit():
            norm = "0"
        elif first in "\"'`":
            norm = "S"
        else:
            norm = tok
        tokens.append((norm, line))
    return tokens


def fingerprints(tokens: list[tuple[str, int]], k: int = 20, w: int = 10) -> list[Fingerprint]:
    if len(tokens) < k:
        return []
    values = [_token_hash(tok) for tok, _ in tokens]
    lines = [ln for _, ln in tokens]
    high = pow(_BASE, k - 1, _MOD)
    hashes: list[int] = []
    h = 0
    for i in range(k):
        h = (h * _BASE + values[i]) % _MOD
    hashes.append(h)
    for i in range(k, len(values)):
        h = (h - values[i - k] * high) % _MOD
        h = (h * _BASE + values[i]) % _MOD
        hashes.append(h)
    if len(hashes) <= w:
        idx = min(range(len(hashes)), key=lambda j: (hashes[j], -j))
        return [Fingerprint(hashes[idx], lines[idx])]
    out: list[Fingerprint] = []
    last = -1
    for start in range(len(hashes) - w + 1):
        window = range(start, start + w)
        idx = min(window, key=lambda j: (hashes[j], -j))
        if idx != last:
            out.append(Fingerprint(hashes[idx], lines[idx]))
            last = idx
    return out


_TOKEN_HASH_CACHE: dict[str, int] = {}


def _token_hash(token: str) -> int:
    cached = _TOKEN_HASH_CACHE.get(token)
    if cached is None:
        value = 0
        for ch in token.encode("utf-8"):
            value = (value * 131 + ch) % _MOD
        cached = value + 1
        if len(_TOKEN_HASH_CACHE) < 100_000:
            _TOKEN_HASH_CACHE[token] = cached
    return cached


def file_fingerprints(text: str, k: int = 20, w: int = 10) -> list[Fingerprint]:
    return fingerprints(tokenize(text), k=k, w=w)


def internal_duplication(files: dict[str, str], k: int = 25, w: int = 10) -> tuple[float, list[dict[str, object]]]:
    """Share of fingerprints that occur more than once inside one repository, plus examples."""
    occurrences: dict[int, list[tuple[str, int]]] = defaultdict(list)
    total = 0
    for path, text in files.items():
        for fp in file_fingerprints(text, k=k, w=w):
            occurrences[fp.hash].append((path, fp.line))
            total += 1
    if total == 0:
        return 0.0, []
    duplicated = 0
    pairs: dict[tuple[str, str], int] = defaultdict(int)
    for locations in occurrences.values():
        if len(locations) > 1:
            duplicated += len(locations)
            first = locations[0][0]
            for other, _line in locations[1:]:
                pairs[(first, other) if first <= other else (other, first)] += 1
    examples = [
        {"files": list(pair), "shared_fingerprints": count}
        for pair, count in sorted(pairs.items(), key=lambda item: -item[1])[:5]
    ]
    return duplicated / total, examples
