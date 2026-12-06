"""In-memory sliding-window rate limiting and client IP extraction.

The module has no dependency. It keeps bounded per-key state in memory and
does not bind to an HTTP framework or external data store.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = [
    "MemoryRateLimiter",
    "RateLimitDecision",
    "RateLimitRule",
    "client_ip",
]


@dataclass(frozen=True, slots=True)
class RateLimitRule:
    """Define the maximum allowed cost within one sliding window."""

    limit: int
    window_seconds: float

    def __post_init__(self) -> None:
        """Validate the limit and window duration.

        Raises:
            ValueError: If `limit` is less than 1 or `window_seconds` is not
                a finite number above zero.

        """
        if isinstance(self.limit, bool) or self.limit < 1:
            msg = "The rate limit must be 1 or more."
            raise ValueError(msg)
        if (
            isinstance(self.window_seconds, bool)
            or not math.isfinite(self.window_seconds)
            or self.window_seconds <= 0
        ):
            msg = "The window duration must be a finite number above zero."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Report the result of one rate limit check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after: int


@dataclass(slots=True)
class _WindowState:
    window_index: int
    window_seconds: float
    previous_count: int
    current_count: int


def _retry_after_seconds(
    *,
    rule: RateLimitRule,
    weight: float,
    previous_count: int,
    current_count: int,
    cost: int,
) -> int:
    window_seconds = rule.window_seconds
    limit = rule.limit
    if cost > limit:
        return max(1, math.ceil(window_seconds))
    if current_count + cost <= limit:
        weighted = previous_count * weight + current_count
        wait_seconds = window_seconds * (weighted + cost - limit) / previous_count
    else:
        remaining_in_window = window_seconds * weight
        next_window_wait = (
            window_seconds * (current_count + cost - limit) / current_count
        )
        wait_seconds = remaining_in_window + next_window_wait
    return max(1, math.ceil(wait_seconds))


class MemoryRateLimiter:
    """Apply sliding-window counter limits in thread-safe bounded memory."""

    def __init__(
        self,
        max_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create a limiter with an LRU key cap and monotonic clock.

        Raises:
            ValueError: If `max_keys` is less than 1.

        """
        if isinstance(max_keys, bool) or max_keys < 1:
            msg = "The maximum key count must be 1 or more."
            raise ValueError(msg)
        self._max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _WindowState] = OrderedDict()

    def check(
        self,
        key: str,
        rule: RateLimitRule,
        *,
        cost: int = 1,
    ) -> RateLimitDecision:
        """Check whether `key` can consume `cost` units under `rule`.

        When the check rejects the request, counters do not increase and
        `retry_after` is at least 1 second.

        Raises:
            ValueError: If `cost` is less than 1.

        """
        if isinstance(cost, bool) or cost < 1:
            msg = "The request cost must be 1 or more."
            raise ValueError(msg)

        window = rule.window_seconds

        with self._lock:
            now = self._clock()
            window_index = math.floor(now / window)
            weight = max(0.0, min(1.0, 1.0 - (now - window_index * window) / window))
            state = self._entries.get(key)
            if state is not None:
                self._entries.move_to_end(key)

            if state is None or state.window_seconds != window:
                previous_count = 0
                current_count = 0
            elif window_index == state.window_index:
                previous_count = state.previous_count
                current_count = state.current_count
            elif window_index == state.window_index + 1:
                previous_count = state.current_count
                current_count = 0
            else:
                previous_count = 0
                current_count = 0

            weighted = previous_count * weight + current_count
            if weighted + cost > rule.limit:
                retry_after = _retry_after_seconds(
                    rule=rule,
                    weight=weight,
                    previous_count=previous_count,
                    current_count=current_count,
                    cost=cost,
                )
                return RateLimitDecision(
                    allowed=False,
                    limit=rule.limit,
                    remaining=0,
                    retry_after=retry_after,
                )

            self._entries[key] = _WindowState(
                window_index=window_index,
                window_seconds=window,
                previous_count=previous_count,
                current_count=current_count + cost,
            )
            if len(self._entries) > self._max_keys:
                self._entries.popitem(last=False)

        remaining = max(0, math.floor(rule.limit - (weighted + cost)))
        return RateLimitDecision(
            allowed=True,
            limit=rule.limit,
            remaining=remaining,
            retry_after=0,
        )

    def reset(self) -> None:
        """Remove all tracked keys and counters from memory."""
        with self._lock:
            self._entries.clear()


def client_ip(headers: Mapping[str, str], remote_addr: str | None = None) -> str:
    """Return the client IP address from request headers or a peer address.

    Header names are matched without case sensitivity in this order:
    `cf-connecting-ip`, the first non-empty comma-separated value of
    `x-forwarded-for`, `x-real-ip`, `remote_addr`, and finally `"unknown"`.
    """
    normalized = {name.lower(): value for name, value in headers.items()}
    cf_ip = normalized.get("cf-connecting-ip", "").strip()
    if cf_ip:
        return cf_ip
    forwarded_for = normalized.get("x-forwarded-for", "")
    for part in forwarded_for.split(","):
        candidate = part.strip()
        if candidate:
            return candidate
    real_ip = normalized.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    if remote_addr is not None:
        peer = remote_addr.strip()
        if peer:
            return peer
    return "unknown"
