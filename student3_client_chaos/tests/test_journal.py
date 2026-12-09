import asyncio

import pytest

from travel_client.contracts import IdempotencyConflictError, Outcome, TripRequest
from travel_client.journal import IdempotencyJournal, JournalState

TRIP = TripRequest("alice", "FL001", 1, "ROOM_STANDARD", 1)


def test_journal_survives_a_new_process(tmp_path):
    path = tmp_path / "journal.db"

    async def first_process():
        journal = IdempotencyJournal(path)
        await journal.claim("k1", TRIP)
        await journal.advance("k1", JournalState.ACTIVE, tx_id="tx-1")
        await journal.record_attempt("k1", "tx-1")

    asyncio.run(first_process())
    entry = asyncio.run(IdempotencyJournal(path).get("k1"))   # "restarted" client
    assert (entry.state, entry.tx_id) == (JournalState.ACTIVE, "tx-1")


def test_advance_keeps_known_fields(tmp_path):
    journal = IdempotencyJournal(tmp_path / "journal.db")

    async def scenario():
        await journal.claim("k1", TRIP)
        await journal.advance("k1", JournalState.ACTIVE, tx_id="tx-1")
        await journal.advance("k1", JournalState.DONE, outcome=Outcome.COMMITTED)
        return await journal.get("k1")

    entry = asyncio.run(scenario())
    assert (entry.state, entry.tx_id, entry.outcome) == \
        (JournalState.DONE, "tx-1", Outcome.COMMITTED)


def test_same_key_for_a_different_trip_is_refused(tmp_path):
    journal = IdempotencyJournal(tmp_path / "journal.db")
    other = TripRequest("alice", "FL001", 2, "ROOM_STANDARD", 1)

    async def scenario():
        await journal.claim("k1", TRIP)
        await journal.claim("k1", TRIP)          # same request: fine
        await journal.claim("k1", other)

    with pytest.raises(IdempotencyConflictError):
        asyncio.run(scenario())


def test_attempts_list_every_transaction_per_key(tmp_path):
    journal = IdempotencyJournal(tmp_path / "journal.db")

    async def scenario():
        await journal.claim("k1", TRIP)
        await journal.record_attempt("k1", "tx-1")
        await journal.record_attempt("k1", "tx-2")
        await journal.record_attempt("k1", "tx-2")   # recorded once

    asyncio.run(scenario())
    assert journal.attempts() == {"k1": ["tx-1", "tx-2"]}
