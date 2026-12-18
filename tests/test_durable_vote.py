
import sys
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from common.transaction_manager import TransactionManager
from common.api_router import create_transaction_router


ROOT_DIR = Path(__file__).resolve().parents[1]


def get_status(db_path, transaction_id):
    with closing(sqlite3.connect(db_path)) as conn:
        row = conn.execute(
            "SELECT status FROM transactions WHERE transaction_id = ?",
            (transaction_id,),
        ).fetchone()

        return row[0] if row else None


def expect_rejected(operation):
    try:
        operation()
    except ValueError:
        return

    raise AssertionError("Operation should have been rejected")


def run_tests():
    print("=== STEP 31: DURABLE VOTE TEST ===")

    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = str(Path(temp_dir) / "test_vote.db")

        # Initialize isolated test database
        with closing(sqlite3.connect(db_path)) as conn:
            conn.executescript(
                (ROOT_DIR / "common/schema.sql").read_text(
                    encoding="utf-8"
                )
            )

            conn.execute(
                """
                INSERT INTO resources
                (resource_id, resource_name, total_capacity)
                VALUES ('FL001', 'Test Flight', 10)
                """
            )

            conn.commit()

        tm = TransactionManager(db_path)

        # Case 1: Unknown transaction
        result = tm.vote_prepare("TX_UNKNOWN")
        assert result["vote"] == "NO"
        assert get_status(db_path, "TX_UNKNOWN") == "ABORTED"

        print("PASS 01: Unknown transaction creates ABORTED tombstone")

        # Case 2: Late BEGIN
        tm.begin_transaction("TX_UNKNOWN")
        assert get_status(db_path, "TX_UNKNOWN") == "ABORTED"

        print("PASS 02: Late BEGIN cannot reactivate transaction")

        # Case 3: ACTIVE without reservation
        tm.begin_transaction("TX_NO")

        result = tm.vote_prepare("TX_NO")
        assert result["vote"] == "NO"
        assert get_status(db_path, "TX_NO") == "ABORTED"

        print("PASS 03: ACTIVE without reservation votes NO")

        # Case 4: Repeated NO vote
        result = tm.vote_prepare("TX_NO")
        assert result["vote"] == "NO"
        assert result["status"] == "ABORTED"

        print("PASS 04: Repeated PREPARE still votes NO")

        # Case 5: Late RESERVE
        expect_rejected(
            lambda: tm.reserve_resource("TX_NO", "FL001", 1)
        )

        print("PASS 05: Late RESERVE rejected after NO vote")

        # Case 6: Reopen database
        tm_restarted = TransactionManager(db_path)

        assert get_status(db_path, "TX_NO") == "ABORTED"

        result = tm_restarted.vote_prepare("TX_NO")
        assert result["vote"] == "NO"

        print("PASS 06: NO vote survives database reopening")

        # Case 7: COMMIT after NO
        expect_rejected(
            lambda: tm_restarted.commit_transaction("TX_NO")
        )

        print("PASS 07: COMMIT rejected after NO vote")

        # Case 8: Valid transaction votes YES
        tm.begin_transaction("TX_YES")
        tm.reserve_resource("TX_YES", "FL001", 2)

        result = tm.vote_prepare("TX_YES")
        assert result["vote"] == "YES"
        assert get_status(db_path, "TX_YES") == "PREPARED"

        print("PASS 08: Valid transaction votes YES")

        # Case 9: Repeated YES vote
        result = tm.vote_prepare("TX_YES")
        assert result["vote"] == "YES"
        assert result["already_prepared"] is True

        print("PASS 09: Repeated PREPARE still votes YES")

        # Case 10: Late PREPARE after COMMIT
        tm.commit_transaction("TX_YES")

        result = tm.vote_prepare("TX_YES")
        assert result["status"] == "COMMITTED"
        assert result["already_committed"] is True
        assert get_status(db_path, "TX_YES") == "COMMITTED"

        print("PASS 10: Late PREPARE preserves COMMITTED status")

        # Case 11: HTTP API returns NO
        app = FastAPI()

        router = create_transaction_router(tm, "test")

        if router.prefix:
            app.include_router(router)
        else:
            app.include_router(router, prefix="/transactions")

        with TestClient(app) as client:
            response = client.post(
                "/transactions/prepare",
                json={"transaction_id": "TX_HTTP_NO"},
            )

            assert response.status_code == 200

            data = response.json()

            assert data["vote"] == "NO"
            assert data["status"] == "ABORTED"

        assert get_status(db_path, "TX_HTTP_NO") == "ABORTED"

        print("PASS 11: HTTP 200 with durable NO vote")

        # Case 12: Final database consistency
        with closing(sqlite3.connect(db_path)) as conn:
            integrity = conn.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]

            pending_count = conn.execute(
                """
                SELECT COUNT(*)
                FROM reservations
                WHERE status = 'PENDING'
                """
            ).fetchone()[0]

            confirmed_quantity = conn.execute(
                """
                SELECT COALESCE(SUM(quantity), 0)
                FROM reservations
                WHERE status = 'CONFIRMED'
                """
            ).fetchone()[0]

            assert integrity == "ok"
            assert pending_count == 0
            assert confirmed_quantity == 2

        print("PASS 12: Final database consistency")

        print("\nTEST PASSED: All 12 durable vote cases passed!")


if __name__ == "__main__":
    run_tests()

