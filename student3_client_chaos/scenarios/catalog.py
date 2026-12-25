"""The fault-injection scenarios (S1-S10).

Each scenario states the theory it demonstrates, the fault it injects and the
result the 2PC system must produce. Invariants are checked for every scenario
by the runner; `expect` adds scenario-specific checks.
"""

from __future__ import annotations

import asyncio

from mock_services.seeds import DEFAULT_SEEDS
from travel_client.contracts import Outcome, SimulatedClientCrash
from travel_client.load import run_load

from .context import Scenario, ScenarioContext

END_PATH = "/api/transactions/*/end"


# ---------------------------------------------------------------- S1 happy path

async def s1_happy_path(ctx: ScenarioContext) -> None:
    async with ctx.client() as client:
        booking = await ctx.book(client, ctx.trip())
    ctx.expect("booking COMMITTED", booking.outcome is Outcome.COMMITTED, str(booking.outcome))
    ctx.expect("exactly one transaction", booking.transactions_created == 1)


# ------------------------------------------------------------ S2 hotel is full

async def s2_hotel_full(ctx: ScenarioContext) -> None:
    async with ctx.client() as client:
        first = await ctx.book(client, ctx.trip(room="ROOM_SUITE"))
        second = await ctx.book(client, ctx.trip(room="ROOM_SUITE"))
    state = await ctx.state()
    ctx.expect("first booking takes the last suite", first.outcome is Outcome.COMMITTED)
    ctx.expect("second booking ABORTED", second.outcome is Outcome.ABORTED, second.reason or "")
    ctx.expect("refusal came from the hotel", "hotel refused" in (second.reason or ""))
    seat = state.reservation_status("airline", second.transaction_id or "")
    ctx.expect("its flight seat was released", seat == "CANCELLED", f"airline reservation: {seat}")


# --------------------------------------------------- S3 lost END reply (+ control)

def _lose_end_reply(ctx: ScenarioContext) -> None:
    ctx.harness.add_rule(action="drop_response", target="coordinator", method="POST",
                         path=END_PATH, hold_ms=4000, times=1)


async def s3_lost_end_reply(ctx: ScenarioContext) -> None:
    _lose_end_reply(ctx)
    async with ctx.client(timeout_s=3.0) as client:
        booking = await ctx.book(client, ctx.trip())
    ctx.expect("booking COMMITTED", booking.outcome is Outcome.COMMITTED, str(booking.outcome))
    ctx.expect("client retried END", booking.retries >= 1, f"retries={booking.retries}")
    ctx.expect("still only ONE transaction", booking.transactions_created == 1,
               f"transactions={booking.transactions_created}")


async def s3b_lost_end_reply_naive(ctx: ScenarioContext) -> None:
    _lose_end_reply(ctx)
    async with ctx.client(timeout_s=3.0, idempotent=False) as client:
        booking = await ctx.book(client, ctx.trip())
    ctx.expect("naive client started a SECOND transaction", booking.transactions_created == 2,
               f"transactions={booking.transactions_created}")


# ------------------------------------------------------- S4 PREPARE times out

async def s4_prepare_timeout(ctx: ScenarioContext) -> None:
    ctx.harness.add_rule(action="delay", target="hotel", path=ctx.harness.phase_path("prepare"),
                         delay_ms=3000, times=1)
    async with ctx.client() as client:
        booking = await ctx.book(client, ctx.trip())
    state = await ctx.state()
    ctx.expect("booking ABORTED", booking.outcome is Outcome.ABORTED, str(booking.outcome))
    ctx.expect("nothing committed anywhere",
               not state.committed_at(booking.transaction_id or ""))


# ------------------------------------------------------- S5 lost COMMIT ACK

async def s5_lost_commit_ack(ctx: ScenarioContext) -> None:
    ctx.harness.add_rule(action="drop_response", target="hotel", path=ctx.harness.phase_path("commit"),
                         hold_ms=2500, times=1)
    async with ctx.client() as client:
        booking = await ctx.book(client, ctx.trip())
    ctx.expect("booking COMMITTED", booking.outcome is Outcome.COMMITTED, str(booking.outcome))
    ctx.expect("END answered before every ACK arrived",
               booking.coordinator_state == "COMMIT_DECIDED", str(booking.coordinator_state))


# ------------------------------------------- S6 participant crash after voting YES

async def s6_participant_crash(ctx: ScenarioContext) -> None:
    ctx.harness.add_rule(action="crash_after_reply", target="hotel",
                         path=ctx.harness.phase_path("prepare"), restart_after_ms=1500, times=1)
    async with ctx.client() as client:
        booking = await ctx.book(client, ctx.trip())
    await ctx.harness.wait_restarts()
    ctx.expect("booking COMMITTED", booking.outcome is Outcome.COMMITTED, str(booking.outcome))


# --------------------------------------- S7 coordinator crash after the decision

