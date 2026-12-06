"""Self-contained SHA-256 HMAC proof-of-work challenges with replay protection.

The module has no dependency. The caller owns the signing secret, challenge
scope, difficulty (`max_number`), lifetime, and HTTP endpoints.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, Protocol
from urllib.parse import parse_qs, quote

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = [
    "MemoryReplayStore",
    "PowChallenge",
    "PowError",
    "PowSolution",
    "ReplayStore",
    "create_challenge",
    "solve_challenge",
    "verify_solution",
]

_ALGORITHM: Final = "SHA-256"
_KEY_CONTEXT: Final[bytes] = b"opendle:pow"
_SALT_NONCE_BYTES: Final[int] = 12


class PowError(Exception):
    """Report an invalid, expired, unsolvable, or replayed challenge."""


def _derive_key(secret: bytes) -> bytes:
    if not secret:
        msg = "The signing secret must not be empty."
        raise ValueError(msg)
    return hmac.digest(secret, _KEY_CONTEXT, "sha256")


def _validate_scope(scope: str) -> None:
    if not scope:
        msg = "The proof-of-work scope must not be empty."
        raise ValueError(msg)


def _sign_challenge(key: bytes, challenge: str, salt: str) -> str:
    payload = f"{_ALGORITHM}:{challenge}:{salt}".encode()
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def _require_algorithm(value: object) -> Literal["SHA-256"]:
    if value != _ALGORITHM:
        msg = "The proof-of-work algorithm is not supported."
        raise PowError(msg)
    return _ALGORITHM


def _require_non_empty_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        msg = f"The proof-of-work field `{field_name}` must be a non-empty string."
        raise PowError(msg)
    return value


def _require_non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        msg = f"The proof-of-work field `{field_name}` must be a non-negative integer."
        raise PowError(msg)
    return value


def _validate_solution_fields(
    *,
    algorithm: object,
    challenge: object,
    number: object,
    salt: object,
    signature: object,
) -> PowSolution:
    return PowSolution(
        algorithm=_require_algorithm(algorithm),
        challenge=_require_non_empty_str(challenge, "challenge"),
        number=_require_non_negative_int(number, "number"),
        salt=_require_non_empty_str(salt, "salt"),
        signature=_require_non_empty_str(signature, "signature"),
    )


def _parse_salt(salt: str) -> tuple[str, int]:
    nonce, separator, query = salt.partition("?")
    if not nonce or not separator or not query:
        msg = "The proof-of-work salt is malformed."
        raise PowError(msg)
    params = parse_qs(query, keep_blank_values=True)
    scopes = params.get("scope")
    expires_values = params.get("expires")
    if (
        scopes is None
        or len(scopes) != 1
        or not scopes[0]
        or expires_values is None
        or len(expires_values) != 1
    ):
        msg = "The proof-of-work salt parameters are malformed."
        raise PowError(msg)
    try:
        expires = int(expires_values[0])
    except ValueError as error:
        msg = "The proof-of-work expiration timestamp is invalid."
        raise PowError(msg) from error
    return scopes[0], expires


@dataclass(frozen=True, slots=True)
class PowChallenge:
    """Represent one signed SHA-256 proof-of-work challenge."""

    algorithm: Literal["SHA-256"]
    challenge: str
    max_number: int
    salt: str
    signature: str

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-ready dictionary representation of the challenge."""
        return {
            "algorithm": self.algorithm,
            "challenge": self.challenge,
            "max_number": self.max_number,
            "salt": self.salt,
            "signature": self.signature,
        }


@dataclass(frozen=True, slots=True)
class PowSolution:
    """Represent one client-submitted proof-of-work solution."""

    algorithm: Literal["SHA-256"]
    challenge: str
    number: int
    salt: str
    signature: str

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> PowSolution:
        """Build a validated `PowSolution` from a mapping.

        Raises:
            PowError: If any required field is missing or invalid.

        """
        return _validate_solution_fields(
            algorithm=data.get("algorithm"),
            challenge=data.get("challenge"),
            number=data.get("number"),
            salt=data.get("salt"),
            signature=data.get("signature"),
        )


class ReplayStore(Protocol):
    """Store claimed proof-of-work tokens until they expire."""

    def claim(self, token: str, expires_at: float) -> bool:
        """Claim `token` until `expires_at`.

        Return `True` when the token was not claimed before, or `False` when
        it is already active in the store.
        """
        ...


