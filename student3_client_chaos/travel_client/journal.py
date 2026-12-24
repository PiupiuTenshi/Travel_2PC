"""Idempotency journal: a client-side write-ahead log of bookings.

Why it exists (Tanenbaum 2nd ed., Sec. 8.3.2 "Lost reply messages"):
booking a trip is not idempotent. If the reply to END_TRANSACTION is lost and
the client simply starts over with a new BEGIN, the customer is booked twice.

Rule: before each network step, the client records where it is and which
transaction id it owns, on disk (fsync via SQLite synchronous=FULL). A retry,
or a restarted client process, reads the journal and continues the SAME
transaction instead of creating a new one.

Tables
  bookings(idem_key PK, request, fingerprint, state, tx_id, outcome, reason, ...)
  attempts(idem_key, tx_id)  -- every transaction id ever created for a key
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .contracts import IdempotencyConflictError, Outcome, TripRequest

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookings (
    idem_key     TEXT PRIMARY KEY,
    request      TEXT NOT NULL,
    fingerprint  TEXT NOT NULL,
    state        TEXT NOT NULL,
    tx_id        TEXT,
    outcome      TEXT,
    reason       TEXT,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    idem_key     TEXT NOT NULL,
    tx_id        TEXT NOT NULL,
    created_at   REAL NOT NULL,
    PRIMARY KEY (idem_key, tx_id)
);
"""


class JournalState(StrEnum):
    NEW = "NEW"                # key claimed, nothing sent yet
    BEGIN_SENT = "BEGIN_SENT"  # BEGIN may have reached the coordinator
    ACTIVE = "ACTIVE"          # we own tx_id; reservations may be in flight
    RESERVED = "RESERVED"      # both legs hold capacity
    END_SENT = "END_SENT"      # END may have started 2PC: never start over now
    ABORT_SENT = "ABORT_SENT"  # client asked to abort
    DONE = "DONE"              # outcome is final and cached


@dataclass(frozen=True)
class JournalEntry:
    idem_key: str
    request: TripRequest
    fingerprint: str
    state: JournalState
    tx_id: str | None
    outcome: Outcome | None
    reason: str | None
    created_at: float
    updated_at: float


def _row_to_entry(row: sqlite3.Row) -> JournalEntry:
    return JournalEntry(
        idem_key=row["idem_key"],
        request=TripRequest.from_dict(json.loads(row["request"])),
        fingerprint=row["fingerprint"],
        state=JournalState(row["state"]),
        tx_id=row["tx_id"],
        outcome=Outcome(row["outcome"]) if row["outcome"] else None,
        reason=row["reason"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class IdempotencyJournal:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # Autocommit mode; multi-statement writes use explicit BEGIN/COMMIT.
        conn = sqlite3.connect(self.path, timeout=10.0, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA synchronous=FULL")  # every commit reaches the disk
            yield conn
        finally:
            conn.close()  # sqlite3's own context manager does NOT close

    # Each public method runs in a worker thread with its own connection, so the
    # event loop is never blocked by fsync.

    async def claim(self, idem_key: str, request: TripRequest) -> JournalEntry:
        """Create the entry for a new key, or return the existing one.

        Raises IdempotencyConflictError if the key was used for another request.
        """
        return await asyncio.to_thread(self._claim, idem_key, request)

    def _claim(self, idem_key: str, request: TripRequest) -> JournalEntry:
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO bookings (idem_key, request, fingerprint, state,"
                    " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (idem_key, json.dumps(request.to_dict()), request.fingerprint(),
                     JournalState.NEW.value, now, now))
                row = conn.execute("SELECT * FROM bookings WHERE idem_key = ?",
                                   (idem_key,)).fetchone()
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        entry = _row_to_entry(row)
        if entry.fingerprint != request.fingerprint():
            raise IdempotencyConflictError(
                f"idempotency key {idem_key!r} was already used for a different trip request")
        return entry

    async def get(self, idem_key: str) -> JournalEntry | None:
        return await asyncio.to_thread(self._get, idem_key)

    def _get(self, idem_key: str) -> JournalEntry | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM bookings WHERE idem_key = ?",
                               (idem_key,)).fetchone()
        return _row_to_entry(row) if row else None

    async def advance(self, idem_key: str, state: JournalState, *, tx_id: str | None = None,
                      outcome: Outcome | None = None, reason: str | None = None) -> None:
        await asyncio.to_thread(self._advance, idem_key, state, tx_id, outcome, reason)

    def _advance(self, idem_key: str, state: JournalState, tx_id: str | None,
                 outcome: Outcome | None, reason: str | None) -> None:
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE bookings SET state = ?, tx_id = COALESCE(?, tx_id),"
                " outcome = COALESCE(?, outcome), reason = COALESCE(?, reason),"
                " updated_at = ? WHERE idem_key = ?",
                (state.value, tx_id, outcome.value if outcome else None, reason,
                 time.time(), idem_key))
            if cursor.rowcount != 1:
                raise KeyError(f"journal has no entry for {idem_key!r}")

    async def reset_transaction(self, idem_key: str) -> None:
        """Forget the current tx id (used when the coordinator never heard of it)."""
        await asyncio.to_thread(self._reset_transaction, idem_key)

    def _reset_transaction(self, idem_key: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE bookings SET state = ?, tx_id = NULL, updated_at = ?"
                         " WHERE idem_key = ?", (JournalState.NEW.value, time.time(), idem_key))

    async def record_attempt(self, idem_key: str, tx_id: str) -> None:
        await asyncio.to_thread(self._record_attempt, idem_key, tx_id)

    def _record_attempt(self, idem_key: str, tx_id: str) -> None:
        with self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO attempts (idem_key, tx_id, created_at)"
                         " VALUES (?, ?, ?)", (idem_key, tx_id, time.time()))

    # ---- read-only helpers for reports and invariant checks (synchronous)

    def entries(self) -> list[JournalEntry]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM bookings ORDER BY created_at").fetchall()
        return [_row_to_entry(row) for row in rows]

    def attempts(self) -> dict[str, list[str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT idem_key, tx_id FROM attempts ORDER BY created_at").fetchall()
        result: dict[str, list[str]] = {}
        for row in rows:
            result.setdefault(row["idem_key"], []).append(row["tx_id"])
        return result
