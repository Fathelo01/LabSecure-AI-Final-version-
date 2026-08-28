"""
LabSecure AI v2 — Redis Client Singleton
Provides a shared Redis connection with graceful in-memory fallback.

If REDIS_URL is not set or Redis is unreachable, all operations transparently
fall back to thread-safe in-memory equivalents so the application keeps running.
"""

import os
import time
import logging
import threading
from typing import Any, Optional

logger = logging.getLogger(__name__)

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

# ── Shared client ──────────────────────────────────────


class _InMemoryFallback:
    """
    Thread-safe in-memory fallback that emulates just the Redis commands we need.
    Used when Redis is unavailable. NOT suitable for multi-process deployments.
    """

    def __init__(self):
        self._store: dict[str, tuple[Any, Optional[float]]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[bytes]:
        with self._lock:
            if key not in self._store:
                return None
            value, expiry = self._store[key]
            if expiry and time.time() > expiry:
                del self._store[key]
                return None
            return value if isinstance(value, bytes) else str(value).encode()

    def set(self, key: str, value: Any, ex: Optional[int] = None) -> bool:
        with self._lock:
            expiry = time.time() + ex if ex else None
            self._store[key] = (value, expiry)
            return True

    def incr(self, key: str) -> int:
        with self._lock:
            if key not in self._store:
                self._store[key] = (1, None)
                return 1
            value, expiry = self._store[key]
            if expiry and time.time() > expiry:
                self._store[key] = (1, None)
                return 1
            new_val = int(value) + 1
            self._store[key] = (new_val, expiry)
            return new_val

    def expire(self, key: str, seconds: int) -> bool:
        with self._lock:
            if key not in self._store:
                return False
            value, _ = self._store[key]
            self._store[key] = (value, time.time() + seconds)
            return True

    def ttl(self, key: str) -> int:
        with self._lock:
            if key not in self._store:
                return -2
            _, expiry = self._store[key]
            if expiry is None:
                return -1
            remaining = int(expiry - time.time())
            return max(remaining, -2)

    def delete(self, *keys: str) -> int:
        with self._lock:
            count = 0
            for key in keys:
                if key in self._store:
                    del self._store[key]
                    count += 1
            return count

    def publish(self, channel: str, message: Any) -> int:
        # No-op in fallback mode — pub/sub not supported without Redis
        return 0

    def ping(self) -> bool:
        return True


_client = None
_fallback = _InMemoryFallback()
_using_fallback = False
_init_lock = threading.Lock()


def get_redis():
    """
    Return the shared Redis client (or in-memory fallback if Redis is unavailable).
    Thread-safe lazy initialization.
    """
    global _client, _using_fallback

    if _client is not None:
        return _client

    with _init_lock:
        if _client is not None:
            return _client

        try:
            import redis as _redis
            r = _redis.from_url(REDIS_URL, decode_responses=False, socket_connect_timeout=2)
            r.ping()
            _client = r
            _using_fallback = False
            logger.info(f"✓ Redis connected: {REDIS_URL}")
        except Exception as e:
            logger.warning(
                f"⚠️  Redis unavailable ({e}). Using an in-memory store instead.\n"
                "   This is fine for a single-process deployment. Two consequences:\n"
                "     • login rate limiting and MFA enrolment are per-process, so they\n"
                "       do not hold across multiple uvicorn workers or replicas;\n"
                "     • revoked sessions (logout, password change) are forgotten on\n"
                "       restart, so a stolen refresh token would work again.\n"
                "   Start Redis and set REDIS_URL to remove both."
            )
            _client = _fallback
            _using_fallback = True

    return _client


def is_using_fallback() -> bool:
    """
    True when the in-memory store is in use rather than a real Redis.

    This initialises the client if nothing has touched it yet. Reading the flag
    alone reported "connected" on a process that had never attempted a
    connection, which made /health actively misleading.
    """
    get_redis()
    return _using_fallback


def redis_status() -> dict:
    """Connection detail for /health, without leaking credentials from the URL."""
    fallback = is_using_fallback()
    safe_url = REDIS_URL.split("@")[-1] if "@" in REDIS_URL else REDIS_URL
    return {
        "backend": "in-memory" if fallback else "redis",
        "url": safe_url,
        "durable_session_revocation": not fallback,
        "shared_across_workers": not fallback,
    }
