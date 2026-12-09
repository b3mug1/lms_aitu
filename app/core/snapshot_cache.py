from __future__ import annotations

from hashlib import sha256
from time import monotonic

from app.lms.base import LMSSnapshot

SNAPSHOT_TTL_SECONDS = 60.0
MAX_CACHED_SNAPSHOTS = 128
_snapshot_cache: dict[tuple[str, int, str], tuple[float, LMSSnapshot]] = {}


def cached_snapshot_key(database_url: str, user_id: int, cookie: str) -> tuple[str, int, str]:
    """Build a scoped cache key tied to database, user, and cookie hash."""
    return database_url, user_id, sha256(cookie.encode("utf-8")).hexdigest()


def get_cached_snapshot(
    database_url: str, user_id: int, cookie: str, *, now_mono: float | None = None
) -> LMSSnapshot | None:
    """Return a non-expired cached snapshot for the given user session, if present."""
    key = cached_snapshot_key(database_url, user_id, cookie)
    entry = _snapshot_cache.get(key)
    if entry is None:
        return None
    current = monotonic() if now_mono is None else now_mono
    if entry[0] <= current:
        _snapshot_cache.pop(key, None)
        return None
    return entry[1]


def set_cached_snapshot(
    database_url: str,
    user_id: int,
    cookie: str,
    snapshot: LMSSnapshot,
    *,
    ttl_seconds: float = SNAPSHOT_TTL_SECONDS,
) -> None:
    """Store a user's snapshot in the bounded in-memory TTL cache."""
    key = cached_snapshot_key(database_url, user_id, cookie)
    if key not in _snapshot_cache and len(_snapshot_cache) >= MAX_CACHED_SNAPSHOTS:
        oldest_key = min(_snapshot_cache, key=lambda item: _snapshot_cache[item][0])
        _snapshot_cache.pop(oldest_key, None)
    _snapshot_cache[key] = (monotonic() + ttl_seconds, snapshot)


def invalidate_user_snapshots(database_url: str, user_id: int) -> None:
    """Drop all cached snapshots belonging to a given user."""
    for key in list(_snapshot_cache):
        if key[0] == database_url and key[1] == user_id:
            _snapshot_cache.pop(key, None)
