"""Adapters: the ONLY place that knows the teammates' HTTP APIs.

If Student 1 or Student 2 change paths, field names or status codes, add a new
adapter class here and register it under a new profile name; then switch the
profile in the config file. The booking core never changes.

Profiles
  sv1-v1  Student 1 C# Coordinator, branch develop @ 99463c0
          POST /api/transactions                 -> {"transactionId", "status", ...}
          POST /api/transactions/{id}/end        -> {"status": "COMMITTED" | ...}
          POST /api/transactions/{id}/abort      -> 200, or 409 if COMMIT decided
          GET  /api/transactions/{id}            -> 200 / 404
  sv2-v1  Student 2 Python Resource Manager, branch student2 @ 660f483
          POST /transactions/begin    {"transaction_id"}
          POST /transactions/reserve  {"transaction_id", "resource_id", "quantity"}
          refusals are HTTP 409 {"detail": "..."}
"""

from __future__ import annotations

from .contracts import CoordinatorAPI, NotFoundError, ResourceManagerAPI, TransientError, TxState
from .transport import HttpTransport


def _state(value: object, where: str) -> TxState:
    try:
        return TxState(str(value))
    except ValueError as exc:
        # An unknown state is a contract problem, not a business refusal.
        raise TransientError(f"{where}: unexpected coordinator state {value!r}") from exc


class Sv1CoordinatorAdapter:
    def __init__(self, base_url: str, timeout_s: float):
        self._http = HttpTransport(base_url, timeout_s, label="coordinator")

    async def begin(self) -> str:
        body = await self._http.request("POST", "/api/transactions")
        tx_id = (body or {}).get("transactionId")
        if not tx_id:
            raise TransientError("coordinator BEGIN: reply has no transactionId")
        return str(tx_id)

    async def end(self, tx_id: str) -> TxState:
        body = await self._http.request("POST", f"/api/transactions/{tx_id}/end")
        return _state((body or {}).get("status"), "END")

    async def abort(self, tx_id: str) -> TxState:
        body = await self._http.request("POST", f"/api/transactions/{tx_id}/abort")
        return _state((body or {}).get("status"), "ABORT")

    async def status(self, tx_id: str) -> TxState | None:
        try:
            body = await self._http.request("GET", f"/api/transactions/{tx_id}")
        except NotFoundError:
            return None
        return _state((body or {}).get("status"), "STATUS")

    async def aclose(self) -> None:
        await self._http.aclose()


class Sv2ResourceManagerAdapter:
    def __init__(self, name: str, base_url: str, timeout_s: float):
        self.name = name
        self._http = HttpTransport(base_url, timeout_s, label=name)

    async def begin(self, tx_id: str) -> None:
        await self._http.request("POST", "/transactions/begin", json={"transaction_id": tx_id})

    async def reserve(self, tx_id: str, resource_id: str, quantity: int) -> None:
        await self._http.request("POST", "/transactions/reserve", json={
            "transaction_id": tx_id,
            "resource_id": resource_id,
            "quantity": quantity,
        })

    async def aclose(self) -> None:
        await self._http.aclose()


COORDINATOR_PROFILES = {"sv1-v1": Sv1CoordinatorAdapter}
RESOURCE_MANAGER_PROFILES = {"sv2-v1": Sv2ResourceManagerAdapter}


def make_coordinator(profile: str, base_url: str, timeout_s: float) -> CoordinatorAPI:
    try:
        cls = COORDINATOR_PROFILES[profile]
    except KeyError:
        raise ValueError(f"unknown coordinator API profile {profile!r}; "
                         f"known: {sorted(COORDINATOR_PROFILES)}") from None
    return cls(base_url, timeout_s)


def make_resource_manager(profile: str, name: str, base_url: str,
                          timeout_s: float) -> ResourceManagerAPI:
    try:
        cls = RESOURCE_MANAGER_PROFILES[profile]
    except KeyError:
        raise ValueError(f"unknown resource manager API profile {profile!r}; "
                         f"known: {sorted(RESOURCE_MANAGER_PROFILES)}") from None
    return cls(name, base_url, timeout_s)
