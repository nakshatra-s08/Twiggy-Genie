"""Database-backed sliding-window rate limiter and trusted-proxy client IP extraction.

Shared across workers via the ``rate_limit_events`` table (zero Redis dependency).
``X-Forwarded-For`` is ONLY honored when the immediate peer IP matches ``TRUSTED_PROXY_IPS``,
walking right-to-left past trusted proxy hops to resist spoofed client headers.
"""

from __future__ import annotations

import hashlib
import ipaddress
import threading
import time
from collections import deque
from datetime import timedelta

from fastapi import Request
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import RateLimitEvent, utc_now


class SlidingWindowRateLimiter:
    """In-memory fallback limiter kept for unit tests and defense-in-depth."""

    def __init__(self, *, window_seconds: float = 60.0) -> None:
        self._window = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str, *, max_requests: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self._window
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= max_requests:
                retry_after = max(1, int(self._window - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            if len(self._buckets) > 4096:
                stale = [k for k, v in self._buckets.items() if not v or v[-1] <= cutoff]
                for k in stale:
                    self._buckets.pop(k, None)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


_sqlite_db_rate_limit_lock = threading.RLock()


def _check_db_rate_limit_locked(
    session: Session,
    *,
    bucket: str,
    client_key: str,
    max_requests: int,
    cutoff,
    now,
    window_seconds: float,
) -> tuple[bool, int]:
    session.execute(
        delete(RateLimitEvent).where(
            RateLimitEvent.bucket == bucket,
            RateLimitEvent.created_at <= cutoff,
        )
    )
    count = int(
        session.scalar(
            select(func.count(RateLimitEvent.id)).where(
                RateLimitEvent.bucket == bucket,
                RateLimitEvent.client_key == client_key,
                RateLimitEvent.created_at > cutoff,
            )
        )
        or 0
    )
    if count >= max_requests:
        oldest = session.scalar(
            select(func.min(RateLimitEvent.created_at)).where(
                RateLimitEvent.bucket == bucket,
                RateLimitEvent.client_key == client_key,
                RateLimitEvent.created_at > cutoff,
            )
        )
        session.commit()
        if oldest is not None:
            from app.commerce.confirmation import ensure_utc

            elapsed = (now - ensure_utc(oldest)).total_seconds()
            retry_after = max(1, int(window_seconds - elapsed) + 1)
        else:
            retry_after = max(1, int(window_seconds))
        return False, retry_after

    session.add(RateLimitEvent(bucket=bucket, client_key=client_key, created_at=now))
    session.commit()
    return True, 0


def check_db_rate_limit(
    session: Session,
    *,
    bucket: str,
    client_key: str,
    max_requests: int,
    window_seconds: float = 60.0,
) -> tuple[bool, int]:
    """Shared sliding-window check serialized per key across PostgreSQL workers."""
    now = utc_now()
    cutoff = now - timedelta(seconds=window_seconds)
    norm_bucket = bucket[:32]
    norm_key = client_key[:128]
    if session.get_bind().dialect.name == "postgresql":
        # Transaction-scoped advisory lock closes the count-then-insert race across workers.
        material = f"{norm_bucket}\0{norm_key}".encode("utf-8")
        lock_id = int.from_bytes(
            hashlib.blake2b(material, digest_size=8).digest(), "big", signed=True
        )
        session.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})
        return _check_db_rate_limit_locked(
            session,
            bucket=norm_bucket,
            client_key=norm_key,
            max_requests=max_requests,
            cutoff=cutoff,
            now=now,
            window_seconds=window_seconds,
        )

    # SQLite is prohibited in production; this only coordinates same-process local tests/dev.
    with _sqlite_db_rate_limit_lock:
        return _check_db_rate_limit_locked(
            session,
            bucket=norm_bucket,
            client_key=norm_key,
            max_requests=max_requests,
            cutoff=cutoff,
            now=now,
            window_seconds=window_seconds,
        )


def _ip_matches_trusted(ip_str: str, trusted_entries: list[str]) -> bool:
    if not trusted_entries:
        return False
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    for entry in trusted_entries:
        try:
            if "/" in entry:
                if ip_obj in ipaddress.ip_network(entry, strict=False):
                    return True
            else:
                if ip_obj == ipaddress.ip_address(entry):
                    return True
        except ValueError:
            continue
    return False


def get_client_ip(request: Request, settings: Settings | None = None) -> str:
    """Resolve client IP without trusting arbitrary ``X-Forwarded-For`` headers.

    ``X-Forwarded-For`` is ignored unless the immediate socket peer IP is explicitly
    listed in ``settings.trusted_proxy_list``. When trusted, walks right-to-left skipping
    trusted proxy hops and returns the first untrusted client IP.
    """
    peer_ip = request.client.host if (request.client and request.client.host) else "unknown"
    trusted = settings.trusted_proxy_list if settings is not None else []
    if not trusted or not _ip_matches_trusted(peer_ip, trusted):
        return peer_ip

    forwarded = request.headers.get("X-Forwarded-For")
    if not forwarded:
        return peer_ip

    hops = [part.strip() for part in forwarded.split(",") if part.strip()]
    for hop in reversed(hops):
        if not _ip_matches_trusted(hop, trusted):
            return hop
    return hops[0] if hops else peer_ip


eval_rate_limiter = SlidingWindowRateLimiter(window_seconds=60.0)
signup_rate_limiter = SlidingWindowRateLimiter(window_seconds=60.0)
login_rate_limiter = SlidingWindowRateLimiter(window_seconds=60.0)


def reset_all_rate_limiters(session: Session | None = None) -> None:
    eval_rate_limiter.reset()
    signup_rate_limiter.reset()
    login_rate_limiter.reset()
    if session is not None:
        session.execute(delete(RateLimitEvent))
        session.commit()
