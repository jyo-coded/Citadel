"""Password hashing, token generation and constant-time helpers."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import string

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# Argon2id with OWASP-recommended parameters (m=19 MiB, t=2, p=1).
_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)
# Used to burn equal time when the account does not exist (prevents user enumeration by timing).
_DUMMY_HASH = _hasher.hash("citadel-dummy-password-for-timing")

_COMMON_PASSWORDS = {
    "password", "password1", "password123", "12345678", "123456789", "1234567890", "qwerty123",
    "qwertyuiop", "iloveyou", "11111111", "00000000", "abc12345", "admin123", "welcome1",
    "letmein123", "football1", "monkey123", "passw0rd", "p@ssw0rd", "hackathon", "hackathon2026",
    "owasp2026", "cybershield", "cybershield26", "changeme", "changeme123",
}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        try:
            _hasher.verify(_DUMMY_HASH, password + "x")
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            pass
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def password_problem(password: str, email: str | None = None) -> str | None:
    """Return a human message if the password is unacceptable, else None."""
    if len(password) < 10:
        return "Use at least 10 characters."
    if len(password) > 256:
        return "Use at most 256 characters."
    lowered = password.lower()
    if lowered in _COMMON_PASSWORDS:
        return "This password is too common."
    if email and lowered == email.lower():
        return "The password cannot be your email address."
    if len(set(password)) < 4:
        return "Use a less repetitive password."
    return None


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


_CODE_ALPHABET = "".join(ch for ch in string.ascii_uppercase + string.digits if ch not in "O0I1L")


def new_code(length: int = 8) -> str:
    """Human-friendly code without ambiguous characters (used for team join codes)."""
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(length))


def hmac_sha256_hex(secret: str, payload: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