async def s7_coordinator_crash(ctx: ScenarioContext) -> None:
    ctx.harness.add_rule(action="crash_before", target="airline", path=ctx.harness.phase_path("commit"),
                         crash="coordinator", restart_after_ms=1500, times=1)
    async with ctx.client() as client:
        booking = await ctx.book(client, ctx.trip())
    await ctx.harness.wait_restarts()
    ctx.expect("booking COMMITTED", booking.outcome is Outcome.COMMITTED, str(booking.outcome))
    ctx.expect("client survived the coordinator outage by retrying", booking.retries >= 1,
               f"retries={booking.retries}")


# ------------------------------------------------- S8 race for the last seats

async def s8_concurrent_race(ctx: ScenarioContext) -> None:
    async with ctx.client() as client:
        requests = [(f"race-{i:02d}", ctx.trip(flight="FL_RACE", room="ROOM_RACE"))
                    for i in range(20)]
        report = await run_load(client, requests, concurrency=20)
    ctx.result.bookings.extend(report.results)
    counts = report.counts
    ctx.note("load summary: " + str(report.summary()))
    ctx.expect("exactly 5 bookings COMMITTED (5 seats)", counts["COMMITTED"] == 5, str(dict(counts)))
    ctx.expect("the other 15 ABORTED", counts["ABORTED"] == 15, str(dict(counts)))


# --------------------------------------------- S9 client crash, then resume

async def s9_client_crash_resume(ctx: ScenarioContext) -> None:
    def crash_after_reserve(stage: str) -> None:
        if stage == "after_reserve":
            raise SimulatedClientCrash("client process died after reserving")

    request = ctx.trip()
    key = "s9-booking"
    crashed = False
    async with ctx.client(fault_hook=crash_after_reserve) as client:
        try:
            await ctx.book(client, request, key)
        except SimulatedClientCrash:
            crashed = True
    ctx.note("CLIENT CRASH after reserving both legs (journal kept on disk)")
    async with ctx.client() as restarted:
        booking = await ctx.book(restarted, request, key)
        again = await ctx.book(restarted, request, key)
    ctx.expect("first client crashed", crashed)
    ctx.expect("restarted client COMMITTED the same booking", booking.outcome is Outcome.COMMITTED)
    ctx.expect("no new transaction after restart", booking.transactions_created == 0,
               f"transactions={booking.transactions_created}")
    ctx.expect("a third call is answered from the journal", again.from_cache)


# ------------------------------------------------------- S10 random chaos soak

async def s10_random_chaos(ctx: ScenarioContext) -> None:
    add = ctx.harness.add_rule
    add(action="delay", target="hotel", path=ctx.harness.phase_path("prepare"), delay_ms=2500,
        probability=0.15, times=None, note="slow vote -> coordinator timeout")
    add(action="error", target="airline", path=ctx.harness.phase_path("prepare"), status=503,
        probability=0.10, times=None, note="participant fails while voting")
    add(action="error", target="hotel", path="/transactions/reserve", status=503,
        probability=0.15, times=None, note="transient RM failure")
    add(action="drop_response", target="airline", path=ctx.harness.phase_path("commit"), hold_ms=2500,
        probability=0.20, times=None, note="lost COMMIT ACK")
    add(action="drop_response", target="coordinator", method="POST", path=END_PATH,
        hold_ms=3500, probability=0.10, times=None, note="lost END reply")
    async with ctx.client(timeout_s=3.0) as client:
        requests = [(f"soak-{i:02d}", ctx.trip(flight="FL_SOAK", room="ROOM_SOAK"))
                    for i in range(30)]
        report = await run_load(client, requests, concurrency=10)
    ctx.result.bookings.extend(report.results)
    ctx.note("load summary: " + str(report.summary()))
    rules = ", ".join(f"{r.note}: fired {r.fired}" for r in ctx.harness.engine.rules())
    ctx.note("faults injected: " + rules)
    unknown = report.counts["UNKNOWN"]
    ctx.expect("every booking reached a final outcome", unknown == 0, f"UNKNOWN={unknown}")
    ctx.expect("all 30 requests accounted for", len(report.results) == len(requests))


