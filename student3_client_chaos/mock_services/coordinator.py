"""Test double of the Student 1 Coordinator (TP Monitor / 2PC).

Mirrors the client-facing API and the recovery behaviour of branch ``develop``
@ 99463c0 (C# CoordinatorService):
  * states ACTIVE -> PREPARING -> COMMIT_DECIDED/ABORT_DECIDED -> COMMITTED/ABORTED
  * the global decision is written to disk BEFORE any COMMIT/ABORT is sent
  * missing ACKs are retried with exponential backoff (idempotent at the RMs)
  * on startup an abandoned PREPARING becomes ABORT_DECIDED; expired ACTIVE aborts
  * repeated END returns the existing decision; ABORT after COMMIT -> HTTP 409

Assumption (documented in README): it talks to participants with the Student 2
API (/transactions/prepare|commit|abort, {"transaction_id"}), i.e. the contract
the team still has to agree on.

Run: python -m mock_services.coordinator --port 18000 --db coordinator.db \
        --participant airline=http://127.0.0.1:18001 --participant hotel=http://127.0.0.1:18002
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import time
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException

from .db import connect, init_db, write_transaction

log = logging.getLogger("mock.coordinator")

SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    acks TEXT NOT NULL DEFAULT '{}',
    retry_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    details TEXT,
    created_at REAL NOT NULL
);
"""


class Status(StrEnum):
    ACTIVE = "ACTIVE"
    PREPARING = "PREPARING"
    COMMIT_DECIDED = "COMMIT_DECIDED"
    ABORT_DECIDED = "ABORT_DECIDED"
    COMMITTED = "COMMITTED"
    ABORTED = "ABORTED"


DECIDED = (Status.COMMIT_DECIDED, Status.ABORT_DECIDED)


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, UTC).isoformat() if ts is not None else None


class CommitConflict(Exception):
    pass


