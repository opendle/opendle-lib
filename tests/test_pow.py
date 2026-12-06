"""Check SHA-256 HMAC proof-of-work challenges and replay protection."""

from __future__ import annotations

import hashlib
import hmac
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import cast

import pytest

from opendle.pow import (
    MemoryReplayStore,
    PowChallenge,
    PowError,
    PowSolution,
    create_challenge,
    solve_challenge,
    verify_solution,
)

_SECRET = b"test-signing-secret"


class ManualClock:
    """Provide a deterministic wall clock for replay store tests."""

    def __init__(self, current: float = 1_700_000_000.0) -> None:
        """Start the clock at `current` seconds."""
        self.current = current

    def __call__(self) -> float:
        """Return the current timestamp."""
        return self.current


def test_create_solve_and_verify_round_trip_with_special_scope() -> None:
    """A solved challenge verifies as both dataclass and JSON-like mapping."""
    now = 1_700_000_000.0
    scope = "auth/signup?v=1+beta space"
    challenge = create_challenge(
        _SECRET,
        scope=scope,
        max_number=200,
        ttl_seconds=120,
        now=now,
    )

    as_dict = challenge.to_dict()
    assert as_dict == {
        "algorithm": "SHA-256",
        "challenge": challenge.challenge,
        "max_number": 200,
        "salt": challenge.salt,
        "signature": challenge.signature,
    }
    assert challenge.salt.endswith("&expires=1700000120")

    solution = solve_challenge(challenge)
    verify_solution(_SECRET, solution, scope=scope, now=now + 119.5)

    payload: dict[str, object] = {
        "algorithm": solution.algorithm,
        "challenge": solution.challenge,
        "number": solution.number,
        "salt": solution.salt,
        "signature": solution.signature,
    }
    verify_solution(_SECRET, payload, scope=scope, now=now + 10.0)


def test_default_clock_paths_work_without_explicit_now() -> None:
    """Default wall-clock calls create and verify challenges."""
    challenge = create_challenge(_SECRET, scope="login", max_number=20, ttl_seconds=60)
    solution = solve_challenge(challenge)
    verify_solution(_SECRET, solution, scope="login")


def test_create_and_verify_validate_configuration_arguments() -> None:
    """Empty secret, empty scope, bad max_number, and bad ttl raise ValueError."""
    with pytest.raises(ValueError, match="secret"):
        create_challenge(b"", scope="signup")
    with pytest.raises(ValueError, match="scope"):
        create_challenge(_SECRET, scope="")
    with pytest.raises(ValueError, match="maximum number"):
        create_challenge(_SECRET, scope="signup", max_number=-1)
    with pytest.raises(ValueError, match="maximum number"):
        create_challenge(_SECRET, scope="signup", max_number=True)
    with pytest.raises(ValueError, match="lifetime"):
        create_challenge(_SECRET, scope="signup", ttl_seconds=0)
    with pytest.raises(ValueError, match="lifetime"):
        create_challenge(_SECRET, scope="signup", ttl_seconds=False)

    challenge = create_challenge(_SECRET, scope="signup", max_number=0, now=100.0)
    solution = solve_challenge(challenge)
    assert solution.number == 0

    with pytest.raises(ValueError, match="secret"):
        verify_solution(b"", solution, scope="signup", now=100.0)
    with pytest.raises(ValueError, match="scope"):
        verify_solution(_SECRET, solution, scope="", now=100.0)


def test_solution_field_validation_rejects_bad_mappings_and_dataclasses() -> None:
    """Invalid algorithms, strings, and numbers raise PowError."""
    base: dict[str, object] = {
        "algorithm": "SHA-256",
        "challenge": "a" * 64,
        "number": 0,
        "salt": "0123456789abcdef01234567?scope=signup&expires=200",
        "signature": "b" * 64,
    }

    with pytest.raises(PowError, match="algorithm"):
        PowSolution.from_mapping({**base, "algorithm": "SHA-512"})
    with pytest.raises(PowError, match="challenge"):
        PowSolution.from_mapping({**base, "challenge": ""})
    with pytest.raises(PowError, match="salt"):
        PowSolution.from_mapping({**base, "salt": 123})
    with pytest.raises(PowError, match="signature"):
        PowSolution.from_mapping({**base, "signature": None})
    with pytest.raises(PowError, match="number"):
        PowSolution.from_mapping({**base, "number": -1})
    with pytest.raises(PowError, match="number"):
        PowSolution.from_mapping({**base, "number": True})
    with pytest.raises(PowError, match="number"):
        PowSolution.from_mapping({**base, "number": "0"})

    bad_solution = PowSolution(
        algorithm=cast("object", "MD5"),  # type: ignore[arg-type]
        challenge="c",
        number=1,
        salt="s",
        signature="sig",
    )
    with pytest.raises(PowError, match="algorithm"):
        verify_solution(_SECRET, bad_solution, scope="signup", now=100.0)