class MemoryReplayStore:
    """Track claimed proof-of-work tokens in thread-safe bounded memory."""

    def __init__(
        self,
        max_entries: int = 50_000,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Create a replay store with a maximum entry count and wall clock.

        Raises:
            ValueError: If `max_entries` is less than 1.

        """
        if isinstance(max_entries, bool) or max_entries < 1:
            msg = "The maximum replay entry count must be 1 or more."
            raise ValueError(msg)
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, float] = {}

    def claim(self, token: str, expires_at: float) -> bool:
        """Claim `token` until `expires_at` and evict expired or oldest entries.

        Return `False` when `token` is already claimed and unexpired, or
        `True` otherwise.
        """
        with self._lock:
            now = self._clock()
            expired = [key for key, expiry in self._entries.items() if expiry <= now]
            for key in expired:
                del self._entries[key]
            if token in self._entries:
                return False
            self._entries[token] = expires_at
            if len(self._entries) > self._max_entries:
                oldest = next(iter(self._entries))
                del self._entries[oldest]
            return True


def create_challenge(
    secret: bytes,
    *,
    scope: str,
    max_number: int = 100_000,
    ttl_seconds: int = 300,
    now: float | None = None,
) -> PowChallenge:
    """Create a signed SHA-256 proof-of-work challenge for `scope`.

    Raises:
        ValueError: If `secret` or `scope` is empty, `max_number` is below 0,
            or `ttl_seconds` is below 1.

    """
    key = _derive_key(secret)
    _validate_scope(scope)
    if isinstance(max_number, bool) or max_number < 0:
        msg = "The maximum number must be 0 or more."
        raise ValueError(msg)
    if isinstance(ttl_seconds, bool) or ttl_seconds < 1:
        msg = "The challenge lifetime must be 1 second or more."
        raise ValueError(msg)

    current_time = time.time() if now is None else now
    number = secrets.randbelow(max_number + 1)
    expires = int(current_time + ttl_seconds)
    nonce = secrets.token_hex(_SALT_NONCE_BYTES)
    encoded_scope = quote(scope, safe="")
    salt = f"{nonce}?scope={encoded_scope}&expires={expires}"
    challenge = hashlib.sha256(f"{salt}{number}".encode()).hexdigest()
    signature = _sign_challenge(key, challenge, salt)
    return PowChallenge(
        algorithm=_ALGORITHM,
        challenge=challenge,
        max_number=max_number,
        salt=salt,
        signature=signature,
    )


def verify_solution(
    secret: bytes,
    solution: PowSolution | Mapping[str, object],
    *,
    scope: str,
    replay_store: ReplayStore | None = None,
    now: float | None = None,
) -> None:
    """Verify a proof-of-work solution against `secret`, `scope`, and time.

    Raises:
        ValueError: If `secret` or `scope` is empty.
        PowError: If any field, salt parameter, signature, hash, expiration,
            or replay check fails.

    """
    key = _derive_key(secret)
    _validate_scope(scope)

    parsed = (
        _validate_solution_fields(
            algorithm=solution.algorithm,
            challenge=solution.challenge,
            number=solution.number,
            salt=solution.salt,
            signature=solution.signature,
        )
        if isinstance(solution, PowSolution)
        else PowSolution.from_mapping(solution)
    )

    salt_scope, expires = _parse_salt(parsed.salt)
    if salt_scope != scope:
        msg = "The proof-of-work scope does not match."
        raise PowError(msg)

    current_time = time.time() if now is None else now
    if expires <= current_time:
        msg = "The proof-of-work challenge has expired."
        raise PowError(msg)

    expected_signature = _sign_challenge(key, parsed.challenge, parsed.salt)
    if not hmac.compare_digest(expected_signature, parsed.signature):
        msg = "The proof-of-work signature is invalid."
        raise PowError(msg)

    computed_challenge = hashlib.sha256(
        f"{parsed.salt}{parsed.number}".encode(),
    ).hexdigest()
    if not hmac.compare_digest(computed_challenge, parsed.challenge):
        msg = "The proof-of-work hash does not match."
        raise PowError(msg)

    if replay_store is not None and not replay_store.claim(
        parsed.signature,
        float(expires),
    ):
        msg = "The proof-of-work solution was already used."
        raise PowError(msg)


def solve_challenge(challenge: PowChallenge) -> PowSolution:
    """Find the solution number for `challenge` by testing `0..max_number`.

    Raises:
        PowError: If the challenge algorithm or `max_number` is invalid, or
            if no number up to `max_number` matches `challenge.challenge`.

    """
    algorithm = _require_algorithm(challenge.algorithm)
    max_number = _require_non_negative_int(challenge.max_number, "max_number")
    base_hash = hashlib.sha256(challenge.salt.encode())
    for number in range(max_number + 1):
        candidate = base_hash.copy()
        candidate.update(str(number).encode("ascii"))
        if candidate.hexdigest() == challenge.challenge:
            return PowSolution(
                algorithm=algorithm,
                challenge=challenge.challenge,
                number=number,
                salt=challenge.salt,
                signature=challenge.signature,
            )
    msg = "No proof-of-work solution was found within max_number."
    raise PowError(msg)
