"""Atomic token-bucket rate limiter (Redis Lua in server mode, in-memory in local mode)."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

_LUA_TOKEN_BUCKET = (
    """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_rate = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local requested = tonumber(ARGV[4])

local data = redis.call("HMGET", key, "tokens", "last_ts")
local tokens = tonumber(data[1])
local last_ts = tonumber(data[2])

if tokens == nil then
    tokens = capacity
    last_ts = now
else
    local elapsed = math.max(0, now - last_ts)
    tokens = math.min(capacity, tokens + elapsed * refill_rate)
    last_ts = now
end

local allowed = 0
local retry_after = 0
if tokens >= requested then
    tokens = tokens - requested
    allowed = 1
else
    local deficit = requested - tokens
    if refill_rate > 0 then
        retry_after = math.ceil(deficit / refill_rate)
    else
        retry_after = 60
    end
end

redis.call("HMSET", key, "tokens", tokens, "last_ts", last_ts)
local ttl = math.max(60, math.ceil(capacity / math.max(refill_rate, 0.001)) * 2)
redis.call("EXPIRE", key, ttl)
return {allowed, tokens, retry_after}
"""  # noqa: S105
)


@dataclass(frozen=True)
class RateLimitResult:
    """Result of a rate-limit token consumption check."""

    allowed: bool
    remaining: float
    retry_after_s: int


class RateLimiter:
    """Token-bucket rate limiter supporting Redis atomic Lua or in-memory fallback."""

    def __init__(self, redis_client: Any | None = None) -> None:
        self._redis = redis_client
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = asyncio.Lock()

    async def check(
        self,
        key: str,
        *,
        capacity: int,
        refill_per_s: float,
        cost: int = 1,
    ) -> RateLimitResult:
        """Attempt to consume `cost` tokens from bucket `key`."""
        if self._redis is not None:
            now = time.time()
            res = await self._redis.eval(
                _LUA_TOKEN_BUCKET,
                1,
                f"rl:{key}",
                str(capacity),
                str(refill_per_s),
                str(now),
                str(cost),
            )
            allowed = int(res[0]) == 1
            remaining = float(res[1])
            retry_after = int(res[2])
            return RateLimitResult(
                allowed=allowed,
                remaining=remaining,
                retry_after_s=max(0, retry_after),
            )

        async with self._lock:
            now = time.monotonic()
            tokens, last_ts = self._buckets.get(key, (float(capacity), now))
            elapsed = max(0.0, now - last_ts)
            tokens = min(float(capacity), tokens + elapsed * refill_per_s)
            if tokens >= cost:
                tokens -= cost
                self._buckets[key] = (tokens, now)
                return RateLimitResult(allowed=True, remaining=tokens, retry_after_s=0)
            deficit = cost - tokens
            retry_after = max(1, int((deficit / max(refill_per_s, 1e-6)) + 0.999))
            self._buckets[key] = (tokens, now)
            return RateLimitResult(allowed=False, remaining=tokens, retry_after_s=retry_after)
