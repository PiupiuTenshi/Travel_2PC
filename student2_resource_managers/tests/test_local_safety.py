"""Locking, interleavings and failure boundaries of one participant."""
import multiprocessing
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from rm_support import ROOT, isolated_rm, check_db
from common.transaction_manager import TransactionManager
from test_crash_during_commit import CRASH_CODE


def test_connections():
    with isolated_rm() as tm:
        with tm.get_connection() as db:
            assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 10000
            mode = db.execute("PRAGMA journal_mode").fetchone()[0]
            sync = db.execute("PRAGMA synchronous").fetchone()[0]
            print(f"SQLite {sqlite3.sqlite_version}, journal={mode}, synchronous={sync}")
            assert mode not in {"off", "memory"} and sync >= 2
        with pytest.raises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")


def reserve_in_process(path, tid, barrier, results):
    tm = TransactionManager(path)
    barrier.wait(timeout=30)
    try:
        result = tm.reserve_resource(tid, "FL001", 3)
        assert result["created"]
        results.put("held")
    except ValueError as error:
        assert "Insufficient capacity" in str(error)
        results.put("refused")


def test_multiprocess_capacity():
    ctx = multiprocessing.get_context("spawn")
    with isolated_rm() as tm:
        barrier, results = ctx.Barrier(6), ctx.Queue()
        workers = []
        try:
            for i in range(6):
                tid = f"worker-{i}"
                tm.begin_transaction(tid)
                p = ctx.Process(target=reserve_in_process, args=(tm.db_path, tid, barrier, results))
                p.start()
                workers.append(p)
            for p in workers:
                p.join(timeout=45)
                assert p.exitcode == 0
            outcomes = [results.get(timeout=3) for _ in workers]
            assert outcomes.count("held") == outcomes.count("refused") == 3
            assert tm.list_resources_with_availability()[0]["pending_capacity"] == 9
            check_db(tm)
        finally:
            for p in workers:
                if p.is_alive():
                    p.kill()
                p.join()
                p.close()
            results.close()


def race(*operations):
    barrier = Barrier(len(operations))

    def call(operation):
        barrier.wait(timeout=10)
        try:
            return operation()
        except ValueError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        return list(pool.map(call, operations))


def test_concurrent_begin_reserve_and_conflict():
    with isolated_rm() as tm:
        begins = race(*[lambda: tm.begin_transaction("trip")] * 5)
        assert sum(r["created"] for r in begins) == 1
        reserve = lambda: tm.reserve_resource("trip", "FL001", 3)
        holds = race(*[reserve] * 5)
        assert sum(r["created"] for r in holds) == 1
        assert {r["reservation_id"] for r in holds} == {"trip:FL001"}
        with pytest.raises(ValueError, match="Conflicting"):
            tm.reserve_resource("trip", "FL001", 4)
        assert tm.list_resources_with_availability()[0]["pending_capacity"] == 3
        assert tm.reserve_resource("trip", "FL002", 1)["created"]
        assert tm.vote_prepare("trip")["vote"] == "YES"
        assert tm.commit_transaction("trip")["confirmed_reservations"] == 2
        check_db(tm)


def test_begin_vs_abort():
    with isolated_rm() as tm:
        begin, abort = race(lambda: tm.begin_transaction("t"), lambda: tm.abort_transaction("t"))
        assert (begin["status"], begin["created"]) in {("ACTIVE", True), ("ABORTED", False)}
        assert abort["status"] == tm.begin_transaction("t")["status"] == "ABORTED"
        check_db(tm)


def test_reserve_vs_prepare():
    with isolated_rm() as tm:
        tm.begin_transaction("t")
        hold, vote = race(lambda: tm.reserve_resource("t", "FL001", 2), lambda: tm.vote_prepare("t"))
        if vote["vote"] == "NO":
            assert hold == "Transaction is not ACTIVE"
            assert tm.get_transaction("t")["status"] == "ABORTED"
        else:
            assert hold["created"] and vote["vote"] == "YES"
            assert tm.get_transaction("t")["status"] == "PREPARED"
        check_db(tm)


@pytest.mark.parametrize("prepared", [True, False])
def test_prepare_commit_abort_race(prepared):
    # Adversarial inputs at ONE RM only. A correct coordinator never sends both.
    for _ in range(5):
        with isolated_rm() as tm:
            tm.begin_transaction("t")
            tm.reserve_resource("t", "FL001", 1)
            if prepared:
                assert tm.vote_prepare("t")["vote"] == "YES"
            vote, commit, abort = race(lambda: tm.vote_prepare("t"),
                                       lambda: tm.commit_transaction("t"),
                                       lambda: tm.abort_transaction("t"))
            final = tm.get_transaction("t")["status"]
            if final == "COMMITTED":
                assert commit["status"] == final
                assert abort == "Cannot ABORT a COMMITTED transaction"
                assert vote["vote"] == "YES"
            else:
                assert final == abort["status"] == "ABORTED"
                assert commit in {"Cannot COMMIT a ACTIVE transaction", "Cannot COMMIT a ABORTED transaction"}
                assert (vote["vote"], vote["status"]) in {("YES", "PREPARED"), ("NO", "ABORTED")}
            assert tm.begin_transaction("t")["status"] == final
            with pytest.raises(ValueError, match="not ACTIVE"):
                tm.reserve_resource("t", "FL002", 1)
            check_db(tm)


@pytest.mark.parametrize("pending", [True, False])
def test_failed_vote_is_not_a_no(pending):
    from fastapi.testclient import TestClient
    from common.application import create_app

    with isolated_rm() as tm:
        tm.begin_transaction("t")
        if pending:
            tm.reserve_resource("t", "FL001", 1)
        with tm.get_connection() as db:
            db.execute("""CREATE TRIGGER fail_write BEFORE UPDATE ON transactions
                          BEGIN SELECT RAISE(ABORT, 'injected storage failure'); END""")
        with TestClient(create_app("airline", tm.db_path), raise_server_exceptions=False) as client:
            response = client.post("/transactions/prepare", json={"transaction_id": "t"})
            assert response.status_code == 500 and "vote" not in response.text
        assert tm.get_transaction("t")["status"] == "ACTIVE"
        check_db(tm)


def test_crash_during_abort():
    with isolated_rm() as tm:
        tid = "TX_CRASH"
        tm.begin_transaction(tid)
        tm.reserve_resource(tid, "FL001", 3)
        assert tm.vote_prepare(tid)["vote"] == "YES"
        child = subprocess.run([sys.executable, "-c", CRASH_CODE, tm.db_path, "abort"],
                               cwd=ROOT, capture_output=True, text=True, timeout=15)
        assert child.returncode == 98, child.stderr
        recovered = TransactionManager(tm.db_path)
        assert recovered.get_transaction(tid)["status"] == "PREPARED"
        assert recovered.list_resources_with_availability()[0]["pending_capacity"] == 3
        check_db(recovered)
        assert recovered.abort_transaction(tid)["cancelled_reservations"] == 1
        assert recovered.abort_transaction(tid)["already_aborted"]
        assert recovered.list_resources_with_availability()[0]["available_capacity"] == 10
        check_db(recovered)
