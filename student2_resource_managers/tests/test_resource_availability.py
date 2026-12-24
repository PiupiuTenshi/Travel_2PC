
import sys
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.transaction_manager import TransactionManager


ROOT_DIR = Path(__file__).resolve().parents[1]


def check_capacity(tm, resource_id, pending, confirmed, available):
    resources = tm.list_resources_with_availability()

    resource = next(
        r for r in resources
        if r["resource_id"] == resource_id
    )

    actual = (
        resource["pending_capacity"],
        resource["confirmed_capacity"],
        resource["available_capacity"],
    )

    expected = (pending, confirmed, available)

    assert actual == expected, (
        f"Expected {expected}, got {actual}"
    )


def run_tests():
    print("=== STEP 32: RESOURCE AVAILABILITY TEST ===")

    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = str(Path(temp_dir) / "test_availability.db")

        with closing(sqlite3.connect(db_path)) as conn:
            conn.executescript(
                (ROOT_DIR / "common/schema.sql").read_text(
                    encoding="utf-8"
                )
            )

            conn.executemany(
                """
                INSERT INTO resources
                (resource_id, resource_name, total_capacity)
                VALUES (?, ?, ?)
                """,
                [
                    ("FL001", "Test Flight 1", 10),
                    ("FL002", "Test Flight 2", 8),
                ],
            )

            conn.commit()

        tm = TransactionManager(db_path)

        # Case 1: Initial capacity
        check_capacity(tm, "FL001", 0, 0, 10)
        print("PASS 01: Initial available capacity")

        # Case 2: Reserve resource
        tm.begin_transaction("TX_COMMIT")
        tm.reserve_resource("TX_COMMIT", "FL001", 3)

        check_capacity(tm, "FL001", 3, 0, 7)
        print("PASS 02: RESERVE decreases available capacity")

        # Case 3: Prepare transaction
        result = tm.vote_prepare("TX_COMMIT")
        assert result["vote"] == "YES"

        check_capacity(tm, "FL001", 3, 0, 7)
        print("PASS 03: PREPARE preserves resource hold")

        # Case 4: Commit transaction
        tm.commit_transaction("TX_COMMIT")

        check_capacity(tm, "FL001", 0, 3, 7)
        print("PASS 04: COMMIT converts PENDING to CONFIRMED")

        # Case 5: Another reservation
        tm.begin_transaction("TX_ABORT_ACTIVE")
        tm.reserve_resource("TX_ABORT_ACTIVE", "FL001", 4)

        check_capacity(tm, "FL001", 4, 3, 3)
        print("PASS 05: Multiple transactions share capacity")

        # Case 6: Abort ACTIVE transaction
        tm.abort_transaction("TX_ABORT_ACTIVE")

        check_capacity(tm, "FL001", 0, 3, 7)
        print("PASS 06: ABORT from ACTIVE releases capacity")

        # Case 7: Prepare another transaction
        tm.begin_transaction("TX_ABORT_PREPARED")
        tm.reserve_resource("TX_ABORT_PREPARED", "FL001", 2)

        result = tm.vote_prepare("TX_ABORT_PREPARED")
        assert result["vote"] == "YES"

        check_capacity(tm, "FL001", 2, 3, 5)
        print("PASS 07: PREPARED resources remain reserved")

        # Case 8: Abort PREPARED transaction
        tm.abort_transaction("TX_ABORT_PREPARED")

        check_capacity(tm, "FL001", 0, 3, 7)
        print("PASS 08: ABORT from PREPARED releases capacity")

        # Case 9: Durable NO vote
        tm.begin_transaction("TX_NO")

        result = tm.vote_prepare("TX_NO")
        assert result["vote"] == "NO"

        check_capacity(tm, "FL001", 0, 3, 7)
        print("PASS 09: NO vote does not affect capacity")

        # Case 10: Resource isolation
        check_capacity(tm, "FL002", 0, 0, 8)
        print("PASS 10: Other resource remains unchanged")

        print("\nTEST PASSED: All 10 resource availability cases passed!")


if __name__ == "__main__":
    run_tests()
