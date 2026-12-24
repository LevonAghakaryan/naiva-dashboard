"""Failed-attempt limiter for login, 2FA and emails (sliding window, per key).

FailureLimiter lives in one process's memory (fine for one server process; resets on restart).
RedisFailureLimiter shares the counters between workers/servers: set REDIS_URL (make_limiter picks it).

Keys whose window is empty are dropped, and the table has a hard size cap, so random keys (an attacker
trying millions of logins) can't grow memory without bound.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from collections import deque

log = logging.getLogger(__name__)

MAX_KEYS = 100_000


class FailureLimiter:
    def __init__(self, max_failures: int, window_seconds: float, max_keys: int = MAX_KEYS):
        self.max_failures = max_failures
        self.window = window_seconds
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _count(self, key: str, now: float) -> int:
        hits = self._hits.get(key)
        if hits is None:
            return 0
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if not hits:
            del self._hits[key]
            return 0
        return len(hits)

    def _evict(self, now: float) -> None:
        """Over the cap: drop expired keys first, then the oldest ones."""
        for key in list(self._hits):
            self._count(key, now)
        while len(self._hits) >= self.max_keys:
            del self._hits[next(iter(self._hits))]

    def blocked(self, *keys: str, limit: int | None = None) -> bool:
        """True when any key has `limit` (default max_failures) failures inside the window."""
        now = time.monotonic()
        wanted = self.max_failures if limit is None else limit
        with self._lock:
            return any(self._count(k, now) >= wanted for k in keys)

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                if k not in self._hits:
                    if len(self._hits) >= self.max_keys:
                        self._evict(now)
                    self._hits[k] = deque()
                self._hits[k].append(now)

    def clear(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._hits.pop(k, None)

    def clear_prefix(self, *prefixes: str) -> None:
        """Drops every key that starts with one of these (e.g. all "pair:<login>|<ip>" keys of a login)."""
        with self._lock:
            for k in [k for k in self._hits if k.startswith(prefixes)]:
                del self._hits[k]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class RedisFailureLimiter:
    """The same limiter shared by every worker and server through Redis (REDIS_URL): one sorted set per key,
    scored by time. If Redis is unreachable it falls back to this process's memory (logged), so a Redis
    outage never blocks every login."""

    def __init__(self, name: str, max_failures: int, window_seconds: float, client=None, url: str = ""):
        self.name = name
        self.max_failures = max_failures
        self.window = window_seconds
        self._fallback = FailureLimiter(max_failures, window_seconds)
        if client is None:
            import redis  # only needed when REDIS_URL is set
            client = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)
        self.r = client

    def _k(self, key: str) -> str:
        return f"creatorly:rl:{self.name}:{key}"

    def _down(self, exc: Exception) -> None:
        log.warning("rate limiter: Redis unavailable (%s), using process memory", exc.__class__.__name__)

    def blocked(self, *keys: str, limit: int | None = None) -> bool:
        wanted = self.max_failures if limit is None else limit
        now = time.time()
        try:
            pipe = self.r.pipeline()
            for k in keys:
                pipe.zremrangebyscore(self._k(k), 0, now - self.window)
                pipe.zcard(self._k(k))
            counts = pipe.execute()[1::2]
        except Exception as exc:  # noqa: BLE001 — any Redis error → memory
            self._down(exc)
            return self._fallback.blocked(*keys, limit=limit)
        return any(c >= wanted for c in counts)

    def fail(self, *keys: str) -> None:
        now = time.time()
        try:
            pipe = self.r.pipeline()
            for k in keys:
                pipe.zadd(self._k(k), {f"{now}:{secrets.token_hex(4)}": now})
                pipe.expire(self._k(k), int(self.window) + 1)
            pipe.execute()
        except Exception as exc:  # noqa: BLE001
            self._down(exc)
            self._fallback.fail(*keys)

    def clear(self, *keys: str) -> None:
        try:
            if keys:
                self.r.delete(*(self._k(k) for k in keys))
        except Exception as exc:  # noqa: BLE001
            self._down(exc)
        self._fallback.clear(*keys)

    def clear_prefix(self, *prefixes: str) -> None:
        try:
            for p in prefixes:
                for key in self.r.scan_iter(match=self._k(p) + "*", count=500):
                    self.r.delete(key)
        except Exception as exc:  # noqa: BLE001
            self._down(exc)
        self._fallback.clear_prefix(*prefixes)

    def reset(self) -> None:
        try:
            for key in self.r.scan_iter(match=self._k("*"), count=500):
                self.r.delete(key)
        except Exception as exc:  # noqa: BLE001
            self._down(exc)
        self._fallback.reset()


def make_limiter(name: str, max_failures: int, window_seconds: float):
    """Redis when REDIS_URL is set (several workers / servers), else process memory."""
    from core.config import settings
    if settings.redis_url.strip():
        return RedisFailureLimiter(name, max_failures, window_seconds, url=settings.redis_url.strip())
    return FailureLimiter(max_failures, window_seconds)
