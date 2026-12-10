from __future__ import annotations

import logging
from hashlib import sha256
from time import monotonic
from typing import TYPE_CHECKING

from redis.exceptions import RedisError

from app.lms.base import LMSSnapshot

if TYPE_CHECKING:
    from redis.asyncio import Redis

logger = logging.getLogger(__name__)

SNAPSHOT_TTL_SECONDS = 60.0
MAX_CACHED_SNAPSHOTS = 128
_snapshot_cache: dict[tuple[str, int, str], tuple[float, LMSSnapshot]] = {}


def cached_snapshot_key(database_url: str, user_id: int, cookie: str) -> tuple[str, int, str]:
    """Build a scoped cache key tied to database, user, and cookie hash."""
    return database_url, user_id, sha256(cookie.encode("utf-8")).hexdigest()


def _redis_snapshot_key(database_url: str, user_id: int, cookie: str) -> str:
    db_hash = sha256(database_url.encode("utf-8")).hexdigest()[:12]
    cookie_hash = sha256(cookie.encode("utf-8")).hexdigest()[:24]
    return f"moodle:snapshot:{db_hash}:{user_id}:{cookie_hash}"


def _redis_snapshot_prefix(database_url: str, user_id: int) -> str:
    db_hash = sha256(database_url.encode("utf-8")).hexdigest()[:12]
    return f"moodle:snapshot:{db_hash}:{user_id}:*"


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


async def aget_cached_snapshot(
    database_url: str,
    user_id: int,
    cookie: str,
    *,
    redis_client: Redis | None = None,
) -> LMSSnapshot | None:
    """Read a cached snapshot from Redis if available, falling back to in-memory cache."""
    if redis_client is not None:
        try:
            raw = await redis_client.get(_redis_snapshot_key(database_url, user_id, cookie))
            if raw is not None:
                return LMSSnapshot.model_validate_json(raw)
            return None
        except (RedisError, ValueError) as exc:
            logger.warning("Redis snapshot get failed (%s); checking memory", type(exc).__name__)
    return get_cached_snapshot(database_url, user_id, cookie)


async def aset_cached_snapshot(
    database_url: str,
    user_id: int,
    cookie: str,
    snapshot: LMSSnapshot,
    *,
    ttl_seconds: float = SNAPSHOT_TTL_SECONDS,
    redis_client: Redis | None = None,
) -> None:
    """Store a snapshot in Redis when configured, else in the bounded in-memory cache."""
    if redis_client is not None:
        try:
            await redis_client.set(
                _redis_snapshot_key(database_url, user_id, cookie),
                snapshot.model_dump_json(),
                ex=max(1, int(ttl_seconds)),
            )
            return
        except RedisError as exc:
            logger.warning("Redis snapshot set failed (%s); storing in memory", type(exc).__name__)
    set_cached_snapshot(database_url, user_id, cookie, snapshot, ttl_seconds=ttl_seconds)


async def ainvalidate_user_snapshots(
    database_url: str,
    user_id: int,
    *,
    redis_client: Redis | None = None,
) -> None:
    """Drop all cached snapshots for a user from both Redis and local memory."""
    invalidate_user_snapshots(database_url, user_id)
    if redis_client is not None:
        try:
            keys = [
                key
                async for key in redis_client.scan_iter(
                    match=_redis_snapshot_prefix(database_url, user_id)
                )
            ]
            if keys:
                await redis_client.delete(*keys)
        except RedisError as exc:
            logger.warning("Redis snapshot invalidate failed (%s)", type(exc).__name__)