class Coordinator:
    def __init__(self, db_path: Path, participants: dict[str, str], *,
                 participant_timeout_s: float, active_ttl_s: float,
                 retry_base_s: float = 0.5, retry_cap_s: float = 4.0):
        self.db_path = db_path
        self.participants = participants
        self.active_ttl_s = active_ttl_s
        self.retry_base_s = retry_base_s
        self.retry_cap_s = retry_cap_s
        self._gates: dict[str, asyncio.Lock] = {}
        self._http = httpx.AsyncClient(timeout=participant_timeout_s)

    async def aclose(self) -> None:
        await self._http.aclose()

    def _gate(self, tx_id: str) -> asyncio.Lock:
        return self._gates.setdefault(tx_id, asyncio.Lock())

    # ---------------------------------------------------------------- persistence

    def load(self, tx_id: str) -> dict | None:
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
        return dict(row) if row else None

    def logs(self, tx_id: str) -> list[dict]:
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM logs WHERE transaction_id = ? ORDER BY id",
                                (tx_id,)).fetchall()
        return [dict(row) for row in rows]

    def _transition(self, tx_id: str, expected: tuple[Status, ...], new: Status,
                    event: str, details: str | None = None) -> None:
        now = time.time()
        with write_transaction(self.db_path) as conn:
            row = conn.execute("SELECT status FROM transactions WHERE id = ?",
                               (tx_id,)).fetchone()
            if row is None or Status(row["status"]) not in expected:
                raise RuntimeError(f"invalid transition {row and row['status']} -> {new}")
            conn.execute("UPDATE transactions SET status = ?, updated_at = ?, next_retry_at = ?"
                         " WHERE id = ?", (new.value, now, now if new in DECIDED else None, tx_id))
            conn.execute("INSERT INTO logs (transaction_id, event_type, details, created_at)"
                         " VALUES (?, ?, ?, ?)", (tx_id, event, details, now))
        log.info("%s %s %s", tx_id[:8], event, details or "")

    def _ack(self, tx_id: str, participant: str) -> None:
        now = time.time()
        with write_transaction(self.db_path) as conn:
            acks = json.loads(conn.execute("SELECT acks FROM transactions WHERE id = ?",
                                           (tx_id,)).fetchone()["acks"])
            acks[participant] = True
            conn.execute("UPDATE transactions SET acks = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(acks), now, tx_id))
            conn.execute("INSERT INTO logs (transaction_id, event_type, created_at)"
                         " VALUES (?, ?, ?)", (tx_id, f"ACK_{participant.upper()}", now))

    def _schedule_retry(self, tx_id: str) -> None:
        now = time.time()
        with write_transaction(self.db_path) as conn:
            count = conn.execute("SELECT retry_count FROM transactions WHERE id = ?",
                                 (tx_id,)).fetchone()["retry_count"]
            delay = min(self.retry_cap_s, self.retry_base_s * (2 ** min(count, 10)))
            conn.execute("UPDATE transactions SET retry_count = ?, next_retry_at = ?,"
                         " updated_at = ? WHERE id = ?", (count + 1, now + delay, now, tx_id))
            conn.execute("INSERT INTO logs (transaction_id, event_type, details, created_at)"
                         " VALUES (?, 'RETRY_SCHEDULED', ?, ?)",
                         (tx_id, f"Attempt={count + 1};DelaySeconds={delay}", now))

    # ------------------------------------------------------------- 2PC primitives

    def begin(self) -> dict:
        tx_id = str(uuid.uuid4())
        now = time.time()
        with write_transaction(self.db_path) as conn:
            conn.execute("INSERT INTO transactions (id, status, created_at, updated_at,"
                         " expires_at) VALUES (?, 'ACTIVE', ?, ?, ?)",
                         (tx_id, now, now, now + self.active_ttl_s))
            conn.execute("INSERT INTO logs (transaction_id, event_type, created_at)"
                         " VALUES (?, 'STARTED', ?)", (tx_id, now))
        return self.load(tx_id)

    async def end(self, tx_id: str) -> dict | None:
        async with self._gate(tx_id):
            tx = self.load(tx_id)
            if tx is None:
                return None
            status = Status(tx["status"])
            if status is Status.PREPARING:  # abandoned attempt: no durable COMMIT exists
                self._transition(tx_id, (Status.PREPARING,), Status.ABORT_DECIDED,
                                 "DECISION_ABORT_RESUME")
                await self._notify(tx_id)
                return self.load(tx_id)
            if status is not Status.ACTIVE:  # repeated END never changes a decision
                return tx
            if tx["expires_at"] <= time.time():
                self._transition(tx_id, (Status.ACTIVE,), Status.ABORT_DECIDED,
                                 "DECISION_ABORT_EXPIRED_END")
                await self._notify(tx_id)
                return self.load(tx_id)

            self._transition(tx_id, (Status.ACTIVE,), Status.PREPARING, "PREPARING")
            names = list(self.participants)
            votes = await asyncio.gather(*(self._prepare(name, tx_id) for name in names))
            commit = all(vote == "YES" for vote in votes)
            # Write-ahead rule: the decision is durable before anyone hears it.
            self._transition(tx_id, (Status.PREPARING,),
                             Status.COMMIT_DECIDED if commit else Status.ABORT_DECIDED,
                             "DECISION_COMMIT" if commit else "DECISION_ABORT",
                             ";".join(f"{n}={v}" for n, v in zip(names, votes)))
            await self._notify(tx_id)
            return self.load(tx_id)

    async def abort(self, tx_id: str) -> dict | None:
        async with self._gate(tx_id):
            tx = self.load(tx_id)
            if tx is None:
                return None
            status = Status(tx["status"])
            if status in (Status.COMMIT_DECIDED, Status.COMMITTED):
                raise CommitConflict()
            if status in (Status.ACTIVE, Status.PREPARING):
                self._transition(tx_id, (status,), Status.ABORT_DECIDED, "DECISION_ABORT_CLIENT")
                await self._notify(tx_id)
            return self.load(tx_id)

    async def _prepare(self, name: str, tx_id: str) -> str:
        try:
            response = await self._http.post(f"{self.participants[name]}/transactions/prepare",
                                             json={"transaction_id": tx_id})
        except httpx.HTTPError as exc:
            log.warning("%s PREPARE %s: no response (%s)", tx_id[:8], name, type(exc).__name__)
            return "NO_RESPONSE"
        if response.status_code == 200:
            vote = response.json().get("vote")
            if vote in ("YES", "NO"):
                return vote
        if response.status_code == 409:
            return "NO"
        return "NO_RESPONSE"

    async def _notify(self, tx_id: str) -> None:
        tx = self.load(tx_id)
        status = Status(tx["status"])
        if status not in DECIDED:
            return
        action, expected = (("commit", "COMMITTED") if status is Status.COMMIT_DECIDED
                            else ("abort", "ABORTED"))
        acks = json.loads(tx["acks"])
        for name, url in self.participants.items():
            if acks.get(name):
                continue
            try:
                response = await self._http.post(f"{url}/transactions/{action}",
                                                  json={"transaction_id": tx_id})
                if response.status_code == 200 and response.json().get("status") == expected:
                    self._ack(tx_id, name)
                else:
                    log.warning("%s %s %s: HTTP %s", tx_id[:8], action, name, response.status_code)
            except httpx.HTTPError as exc:
                log.warning("%s %s %s: no ACK (%s)", tx_id[:8], action, name, type(exc).__name__)
        acks = json.loads(self.load(tx_id)["acks"])
        if all(acks.get(name) for name in self.participants):
            final = Status.COMMITTED if status is Status.COMMIT_DECIDED else Status.ABORTED
            self._transition(tx_id, (status,), final, "FINISHED")
        else:
            self._schedule_retry(tx_id)

    # ------------------------------------------------------------------ recovery

    def recover_on_startup(self) -> None:
        now = time.time()
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT id, status, expires_at FROM transactions WHERE"
                                " status = 'PREPARING' OR (status = 'ACTIVE' AND expires_at <= ?)",
                                (now,)).fetchall()
        for row in rows:
            status = Status(row["status"])
            event = ("DECISION_ABORT_STARTUP" if status is Status.PREPARING
                     else "DECISION_ABORT_EXPIRED_STARTUP")
            self._transition(row["id"], (status,), Status.ABORT_DECIDED, event)

    async def retry_loop(self, scan_s: float) -> None:
        while True:
            await asyncio.sleep(scan_s)
            now = time.time()
            with connect(self.db_path) as conn:
                ids = [r["id"] for r in conn.execute(
                    "SELECT id FROM transactions WHERE status IN ('COMMIT_DECIDED','ABORT_DECIDED')"
                    " AND (next_retry_at IS NULL OR next_retry_at <= ?) ORDER BY next_retry_at"
                    " LIMIT 25", (now,)).fetchall()]
            for tx_id in ids:
                with contextlib.suppress(Exception):
                    async with self._gate(tx_id):
                        tx = self.load(tx_id)
                        if (tx and Status(tx["status"]) in DECIDED
                                and (tx["next_retry_at"] or 0) <= time.time()):
                            await self._notify(tx_id)

    async def expiry_loop(self, scan_s: float) -> None:
        while True:
            await asyncio.sleep(scan_s)
            now = time.time()
            with connect(self.db_path) as conn:
                ids = [r["id"] for r in conn.execute(
                    "SELECT id FROM transactions WHERE status = 'ACTIVE' AND expires_at <= ?"
                    " LIMIT 25", (now,)).fetchall()]
            for tx_id in ids:
                with contextlib.suppress(Exception):
                    async with self._gate(tx_id):
                        tx = self.load(tx_id)
                        if tx and tx["status"] == "ACTIVE" and tx["expires_at"] <= time.time():
                            self._transition(tx_id, (Status.ACTIVE,), Status.ABORT_DECIDED,
                                             "DECISION_ABORT_EXPIRED")
                            await self._notify(tx_id)


