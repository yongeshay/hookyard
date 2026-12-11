"""Helpers for deterministic offline stubs."""
import hashlib


def digest(*parts: object) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()


def number(*parts: object, mod: int = 1000) -> int:
    return int(digest(*parts)[:12], 16) % mod


def fake_bytes(kind: str, *parts: object) -> bytes:
    return f"STUB-{kind}:{digest(*parts)}".encode()
