"""Optional Redis-backed state store with graceful in-memory fallback."""

from __future__ import annotations

import json
import logging
import uuid
from collections import OrderedDict, deque
from time import monotonic, time
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

_MEMORY_MAX_KEYS = 10_000


def create_redis_client(redis_url: str | None) -> Redis | None:
    """Create an async Redis client when REDIS_URL is configured."""
    if not redis_url:
        return None
    return Redis.from_url(
        redis_url,
        decode_responses=True,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
        health_check_interval=30,
    )


class StateStore:
    """Shared ephemeral state, cooldowns, and sliding-window rate limits."""

    def __init__(self, redis_client: Redis | None = None, prefix: str = "moodle") -> None:
        self._redis = redis_client
        self._prefix = prefix
        self._kv: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._windows: OrderedDict[str, deque[float]] = OrderedDict()

    @property
    def redis(self) -> Redis | None:
        return self._redis

    def _key(self, namespace: str, key: str) -> str:
        return f"{self._prefix}:{namespace}:{key}"

    def _prune_kv(self, full_key: str, now_mono: float) -> str | None:
        entry = self._kv.get(full_key)
        if entry is None:
            return None
        expires_at, raw = entry
        if expires_at <= now_mono:
            self._kv.pop(full_key, None)
            return None
        self._kv.move_to_end(full_key)
        return raw

    def _set_mem(self, full_key: str, raw: str, ttl_seconds: float) -> None:
        self._kv[full_key] = (monotonic() + max(ttl_seconds, 1.0), raw)
        self._kv.move_to_end(full_key)
        while len(self._kv) > _MEMORY_MAX_KEYS:
            self._kv.popitem(last=False)

    async def set_json(
        self, namespace: str, key: str, value: Any, ttl_seconds: float
    ) -> None:
        full_key = self._key(namespace, key)
        raw = json.dumps(value, ensure_ascii=False)
        if self._redis is not None:
            try:
                await self._redis.set(full_key, raw, ex=max(1, int(ttl_seconds)))
                return
            except RedisError as exc:
                logger.warning("Redis set_json failed (%s); falling back to memory", type(exc).__name__)
        self._set_mem(full_key, raw, ttl_seconds)

    async def get_json(self, namespace: str, key: str) -> Any | None:
        full_key = self._key(namespace, key)
        if self._redis is not None:
            try:
                raw = await self._redis.get(full_key)
                return json.loads(raw) if raw is not None else None
            except (RedisError, json.JSONDecodeError) as exc:
                logger.warning("Redis get_json failed (%s); checking memory fallback", type(exc).__name__)
        raw = self._prune_kv(full_key, monotonic())
        return json.loads(raw) if raw is not None else None

    async def delete(self, namespace: str, key: str) -> None:
        full_key = self._key(namespace, key)
        if self._redis is not None:
            try:
                await self._redis.delete(full_key)
            except RedisError as exc:
                logger.warning("Redis delete failed (%s)", type(exc).__name__)
        self._kv.pop(full_key, None)

    async def get_cooldown_remaining(self, namespace: str, key: str) -> int:
        full_key = self._key(namespace, key)
        if self._redis is not None:
            try:
                ttl = await self._redis.ttl(full_key)
                return max(0, int(ttl)) if ttl and ttl > 0 else 0
            except RedisError as exc:
                logger.warning("Redis ttl failed (%s); checking memory fallback", type(exc).__name__)
        entry = self._kv.get(full_key)
        if entry is None:
            return 0
        remaining = entry[0] - monotonic()
        if remaining <= 0:
            self._kv.pop(full_key, None)
            return 0
        return max(1, int(remaining))

    async def set_cooldown(self, namespace: str, key: str, ttl_seconds: float) -> None:
        await self.set_json(namespace, key, 1, ttl_seconds)

    async def allow_sliding_window(
        self,
        namespace: str,
        key: str,
        *,
        limit: int,
        window_seconds: float,
    ) -> bool:
        full_key = self._key(namespace, key)
        if self._redis is not None:
            now_s = time()
            cutoff = now_s - window_seconds
            member = f"{now_s:.6f}:{uuid.uuid4().hex[:8]}"
            try:
                async with self._redis.pipeline(transaction=True) as pipe:
                    pipe.zremrangebyscore(full_key, "-inf", cutoff)
                    pipe.zcard(full_key)
                    pipe.zadd(full_key, {member: now_s})
                    pipe.expire(full_key, max(1, int(window_seconds) + 5))
                    results = await pipe.execute()
                current_count = int(results[1])
                if current_count >= limit:
                    await self._redis.zrem(full_key, member)
                    return False
                return True
            except RedisError as exc:
                logger.warning("Redis rate-limit failed (%s); falling back to memory", type(exc).__name__)

        now_mono = monotonic()
        bucket = self._windows.get(full_key)
        if bucket is None:
            if len(self._windows) >= _MEMORY_MAX_KEYS:
                self._windows.popitem(last=False)
            bucket = deque()
            self._windows[full_key] = bucket
        else:
            self._windows.move_to_end(full_key)
        while bucket and now_mono - bucket[0] >= window_seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now_mono)
        return True
