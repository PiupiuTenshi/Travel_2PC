import asyncio
import random

import pytest

from tests.fakes import FakeCoordinator, FakeRM, FaultScript
from travel_client.booking import BookingClient
from travel_client.contracts import (
    IdempotencyConflictError,
    Outcome,
    SimulatedClientCrash,
    TripRequest,
)
from travel_client.journal import IdempotencyJournal, JournalState
from travel_client.retry import RetryPolicy

FAST = RetryPolicy(max_attempts=5, base_delay_s=0.0, max_delay_s=0.0, deadline_s=5)
TRIP = TripRequest("cust-1", "FL001", 1, "ROOM_STANDARD", 1)


class World:
    def __init__(self, tmp_path, hotel_rooms: int = 5):
        self.faults = FaultScript()
        self.airline = FakeRM("airline", {"FL001": 10}, self.faults)
        self.hotel = FakeRM("hotel", {"ROOM_STANDARD": hotel_rooms}, self.faults)
        self.coordinator = FakeCoordinator([self.airline, self.hotel], self.faults)
        self.journal_path = tmp_path / "journal.db"

    def client(self, **kwargs) -> BookingClient:
        kwargs.setdefault("policy", FAST)
        return BookingClient(self.coordinator, self.airline, self.hotel,
                             IdempotencyJournal(self.journal_path),
                             rng=random.Random(1), **kwargs)


def run(coro):
    return asyncio.run(coro)


def test_happy_path_commits_once(tmp_path):
    world = World(tmp_path)
    result = run(world.client().book_trip(TRIP, "k1"))
    assert result.outcome is Outcome.COMMITTED
    assert result.transactions_created == 1
    assert world.airline.committed() == world.hotel.committed() == [result.transaction_id]
    entry = IdempotencyJournal(world.journal_path).entries()[0]
    assert entry.state is JournalState.DONE and entry.outcome is Outcome.COMMITTED


def test_lost_end_reply_is_retried_without_double_booking(tmp_path):
    world = World(tmp_path)
    world.faults.add("coordinator.end", "lose_reply")
    result = run(world.client().book_trip(TRIP, "k1"))
    assert result.outcome is Outcome.COMMITTED
    assert result.transactions_created == 1
    assert result.retries >= 1
    assert len(world.hotel.committed()) == 1


def test_naive_client_double_books_when_end_reply_is_lost(tmp_path):
    world = World(tmp_path)
    world.faults.add("coordinator.end", "lose_reply")
    result = run(world.client(idempotent=False).book_trip(TRIP, "k1"))
    assert result.outcome is Outcome.COMMITTED
    assert result.transactions_created == 2
    assert len(world.hotel.committed()) == 2  # the bug the journal prevents
    assert len(IdempotencyJournal(world.journal_path).attempts()["k1"]) == 2


def test_refusal_aborts_and_releases_the_other_leg(tmp_path):
    world = World(tmp_path, hotel_rooms=0)
    result = run(world.client().book_trip(TRIP, "k1"))
    assert result.outcome is Outcome.ABORTED
    assert "hotel refused" in result.reason
    assert world.airline.committed() == []
    assert world.airline.reservations[result.transaction_id][2] == "CANCELLED"


def test_repeated_key_is_answered_from_journal(tmp_path):
    world = World(tmp_path)
    client = world.client()
    first = run(client.book_trip(TRIP, "k1"))
    calls_before = len(world.faults.calls)
    second = run(client.book_trip(TRIP, "k1"))
    assert second.from_cache and second.outcome is first.outcome
    assert len(world.faults.calls) == calls_before  # no network traffic at all


def test_same_key_for_a_different_trip_is_rejected(tmp_path):
    world = World(tmp_path)
    run(world.client().book_trip(TRIP, "k1"))
    other = TripRequest("cust-1", "FL001", 2, "ROOM_STANDARD", 1)
    with pytest.raises(IdempotencyConflictError):
        run(world.client().book_trip(other, "k1"))


def test_client_crash_after_reserve_resumes_same_transaction(tmp_path):
    world = World(tmp_path)

    def crash(stage: str) -> None:
        if stage == "after_reserve":
            raise SimulatedClientCrash("client process died")

    with pytest.raises(SimulatedClientCrash):
        run(world.client(fault_hook=crash).book_trip(TRIP, "k1"))
    entry = IdempotencyJournal(world.journal_path).entries()[0]
    assert entry.state is JournalState.RESERVED

    resumed = run(world.client().book_trip(TRIP, "k1"))  # "restarted" client
    assert resumed.outcome is Outcome.COMMITTED
    assert resumed.transactions_created == 0
    assert resumed.transaction_id == entry.tx_id
    assert IdempotencyJournal(world.journal_path).attempts()["k1"] == [entry.tx_id]


def test_resume_after_lost_end_reply_learns_commit_from_status(tmp_path):
    world = World(tmp_path)
    world.faults.add("coordinator.end", *["lose_reply"] + ["fail"] * 10)
    first = run(world.client().book_trip(TRIP, "k1"))
    assert first.outcome is Outcome.UNKNOWN  # gave up, journal stays at END_SENT
    second = run(world.client().book_trip(TRIP, "k1"))
    assert second.outcome is Outcome.COMMITTED
    assert len(world.hotel.committed()) == 1


def test_transient_reserve_failures_are_retried(tmp_path):
    world = World(tmp_path)
    world.faults.add("hotel.reserve", "fail", "lose_reply")
    result = run(world.client().book_trip(TRIP, "k1"))
    assert result.outcome is Outcome.COMMITTED
    assert result.retries == 2


def _crash_at(stage_name: str):
    def hook(stage: str) -> None:
        if stage == stage_name:
            raise SimulatedClientCrash(f"crash at {stage}")
    return hook


def test_coordinator_forgetting_tx_after_end_never_rebooks(tmp_path):
    """END was sent, then the coordinator lost its record (e.g. a wiped database).
    The tx may have committed, so starting a new one could double-book."""
    world = World(tmp_path)
    world.faults.add("coordinator.end", "lose_reply")   # END commits, reply lost ...
    world.faults.add("coordinator.end", "fail")         # ... then the coordinator goes down
    world.faults.add("coordinator.end", "fail")
    world.faults.add("coordinator.end", "fail")
    world.faults.add("coordinator.end", "fail")
    first = run(world.client().book_trip(TRIP, "k1"))
    assert first.outcome is Outcome.UNKNOWN
    world.coordinator.state.clear()                       # coordinator forgot everything
    again = run(world.client().book_trip(TRIP, "k1"))
    assert again.outcome is Outcome.UNKNOWN
    assert again.transactions_created == 0                # no second booking
    assert "manual reconciliation" in (again.reason or "")
    assert len(world.hotel.committed()) == 1
    entry = IdempotencyJournal(world.journal_path).entries()[0]
    assert entry.state is JournalState.END_SENT


def test_coordinator_forgetting_tx_before_end_starts_over_safely(tmp_path):
    world = World(tmp_path)
    with pytest.raises(SimulatedClientCrash):
        run(world.client(fault_hook=_crash_at("after_reserve")).book_trip(TRIP, "k1"))
    old_tx = IdempotencyJournal(world.journal_path).entries()[0].tx_id
    world.coordinator.state.clear()                       # END was never sent
    result = run(world.client().book_trip(TRIP, "k1"))
    assert result.outcome is Outcome.COMMITTED
    assert result.transactions_created == 1 and result.transaction_id != old_tx
