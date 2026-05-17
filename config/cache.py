"""In-process TTL cache for expensive computations.

Uses cachetools TTLCache when available; falls back to a no-op cache
that computes on every call (so cachetools is optional).

Usage
-----
    from config.cache import cached_result, invalidate

    @cached_result("farm_summary", ttl=300)
    def get_farm_summary(farm_id: int) -> dict: ...

    invalidate("farm_summary")   # clear all entries for this namespace
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

try:
    from cachetools import TTLCache
    _CACHETOOLS = True
except ImportError:
    _CACHETOOLS = False
    logger.info("cachetools not installed; caching disabled (results always recomputed)")

F = TypeVar("F", bound=Callable[..., Any])

# Global registry: namespace → TTLCache
_CACHES: dict[str, Any] = {}
_LOCK = threading.Lock()

_DEFAULT_MAXSIZE = 128
_DEFAULT_TTL = 300   # 5 minutes


def _get_cache(namespace: str, ttl: int = _DEFAULT_TTL, maxsize: int = _DEFAULT_MAXSIZE):
    """Return (or create) the TTLCache for this namespace."""
    with _LOCK:
        if namespace not in _CACHES:
            if _CACHETOOLS:
                _CACHES[namespace] = TTLCache(maxsize=maxsize, ttl=ttl)
            else:
                _CACHES[namespace] = None  # sentinel — no-op
    return _CACHES[namespace]


def _cache_key(*args, **kwargs) -> str:
    """Stable string key from function arguments."""
    try:
        raw = json.dumps({"a": args, "k": kwargs}, sort_keys=True, default=str)
        return hashlib.md5(raw.encode()).hexdigest()  # noqa: S324 — not crypto
    except Exception:
        return str(args) + str(kwargs)


def cached_result(namespace: str, ttl: int = _DEFAULT_TTL, maxsize: int = _DEFAULT_MAXSIZE):
    """Decorator that caches function return values by argument hash.

    Parameters
    ----------
    namespace : logical group name (used to invalidate all entries together)
    ttl       : seconds before a cache entry expires
    maxsize   : max number of distinct argument sets to cache

    Example
    -------
    @cached_result("farm_summary", ttl=300)
    def get_farm_summary(farm_id: int) -> dict:
        ...
    """
    def decorator(fn: F) -> F:
        def wrapper(*args, **kwargs):
            cache = _get_cache(namespace, ttl=ttl, maxsize=maxsize)
            if cache is None:
                return fn(*args, **kwargs)

            key = _cache_key(*args, **kwargs)
            with _LOCK:
                if key in cache:
                    return cache[key]

            result = fn(*args, **kwargs)

            with _LOCK:
                try:
                    cache[key] = result
                except Exception:
                    pass   # cache full or eviction in progress

            return result

        wrapper.__wrapped__ = fn  # type: ignore[attr-defined]
        wrapper.__name__ = fn.__name__
        return wrapper  # type: ignore[return-value]

    return decorator


def invalidate(namespace: str) -> int:
    """Clear all cached entries for a namespace. Returns number cleared."""
    with _LOCK:
        cache = _CACHES.get(namespace)
        if cache is None:
            return 0
        n = len(cache)
        cache.clear()
    return n


def invalidate_all() -> None:
    """Clear all caches."""
    with _LOCK:
        for cache in _CACHES.values():
            if cache is not None:
                cache.clear()


def cache_stats() -> dict[str, dict]:
    """Return size and maxsize for each namespace."""
    stats = {}
    with _LOCK:
        for ns, cache in _CACHES.items():
            if cache is not None:
                stats[ns] = {
                    "size": len(cache),
                    "maxsize": cache.maxsize,
                    "ttl": cache.ttl,
                }
            else:
                stats[ns] = {"size": 0, "maxsize": 0, "ttl": 0, "disabled": True}
    return stats