def to_response(tx: dict) -> dict:
    acks = json.loads(tx["acks"])
    return {
        "transactionId": tx["id"],
        "status": tx["status"],
        "airlineAck": bool(acks.get("airline")),
        "hotelAck": bool(acks.get("hotel")),
        "acks": acks,
        "retryCount": tx["retry_count"],
        "nextRetryAtUtc": _iso(tx["next_retry_at"]),
        "createdAtUtc": _iso(tx["created_at"]),
        "expiresAtUtc": _iso(tx["expires_at"]),
    }


def create_app(coordinator: Coordinator, *, retry_scan_s: float,
               cleanup_scan_s: float) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        coordinator.recover_on_startup()  # before accepting any request
        tasks = [asyncio.create_task(coordinator.retry_loop(retry_scan_s)),
                 asyncio.create_task(coordinator.expiry_loop(cleanup_scan_s))]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await coordinator.aclose()

    app = FastAPI(title="Mock Coordinator (Student 1 test double)", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "Coordinator"}

    @app.post("/api/transactions")
    def begin() -> dict:
        return to_response(coordinator.begin())

    @app.get("/api/transactions/{tx_id}")
    def get(tx_id: str) -> dict:
        tx = coordinator.load(tx_id)
        if tx is None:
            raise HTTPException(status_code=404)
        return to_response(tx)

    @app.get("/api/transactions/{tx_id}/logs")
    def logs(tx_id: str) -> list[dict]:
        if coordinator.load(tx_id) is None:
            raise HTTPException(status_code=404)
        return [{"eventType": row["event_type"], "details": row["details"],
                 "createdAtUtc": _iso(row["created_at"])} for row in coordinator.logs(tx_id)]

    @app.post("/api/transactions/{tx_id}/end")
    async def end(tx_id: str) -> dict:
        tx = await coordinator.end(tx_id)
        if tx is None:
            raise HTTPException(status_code=404)
        return to_response(tx)

    @app.post("/api/transactions/{tx_id}/abort")
    async def abort(tx_id: str) -> dict:
        try:
            tx = await coordinator.abort(tx_id)
        except CommitConflict:
            raise HTTPException(status_code=409,
                                detail="Cannot ABORT: COMMIT was already decided.") from None
        if tx is None:
            raise HTTPException(status_code=404)
        return to_response(tx)

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--participant", action="append", required=True,
                        help="name=base_url, in notification order (e.g. airline=http://...)")
    parser.add_argument("--participant-timeout", type=float, default=2.0)
    parser.add_argument("--active-ttl", type=float, default=120.0)
    parser.add_argument("--retry-scan", type=float, default=0.5)
    parser.add_argument("--retry-cap", type=float, default=4.0)
    parser.add_argument("--cleanup-scan", type=float, default=1.0)
    args = parser.parse_args()

    participants = {}
    for item in args.participant:
        name, _, url = item.partition("=")
        participants[name] = url.rstrip("/")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    init_db(args.db, SCHEMA)
    coordinator = Coordinator(args.db, participants,
                              participant_timeout_s=args.participant_timeout,
                              active_ttl_s=args.active_ttl, retry_cap_s=args.retry_cap)
    app = create_app(coordinator, retry_scan_s=args.retry_scan, cleanup_scan_s=args.cleanup_scan)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
