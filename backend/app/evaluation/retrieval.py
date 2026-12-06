"""Lexical code retrieval (BM25 over line-window chunks) — deterministic and model-free."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")
STOPWORDS = frozenset(
    """the a an and or of to in on for with by is are be as at from this that it its into via using use
    should must can will user users able allow allows system app application feature features implement
    implemented provide provides support supports based data new get set""".split()
)
SYNONYMS: dict[str, list[str]] = {
    "login": ["auth", "signin", "authenticate", "session", "jwt", "token", "password", "oauth"],
    "auth": ["login", "signin", "authenticate", "jwt", "token", "session", "oauth", "password"],
    "authentication": ["auth", "login", "jwt", "token", "session", "password"],
    "register": ["signup", "registration", "create", "account"],
    "signup": ["register", "registration", "account"],
    "payment": ["pay", "stripe", "razorpay", "checkout", "invoice", "billing", "transaction"],
    "notification": ["notify", "email", "sms", "push", "alert", "mail", "twilio", "sendgrid", "nodemailer"],
    "email": ["mail", "smtp", "nodemailer", "sendgrid", "notify"],
    "search": ["query", "filter", "find", "index", "lookup", "elastic"],
    "upload": ["file", "multer", "storage", "s3", "blob", "multipart", "bucket"],
    "chat": ["message", "socket", "websocket", "realtime", "room", "conversation"],
    "realtime": ["socket", "websocket", "sse", "pusher", "subscribe", "live"],
    "map": ["location", "geo", "latitude", "longitude", "leaflet", "mapbox", "geolocation", "coordinates"],
    "location": ["geo", "latitude", "longitude", "gps", "map", "geolocation"],
    "dashboard": ["chart", "graph", "analytics", "stats", "metrics", "report"],
    "analytics": ["chart", "stats", "metrics", "aggregate", "report", "dashboard"],
    "prediction": ["predict", "model", "inference", "classifier", "train", "ml"],
    "recommendation": ["recommend", "suggest", "similarity", "ranking", "score"],
    "database": ["db", "schema", "model", "query", "sql", "mongo", "postgres", "collection"],
    "encryption": ["encrypt", "decrypt", "cipher", "aes", "crypto", "hash", "rsa"],
    "admin": ["role", "permission", "rbac", "authorize", "dashboard", "moderator"],
    "role": ["permission", "rbac", "authorize", "admin", "access"],
    "api": ["endpoint", "route", "router", "controller", "handler", "rest", "graphql"],
    "scan": ["scanner", "detect", "analyze", "vulnerability", "check"],
    "vulnerability": ["cve", "scan", "exploit", "detect", "risk", "severity"],
    "phishing": ["url", "detect", "classifier", "domain", "spam"],
    "otp": ["verify", "code", "totp", "sms", "2fa", "mfa"],
    "camera": ["video", "image", "capture", "opencv", "webcam"],
    "voice": ["speech", "audio", "microphone", "transcribe", "tts", "stt"],
}


def terms(text: str) -> list[str]:
    out = []
    for raw in _WORD.findall(text):
        word = raw.lower()
        if len(word) < 2 or word in STOPWORDS:
            continue
        if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        out.append(word)
    return out


def expand_query(query_terms: list[str], hints: list[str]) -> list[str]:
    expanded = list(query_terms)
    for t in query_terms:
        expanded.extend(SYNONYMS.get(t, []))
    for hint in hints:
        expanded.extend(terms(hint))
    return expanded


@dataclass
class Chunk:
    path: str
    start: int
    end: int
    text: str


def chunk_text(path: str, text: str, size: int = 40, overlap: int = 10) -> list[Chunk]:
    lines = text.splitlines()
    if not lines:
        return []
    chunks = []
    step = max(1, size - overlap)
    for start in range(0, len(lines), step):
        window = lines[start : start + size]
        if not any(line.strip() for line in window):
            continue
        chunks.append(Chunk(path=path, start=start + 1, end=start + len(window), text="\n".join(window)))
        if start + size >= len(lines):
            break
    return chunks


class BM25:
    def __init__(self, chunks: list[Chunk], k1: float = 1.4, b: float = 0.75):
        self.chunks = chunks
        self.k1, self.b = k1, b
        self.tfs: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for chunk in chunks:
            tf = Counter(terms(chunk.path.replace("/", " ") + " " + chunk.text))
            self.tfs.append(tf)
            df.update(tf.keys())
        self.n = len(chunks)
        self.avgdl = (sum(sum(tf.values()) for tf in self.tfs) / self.n) if self.n else 1.0
        self.idf = {t: math.log(1 + (self.n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    def search(self, query: list[str], k: int = 4, per_file: int = 2) -> list[tuple[Chunk, float]]:
        if not self.n or not query:
            return []
        q = Counter(query)
        scored: list[tuple[float, int]] = []
        for i, tf in enumerate(self.tfs):
            dl = sum(tf.values()) or 1
            score = 0.0
            for term, qf in q.items():
                f = tf.get(term)
                if not f:
                    continue
                idf = self.idf.get(term, 0.0)
                score += qf * idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            if score > 0:
                scored.append((score, i))
        scored.sort(reverse=True)
        results: list[tuple[Chunk, float]] = []
        per: Counter[str] = Counter()
        for score, i in scored:
            chunk = self.chunks[i]
            if per[chunk.path] >= per_file:
                continue
            if any(c.path == chunk.path and not (chunk.end < c.start or chunk.start > c.end) for c, _ in results):
                continue
            per[chunk.path] += 1
            results.append((chunk, score))
            if len(results) >= k:
                break
        return results
