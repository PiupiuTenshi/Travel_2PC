import asyncio
import random

import pytest

from travel_client.contracts import RejectedError, RetryExhaustedError, TransientError
from travel_client.retry import RetryPolicy, call_with_retry


def run(coro):
    return asyncio.run(coro)


async def _no_sleep(_: float) -> None:
    return None


def test_backoff_ceiling_doubles_and_caps():
    policy = RetryPolicy(base_delay_s=0.2, max_delay_s=1.0)
    assert [policy.backoff_ceiling(n) for n in range(1, 6)] == [0.2, 0.4, 0.8, 1.0, 1.0]


def test_jitter_stays_within_ceiling():
    policy = RetryPolicy(base_delay_s=0.5, max_delay_s=4.0)
    rng = random.Random(7)
    for attempt in range(1, 8):
        assert 0 <= policy.delay_for(attempt, rng) <= policy.backoff_ceiling(attempt)


def test_transient_errors_are_retried_until_success():
    outcomes = [TransientError("x"), TransientError("y"), "ok"]

    async def op():
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    seen = []
    result = run(call_with_retry(op, RetryPolicy(), label="op", sleep=_no_sleep,
                                 on_retry=lambda *args: seen.append(args[1])))
    assert result == "ok" and seen == [1, 2]


def test_gives_up_after_max_attempts():
    async def op():
        raise TransientError("down")

    with pytest.raises(RetryExhaustedError) as info:
        run(call_with_retry(op, RetryPolicy(max_attempts=3), label="op", sleep=_no_sleep))
    assert info.value.attempts == 3


def test_refusals_are_not_retried():
    calls = []

    async def op():
        calls.append(1)
        raise RejectedError("no", status=409)

    with pytest.raises(RejectedError):
        run(call_with_retry(op, RetryPolicy(), label="op", sleep=_no_sleep))
    assert len(calls) == 1


def test_deadline_stops_retrying():
    now = [0.0]

    async def op():
        now[0] += 10
        raise TransientError("slow")

    with pytest.raises(RetryExhaustedError):
        run(call_with_retry(op, RetryPolicy(max_attempts=100, deadline_s=25), label="op",
                            sleep=_no_sleep, clock=lambda: now[0]))
    assert now[0] <= 30
