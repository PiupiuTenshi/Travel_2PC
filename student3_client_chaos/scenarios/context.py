"""Scenario model and the lifecycle of one scenario run.

run_scenario():
  1. fresh run directory (new databases, new journal)
  2. start proxy + services (Harness)
  3. scenario body: install fault rules, book trips, record expectations
  4. wait until the system settles (no holds, no open decisions)
  5. check invariants, collect trace and coordinator logs, stop everything
"""

from __future__ import annotations

import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from chaos_injector.harness import Harness
from travel_client.adapters import make_coordinator
from travel_client.booking import BookingClient, FaultHook
from travel_client.config import build_client
from travel_client.contracts import BookingResult, TripRequest
from travel_client.journal import IdempotencyJournal
from travel_client.retry import RetryPolicy

from .invariants import Check, InvariantChecker, SystemState


@dataclass
class Scenario:
    id: str
    title: str
    theory: str
    story: str
    expected: str
    body: Callable[["ScenarioContext"], Awaitable[None]]
    seeds: dict[str, list] | None = None
    variables: dict[str, str] | None = None
    expect_violations: frozenset[str] = frozenset()
    settle_timeout_s: float = 30.0
    rng_seed: int | None = None
    full_trace: bool = True


@dataclass
class ScenarioResult:
    scenario: Scenario
    passed: bool = False
    error: str | None = None
    duration_s: float = 0.0
    settled: bool = False
    bookings: list[BookingResult] = field(default_factory=list)
    expectations: list[Check] = field(default_factory=list)
    invariants: list[Check] = field(default_factory=list)
    trace: str = ""
    notes: list[str] = field(default_factory=list)
    coordinator_logs: dict[str, list[str]] = field(default_factory=dict)
    run_dir: str = ""


class ScenarioContext:
    def __init__(self, harness: Harness, config: dict[str, Any], run_dir: Path,
                 checker: InvariantChecker, result: ScenarioResult):
        self.harness = harness
        self.config = config
        self.run_dir = run_dir
        self.journal_path = run_dir / "client_journal.db"
        self.checker = checker
        self.result = result
        self._customer = 0

    def trip(self, flight: str = "FL001", room: str = "ROOM_STANDARD", *,
             seats: int = 1, rooms: int = 1) -> TripRequest:
        self._customer += 1
        return TripRequest(f"customer-{self._customer:03d}", flight, seats, room, rooms)

    def client(self, *, idempotent: bool = True, timeout_s: float | None = None,
               policy: RetryPolicy | None = None,
               fault_hook: FaultHook | None = None) -> BookingClient:
        return build_client(self.config, self.journal_path, idempotent=idempotent,
                            timeout_s=timeout_s, policy=policy, fault_hook=fault_hook)

    async def book(self, client: BookingClient, request: TripRequest,
                   key: str | None = None) -> BookingResult:
        booking = await client.book_trip(request, idempotency_key=key)
        self.result.bookings.append(booking)
        return booking

    def expect(self, what: str, condition: bool, details: str = "") -> None:
        self.result.expectations.append(Check(what, bool(condition), details))

    def note(self, text: str) -> None:
        self.result.notes.append(text)
        self.harness.trace.event(text)

    async def state(self) -> SystemState:
        return await self.checker.snapshot()


async def _coordinator_logs(base_url: str, tx_ids: list[str]) -> dict[str, list[str]]:
    logs: dict[str, list[str]] = {}
    async with httpx.AsyncClient(base_url=base_url, timeout=3.0) as client:
        for tx in tx_ids:
            try:
                response = await client.get(f"/api/transactions/{tx}/logs")
                if response.status_code == 200:
                    logs[tx] = [f"{row.get('eventType')} {row.get('details') or ''}".strip()
                                for row in response.json()]
            except httpx.HTTPError:
                pass
    return logs


async def run_scenario(scenario: Scenario, config: dict[str, Any],
                       runs_root: Path) -> ScenarioResult:
    result = ScenarioResult(scenario)
    run_dir = (runs_root / scenario.id).resolve()
    result.run_dir = str(run_dir)
    started = time.perf_counter()
    harness = Harness(config, run_dir, variables=scenario.variables, seeds=scenario.seeds,
                      rng_seed=scenario.rng_seed)
    coordinator_url = harness.specs["coordinator"].url
    profile = config.get("api_profiles", {}).get("coordinator", "sv1-v1")
    direct_coordinator = make_coordinator(profile, coordinator_url, 3.0)
    try:
        missing = [rm for rm in ("airline", "hotel") if harness.db_path(rm) is None]
        if missing:
            raise RuntimeError(f"config: services {missing} need a db_path - the invariant "
                               "checker reads the RM databases directly")
        await harness.start()
        journal = IdempotencyJournal(run_dir / "client_journal.db")
        checker = InvariantChecker({rm: harness.db_path(rm) for rm in ("airline", "hotel")},
                                   direct_coordinator, journal)
        context = ScenarioContext(harness, config, run_dir, checker, result)
        harness.trace.reset()
        await scenario.body(context)
        await harness.wait_restarts()
        # quiescence: let delayed / held messages reach their target before judging
        await harness.proxy.wait_idle(scenario.settle_timeout_s)
        result.settled, state = await checker.wait_settled(scenario.settle_timeout_s)
        result.invariants = checker.check(state)
        tx_ids = [b.transaction_id for b in result.bookings if b.transaction_id]
        if scenario.full_trace:
            result.coordinator_logs = await _coordinator_logs(coordinator_url, tx_ids[:5])
            result.trace = harness.trace.format()
        else:
            result.trace = "\n".join(harness.trace.format().splitlines()[:40])
    except Exception as exc:  # report the failure instead of crashing the whole run
        result.error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=6)}"
    finally:
        await direct_coordinator.aclose()
        await harness.stop()
    result.duration_s = round(time.perf_counter() - started, 1)
    result.passed = _verdict(result)
    return result


def _verdict(result: ScenarioResult) -> bool:
    if result.error is not None:
        return False
    if not all(check.ok for check in result.expectations):
        return False
    for check in result.invariants:
        expected_to_break = check.name in result.scenario.expect_violations
        if check.ok == expected_to_break:
            return False
    return True
