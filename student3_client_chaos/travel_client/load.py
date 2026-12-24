"""Concurrent load generator: many customers booking at the same time."""

from __future__ import annotations

import asyncio
import statistics
import time
from collections import Counter
from dataclasses import dataclass, field

from .booking import BookingClient
from .contracts import BookingResult, TripRequest


@dataclass
class LoadReport:
    results: list[BookingResult] = field(default_factory=list)
    duration_s: float = 0.0

    @property
    def counts(self) -> Counter:
        return Counter(str(result.outcome) for result in self.results)

    def latency_ms(self, quantile: float) -> float:
        values = sorted(result.latency_ms for result in self.results)
        if not values:
            return 0.0
        index = min(len(values) - 1, max(0, round(quantile * (len(values) - 1))))
        return values[index]

    def summary(self) -> dict:
        latencies = [result.latency_ms for result in self.results]
        return {
            "requests": len(self.results),
            "outcomes": dict(self.counts),
            "retries": sum(result.retries for result in self.results),
            "duration_s": round(self.duration_s, 2),
            "throughput_per_s": round(len(self.results) / self.duration_s, 2)
            if self.duration_s else 0.0,
            "latency_ms": {
                "mean": round(statistics.fmean(latencies), 1) if latencies else 0.0,
                "p50": self.latency_ms(0.50),
                "p95": self.latency_ms(0.95),
                "max": max(latencies, default=0.0),
            },
        }

    def format(self) -> str:
        s = self.summary()
        lines = [
            f"requests        : {s['requests']}",
            f"outcomes        : {s['outcomes']}",
            f"transient retries: {s['retries']}",
            f"duration        : {s['duration_s']} s ({s['throughput_per_s']} bookings/s)",
            "latency ms      : mean {mean}  p50 {p50}  p95 {p95}  max {max}".format(
                **s["latency_ms"]),
        ]
        return "\n".join(lines)


async def run_load(client: BookingClient, requests: list[tuple[str, TripRequest]],
                   concurrency: int) -> LoadReport:
    """Book every (idempotency_key, request) pair, at most ``concurrency`` at once."""
    gate = asyncio.Semaphore(max(1, concurrency))
    report = LoadReport()

    async def one(key: str, request: TripRequest) -> None:
        async with gate:
            report.results.append(await client.book_trip(request, idempotency_key=key))

    started = time.perf_counter()
    await asyncio.gather(*(one(key, request) for key, request in requests))
    report.duration_s = time.perf_counter() - started
    return report