def test_verify_solution_rejects_malformed_salt_scope_expiry_signature_and_hash() -> (
    None
):
    """Each verification gate raises PowError with a clear reason."""
    now = 1_000.0
    challenge = create_challenge(
        _SECRET,
        scope="signup",
        max_number=50,
        ttl_seconds=60,
        now=now,
    )
    solution = solve_challenge(challenge)

    for bad_salt in ("no-query", "?scope=signup&expires=2000", "nonce?"):
        with pytest.raises(PowError, match="salt is malformed"):
            verify_solution(
                _SECRET,
                replace(solution, salt=bad_salt),
                scope="signup",
                now=now,
            )

    for bad_params in (
        "nonce?expires=2000",
        "nonce?scope=&expires=2000",
        "nonce?scope=a&scope=b&expires=2000",
        "nonce?scope=signup",
        "nonce?scope=signup&expires=2000&expires=3000",
    ):
        with pytest.raises(PowError, match="parameters are malformed"):
            verify_solution(
                _SECRET,
                replace(solution, salt=bad_params),
                scope="signup",
                now=now,
            )

    with pytest.raises(PowError, match="expiration"):
        verify_solution(
            _SECRET,
            replace(solution, salt="nonce?scope=signup&expires=not-an-int"),
            scope="signup",
            now=now,
        )

    with pytest.raises(PowError, match="scope does not match"):
        verify_solution(_SECRET, solution, scope="other", now=now)

    with pytest.raises(PowError, match="expired"):
        verify_solution(_SECRET, solution, scope="signup", now=now + 60.0)

    with pytest.raises(PowError, match="signature"):
        verify_solution(b"wrong-secret", solution, scope="signup", now=now)

    with pytest.raises(PowError, match="signature"):
        verify_solution(
            _SECRET,
            replace(solution, signature="0" * 64),
            scope="signup",
            now=now,
        )

    with pytest.raises(PowError, match="hash"):
        verify_solution(
            _SECRET,
            replace(solution, number=solution.number + 1),
            scope="signup",
            now=now,
        )


def test_verify_solution_uses_exact_hmac_derivation() -> None:
    """Key derivation and signature format match the documented SHA-256 HMAC."""
    now = 500.0
    challenge = create_challenge(
        _SECRET,
        scope="contact",
        max_number=0,
        ttl_seconds=30,
        now=now,
    )
    key = hmac.digest(_SECRET, b"opendle:pow", "sha256")
    expected_challenge = hashlib.sha256(f"{challenge.salt}0".encode()).hexdigest()
    expected_signature = hmac.new(
        key,
        f"SHA-256:{expected_challenge}:{challenge.salt}".encode(),
        hashlib.sha256,
    ).hexdigest()

    assert challenge.challenge == expected_challenge
    assert challenge.signature == expected_signature


def test_replay_store_blocks_reuse_and_evicts_expired_and_oldest_entries() -> None:
    """MemoryReplayStore blocks active replays and bounds stored entries."""
    with pytest.raises(ValueError, match="replay"):
        MemoryReplayStore(max_entries=0)
    with pytest.raises(ValueError, match="replay"):
        MemoryReplayStore(max_entries=True)

    clock = ManualClock(1_000.0)
    store = MemoryReplayStore(max_entries=2, clock=clock)

    challenge = create_challenge(
        _SECRET,
        scope="signup",
        max_number=10,
        ttl_seconds=60,
        now=clock.current,
    )
    solution = solve_challenge(challenge)

    verify_solution(
        _SECRET,
        solution,
        scope="signup",
        replay_store=store,
        now=clock.current,
    )
    with pytest.raises(PowError, match="already used"):
        verify_solution(
            _SECRET,
            solution,
            scope="signup",
            replay_store=store,
            now=clock.current,
        )

    # Filling beyond max_entries evicts the oldest active token.
    assert store.claim("second", clock.current + 120.0) is True
    assert store.claim("third", clock.current + 120.0) is True
    assert store.claim("second", clock.current + 120.0) is False
    # The first entry was evicted when "third" arrived.
    assert store.claim(solution.signature, clock.current + 60.0) is True

    # Advancing time past expiry evicts expired entries on the next claim.
    clock.current = 1_200.0
    assert store.claim("third", clock.current + 60.0) is True


def test_replay_store_is_thread_safe() -> None:
    """Concurrent claims for one token succeed exactly once."""
    clock = ManualClock(1_000.0)
    store = MemoryReplayStore(clock=clock)

    def attempt(_: int) -> bool:
        return store.claim("one-token", clock.current + 60.0)

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(attempt, range(50)))

    assert sum(results) == 1


def test_solve_challenge_rejects_unsolvable_or_invalid_challenges() -> None:
    """Solver raises PowError when no number matches or fields are invalid."""
    unsolvable = PowChallenge(
        algorithm="SHA-256",
        challenge="0" * 64,
        max_number=5,
        salt="nonce?scope=signup&expires=2000",
        signature="f" * 64,
    )
    with pytest.raises(PowError, match="max_number"):
        solve_challenge(unsolvable)

    bad_algo = PowChallenge(
        algorithm=cast("object", "SHA-1"),  # type: ignore[arg-type]
        challenge="0" * 64,
        max_number=5,
        salt="nonce?scope=signup&expires=2000",
        signature="f" * 64,
    )
    with pytest.raises(PowError, match="algorithm"):
        solve_challenge(bad_algo)

    bad_max = replace(unsolvable, max_number=-1)
    with pytest.raises(PowError, match="max_number"):
        solve_challenge(bad_max)
