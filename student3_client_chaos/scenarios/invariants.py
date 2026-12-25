"""Ground-truth checks after a scenario.

The checker reads the Resource Managers' SQLite files directly (read-only,
same schema as Student 2) and asks the Coordinator for each transaction's
state, bypassing the chaos proxy so the checks themselves are never disturbed.

Invariants
  atomicity              no transaction is COMMITTED at one RM only
  coordinator_agreement  RM outcomes never contradict the coordinator's decision
  client_agreement       what the client told the customer is what happened
  no_duplicate_booking   one idempotency key -> at most one committed transaction
  no_overbooking         PENDING + CONFIRMED <= capacity for every resource
  locks_released         after settling: no PENDING hold, no PREPARED, no open decision
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from travel_client.contracts import CoordinatorAPI, ClientError, Outcome, TxState
from travel_client.journal import IdempotencyJournal

RMS = ("airline", "hotel")


@dataclass
class Check:
    name: str
    ok: bool
    details: str = ""


@dataclass
class SystemState:
    rm_tx: dict[str, dict[str, str]] = field(default_factory=dict)
    reservations: dict[str, list[dict]] = field(default_factory=dict)
    capacity: dict[str, dict[str, int]] = field(default_factory=dict)
    coordinator: dict[str, str | None] = field(default_factory=dict)

    def committed_at(self, tx: str) -> list[str]:
        return [rm for rm in RMS if self.rm_tx.get(rm, {}).get(tx) == "COMMITTED"]

    def reservation_status(self, rm: str, tx: str) -> str | None:
        for row in self.reservations.get(rm, []):
            if row["transaction_id"] == tx:
                return row["status"]
        return None

    def all_tx_ids(self) -> set[str]:
        ids: set[str] = set(self.coordinator)
        for rm in RMS:
            ids.update(self.rm_tx.get(rm, {}))
        return ids


def read_rm(db_path: Path) -> tuple[dict[str, str], list[dict], dict[str, int]]:
    for attempt in range(20):
        try:
            conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA query_only=ON")  # never write by accident
                tx = {r["transaction_id"]: r["status"]
                      for r in conn.execute("SELECT transaction_id, status FROM transactions")}
                res = [dict(r) for r in conn.execute(
                    "SELECT transaction_id, resource_id, quantity, status FROM reservations")]
                cap = {r["resource_id"]: r["total_capacity"]
                       for r in conn.execute("SELECT resource_id, total_capacity FROM resources")}
                return tx, res, cap
            finally:
                conn.close()
        except sqlite3.OperationalError:
            if attempt == 19:
                raise
            time.sleep(0.1)
    raise AssertionError("unreachable")


class InvariantChecker:
    def __init__(self, rm_db_paths: dict[str, Path], coordinator: CoordinatorAPI,
                 journal: IdempotencyJournal):
        self.rm_db_paths = rm_db_paths
        self.coordinator = coordinator
        self.journal = journal

    async def snapshot(self) -> SystemState:
        state = SystemState()
        for rm in RMS:
            tx, res, cap = await asyncio.to_thread(read_rm, self.rm_db_paths[rm])
            state.rm_tx[rm], state.reservations[rm], state.capacity[rm] = tx, res, cap
        scope = {tx for attempts in self.journal.attempts().values() for tx in attempts}
        for rm in RMS:
            scope.update(state.rm_tx[rm])
        for tx in sorted(scope):
            try:
                coord_state = await self.coordinator.status(tx)
                state.coordinator[tx] = str(coord_state) if coord_state else None
            except ClientError:
                state.coordinator[tx] = "UNREACHABLE"
        return state

    @staticmethod
    def open_items(state: SystemState) -> list[str]:
        """Things that still hold resources or wait for a decision."""
        items = []
        for rm in RMS:
            for row in state.reservations[rm]:
                if row["status"] == "PENDING":
                    items.append(f"{rm}: PENDING hold for tx {row['transaction_id'][:8]}")
            for tx, status in state.rm_tx[rm].items():
                if status in ("ACTIVE", "PREPARED"):
                    items.append(f"{rm}: tx {tx[:8]} still {status}")
        for tx, status in state.coordinator.items():
            if status not in ("COMMITTED", "ABORTED"):
                items.append(f"coordinator: tx {tx[:8]} is {status}")
        return items

    async def wait_settled(self, timeout_s: float = 30.0) -> tuple[bool, SystemState]:
        deadline = time.monotonic() + timeout_s
        while True:
            state = await self.snapshot()
            if not self.open_items(state):
                return True, state
            if time.monotonic() >= deadline:
                return False, state
            await asyncio.sleep(0.5)

    def check(self, state: SystemState) -> list[Check]:
        checks = []
        all_tx = state.all_tx_ids()

        partial = [f"{tx[:8]} committed only at {state.committed_at(tx)}"
                   for tx in sorted(all_tx) if len(state.committed_at(tx)) == 1]
        checks.append(Check("atomicity", not partial,
                            "; ".join(partial) or f"{len(all_tx)} transactions all-or-nothing"))

        contradictions = []
        for tx in sorted(all_tx):
            coord = state.coordinator.get(tx)
            committed = state.committed_at(tx)
            aborted = [rm for rm in RMS if state.rm_tx[rm].get(tx) == "ABORTED"]
            if coord is None:
                contradictions.append(f"{tx[:8]} unknown to coordinator")
                continue
            try:
                decision = TxState(coord)
            except ValueError:
                contradictions.append(f"{tx[:8]} invalid state {coord}")
                continue
            if decision.is_abort and committed:
                contradictions.append(f"{tx[:8]} coordinator {coord} but committed at {committed}")
            if decision.is_commit and aborted:
                contradictions.append(f"{tx[:8]} coordinator {coord} but aborted at {aborted}")
            if decision is TxState.ABORTED and len(aborted) != 2:
                contradictions.append(f"{tx[:8]} coordinator ABORTED but RMs {aborted}")
            if decision is TxState.COMMITTED and len(committed) != 2:
                contradictions.append(f"{tx[:8]} coordinator COMMITTED but RMs {committed}")
        checks.append(Check("coordinator_agreement", not contradictions,
                            "; ".join(contradictions) or "RM outcomes match every decision"))

        wrong = []
        unknown = 0
        for entry in self.journal.entries():
            if entry.outcome is None or entry.outcome is Outcome.UNKNOWN or not entry.tx_id:
                unknown += 1
                continue
            committed = state.committed_at(entry.tx_id)
            if entry.outcome is Outcome.COMMITTED and len(committed) != 2:
                wrong.append(f"{entry.idem_key[:8]} told COMMITTED, RMs committed {committed}")
            if entry.outcome is Outcome.ABORTED and state.coordinator.get(entry.tx_id) != "ABORTED":
                wrong.append(f"{entry.idem_key[:8]} told ABORTED without matching coordinator state at {committed}")
        detail = "; ".join(wrong) or "every reported outcome is true"
        if unknown:
            detail += f" ({unknown} booking(s) without a final outcome)"
        checks.append(Check("client_agreement", not wrong and not unknown, detail))

        duplicates = []
        for key, attempts in self.journal.attempts().items():
            committed_txs = [tx for tx in attempts if len(state.committed_at(tx)) == 2]
            if len(committed_txs) > 1:
                duplicates.append(f"key {key[:8]} booked {len(committed_txs)} times "
                                  f"(tx {', '.join(t[:8] for t in committed_txs)})")
        checks.append(Check("no_duplicate_booking", not duplicates,
                            "; ".join(duplicates) or "each idempotency key booked at most once"))

        over = []
        for rm in RMS:
            used: dict[str, int] = defaultdict(int)
            for row in state.reservations[rm]:
                if row["status"] in ("PENDING", "CONFIRMED"):
                    used[row["resource_id"]] += row["quantity"]
            for resource, quantity in used.items():
                capacity = state.capacity[rm].get(resource, 0)
                if quantity > capacity:
                    over.append(f"{rm}:{resource} {quantity}/{capacity}")
        checks.append(Check("no_overbooking", not over,
                            "; ".join(over) or "capacity respected everywhere"))

        invalid = []
        for rm in RMS:
            confirmed = set()
            for row in state.reservations[rm]:
                tx = row["transaction_id"]
                expected = {"COMMITTED": "CONFIRMED", "ABORTED": "CANCELLED"}.get(
                    state.rm_tx[rm].get(tx))
                if row["status"] != expected:
                    invalid.append(f"{rm} {tx[:8]}: {row['status']} expected {expected}")
                if row["status"] == "CONFIRMED":
                    confirmed.add(tx)
            for tx, status in state.rm_tx[rm].items():
                if status == "COMMITTED" and tx not in confirmed:
                    invalid.append(f"{rm} {tx[:8]}: missing CONFIRMED reservation")
        checks.append(Check("reservation_agreement", not invalid, "; ".join(invalid)))

        items = self.open_items(state)
        checks.append(Check("locks_released", not items,
                            "; ".join(items[:6]) or "no holds, no in-doubt transactions"))
        return checks
