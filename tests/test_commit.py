
import sys
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from common.transaction_manager import TransactionManager


def main():
    print("=== STEP 23: COMMIT TEST ===")

    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = Path(temp_dir) / "commit_test.db"
        schema_path = ROOT_DIR / "common" / "schema.sql"

        # Initialize an isolated test database.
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
                ("TEST_FLIGHT", "Commit Test Flight", 10),
            )

            conn.commit()

        tm = TransactionManager(db_path)

        transaction_id = "TX_COMMIT_TEST"

        # Create and prepare a test transaction.
        tm.begin_transaction(transaction_id)

        tm.reserve_resource(
            transaction_id,
            "TEST_FLIGHT",
            3,
        )

        tm.prepare_transaction(transaction_id)

        print("Before COMMIT:", tm.get_transaction(transaction_id))

        # First COMMIT request.
        first_result = tm.commit_transaction(transaction_id)
        print("First COMMIT:", first_result)

        # Retry the same COMMIT request.
        second_result = tm.commit_transaction(transaction_id)
        print("Second COMMIT:", second_result)

        # Verify persisted transaction state.
        saved_transaction = tm.get_transaction(transaction_id)

        print("Saved transaction status:", saved_transaction["status"])

        # Verify persisted reservation state.
        with closing(sqlite3.connect(db_path)) as conn:
            reservations = conn.execute(
                """
                SELECT quantity, status
                FROM reservations
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            ).fetchall()

        print("Saved reservations:", reservations)

        if (
            first_result["status"] == "COMMITTED"
            and first_result["already_committed"] is False
            and first_result["confirmed_reservations"] == 1
            and second_result["status"] == "COMMITTED"
            and second_result["already_committed"] is True
            and saved_transaction["status"] == "COMMITTED"
            and reservations == [(3, "CONFIRMED")]
        ):
            print("TEST PASSED: COMMIT is atomic and idempotent!")
        else:
            raise AssertionError(
                "TEST FAILED: Unexpected COMMIT behavior!"
            )


if __name__ == "__main__":
    main()
