"""Fault rules: which message to disturb, and how.

A rule matches HTTP messages passing through one proxy listener (target) by
method and path glob. Actions model the failure classes of Lecture 05
(slides 18-20) and Tanenbaum Sec. 8.3.2:

  delay              timing failure: forward after delay_ms
  drop_request       omission (request lost): never forwarded, caller times out
  error              server fails: answer HTTP `status` without forwarding
  drop_response      omission (reply lost): forwarded and applied, reply never arrives
  crash_before       crash: kill `crash` service, message is not delivered
  crash_after_apply  crash: deliver, then kill before the reply is sent (reply lost)
  crash_after_reply  crash: deliver, kill, the reply already on the wire still arrives

`skip` ignores the first N matching messages, `times` limits how often the rule
fires (None = always) and `probability` makes it random (seeded engine).
"""

from __future__ import annotations

import fnmatch
import random
import uuid
from dataclasses import asdict, dataclass, field, fields

ACTIONS = ("delay", "drop_request", "error", "drop_response",
           "crash_before", "crash_after_apply", "crash_after_reply")
CRASH_ACTIONS = ("crash_before", "crash_after_apply", "crash_after_reply")


@dataclass
class FaultRule:
    action: str
    target: str = "*"
    method: str = "*"
    path: str = "*"
    delay_ms: int = 0
    hold_ms: int = 3000
    status: int = 503
    crash: str | None = None
    restart_after_ms: int | None = None
    skip: int = 0
    times: int | None = 1
    probability: float = 1.0
    note: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    seen: int = 0
    fired: int = 0

    def __post_init__(self) -> None:
        if self.action not in ACTIONS:
            raise ValueError(f"unknown action {self.action!r}; use one of {ACTIONS}")
        if not 0.0 <= self.probability <= 1.0:
            raise ValueError("probability must be between 0 and 1")
        if self.times is not None and self.times < 1:
            raise ValueError("times must be >= 1, or null for unlimited")
        if self.skip < 0 or self.delay_ms < 0 or self.hold_ms < 0:
            raise ValueError("skip, delay_ms and hold_ms must be >= 0")
        if not self.path.startswith(("/", "*")):
            raise ValueError(
                f"path {self.path!r} must start with '/' or '*'. A Windows path here usually "
                "means Git Bash rewrote it: run with MSYS_NO_PATHCONV=1 or use PowerShell")
        if self.action == "error" and not 400 <= self.status <= 599:
            raise ValueError("error status must be an HTTP 4xx/5xx code")
        if self.action in CRASH_ACTIONS and self.crash is None:
            self.crash = self.target if self.target != "*" else None
            if self.crash is None:
                raise ValueError("crash actions need a concrete target or `crash` service")
        self.method = self.method.upper()

    @property
    def exhausted(self) -> bool:
        return self.times is not None and self.fired >= self.times

    def matches(self, target: str, method: str, path: str) -> bool:
        return ((self.target == "*" or self.target == target)
                and (self.method == "*" or self.method == method.upper())
                and fnmatch.fnmatchcase(path, self.path))

    def describe(self) -> str:
        detail = {
            "delay": f"delay {self.delay_ms} ms",
            "drop_request": "drop request",
            "error": f"answer HTTP {self.status}",
            "drop_response": "drop reply",
            "crash_before": f"crash {self.crash} before delivery",
            "crash_after_apply": f"crash {self.crash} after applying (reply lost)",
            "crash_after_reply": f"crash {self.crash} right after replying",
        }[self.action]
        if self.action in CRASH_ACTIONS and self.restart_after_ms is not None:
            detail += f", restart after {self.restart_after_ms} ms"
        return detail

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "FaultRule":
        allowed = {f.name for f in fields(cls)} - {"seen", "fired"}
        unknown = set(data) - allowed - {"seen", "fired"}
        if unknown:
            raise ValueError(f"unknown rule fields: {sorted(unknown)}")
        return cls(**{key: value for key, value in data.items() if key in allowed})


class RuleEngine:
    """Ordered rule list; the first rule that matches and fires wins."""

    def __init__(self, seed: int | None = None):
        self._rules: list[FaultRule] = []
        self._seed = seed
        self._streams: dict[str, random.Random] = {}
        self._sequence = 0

    def add(self, rule: FaultRule) -> FaultRule:
        # Independent streams keep a seeded rule reproducible even when
        # concurrent requests on other endpoints arrive in a different order.
        seed = None if self._seed is None else f"{self._seed}:{self._sequence}"
        self._streams[rule.id] = random.Random(seed)
        self._sequence += 1
        self._rules.append(rule)
        return rule

    def remove(self, rule_id: str) -> bool:
        self._streams.pop(rule_id, None)
        before = len(self._rules)
        self._rules = [rule for rule in self._rules if rule.id != rule_id]
        return len(self._rules) != before

    def clear(self) -> None:
        self._rules.clear()
        self._streams.clear()

    def rules(self) -> list[FaultRule]:
        return list(self._rules)

    def pick(self, target: str, method: str, path: str) -> FaultRule | None:
        for rule in self._rules:
            if rule.exhausted or not rule.matches(target, method, path):
                continue
            rule.seen += 1
            if rule.seen <= rule.skip:
                continue
            if rule.probability < 1.0 and self._streams[rule.id].random() >= rule.probability:
                continue
            rule.fired += 1
            return rule
        return None
