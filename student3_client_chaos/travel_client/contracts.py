"""Types and interfaces the client core depends on.

The core (booking flow, retries, idempotency journal) only talks to the two
Protocols below. Everything specific to the Student 1 / Student 2 HTTP APIs
lives in ``adapters.py``, so an API change on their side touches one file.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Protocol


class Outcome(StrEnum):
    """What the client can tell the customer about a booking."""

    COMMITTED = "COMMITTED"   # both flight and hotel are booked (or decided to be)
    ABORTED = "ABORTED"       # nothing is booked
    UNKNOWN = "UNKNOWN"       # gave up before learning the global decision


class TxState(StrEnum):
    """Coordinator transaction states (Student 1 state machine)."""

    ACTIVE = "ACTIVE"
    PREPARING = "PREPARING"
    COMMIT_DECIDED = "COMMIT_DECIDED"
    ABORT_DECIDED = "ABORT_DECIDED"
    COMMITTED = "COMMITTED"
    ABORTED = "ABORTED"

    @property
    def is_commit(self) -> bool:
        return self in (TxState.COMMIT_DECIDED, TxState.COMMITTED)

    @property
    def is_abort(self) -> bool:
        return self in (TxState.ABORT_DECIDED, TxState.ABORTED)

    @property
    def is_decided(self) -> bool:
        return self.is_commit or self.is_abort


@dataclass(frozen=True)
class TripRequest:
    """One logical booking: a flight leg plus a hotel leg."""

    customer_id: str
    flight_id: str
    seats: int
    room_id: str
    rooms: int

    def __post_init__(self) -> None:
        if self.seats <= 0 or self.rooms <= 0:
            raise ValueError("seats and rooms must be positive")
        for name in ("customer_id", "flight_id", "room_id"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must not be empty")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TripRequest":
        return cls(**data)

    def fingerprint(self) -> str:
        """Stable hash used to detect a key reused for a different request."""
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class BookingResult:
    idempotency_key: str
    request: TripRequest
    outcome: Outcome
    transaction_id: str | None = None
    coordinator_state: str | None = None
    reason: str | None = None
    transactions_created: int = 0   # how many BEGINs this call issued
    retries: int = 0                # transient failures that were retried
    from_cache: bool = False        # answered from the journal, no network
    latency_ms: float = 0.0
    events: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["outcome"] = str(self.outcome)
        return data


# --------------------------------------------------------------------------- errors

class ClientError(Exception):
    """Base class for every error raised by the client library."""


class TransientError(ClientError):
    """Network failure, timeout, HTTP 5xx/429: safe to retry an idempotent call.

    ``ambiguous`` is True when the request may have been processed (timeout or
    connection lost after sending), so the caller cannot know the effect.
    """

    def __init__(self, message: str, *, status: int | None = None, ambiguous: bool = True):
        super().__init__(message)
        self.status = status
        self.ambiguous = ambiguous


class RejectedError(ClientError):
    """The service understood the request and refused it (HTTP 4xx)."""

    def __init__(self, message: str, *, status: int, detail: str | None = None):
        super().__init__(message)
        self.status = status
        self.detail = detail or message


class NotFoundError(RejectedError):
    pass


class RetryExhaustedError(ClientError):
    """A transient error kept happening until the retry budget ran out."""

    def __init__(self, label: str, attempts: int, last_error: Exception):
        super().__init__(f"{label}: gave up after {attempts} attempts ({last_error})")
        self.label = label
        self.attempts = attempts
        self.last_error = last_error


class IdempotencyConflictError(ClientError):
    """The same idempotency key was reused for a different trip request."""


class SimulatedClientCrash(ClientError):
    """Raised by a fault hook to simulate the client process dying mid-booking."""


# ----------------------------------------------------------------------- interfaces

class CoordinatorAPI(Protocol):
    """Transaction primitives of the TP Monitor (Fig. 1-8)."""

    async def begin(self) -> str:
        """BEGIN_TRANSACTION. Returns the new transaction id."""

    async def end(self, tx_id: str) -> TxState:
        """END_TRANSACTION: run 2PC and return the resulting state."""

    async def abort(self, tx_id: str) -> TxState:
        """ABORT_TRANSACTION. Raises RejectedError(409) if COMMIT was already decided."""

    async def status(self, tx_id: str) -> TxState | None:
        """Read the transaction state. None if the coordinator does not know it."""

    async def aclose(self) -> None: ...


class ResourceManagerAPI(Protocol):
    """Data operations the client sends directly to a Resource Manager."""

    name: str

    async def begin(self, tx_id: str) -> None:
        """Enlist this RM in the transaction (idempotent per tx_id)."""

    async def reserve(self, tx_id: str, resource_id: str, quantity: int) -> None:
        """Tentatively hold capacity (idempotent per tx_id + resource_id)."""

    async def aclose(self) -> None: ...
