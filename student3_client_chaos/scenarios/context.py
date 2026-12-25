"""Scenario model and the lifecycle of one scenario run.

run_scenario():
  1. fresh run directory (new databases, new journal)
  2. start proxy + services (Harness)
  3. scenario body: install fault rules, book trips, record expectations
  4. wait until the system settles (no holds, no open decisions)
  5. check invariants, collect trace and coordinator logs, stop everything
"""

from __future__ import annotations

import json
import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from chaos_injector.harness import Harness
from mock_services.seeds import DEFAULT_SEEDS
from travel_client.adapters import make_coordinator
from travel_client.booking import BookingClient, FaultHook
from travel_client.config import build_client
from travel_client.contracts import BookingResult, TripRequest
from travel_client.journal import IdempotencyJournal
from travel_client.retry import RetryPolicy

from .invariants import Check, InvariantChecker, SystemState, read_rm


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


def _check_evidence(ctx: ScenarioContext, state: SystemState) -> None:
    """A successful booking alone does not prove a fault was exercised."""
    harness = ctx.harness
    case = ctx.result.scenario.id
    rules = harness.engine.rules()
    expected = {"S3": 1, "S3b": 1, "S4": 1, "S5": 1, "S6": 1, "S7": 1, "S10": 5}
    if case in expected:
        ctx.expect("all required faults triggered",
                   len(rules) == expected[case] and all(rule.fired > 0 for rule in rules),
                   ", ".join(f"{r.target} {r.path} {r.action}={r.fired}" for r in rules))
    if case in ("S6", "S7"):
        name = "hotel" if case == "S6" else "coordinator"
        events = [event for _, service, event in harness.controller.events if service == name]
        ctx.expect(f"{name} crashed and restarted", events == ["start", "kill", "start"],
                   " -> ".join(events))

    invalid = []
    for tx, status in state.coordinator.items():
        logs = ctx.result.coordinator_logs.get(tx, [])
        events = [row.split()[0] for row in logs if row]
        decisions = [e for e in events if e.startswith("DECISION_")]
        expected_prefix = "DECISION_COMMIT" if status == "COMMITTED" else "DECISION_ABORT"
        if (len(decisions) != 1 or not decisions[0].startswith(expected_prefix)
                or not all(ack in events and events.index(ack) > events.index(decisions[0])
                           for ack in ("ACK_AIRLINE", "ACK_HOTEL"))):
            invalid.append(tx)
    ctx.expect("one durable decision before both ACKs per transaction",
               bool(state.coordinator) and not invalid, ", ".join(invalid))

    if case in ("S4", "S5", "S6", "S7"):
        tx = ctx.result.bookings[0].transaction_id
        logs = ctx.result.coordinator_logs.get(tx, [])
        if case == "S4":
            ctx.expect("Hotel timeout caused ABORT", any(
                line.startswith("DECISION_ABORT ") and "hotel=no_response" in line.lower()
                for line in logs))
        records = [r for r in harness.trace.records() if r.tx == tx]
        if case in ("S5", "S6"):
            commits = [r for r in records if r.route == "coordinator->hotel"
                       and r.message == "GLOBAL_COMMIT"]
            if case == "S5":
                ctx.expect("Hotel applied COMMIT before ACK loss", bool(commits)
                           and "reply lost (was 200 ACK COMMITTED)" in commits[0].reply)
            else:
                ctx.expect("Hotel voted YES then missed the first COMMIT", any(
                    r.route == "coordinator->hotel" and r.message == "VOTE_REQUEST"
                    and r.reply == "200 VOTE_COMMIT" and r.fault for r in records)
                    and bool(commits) and commits[0].reply.startswith("NO_RESPONSE"))
            ctx.expect("COMMIT retried and acknowledged by Hotel",
                       any(line.startswith("RETRY_SCHEDULED") for line in logs)
                       and len(commits) >= 2 and commits[-1].reply == "200 ACK COMMITTED")
        if case == "S7":
            commits = [r for r in records if r.route == "coordinator->airline"
                       and r.message == "GLOBAL_COMMIT"]
            ctx.expect("Coordinator replayed the interrupted COMMIT",
                       len(commits) >= 2 and commits[0].reply.startswith("NO_RESPONSE")
                       and commits[-1].reply == "200 ACK COMMITTED")
            ctx.expect("recovered original COMMIT", any(
                line.startswith("DECISION_COMMIT") for line in logs)
                and state.coordinator.get(tx) == "COMMITTED")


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
        initial = {rm: read_rm(harness.db_path(rm))[2] for rm in ("airline", "hotel")}
        expected = {rm: {row[0]: row[2] for row in harness.seeds.get(rm, DEFAULT_SEEDS[rm])}
                    for rm in initial}
        context.expect("initial capacities match scenario", initial == expected, str(initial))
        if initial != expected:
            raise ValueError(f"Unexpected inventory, expected {expected}")
        harness.trace.reset()
        await scenario.body(context)
        await harness.wait_restarts()
        # quiescence: let delayed / held messages reach their target before judging
        context.expect("proxy drained", await harness.proxy.wait_idle(scenario.settle_timeout_s))
        result.settled, state = await checker.wait_settled(scenario.settle_timeout_s)
        context.expect("resource capacities unchanged", state.capacity == initial, str(state.capacity))
        (run_dir / "rm-state.json").write_text(json.dumps({
            "initial_capacity": initial, "final_capacity": state.capacity,
            "transactions": state.rm_tx, "reservations": state.reservations,
            "coordinator": state.coordinator,
        }, indent=2), encoding="utf-8")
        result.invariants = checker.check(state)
        result.coordinator_logs = await _coordinator_logs(coordinator_url, sorted(state.all_tx_ids()))
        _check_evidence(context, state)
        trace = harness.trace.format()
        (run_dir / "trace.txt").write_text(trace, encoding="utf-8")
        result.trace = trace if scenario.full_trace else "\n".join(trace.splitlines()[:40])
    except Exception as exc:  # report the failure instead of crashing the whole run
        result.error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=6)}"
    finally:
        await direct_coordinator.aclose()
        await harness.stop()
    result.duration_s = round(time.perf_counter() - started, 1)
    result.passed = _verdict(result)
    return result


def _verdict(result: ScenarioResult) -> bool:
    if result.error is not None or not result.settled or not result.invariants:
        return False
    if not all(check.ok for check in result.expectations):
        return False
    failed = {check.name for check in result.invariants if not check.ok}
    return failed == result.scenario.expect_violations
