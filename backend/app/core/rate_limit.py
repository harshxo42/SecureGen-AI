"""Lightweight Redis-backed sliding/fixed-window rate limiter with in-memory fallback for unit tests."""
import threading
import time
import redis
from fastapi import Request

from app.core.config import get_settings

_MEM_LOCK = threading.Lock()
_MEM_BUCKETS: dict[str, tuple[int, float]] = {}
_REDIS_CLIENT: redis.Redis | None = None


def _get_redis() -> redis.Redis | None:
    global _REDIS_CLIENT
    settings = get_settings()
    if settings.ENVIRONMENT == "test":
        return None
    if _REDIS_CLIENT is None:
        _REDIS_CLIENT = redis.Redis.from_url(
            settings.REDIS_URL,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
    return _REDIS_CLIENT


def reset_in_memory_rate_limits() -> None:
    """Clear in-memory rate limit buckets between unit tests."""
    with _MEM_LOCK:
        _MEM_BUCKETS.clear()


def get_client_ip(request: Request) -> str:
    """Extract client IP propagated by Nginx edge proxy or fallback to socket peer."""
    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        return real_ip.strip()
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _increment_counter(key: str, window_seconds: int) -> int:
    client = _get_redis()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.incr(key)
            pipe.expire(key, window_seconds, nx=True)
            count, _ = pipe.execute()
            return int(count)
        except Exception:
            pass

    now = time.monotonic()
    with _MEM_LOCK:
        cur = _MEM_BUCKETS.get(key)
        if cur is None or cur[1] <= now:
            _MEM_BUCKETS[key] = (1, now + window_seconds)
            return 1
        new_count = cur[0] + 1
        _MEM_BUCKETS[key] = (new_count, cur[1])
        return new_count


def check_invalid_auth_rate_limit(request: Request, max_failures: int = 10, window_seconds: int = 60) -> bool:
    """Record an invalid/expired/forged auth attempt for client IP; return True if rate-limited."""
    ip = get_client_ip(request)
    count = _increment_counter(f"rl:bad_auth:{ip}", window_seconds)
    return count > max_failures


def is_invalid_auth_rate_limited(request: Request, max_failures: int = 10, window_seconds: int = 60) -> bool:
    """Check without incrementing whether client IP is already blocked for excessive invalid tokens."""
    ip = get_client_ip(request)
    key = f"rl:bad_auth:{ip}"
    client = _get_redis()
    if client is not None:
        try:
            val = client.get(key)
            return int(val) > max_failures if val is not None else False
        except Exception:
            pass
    now = time.monotonic()
    with _MEM_LOCK:
        cur = _MEM_BUCKETS.get(key)
        return cur is not None and cur[1] > now and cur[0] > max_failures


def check_user_action_rate_limit(
    user_id: str, scope: str, max_requests: int, window_seconds: int
) -> bool:
    """Enforce per-verified-user rate limit independent of token rotation."""
    count = _increment_counter(f"rl:user:{scope}:{user_id}", window_seconds)
    return count > max_requests