SCENARIOS: list[Scenario] = [
    Scenario(
        "S1", "Dat cho binh thuong (happy path)",
        "Fig. 1-10 TP monitor; Fig. 8-18 2PC khong co loi",
        "Mot khach dat 1 ghe FL001 + 1 phong ROOM_STANDARD, khong co loi nao.",
        "Ca hai RM COMMITTED, client bao COMMITTED, dung 1 transaction.",
        s1_happy_path),
    Scenario(
        "S2", "Khach san het phong -> huy ca chuyen bay",
        "Atomicity (ACID); ABORT_TRANSACTION (Fig. 1-8)",
        "Hotel chi con 1 phong suite. Khach thu 2 dat suite thi Hotel tu choi (409).",
        "Khach 1 COMMITTED. Khach 2 ABORTED, ghe may bay da giu tam cua khach 2 duoc nha "
        "(CANCELLED).",
        s2_hotel_full,
        seeds={"airline": DEFAULT_SEEDS["airline"],
               "hotel": [["ROOM_STANDARD", "Standard Room", 5], ["ROOM_SUITE", "Suite Room", 1]]}),
    Scenario(
        "S3", "Mat phan hoi END_TRANSACTION - client co idempotency",
        "Sec. 8.3.2 lost reply messages, idempotent requests; client-side WAL",
        "Proxy chuyen END toi Coordinator (2PC chay va COMMIT) nhung lam mat phan hoi. "
        "Client timeout sau 3 s.",
        "Client doc nhat ky, gui lai END cho DUNG transaction cu -> COMMITTED, chi 1 booking.",
        s3_lost_end_reply),
    Scenario(
        "S3b", "Doi chung: cung loi nhung client KHONG co idempotency",
        "Sec. 8.3.2: retry mot thao tac khong idempotent -> thuc hien 2 lan",
        "Giong S3, nhung client ngay tho: loi la BEGIN lai tu dau.",
        "Khach bi DAT 2 LAN (2 transaction cung COMMITTED). Bat bien no_duplicate_booking "
        "PHAI bi vi pham - chung minh vi sao can idempotency token.",
        s3b_lost_end_reply_naive,
        expect_violations=frozenset({"no_duplicate_booking"})),
    Scenario(
        "S4", "Hotel tra loi VOTE_REQUEST qua cham (timeout)",
        "Fig. 8-18: Coordinator o WAIT het thoi gian -> GLOBAL_ABORT; timing failure",
        "Proxy giu VOTE_REQUEST toi Hotel 3 s, Coordinator chi cho 2 s.",
        "Coordinator coi Hotel khong tra loi -> GLOBAL_ABORT. Khong RM nao COMMITTED, "
        "khong con giu cho.",
        s4_prepare_timeout),
    Scenario(
        "S5", "Mat ACK cua GLOBAL_COMMIT",
        "Sec. 8.5.1: quyet dinh da ghi log -> gui lai; COMMIT idempotent tai RM",
        "Hotel nhan GLOBAL_COMMIT va commit, nhung phan hoi ACK bi mat.",
        "Client nhan COMMIT_DECIDED; Coordinator retry, Hotel tra 'da commit' -> COMMITTED, "
        "khong commit 2 lan.",
        s5_lost_commit_ack),
    Scenario(
        "S6", "Hotel crash ngay sau khi bo phieu VOTE_COMMIT",
        "Fig. 8-19/8-21: participant o READY; khoi phuc tu log ben vung",
        "Hotel ghi PREPARED, gui YES roi bi kill (khoi dong lai sau 1.5 s).",
        "Coordinator quyet COMMIT, gui toi Hotel that bai, retry. Hotel khoi dong lai van "
        "PREPARED -> nhan GLOBAL_COMMIT -> ca hai COMMITTED.",
        s6_participant_crash),
    Scenario(
        "S7", "Coordinator crash sau khi ghi quyet dinh COMMIT",
        "Fig. 8-20 / slide 32: coordinator khoi dong lai, gui lai quyet dinh da ghi log",
        "Coordinator bi kill dung luc gui GLOBAL_COMMIT dau tien (quyet dinh da nam tren dia). "
        "Khoi dong lai sau 1.5 s.",
        "Coordinator doc log, gui lai GLOBAL_COMMIT; client retry END va nhan COMMIT. "
        "Ca hai RM COMMITTED.",
        s7_coordinator_crash),
    Scenario(
        "S8", "20 khach tranh 5 ghe cuoi cung",
        "Isolation / concurrency control: giu cho tam (PENDING) duoi khoa ghi",
        "20 booking dong thoi cho chuyen bay FL_RACE chi co 5 ghe.",
        "Dung 5 COMMITTED, 15 ABORTED, khong ban vuot so ghe.",
        s8_concurrent_race,
        seeds={"airline": [["FL_RACE", "Race flight", 5]],
               "hotel": [["ROOM_RACE", "Race room", 100]]},
        full_trace=False),
    Scenario(
        "S9", "Client crash giua chung roi chay lai",
        "Write-ahead log phia client; idempotency key",
        "Client da giu cho ca 2 ben thi process chet (truoc END). Mot client moi chay lai voi "
        "cung idempotency key.",
        "Client moi doc nhat ky, tiep tuc DUNG transaction cu -> COMMITTED, khong tao "
        "transaction moi; goi lan 3 tra loi tu nhat ky.",
        s9_client_crash_resume),
    Scenario(
        "S10", "Chaos ngau nhien: 30 booking + 5 loai loi",
        "Tong hop: omission, timing, crash; cac bat bien phai luon dung",
        "30 booking (10 dong thoi) trong khi proxy gay loi ngau nhien (seed co dinh).",
        "Moi booking co ket qua cuoi cung; atomicity, khong dat trung, khong ban vuot, "
        "khong con giu cho.",
        s10_random_chaos,
        seeds={"airline": [["FL_SOAK", "Soak flight", 100]],
               "hotel": [["ROOM_SOAK", "Soak room", 100]]},
        rng_seed=2026, settle_timeout_s=60.0, full_trace=False),
]

BY_ID = {scenario.id.upper(): scenario for scenario in SCENARIOS}
