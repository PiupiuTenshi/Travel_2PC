"""Retry with capped exponential backoff and full jitter.

Only TransientError is retried. RejectedError (a business "no") is returned
to the caller immediately: retrying a refusal would not change the answer.
Retrying is only correct for idempotent operations; the booking flow makes
every step idempotent by reusing the same transaction id.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from .contracts import RetryExhaustedError, TransientError

T = TypeVar("T")


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 8
    base_delay_s: float = 0.2
    max_delay_s: float = 2.0
    deadline_s: float = 30.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_s < 0 or self.max_delay_s < 0 or self.deadline_s <= 0:
            raise ValueError("delays must be >= 0 and deadline > 0")

    def backoff_ceiling(self, attempt: int) -> float:
        """Upper bound of the wait after failed attempt number ``attempt`` (1-based)."""
        return min(self.max_delay_s, self.base_delay_s * (2 ** (attempt - 1)))

    def delay_for(self, attempt: int, rng: random.Random) -> float:
        # Full jitter spreads retries of many concurrent clients apart.
        return rng.uniform(0, self.backoff_ceiling(attempt))

    @classmethod
    def from_dict(cls, data: dict) -> "RetryPolicy":
        return cls(**data)


OnRetry = Callable[[str, int, TransientError, float], None]


async def call_with_retry(
    operation: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    label: str,
    on_retry: OnRetry | None = None,
    rng: random.Random | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> T:
    rng = rng or random.Random()
    started = clock()
    attempt = 0
    while True:
        attempt += 1
        try:
            return await operation()
        except TransientError as error:
            delay = policy.delay_for(attempt, rng)
            out_of_attempts = attempt >= policy.max_attempts
            out_of_time = (clock() - started) + delay > policy.deadline_s
            if out_of_attempts or out_of_time:
                raise RetryExhaustedError(label, attempt, error) from error
            if on_retry is not None:
                on_retry(label, attempt, error, delay)
            await sleep(delay)
