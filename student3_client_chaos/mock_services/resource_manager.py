"""Test double of the Student 2 Resource Manager (Airline or Hotel).

Mirrors the API and rules of branch ``student2`` @ 660f483 so Student 3 can be
developed and tested without the real service:
  * same SQLite schema (resources, transactions, reservations)
  * begin / reserve are idempotent per transaction_id
  * capacity = total_capacity - (PENDING + CONFIRMED), checked under BEGIN IMMEDIATE
  * PREPARE needs a PENDING reservation; refusals are HTTP 409 {"detail": ...}
  * COMMIT / ABORT are idempotent; ABORT of an unknown tx records ABORTED

Run: python -m mock_services.resource_manager --name hotel --port 18002 --db hotel.db
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .db import connect, init_db, write_transaction
from .seeds import DEFAULT_SEEDS

SCHEMA = """
CREATE TABLE IF NOT EXISTS resources (
    resource_id TEXT PRIMARY KEY,
    resource_name TEXT NOT NULL,
    total_capacity INTEGER NOT NULL CHECK (total_capacity >= 0)
);
CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'PREPARED', 'COMMITTED', 'ABORTED')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS reservations (
    reservation_id TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id),
    resource_id TEXT NOT NULL REFERENCES resources(resource_id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'CONFIRMED', 'CANCELLED')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (transaction_id, resource_id)
);
"""

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, strict=True)]


class TransactionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transaction_id: NonEmpty


class ReserveRequest(TransactionRequest):
    resource_id: NonEmpty
    quantity: int = Field(..., gt=0, strict=True)


class Refused(Exception):
    """Business refusal -> HTTP 409."""


class Store:
    def __init__(self, path: Path):
        self.path = path

    def _status(self, conn, tx_id: str) -> str | None:
        row = conn.execute("SELECT status FROM transactions WHERE transaction_id = ?",
                           (tx_id,)).fetchone()
        return row["status"] if row else None

    def _set_status(self, conn, tx_id: str, status: str) -> None:
        conn.execute("UPDATE transactions SET status = ?, updated_at = CURRENT_TIMESTAMP"
                     " WHERE transaction_id = ?", (status, tx_id))

    def begin(self, tx_id: str) -> dict:
        with write_transaction(self.path) as conn:
            status = self._status(conn, tx_id)
            if status is not None:
                return {"transaction_id": tx_id, "status": status, "created": False}
            conn.execute("INSERT INTO transactions (transaction_id, status) VALUES (?, 'ACTIVE')",
                         (tx_id,))
        return {"transaction_id": tx_id, "status": "ACTIVE", "created": True}

    def reserve(self, tx_id: str, resource_id: str, quantity: int) -> dict:
        with write_transaction(self.path) as conn:
            status = self._status(conn, tx_id)
            if status is None:
                raise Refused("Transaction does not exist")
            if status != "ACTIVE":
                raise Refused("Transaction is not ACTIVE")
            existing = conn.execute(
                "SELECT reservation_id, quantity, status FROM reservations"
                " WHERE transaction_id = ? AND resource_id = ?", (tx_id, resource_id)).fetchone()
            if existing is not None:
                if existing["quantity"] == quantity and existing["status"] == "PENDING":
                    return {"reservation_id": existing["reservation_id"], "transaction_id": tx_id,
                            "resource_id": resource_id, "quantity": quantity,
                            "status": "PENDING", "created": False}
                raise Refused("Conflicting reservation already exists")
            resource = conn.execute("SELECT total_capacity FROM resources WHERE resource_id = ?",
                                    (resource_id,)).fetchone()
            if resource is None:
                raise Refused("Resource does not exist")
            reserved = conn.execute(
                "SELECT COALESCE(SUM(quantity), 0) FROM reservations"
                " WHERE resource_id = ? AND status IN ('PENDING', 'CONFIRMED')",
                (resource_id,)).fetchone()[0]
            available = resource["total_capacity"] - reserved
            if quantity > available:
                raise Refused(f"Insufficient capacity: requested={quantity}, available={available}")
            reservation_id = f"{tx_id}:{resource_id}"
            conn.execute("INSERT INTO reservations (reservation_id, transaction_id, resource_id,"
                         " quantity, status) VALUES (?, ?, ?, ?, 'PENDING')",
                         (reservation_id, tx_id, resource_id, quantity))
        return {"reservation_id": reservation_id, "transaction_id": tx_id,
                "resource_id": resource_id, "quantity": quantity, "status": "PENDING",
                "created": True}

    def prepare(self, tx_id: str) -> dict:
        with write_transaction(self.path) as conn:
            status = self._status(conn, tx_id)
            if status is None:
                raise Refused("Transaction does not exist")
            if status == "PREPARED":
                return {"transaction_id": tx_id, "status": "PREPARED", "vote": "YES",
                        "already_prepared": True}
            if status in ("COMMITTED", "ABORTED"):
                raise Refused(f"Cannot PREPARE a {status} transaction")
            pending = conn.execute("SELECT COUNT(*) FROM reservations WHERE transaction_id = ?"
                                   " AND status = 'PENDING'", (tx_id,)).fetchone()[0]
            if pending == 0:
                raise Refused("Cannot PREPARE without a PENDING reservation")
            self._set_status(conn, tx_id, "PREPARED")  # durable before voting YES
        return {"transaction_id": tx_id, "status": "PREPARED", "vote": "YES",
                "already_prepared": False}

    def commit(self, tx_id: str) -> dict:
        with write_transaction(self.path) as conn:
            status = self._status(conn, tx_id)
            if status is None:
                raise Refused("Transaction does not exist")
            if status == "COMMITTED":
                return {"transaction_id": tx_id, "status": "COMMITTED", "already_committed": True}
            if status != "PREPARED":
                raise Refused(f"Cannot COMMIT a {status} transaction")
            confirmed = conn.execute("UPDATE reservations SET status = 'CONFIRMED'"
                                     " WHERE transaction_id = ? AND status = 'PENDING'",
                                     (tx_id,)).rowcount
            if confirmed == 0:
                raise Refused("No PENDING reservations to confirm")
            self._set_status(conn, tx_id, "COMMITTED")
        return {"transaction_id": tx_id, "status": "COMMITTED",
                "confirmed_reservations": confirmed, "already_committed": False}

    def abort(self, tx_id: str) -> dict:
        with write_transaction(self.path) as conn:
            status = self._status(conn, tx_id)
            if status is None:
                conn.execute("INSERT INTO transactions (transaction_id, status)"
                             " VALUES (?, 'ABORTED')", (tx_id,))
                return {"transaction_id": tx_id, "status": "ABORTED",
                        "cancelled_reservations": 0, "already_aborted": False}
            if status == "ABORTED":
                return {"transaction_id": tx_id, "status": "ABORTED", "already_aborted": True}
            if status == "COMMITTED":
                raise Refused("Cannot ABORT a COMMITTED transaction")
            cancelled = conn.execute("UPDATE reservations SET status = 'CANCELLED'"
                                     " WHERE transaction_id = ? AND status = 'PENDING'",
                                     (tx_id,)).rowcount
            self._set_status(conn, tx_id, "ABORTED")
        return {"transaction_id": tx_id, "status": "ABORTED",
                "cancelled_reservations": cancelled, "already_aborted": False}

    def get(self, tx_id: str) -> dict | None:
        with connect(self.path) as conn:
            row = conn.execute("SELECT transaction_id, status, created_at, updated_at"
                               " FROM transactions WHERE transaction_id = ?", (tx_id,)).fetchone()
        return dict(row) if row else None

    def list(self) -> list[dict]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT transaction_id, status, created_at, updated_at"
                                " FROM transactions ORDER BY created_at, transaction_id").fetchall()
        return [dict(row) for row in rows]

    def resources(self) -> list[dict]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT resource_id, resource_name, total_capacity"
                                " FROM resources ORDER BY resource_id").fetchall()
        return [dict(row) for row in rows]


def seed(path: Path, resources: list[list]) -> None:
    with write_transaction(path) as conn:
        conn.executemany("INSERT OR IGNORE INTO resources (resource_id, resource_name,"
                         " total_capacity) VALUES (?, ?, ?)", [tuple(r) for r in resources])


def create_app(name: str, db_path: Path) -> FastAPI:
    store = Store(db_path)
    app = FastAPI(title=f"Mock {name} Resource Manager (Student 2 test double)")

    def guarded(operation, *args) -> dict:
        try:
            return {"service": name, **operation(*args)}
        except Refused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/health")
    def health() -> dict:
        return {"service": name, "status": "healthy"}

    @app.get("/resources")
    def resources() -> dict:
        items = store.resources()
        return {"service": name, "resources": items, "count": len(items)}

    @app.post("/transactions/begin")
    def begin(request: TransactionRequest) -> dict:
        return guarded(store.begin, request.transaction_id)

    @app.post("/transactions/reserve")
    def reserve(request: ReserveRequest) -> dict:
        return guarded(store.reserve, request.transaction_id, request.resource_id,
                       request.quantity)

    @app.post("/transactions/prepare")
    def prepare(request: TransactionRequest) -> dict:
        return guarded(store.prepare, request.transaction_id)

    @app.post("/transactions/commit")
    def commit(request: TransactionRequest) -> dict:
        return guarded(store.commit, request.transaction_id)

    @app.post("/transactions/abort")
    def abort(request: TransactionRequest) -> dict:
        return guarded(store.abort, request.transaction_id)

    @app.get("/transactions")
    def list_transactions() -> dict:
        items = store.list()
        return {"service": name, "transactions": items, "count": len(items)}

    @app.get("/transactions/{transaction_id}")
    def get_transaction(transaction_id: str) -> dict:
        item = store.get(transaction_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Transaction does not exist")
        return {"service": name, **item}

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", required=True, choices=["airline", "hotel"])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--seed", type=Path,
                        help="JSON list of [resource_id, name, capacity]; default: Student 2 data")
    args = parser.parse_args()

    init_db(args.db, SCHEMA)
    if args.seed and args.seed.exists():
        resources = json.loads(args.seed.read_text(encoding="utf-8"))
    else:
        resources = DEFAULT_SEEDS[args.name]
    seed(args.db, resources)
    uvicorn.run(create_app(args.name, args.db), host=args.host, port=args.port,
                log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
