"""Transactional RPC booking client (Student 3).

Role in the X/Open DTP model (Lecture 05, slides 12-13): this client is the
Application Program (AP). It asks the Transaction Manager (Student 1
Coordinator) for transaction boundaries and sends the data operations itself to
the Resource Managers (Student 2 Airline/Hotel):

    1. BEGIN_TRANSACTION                 coordinator  -> tx_id
    2. begin + reserve (flight, hotel)   both RMs, in parallel, same tx_id
       on refusal: ABORT_TRANSACTION     coordinator
    3. END_TRANSACTION                   coordinator runs 2PC -> COMMIT / ABORT

Every step is retried only while it is idempotent, and the idempotency journal
records the step BEFORE it is sent, so a retry or a restarted client continues
the same transaction instead of booking twice.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from .contracts import (
    BookingResult,
    ClientError,
    CoordinatorAPI,
    NotFoundError,
    Outcome,
    RejectedError,
    ResourceManagerAPI,
    RetryExhaustedError,
    TransientError,
    TripRequest,
    TxState,
)
from .journal import IdempotencyJournal, JournalState
from .retry import RetryPolicy, call_with_retry

log = logging.getLogger("travel_client")
T = TypeVar("T")

# Called with a stage name ("after_begin", "after_reserve", "before_end"); a test
# can raise SimulatedClientCrash there to emulate the client process dying.
FaultHook = Callable[[str], None]

ABORT_REASON_2PC = "coordinator decided ABORT (a participant voted NO or did not answer)"


@dataclass(frozen=True)
class _Decision:
    outcome: Outcome
    tx_id: str
    state: TxState | None
    reason: str | None


class _Call:
    """Counters and an event log for one book_trip() call."""

    def __init__(self, key: str, request: TripRequest):
        self.key = key
        self.request = request
        self.retries = 0
        self.created = 0
        self.events: list[str] = []

    def note(self, text: str) -> None:
        self.events.append(text)
        log.info("[CLIENT %s] %s", self.key[:8], text)


class BookingClient:
    def __init__(
        self,
        coordinator: CoordinatorAPI,
        airline: ResourceManagerAPI,
        hotel: ResourceManagerAPI,
        journal: IdempotencyJournal,
        *,
        policy: RetryPolicy | None = None,
        idempotent: bool = True,
        naive_restarts: int = 3,
        fault_hook: FaultHook | None = None,
        rng: random.Random | None = None,
    ):
        self.coordinator = coordinator
        self.airline = airline
        self.hotel = hotel
        self.journal = journal
        self.policy = policy or RetryPolicy()
        self.idempotent = idempotent
        self.naive_restarts = naive_restarts
        self.fault_hook = fault_hook
        self._rng = rng or random.Random()
        self._key_locks: dict[str, asyncio.Lock] = {}

    async def aclose(self) -> None:
        for service in (self.coordinator, self.airline, self.hotel):
            await service.aclose()

    async def __aenter__(self) -> "BookingClient":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    # ------------------------------------------------------------------ public API

    async def book_trip(self, request: TripRequest,
                        idempotency_key: str | None = None) -> BookingResult:
        """Book flight + hotel atomically. Safe to call again with the same key."""
        key = idempotency_key or str(uuid.uuid4())
        call = _Call(key, request)
        started = time.perf_counter()
        # Two concurrent calls with the same key in this process run one after
        # the other; the second one is answered from the journal.
        lock = self._key_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if self.idempotent:
                result = await self._book_idempotent(call)
            else:
                result = await self._book_naive(call)
        result.latency_ms = round((time.perf_counter() - started) * 1000, 1)
        result.retries = call.retries
        result.transactions_created = call.created
        result.events = call.events
        return result

    # ------------------------------------------------------------ idempotent path

    async def _book_idempotent(self, call: _Call) -> BookingResult:
        entry = await self.journal.claim(call.key, call.request)
        if entry.state is JournalState.DONE:
            call.note(f"answered from journal: {entry.outcome} (tx {entry.tx_id})")
            return BookingResult(call.key, call.request, entry.outcome or Outcome.UNKNOWN,
                                 entry.tx_id, reason=entry.reason, from_cache=True)
        try:
            decision = await self._drive(call, entry.state, entry.tx_id, entry.reason)
        except (RetryExhaustedError, RejectedError) as exc:
            # No decision learned. The journal keeps the current step, so calling
            # book_trip again with the same key resumes instead of starting over.
            call.note(f"gave up without a decision: {exc}")
            current = await self.journal.get(call.key)
            return BookingResult(call.key, call.request, Outcome.UNKNOWN,
                                 current.tx_id if current else None, reason=str(exc))
        await self.journal.advance(call.key, JournalState.DONE,
                                   outcome=decision.outcome, reason=decision.reason)
        call.note(f"DONE {decision.outcome} (tx {decision.tx_id})")
        return BookingResult(call.key, call.request, decision.outcome, decision.tx_id,
                             coordinator_state=str(decision.state) if decision.state else None,
                             reason=decision.reason)

    async def _drive(self, call: _Call, stage: JournalState, tx_id: str | None,
                     saved_reason: str | None) -> _Decision:
        if tx_id is not None and stage not in (JournalState.NEW, JournalState.BEGIN_SENT):
            resumed = await self._resume(call, tx_id, stage)
            if isinstance(resumed, _Decision):
                return resumed
            stage = resumed

        if tx_id is None or stage in (JournalState.NEW, JournalState.BEGIN_SENT):
            tx_id = await self._begin(call)
            stage = JournalState.ACTIVE

        if stage is JournalState.ABORT_SENT:
            return await self._abort(call, tx_id, saved_reason or "client abort (resumed)")

        if stage is JournalState.ACTIVE:
            failure = await self._reserve_all(call, tx_id)
            if failure is not None:
                return await self._abort(call, tx_id, failure)
            await self.journal.advance(call.key, JournalState.RESERVED)
            self._hook("after_reserve")

        # From here on, 2PC may already be running: never start a new transaction.
        await self.journal.advance(call.key, JournalState.END_SENT)
        self._hook("before_end")
        return await self._end(call, tx_id)

    async def _resume(self, call: _Call, tx_id: str,
                      stage: JournalState) -> _Decision | JournalState:
        state = await self._retry(call, "STATUS", lambda: self.coordinator.status(tx_id))
        call.note(f"resume from journal step {stage}: coordinator says {state}")
        if state is None:
            return await self._resume_unknown_tx(call, tx_id, stage)
        if state.is_commit:
            return _Decision(Outcome.COMMITTED, tx_id, state, None)
        if state.is_abort:
            return _Decision(Outcome.ABORTED, tx_id, state, ABORT_REASON_2PC)
        if state is TxState.PREPARING:
            return JournalState.END_SENT  # 2PC in progress: wait for it through END
        return stage  # still ACTIVE: continue from the recorded step

    async def _resume_unknown_tx(self, call: _Call, tx_id: str,
                                 stage: JournalState) -> _Decision | JournalState:
        """The coordinator answers 404 for a transaction we created.

        What that means depends on how far we got, and the journal tells us:
        * END never sent (ACTIVE / RESERVED / ABORT_SENT): nobody asked for a
          commit, so the transaction cannot have committed. Safe to conclude.
        * END_SENT: 2PC may have committed it before the coordinator lost or
          purged its record. Starting a new transaction could book the customer
          twice, so we refuse and report UNKNOWN (journal keeps END_SENT).
        """
        if stage is JournalState.END_SENT:
            raise NotFoundError(
                f"coordinator has no record of tx {tx_id} although END was sent; "
                "not starting a new transaction (it may already have committed) - "
                "needs manual reconciliation", status=404)
        if stage is JournalState.ABORT_SENT:
            return _Decision(Outcome.ABORTED, tx_id, None,
                             "coordinator forgot the transaction; END was never sent")
        call.note(f"coordinator does not know tx {tx_id} and END was never sent: start over")
        await self.journal.reset_transaction(call.key)
        return JournalState.NEW

    async def _begin(self, call: _Call) -> str:
        await self.journal.advance(call.key, JournalState.BEGIN_SENT)
        # If this reply is lost, the retry creates a second, empty transaction.
        # The empty one holds nothing and the coordinator expires it (ACTIVE TTL).
        tx_id = await self._retry(call, "BEGIN", self.coordinator.begin)
        call.created += 1
        await self.journal.record_attempt(call.key, tx_id)
        await self.journal.advance(call.key, JournalState.ACTIVE, tx_id=tx_id)
        call.note(f"BEGIN_TRANSACTION -> tx {tx_id}")
        self._hook("after_begin")
        return tx_id

    def _legs(self, request: TripRequest) -> list[tuple[ResourceManagerAPI, str, int]]:
        return [(self.airline, request.flight_id, request.seats),
                (self.hotel, request.room_id, request.rooms)]

    async def _reserve_all(self, call: _Call, tx_id: str) -> str | None:
        """Reserve both legs in parallel. Returns a failure reason, or None."""
        legs = self._legs(call.request)
        results = await asyncio.gather(
            *(self._reserve_leg(call, tx_id, rm, resource, qty) for rm, resource, qty in legs),
            return_exceptions=True)
        failures: list[str] = []
        for (rm, resource, qty), result in zip(legs, results):
            if isinstance(result, RejectedError):
                failures.append(f"{rm.name} refused {resource} x{qty}: {result.detail}")
            elif isinstance(result, RetryExhaustedError):
                failures.append(f"{rm.name} unreachable: {result.last_error}")
            elif isinstance(result, BaseException):
                raise result  # simulated crash, cancellation or a bug
        if failures:
            reason = "; ".join(failures)
            call.note(f"reservation failed -> {reason}")
            return reason
        call.note("reserved " + ", ".join(f"{rm.name}:{res}x{q}" for rm, res, q in legs))
        return None

    async def _reserve_leg(self, call: _Call, tx_id: str, rm: ResourceManagerAPI,
                           resource: str, quantity: int) -> None:
        await self._retry(call, f"{rm.name}.begin", lambda: rm.begin(tx_id))
        await self._retry(call, f"{rm.name}.reserve",
                          lambda: rm.reserve(tx_id, resource, quantity))

    async def _abort(self, call: _Call, tx_id: str, reason: str) -> _Decision:
        await self.journal.advance(call.key, JournalState.ABORT_SENT, reason=reason)
        try:
            state = await self._retry(call, "ABORT", lambda: self.coordinator.abort(tx_id))
        except NotFoundError:
            state = None  # coordinator never knew it: nothing can commit
        except RejectedError as exc:
            if exc.status != 409:
                raise
            # 409: COMMIT was already decided, so the booking did happen.
            state = await self._retry(call, "STATUS", lambda: self.coordinator.status(tx_id))
            if state is not None and state.is_commit:
                call.note("ABORT refused: COMMIT already decided")
                return _Decision(Outcome.COMMITTED, tx_id, state, None)
            raise
        call.note(f"ABORT_TRANSACTION -> {state}")
        return _Decision(Outcome.ABORTED, tx_id, state, reason)

    async def _end(self, call: _Call, tx_id: str) -> _Decision:
        async def end_until_decided() -> TxState:
            # END is idempotent at the coordinator: a repeated END returns the
            # existing decision instead of running 2PC again.
            state = await self.coordinator.end(tx_id)
            if not state.is_decided:
                raise TransientError(f"END returned {state}; decision still pending")
            return state

        state = await self._retry(call, "END", end_until_decided)
        call.note(f"END_TRANSACTION -> {state}")
        if state.is_commit:
            return _Decision(Outcome.COMMITTED, tx_id, state, None)
        return _Decision(Outcome.ABORTED, tx_id, state, ABORT_REASON_2PC)

    # ----------------------------------------------------------------- naive path

    async def _book_naive(self, call: _Call) -> BookingResult:
        """Baseline WITHOUT idempotency, for comparison only.

        On any transient failure it gives up on the current transaction and starts
        over with a brand-new BEGIN. If the failure was a lost reply to END, the
        first transaction already committed, so the customer is booked twice.
        The journal is used for auditing only (claim + attempts), never to resume.
        """
        await self.journal.claim(call.key, call.request)
        last_error: Exception | None = None
        for round_no in range(1, self.naive_restarts + 2):
            tx_id: str | None = None
            try:
                tx_id = await self.coordinator.begin()
                call.created += 1
                await self.journal.record_attempt(call.key, tx_id)
                call.note(f"[naive round {round_no}] BEGIN -> tx {tx_id}")
                for rm, resource, qty in self._legs(call.request):
                    await rm.begin(tx_id)
                    await rm.reserve(tx_id, resource, qty)
                state = await self.coordinator.end(tx_id)
                outcome = Outcome.COMMITTED if state.is_commit else Outcome.ABORTED
                await self.journal.advance(call.key, JournalState.DONE, tx_id=tx_id,
                                           outcome=outcome)
                call.note(f"[naive round {round_no}] END -> {state}")
                return BookingResult(call.key, call.request, outcome, tx_id,
                                     coordinator_state=str(state))
            except RejectedError as exc:
                if tx_id is not None:
                    try:
                        await self.coordinator.abort(tx_id)
                    except ClientError:
                        pass
                call.note(f"[naive round {round_no}] refused: {exc.detail}")
                await self.journal.advance(call.key, JournalState.DONE, tx_id=tx_id,
                                           outcome=Outcome.ABORTED, reason=exc.detail)
                return BookingResult(call.key, call.request, Outcome.ABORTED, tx_id,
                                     reason=exc.detail)
            except TransientError as exc:
                last_error = exc
                call.retries += 1
                call.note(f"[naive round {round_no}] failed ({exc}); "
                          "starting over with a NEW transaction")
                await asyncio.sleep(self.policy.backoff_ceiling(round_no))
        return BookingResult(call.key, call.request, Outcome.UNKNOWN, None,
                             reason=f"naive client gave up: {last_error}")

    # ------------------------------------------------------------------- helpers

    async def _retry(self, call: _Call, label: str, operation: Callable[[], Awaitable[T]]) -> T:
        def on_retry(name: str, attempt: int, error: TransientError, delay: float) -> None:
            call.retries += 1
            call.note(f"retry {name} #{attempt} in {delay:.2f}s ({error})")

        return await call_with_retry(operation, self.policy, label=label,
                                     on_retry=on_retry, rng=self._rng)

    def _hook(self, stage: str) -> None:
        if self.fault_hook is not None:
            self.fault_hook(stage)
