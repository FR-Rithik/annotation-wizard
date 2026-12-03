"""Small process-local sliding-window limits for guest authentication endpoints."""

from __future__ import annotations

import hashlib
import ipaddress
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import Request


@dataclass(frozen=True)
class RateLimit:
    key: str
    maximum: int


class AuthRateLimiter:
    """Bounded in-memory limiter; the deployment runs one API process per host."""

    def __init__(self, max_buckets: int = 20_000) -> None:
        self._max_buckets = max_buckets
        self._events: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def check(self, limits: Sequence[RateLimit], window_seconds: int) -> int | None:
        now = time.monotonic()
        with self._lock:
            retry_after = 0
            for limit in limits:
                bucket = self._events.get(limit.key)
                if bucket is None:
                    continue
                while bucket and now - bucket[0] >= window_seconds:
                    bucket.popleft()
                if len(bucket) >= limit.maximum:
                    retry_after = max(
                        retry_after,
                        max(1, int(window_seconds - (now - bucket[0]))),
                    )
            if retry_after:
                return retry_after

            for limit in limits:
                bucket = self._events.setdefault(limit.key, deque())
                bucket.append(now)
                self._events.move_to_end(limit.key)

            while len(self._events) > self._max_buckets:
                self._events.popitem(last=False)
            return None

    def reset(self) -> None:
        """Clear limiter state for deterministic test isolation."""
        with self._lock:
            self._events.clear()


auth_rate_limiter = AuthRateLimiter()


def account_limit_key(namespace: str, email: str) -> str:
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()
    return f"{namespace}:account:{digest}"


def request_client_ip(request: Request) -> str:
    """Use the address set by the trusted reverse proxy, when it is valid."""
    forwarded_ip = request.headers.get("X-Real-IP")
    if forwarded_ip:
        try:
            return str(ipaddress.ip_address(forwarded_ip.strip()))
        except ValueError:
            pass
    host = request.client.host if request.client else None
    if host:
        try:
            return str(ipaddress.ip_address(host))
        except ValueError:
            pass
    return "unknown"
