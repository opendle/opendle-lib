"""Check in-memory sliding-window rate limiting and client IP extraction."""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor

import pytest

from opendle.rate_limit import (
    MemoryRateLimiter,
    RateLimitDecision,
    RateLimitRule,
    client_ip,
)


class ManualClock:
    """Provide a deterministic monotonic clock for rate limit tests."""

    def __init__(self, current: float = 0.0) -> None:
        """Start the clock at `current` seconds."""
        self.current = current

    def __call__(self) -> float:
        """Return the current clock value."""
        return self.current

    def advance(self, seconds: float) -> None:
        """Move the clock forward by `seconds`."""
        self.current += seconds


def test_rule_validation_rejects_invalid_values() -> None:
    """A rule requires a positive integer limit and finite positive window."""
    with pytest.raises(ValueError, match="limit"):
        RateLimitRule(limit=0, window_seconds=10.0)
    with pytest.raises(ValueError, match="limit"):
        RateLimitRule(limit=True, window_seconds=10.0)
    with pytest.raises(ValueError, match="window"):
        RateLimitRule(limit=1, window_seconds=0.0)
    with pytest.raises(ValueError, match="window"):
        RateLimitRule(limit=1, window_seconds=-5.0)
    with pytest.raises(ValueError, match="window"):
        RateLimitRule(limit=1, window_seconds=math.inf)
    with pytest.raises(ValueError, match="window"):
        RateLimitRule(limit=1, window_seconds=math.nan)
    with pytest.raises(ValueError, match="window"):
        RateLimitRule(limit=1, window_seconds=True)


def test_limiter_validation_rejects_bad_max_keys_and_cost() -> None:
    """The limiter rejects non-positive key caps and non-positive costs."""
    with pytest.raises(ValueError, match="key"):
        MemoryRateLimiter(max_keys=0)
    with pytest.raises(ValueError, match="key"):
        MemoryRateLimiter(max_keys=True)

    limiter = MemoryRateLimiter()
    rule = RateLimitRule(limit=5, window_seconds=10.0)
    with pytest.raises(ValueError, match="cost"):
        limiter.check("client", rule, cost=0)
    with pytest.raises(ValueError, match="cost"):
        limiter.check("client", rule, cost=False)


def test_sliding_window_weighted_average_and_non_incrementing_rejects() -> None:
    """Rejected checks do not change counts and decay matches weighted math."""
    clock = ManualClock(0.0)
    limiter = MemoryRateLimiter(clock=clock)
    rule = RateLimitRule(limit=5, window_seconds=10.0)

    for expected_remaining in (4, 3, 2, 1, 0):
        decision = limiter.check("user-1", rule)
        assert decision == RateLimitDecision(
            allowed=True,
            limit=5,
            remaining=expected_remaining,
            retry_after=0,
        )

    rejected = limiter.check("user-1", rule)
    assert rejected == RateLimitDecision(
        allowed=False,
        limit=5,
        remaining=0,
        retry_after=12,
    )
    # Repeated rejections must not increase the counter or extend wait time.
    assert limiter.check("user-1", rule) == rejected

    # Half a second into the next window, weight is 0.95 -> weighted = 4.75.
    clock.current = 10.5
    early_next = limiter.check("user-1", rule)
    assert early_next == RateLimitDecision(
        allowed=False,
        limit=5,
        remaining=0,
        retry_after=2,
    )

    # At t=12.0, weight is 0.80 -> weighted = 4.0, so 1 unit fits exactly.
    clock.current = 12.0
    allowed_after_decay = limiter.check("user-1", rule)
    assert allowed_after_decay == RateLimitDecision(
        allowed=True,
        limit=5,
        remaining=0,
        retry_after=0,
    )

    # Halfway through the window, weighted = 5 * 0.5 + 1 = 3.5 -> 1 unit left.
    clock.current = 15.0
    mid_window = limiter.check("user-1", rule)
    assert mid_window == RateLimitDecision(
        allowed=True,
        limit=5,
        remaining=0,
        retry_after=0,
    )


