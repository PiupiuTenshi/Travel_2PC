
import sys
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from common.transaction_manager import TransactionManager


def expect_rejected(description, operation, expected_error):
    try:
        operation()
    except ValueError as error:
        assert expected_error in str(error), (
            f"Unexpected error: {error}"
        )
        print(f"PASS: {description}")
        print(f"  Rejected: {error}")
    else:
        raise AssertionError(
            f"FAIL: {description} was incorrectly accepted"
        )


def main():
    print("=== STEP 25: STATE MACHINE TEST ===")

    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = Path(temp_dir) / "state_machine.db"
        schema_path = ROOT_DIR / "common" / "schema.sql"

        # Initialize an isolated database.
        with closing(sqlite3.connect(db_path)) as conn:
            conn.executescript(
                schema_path.read_text(encoding="utf-8")
            )

            conn.execute(
                """
                INSERT INTO resources (
                    resource_id,
                    resource_name,
                    total_capacity
                )
                VALUES (?, ?, ?)
                """,
                ("TEST_FLIGHT", "State Machine Flight", 10),
            )

            conn.commit()

        tm = TransactionManager(db_path)

        # CASE 1: ACTIVE cannot be committed.
        tm.begin_transaction("TX_ACTIVE")

        expect_rejected(
            "COMMIT from ACTIVE",
            lambda: tm.commit_transaction("TX_ACTIVE"),
            "Cannot COMMIT",
        )

        assert tm.get_transaction("TX_ACTIVE")["status"] == "ACTIVE"

        # CASE 2: PREPARE requires a reservation.
        expect_rejected(
            "PREPARE without reservation",
            lambda: tm.prepare_transaction("TX_ACTIVE"),
            "PENDING reservation",
        )

        assert tm.get_transaction("TX_ACTIVE")["status"] == "ACTIVE"

        # Create a valid PREPARED transaction.
        tm.reserve_resource(
            "TX_ACTIVE",
            "TEST_FLIGHT",
            3,
        )

        tm.prepare_transaction("TX_ACTIVE")

        # CASE 3: PREPARED cannot reserve more resources.
        expect_rejected(
            "RESERVE from PREPARED",
            lambda: tm.reserve_resource(
                "TX_ACTIVE", "TEST_FLIGHT", 4
            ),
            "ACTIVE",
        )

        assert tm.get_transaction("TX_ACTIVE")["status"] == "PREPARED"

        # Commit the prepared transaction.
        tm.commit_transaction("TX_ACTIVE")

        # CASE 4: COMMITTED cannot be aborted.
        expect_rejected(
            "ABORT from COMMITTED",
            lambda: tm.abort_transaction("TX_ACTIVE"),
            "Cannot ABORT",
        )

        # CASE 5: COMMITTED cannot be prepared again.
        expect_rejected(
            "PREPARE from COMMITTED",
            lambda: tm.prepare_transaction("TX_ACTIVE"),
            "Cannot PREPARE",
        )

        assert tm.get_transaction("TX_ACTIVE")["status"] == "COMMITTED"

        # CASE 6: ACTIVE can be aborted.
        tm.begin_transaction("TX_ABORT")

        tm.reserve_resource(
            "TX_ABORT",
            "TEST_FLIGHT",
            2,
        )

        abort_result = tm.abort_transaction("TX_ABORT")

        assert abort_result["status"] == "ABORTED"
        assert abort_result["cancelled_reservations"] == 1

        print("PASS: ABORT from ACTIVE")

        # CASE 7: ABORTED cannot be committed.
        expect_rejected(
            "COMMIT from ABORTED",
            lambda: tm.commit_transaction("TX_ABORT"),
            "Cannot COMMIT",
        )

        # CASE 8: ABORTED cannot be prepared.
        expect_rejected(
            "PREPARE from ABORTED",
            lambda: tm.prepare_transaction("TX_ABORT"),
            "Cannot PREPARE",
        )

        # CASE 9: ABORTED cannot reserve resources.
        expect_rejected(
            "RESERVE from ABORTED",
            lambda: tm.reserve_resource(
                "TX_ABORT", "TEST_FLIGHT", 1
            ),
            "ACTIVE",
        )

        assert tm.get_transaction("TX_ABORT")["status"] == "ABORTED"

        # CASE 10: Final database consistency.
        with closing(sqlite3.connect(db_path)) as conn:
            rows = conn.execute(
                """
                SELECT
                    transaction_id,
                    quantity,
                    status
                FROM reservations
                ORDER BY transaction_id
                """
            ).fetchall()

        expected_rows = [
            ("TX_ABORT", 2, "CANCELLED"),
            ("TX_ACTIVE", 3, "CONFIRMED"),
        ]

        assert rows == expected_rows

        print("PASS: Final database consistency")
        print("Final reservations:", rows)

        print()
        print("TEST PASSED: All 10 state machine cases passed!")


if __name__ == "__main__":
    main()
