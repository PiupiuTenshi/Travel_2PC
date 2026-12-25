"""Message trace: every message seen by the proxy, named in 2PC vocabulary.

The trace turns raw HTTP calls into the protocol messages of Fig. 8-18
(VOTE_REQUEST, VOTE_COMMIT, GLOBAL_COMMIT, ...) so a scenario report shows the
exact message sequence, including the faults that were injected.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass

_PHASES = {
    f"{prefix}/{operation}": message
    for prefix in ("/transactions", "/api/2pc")
    for operation, message in (("prepare", "VOTE_REQUEST"), ("commit", "GLOBAL_COMMIT"),
                               ("abort", "GLOBAL_ABORT"))
}

_TX_IN_PATH = re.compile(r"/api/transactions/([^/]+)")


def _message_name(target: str, method: str, path: str) -> tuple[str, str]:
    """Return (sender -> receiver, message name)."""
    if target == "coordinator":
        if method == "POST" and path.rstrip("/") == "/api/transactions":
            return "client->coordinator", "BEGIN_TRANSACTION"
        if path.endswith("/end"):
            return "client->coordinator", "END_TRANSACTION"
        if path.endswith("/abort"):
            return "client->coordinator", "ABORT_TRANSACTION"
        if method == "GET" and path.endswith("/logs"):
            return "client->coordinator", "READ_LOG"
        if method == "GET" and _TX_IN_PATH.fullmatch(path.rstrip("/")):
            return "client->coordinator", "STATUS_QUERY"
        return "client->coordinator", f"{method} {path}"
    if path in _PHASES:
        return f"coordinator->{target}", _PHASES[path]
    names = {
        "/transactions/begin": ("client", "RM_BEGIN"),
        "/transactions/reserve": ("client", "RM_RESERVE"),
    }
    sender, name = names.get(path, ("?", f"{method} {path}"))
    return f"{sender}->{target}", name


def _tx_id(path: str, body: bytes) -> str | None:
    match = _TX_IN_PATH.search(path)
    if match:
        return match.group(1)
    try:
        data = json.loads(body) if body else None
    except ValueError:
        return None
    if isinstance(data, dict):
        return data.get("transaction_id") or data.get("transactionId")
    return None


def summarize_reply(path: str, status: int | None, body: bytes) -> str:
    if status is None:
        return "NO_RESPONSE"
    try:
        data = json.loads(body) if body else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        return f"{status}"
    phase = _PHASES.get(path)
    if phase == "VOTE_REQUEST":
        if status == 200:
            vote = data.get("vote")
            if vote == "YES":
                return "200 VOTE_COMMIT" + (" (already COMMITTED)" if data.get("status") == "COMMITTED" else "")
            if vote == "NO":
                return "200 VOTE_ABORT"
            return "200 INVALID_VOTE"
        if status == 409 and path == "/transactions/prepare":
            return f"409 VOTE_ABORT ({data.get('detail', '')})"
    if phase in ("GLOBAL_COMMIT", "GLOBAL_ABORT") and status == 200:
        expected = "COMMITTED" if phase == "GLOBAL_COMMIT" else "ABORTED"
        if data.get("status") == expected:
            return f"200 ACK {expected}"
        return "200 INVALID_DECISION_RESPONSE"
    if "status" in data and status < 400:
        tx = data.get("transactionId")
        return f"{status} {data['status']}" + (f" tx={str(tx)[:8]}" if tx and "/end" not in path
                                                and path.endswith("transactions") else "")
    if "detail" in data:
        return f"{status} {data['detail']}"
    return str(status)


@dataclass
class TraceRecord:
    seq: int
    at_s: float
    route: str
    message: str
    tx: str | None
    reply: str = ""
    fault: str | None = None
    latency_ms: float = 0.0
    kind: str = "message"   # "message" or "event" (crash / restart / note)

    def format(self) -> str:
        if self.kind == "event":
            return f"  +{self.at_s:7.3f}s  ** {self.message}"
        tx = f" tx={self.tx[:8]}" if self.tx else ""
        fault = f"   [CHAOS: {self.fault}]" if self.fault else ""
        took = f"{self.latency_ms:>7.0f}ms" if self.reply else "   (open)"
        return (f"  +{self.at_s:7.3f}s  {self.route:<22} {self.message:<18}{tx:<12}"
                f"{took} -> {self.reply}{fault}")


class Trace:
    def __init__(self) -> None:
        self._records: list[TraceRecord] = []
        self._origin = time.monotonic()

    def reset(self) -> None:
        self._records.clear()
        self._origin = time.monotonic()

    def _now(self) -> float:
        return round(time.monotonic() - self._origin, 3)

    def begin(self, target: str, method: str, path: str, body: bytes,
              fault: str | None) -> TraceRecord:
        route, name = _message_name(target, method, path)
        record = TraceRecord(len(self._records) + 1, self._now(), route, name,
                             _tx_id(path, body), fault=fault)
        self._records.append(record)
        return record

    @staticmethod
    def finish(record: TraceRecord, path: str, status: int | None, body: bytes,
               started: float, override: str | None = None) -> None:
        record.reply = override or summarize_reply(path, status, body)
        if override and status is None:
            record.reply = "NO_RESPONSE " + override
        record.latency_ms = round((time.monotonic() - started) * 1000, 1)

    def event(self, text: str) -> None:
        self._records.append(TraceRecord(len(self._records) + 1, self._now(), "", text, None,
                                         kind="event"))

    def records(self, since: int = 0) -> list[TraceRecord]:
        return [record for record in self._records if record.seq > since]

    def to_dicts(self, since: int = 0) -> list[dict]:
        return [asdict(record) for record in self.records(since)]

    def format(self, tx_filter: set[str] | None = None) -> str:
        lines = []
        for record in self._records:
            if tx_filter and record.kind == "message" and record.tx not in tx_filter:
                continue
            lines.append(record.format())
        return "\n".join(lines)