def test_skipped_windows_and_window_change_reset_counters() -> None:
    """A gap of two or more windows or a new window length clears old counts."""
    clock = ManualClock(0.0)
    limiter = MemoryRateLimiter(clock=clock)
    rule = RateLimitRule(limit=2, window_seconds=10.0)

    assert limiter.check("k", rule, cost=2).allowed is True
    assert limiter.check("k", rule).allowed is False

    # Skip more than one full window: previous and current counts clear.
    clock.current = 25.0
    after_gap = limiter.check("k", rule)
    assert after_gap == RateLimitDecision(
        allowed=True,
        limit=2,
        remaining=1,
        retry_after=0,
    )

    # Changing the window duration for the same key starts fresh.
    different_rule = RateLimitRule(limit=2, window_seconds=30.0)
    changed = limiter.check("k", different_rule)
    assert changed == RateLimitDecision(
        allowed=True,
        limit=2,
        remaining=1,
        retry_after=0,
    )


def test_cost_above_limit_and_reset_behavior() -> None:
    """A cost above the limit is always rejected and reset clears all keys."""
    clock = ManualClock(0.0)
    limiter = MemoryRateLimiter(clock=clock)
    rule = RateLimitRule(limit=3, window_seconds=0.4)

    too_big = limiter.check("heavy", rule, cost=4)
    assert too_big == RateLimitDecision(
        allowed=False,
        limit=3,
        remaining=0,
        retry_after=1,
    )

    assert limiter.check("heavy", rule, cost=3).allowed is True
    assert limiter.check("heavy", rule).allowed is False

    limiter.reset()
    assert limiter.check("heavy", rule, cost=3).allowed is True


def test_lru_eviction_keeps_recently_used_keys() -> None:
    """Eviction removes the least recently used key when above max_keys."""
    clock = ManualClock(0.0)
    limiter = MemoryRateLimiter(max_keys=2, clock=clock)
    rule = RateLimitRule(limit=1, window_seconds=60.0)

    assert limiter.check("a", rule).allowed is True
    assert limiter.check("b", rule).allowed is True
    # Touching "a" keeps it hot even when rejected, so "b" is evicted next.
    assert limiter.check("a", rule).allowed is False

    assert limiter.check("c", rule).allowed is True
    assert limiter.check("a", rule).allowed is False
    # "b" was evicted, so it gets a fresh allowance again.
    assert limiter.check("b", rule).allowed is True


def test_thread_safety_enforces_exact_limit_under_concurrency() -> None:
    """Concurrent threads do not exceed the configured limit for one key."""
    clock = ManualClock(100.0)
    limiter = MemoryRateLimiter(clock=clock)
    limit = 25
    rule = RateLimitRule(limit=limit, window_seconds=60.0)

    def attempt(_: int) -> bool:
        return limiter.check("shared", rule).allowed

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(attempt, range(80)))

    assert sum(results) == limit


def test_client_ip_precedence_and_fallbacks() -> None:
    """Header lookup follows priority order without case sensitivity."""
    assert (
        client_ip(
            {
                "CF-Connecting-IP": " 198.51.100.10 ",
                "X-Forwarded-For": "203.0.113.1, 203.0.113.2",
                "X-Real-IP": "192.0.2.5",
            },
            remote_addr="127.0.0.1",
        )
        == "198.51.100.10"
    )
    assert (
        client_ip(
            {
                "cf-connecting-ip": "   ",
                "X-Forwarded-For": " , 203.0.113.7 , 10.0.0.1",
                "X-Real-IP": "192.0.2.5",
            },
            remote_addr="127.0.0.1",
        )
        == "203.0.113.7"
    )
    assert (
        client_ip(
            {
                "x-forwarded-for": " , , ",
                "X-Real-IP": " 192.0.2.9 ",
            },
            remote_addr="127.0.0.1",
        )
        == "192.0.2.9"
    )
    assert client_ip({"x-real-ip": ""}, remote_addr=" 10.20.30.40 ") == "10.20.30.40"
    assert client_ip({}, remote_addr="   ") == "unknown"
    assert client_ip({}) == "unknown"
