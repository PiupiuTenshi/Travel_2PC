"""In-memory coordinator and resource managers for fast unit tests.

Faults are scripted per operation name:
  "fail"        raise TransientError before doing anything (request lost)
  "lose_reply"  do the work, then raise TransientError (reply lost)
"""

from __future__ import annotations

from collections import defaultdict

from travel_client.contracts import NotFoundError, RejectedError, TransientError, TxState


class FaultScript:
    def __init__(self) -> None:
        self._plan: dict[str, list[str]] = defaultdict(list)
        self.calls: list[str] = []

    def add(self, operation: str, *actions: str) -> None:
        self._plan[operation].extend(actions)

    def next(self, operation: str) -> str | None:
        self.calls.append(operation)
        return self._plan[operation].pop(0) if self._plan[operation] else None


class FakeRM:
    def __init__(self, name: str, capacity: dict[str, int], faults: FaultScript):
        self.name = name
        self.capacity = dict(capacity)
        self.faults = faults
        self.status: dict[str, str] = {}
        self.reservations: dict[str, tuple[str, int, str]] = {}

    async def _run(self, operation: str, work):
        action = self.faults.next(f"{self.name}.{operation}")
        if action == "fail":
            raise TransientError(f"{self.name}.{operation}: injected failure", ambiguous=False)
        result = work()
        if action == "lose_reply":
            raise TransientError(f"{self.name}.{operation}: reply lost")
        return result

    async def begin(self, tx_id: str) -> None:
        await self._run("begin", lambda: self.status.setdefault(tx_id, "ACTIVE"))

    async def reserve(self, tx_id: str, resource_id: str, quantity: int) -> None:
        def work():
            if tx_id in self.reservations:
                return
            used = sum(q for r, q, s in self.reservations.values()
                       if r == resource_id and s != "CANCELLED")
            if used + quantity > self.capacity.get(resource_id, 0):
                raise RejectedError("no capacity", status=409, detail="Insufficient capacity")
            self.reservations[tx_id] = (resource_id, quantity, "PENDING")
        await self._run("reserve", work)

    def decide(self, tx_id: str, commit: bool) -> None:
        if tx_id in self.reservations:
            resource, quantity, _ = self.reservations[tx_id]
            self.reservations[tx_id] = (resource, quantity, "CONFIRMED" if commit else "CANCELLED")
        self.status[tx_id] = "COMMITTED" if commit else "ABORTED"

    def committed(self) -> list[str]:
        return [tx for tx, status in self.status.items() if status == "COMMITTED"]

    async def aclose(self) -> None:
        pass


class FakeCoordinator:
    def __init__(self, rms: list[FakeRM], faults: FaultScript):
        self.rms = rms
        self.faults = faults
        self.state: dict[str, TxState] = {}
        self._next = 0

    async def _run(self, operation: str, work):
        action = self.faults.next(f"coordinator.{operation}")
        if action == "fail":
            raise TransientError(f"coordinator.{operation}: injected failure", ambiguous=False)
        result = work()
        if action == "lose_reply":
            raise TransientError(f"coordinator.{operation}: reply lost")
        return result

    async def begin(self) -> str:
        def work():
            self._next += 1
            tx = f"tx-{self._next}"
            self.state[tx] = TxState.ACTIVE
            return tx
        return await self._run("begin", work)

    async def end(self, tx_id: str) -> TxState:
        def work():
            if tx_id not in self.state:
                raise NotFoundError("unknown tx", status=404)
            if self.state[tx_id] is TxState.ACTIVE:
                commit = all(tx_id in rm.reservations for rm in self.rms)
                for rm in self.rms:
                    rm.decide(tx_id, commit)
                self.state[tx_id] = TxState.COMMITTED if commit else TxState.ABORTED
            return self.state[tx_id]
        return await self._run("end", work)

    async def abort(self, tx_id: str) -> TxState:
        def work():
            if self.state.get(tx_id, TxState.ACTIVE).is_commit:
                raise RejectedError("commit decided", status=409)
            for rm in self.rms:
                rm.decide(tx_id, False)
            self.state[tx_id] = TxState.ABORTED
            return TxState.ABORTED
        return await self._run("abort", work)

    async def status(self, tx_id: str) -> TxState | None:
        return await self._run("status", lambda: self.state.get(tx_id))

    async def aclose(self) -> None:
        pass
