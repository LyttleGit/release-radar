"""Monotonic rate limiters and Retry-After header parsing."""

from __future__ import annotations

import email.utils
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime


class MonotonicRateLimiter:
    """Thread-safe monotonic interval rate limiter.

    Enforces a minimum spacing between consecutive requests (e.g. 1.10s for
    MusicBrainz's strict 1 req/sec rule or 1.05s for Discogs's 60 req/min PAT
    limit) and supports adaptive slowdown when upstream rate-limit headers report
    low remaining quota.
    """

    def __init__(
        self,
        min_interval_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if min_interval_seconds < 0:
            raise ValueError("min_interval_seconds must be non-negative")
        self._base_interval = float(min_interval_seconds)
        self._current_interval = float(min_interval_seconds)
        self._clock = clock
        self._sleeper = sleeper
        self._lock = threading.Lock()
        self._next_allowed_at: float = 0.0

    @property
    def base_interval(self) -> float:
        return self._base_interval

    @property
    def current_interval(self) -> float:
        with self._lock:
            return self._current_interval

    def set_adaptive_interval(self, interval_seconds: float) -> None:
        """Adjust the active interval (never below base_interval)."""
        with self._lock:
            self._current_interval = max(self._base_interval, float(interval_seconds))

    def reset_interval(self) -> None:
        """Restore active interval back to base_interval."""
        with self._lock:
            self._current_interval = self._base_interval

    def defer(self, delay_seconds: float) -> None:
        """Push back the next allowed request timestamp by at least delay_seconds."""
        if delay_seconds <= 0:
            return
        with self._lock:
            now = self._clock()
            self._next_allowed_at = max(self._next_allowed_at, now + delay_seconds)

    def acquire(self) -> float:
        """Block until the next request slot is permitted. Returns seconds slept."""
        with self._lock:
            now = self._clock()
            wait_seconds = max(0.0, self._next_allowed_at - now)
            if wait_seconds > 0:
                self._sleeper(wait_seconds)
                now = self._clock()
            self._next_allowed_at = now + self._current_interval
            return wait_seconds


def parse_retry_after(
    header_value: str | None,
    *,
    now_utc: datetime | None = None,
    max_wait_seconds: float = 60.0,
) -> float | None:
    """Parse an HTTP Retry-After header (delta-seconds or HTTP-date)."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None

    try:
        seconds = float(raw)
        return max(0.0, min(seconds, max_wait_seconds))
    except ValueError:
        pass

    try:
        parsed_dt = email.utils.parsedate_to_datetime(raw)
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=UTC)
        ref_now = now_utc or datetime.now(UTC)
        delta = (parsed_dt - ref_now).total_seconds()
        return max(0.0, min(delta, max_wait_seconds))
    except (TypeError, ValueError, OverflowError):
        return None
