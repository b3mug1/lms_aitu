from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.core.redis_store import StateStore
from app.core.snapshot_cache import (
    aget_cached_snapshot,
    ainvalidate_user_snapshots,
    aset_cached_snapshot,
)
from app.lms.base import CourseDTO, LMSSnapshot


class _FakePipeline:
    def __init__(self, store: _FakeRedis) -> None:
        self._store = store
        self._ops: list[tuple[str, tuple]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def zremrangebyscore(self, key: str, min_score: str, max_score: float):
        self._ops.append(("zremrangebyscore", (key, max_score)))
        return self

    def zcard(self, key: str):
        self._ops.append(("zcard", (key,)))
        return self

    def zadd(self, key: str, mapping: dict[str, float]):
        self._ops.append(("zadd", (key, mapping)))
        return self

    def expire(self, key: str, ttl: int):
        self._ops.append(("expire", (key, ttl)))
        return self

    async def execute(self) -> list[object]:
        results: list[object] = []
        for op, args in self._ops:
            if op == "zremrangebyscore":
                key, cutoff = args
                zset = self._store.zsets.setdefault(key, {})
                for member in [m for m, s in zset.items() if s <= cutoff]:
                    zset.pop(member, None)
                results.append(0)
            elif op == "zcard":
                (key,) = args
                results.append(len(self._store.zsets.get(key, {})))
            elif op == "zadd":
                key, mapping = args
                self._store.zsets.setdefault(key, {}).update(mapping)
                results.append(len(mapping))
            elif op == "expire":
                results.append(True)
        return results


class _FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, tuple[str, int]] = {}
        self.zsets: dict[str, dict[str, float]] = {}

    async def set(self, key: str, value: str, ex: int = 60) -> bool:
        self.kv[key] = (value, ex)
        return True

    async def get(self, key: str) -> str | None:
        item = self.kv.get(key)
        return item[0] if item else None

    async def ttl(self, key: str) -> int:
        item = self.kv.get(key)
        return item[1] if item else -2

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if self.kv.pop(key, None) is not None:
                removed += 1
        return removed

    async def scan_iter(self, match: str):
        prefix = match.removesuffix("*")
        for key in list(self.kv):
            if key.startswith(prefix):
                yield key

    def pipeline(self, transaction: bool = True):
        return _FakePipeline(self)

    async def zrem(self, key: str, member: str) -> int:
        return 1 if self.zsets.get(key, {}).pop(member, None) is not None else 0


@pytest.mark.asyncio
async def test_state_store_memory_and_redis_modes():
    mem_store = StateStore(None)
    await mem_store.set_json("pending", "101", {"category": "complaint"}, 60)
    assert await mem_store.get_json("pending", "101") == {"category": "complaint"}
    await mem_store.set_cooldown("cd", "101", 30)
    assert await mem_store.get_cooldown_remaining("cd", "101") > 0
    assert await mem_store.allow_sliding_window("rl", "ip", limit=2, window_seconds=60) is True
    assert await mem_store.allow_sliding_window("rl", "ip", limit=2, window_seconds=60) is True
    assert await mem_store.allow_sliding_window("rl", "ip", limit=2, window_seconds=60) is False

    fake_redis = _FakeRedis()
    redis_store = StateStore(fake_redis)  # type: ignore[arg-type]
    await redis_store.set_json("pending", "202", {"category": "suggestion"}, 900)
    assert await redis_store.get_json("pending", "202") == {"category": "suggestion"}
    assert await redis_store.allow_sliding_window("rl", "ip2", limit=1, window_seconds=60) is True
    assert await redis_store.allow_sliding_window("rl", "ip2", limit=1, window_seconds=60) is False


@pytest.mark.asyncio
async def test_redis_snapshot_cache_roundtrip_and_invalidation():
    fake_redis = _FakeRedis()
    snap = LMSSnapshot(
        fetched_at=datetime.now(timezone.utc),
        mode="cookie",
        courses=[CourseDTO(id=1, name="Algorithms")],
    )
    await aset_cached_snapshot("sqlite+aiosqlite:///a.db", 555, "cookie_abc", snap, redis_client=fake_redis)  # type: ignore[arg-type]
    loaded = await aget_cached_snapshot("sqlite+aiosqlite:///a.db", 555, "cookie_abc", redis_client=fake_redis)  # type: ignore[arg-type]
    assert loaded is not None
    assert loaded.courses[0].name == "Algorithms"

    await ainvalidate_user_snapshots("sqlite+aiosqlite:///a.db", 555, redis_client=fake_redis)  # type: ignore[arg-type]
    assert await aget_cached_snapshot("sqlite+aiosqlite:///a.db", 555, "cookie_abc", redis_client=fake_redis) is None  # type: ignore[arg-type]
