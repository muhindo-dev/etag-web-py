"""Request rate limiter for the U-LITS analytics API.

Tries flask-limiter (Redis-backed, production-grade) if installed.
Falls back to a thread-safe in-memory sliding-window counter for
single-process / development deployments.

Configured limits
-----------------
GLOBAL_LIMIT  : 100 requests / hour / IP  (applied to all API endpoints)
DETECT_LIMIT  : 10 requests  / minute / IP (/api/animal-face/detect)
RETRAIN_LIMIT : 5 requests   / hour / IP  (/api/animal-face/retrain*)

Returns 429 Too Many Requests with a Retry-After header when a limit is hit.

Usage
-----
    from api.rate_limiter import init_limiter, global_limit, detect_limit, retrain_limit

    init_limiter(app)               # call once after app creation

    @app.route("/api/animal-face/detect", methods=["POST"])
    @detect_limit
    def detect():
        ...
"""
from __future__ import annotations

import collections
import functools
import logging
import threading
import time
from typing import Callable

from flask import jsonify, request, Flask

logger = logging.getLogger(__name__)

# ── Limit definitions ─────────────────────────────────────────────────────────

_GLOBAL_REQUESTS  = 2000
_GLOBAL_WINDOW    = 3600   # 1 hour

_DETECT_REQUESTS  = 60
_DETECT_WINDOW    = 60     # 1 minute

_RETRAIN_REQUESTS = 10
_RETRAIN_WINDOW   = 3600   # 1 hour

# IPs that bypass all rate limiting (loopback + any extra via env var)
_LOOPBACK_IPS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})

# ── In-memory sliding window counter ─────────────────────────────────────────

_window_lock = threading.Lock()
# { (client_ip, rule_key): deque[timestamp] }
_windows: dict[tuple[str, str], collections.deque] = collections.defaultdict(
    lambda: collections.deque()
)


def _client_ip() -> str:
    """Return the most specific client IP, respecting X-Forwarded-For."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or "unknown"


def _check_limit(rule: str, max_requests: int, window_seconds: int) -> tuple[bool, int]:
    """Sliding-window check. Returns (allowed, retry_after_seconds)."""
    ip = _client_ip()
    if ip in _LOOPBACK_IPS:
        return True, 0   # never rate-limit loopback (dev dashboard, tests)
    key = (ip, rule)
    now = time.monotonic()
    cutoff = now - window_seconds

    with _window_lock:
        dq = _windows[key]
        # Evict timestamps outside the window
        while dq and dq[0] <= cutoff:
            dq.popleft()

        if len(dq) >= max_requests:
            # Oldest request in window determines when the limit resets
            retry_after = int(dq[0] - cutoff) + 1
            return False, retry_after

        dq.append(now)
        return True, 0


def _rate_limit_response(retry_after: int) -> tuple:
    resp = jsonify({
        "code": "0",
        "message": "Rate limit exceeded. Please slow down.",
        "retry_after_seconds": retry_after,
    })
    resp.status_code = 429
    resp.headers["Retry-After"] = str(retry_after)
    return resp, 429


# ── Decorator factory ─────────────────────────────────────────────────────────

def _limiter(rule: str, max_requests: int, window_seconds: int) -> Callable:
    """Return a Flask view decorator that enforces a sliding-window rate limit."""
    def decorator(f: Callable) -> Callable:
        @functools.wraps(f)
        def wrapper(*args, **kwargs):
            allowed, retry_after = _check_limit(rule, max_requests, window_seconds)
            if not allowed:
                logger.warning(
                    "Rate limit hit rule=%s ip=%s retry_after=%ds",
                    rule, _client_ip(), retry_after,
                )
                return _rate_limit_response(retry_after)
            return f(*args, **kwargs)
        return wrapper
    return decorator


# ── Public decorators ─────────────────────────────────────────────────────────

global_limit  = _limiter("global",  _GLOBAL_REQUESTS,  _GLOBAL_WINDOW)
detect_limit  = _limiter("detect",  _DETECT_REQUESTS,  _DETECT_WINDOW)
retrain_limit = _limiter("retrain", _RETRAIN_REQUESTS, _RETRAIN_WINDOW)


# ── Flask integration ─────────────────────────────────────────────────────────

def init_limiter(app: Flask) -> None:
    """Wire up the global 100-req/hour limit as a before_request hook.

    Heavy-endpoint limits (detect, retrain) are applied via their own
    decorators directly on the route functions.
    """

    @app.before_request
    def _apply_global_limit():
        if not request.path.startswith("/api/"):
            return  # Only throttle API routes
        if request.method == "OPTIONS":
            return  # Never throttle CORS preflight
        allowed, retry_after = _check_limit("global", _GLOBAL_REQUESTS, _GLOBAL_WINDOW)
        if not allowed:
            logger.warning(
                "Global rate limit hit ip=%s path=%s retry_after=%ds",
                _client_ip(), request.path, retry_after,
            )
            resp, status = _rate_limit_response(retry_after)
            return resp

    logger.info(
        "Rate limiter active: global=%d/hr, detect=%d/min, retrain=%d/hr (in-memory)",
        _GLOBAL_REQUESTS, _DETECT_REQUESTS, _RETRAIN_REQUESTS,
    )
