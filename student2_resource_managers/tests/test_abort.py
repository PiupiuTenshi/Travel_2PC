
import sys
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from common.transaction_manager import TransactionManager


def main():
    print("=== STEP 24: ABORT TEST ===")

    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = Path(temp_dir) / "abort_test.db"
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
                ("TEST_FLIGHT", "Abort Test Flight", 10),
            )

            conn.commit()

        tm = TransactionManager(db_path)

        transaction_id = "TX_ABORT_TEST"

        # Create and prepare a transaction.
        tm.begin_transaction(transaction_id)

        tm.reserve_resource(
            transaction_id,
            "TEST_FLIGHT",
            3,
        )

        tm.prepare_transaction(transaction_id)

        print(
            "Before ABORT:",
            tm.get_transaction(transaction_id),
        )

        # First ABORT request.
        first_result = tm.abort_transaction(transaction_id)
        print("First ABORT:", first_result)

        # Retry the same ABORT request.
        second_result = tm.abort_transaction(transaction_id)
        print("Second ABORT:", second_result)

        saved_transaction = tm.get_transaction(transaction_id)

        print(
            "Saved transaction status:",
            saved_transaction["status"],
        )

        # Verify cancelled reservations.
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

        assert first_result["status"] == "ABORTED"
        assert first_result["already_aborted"] is False
        assert first_result["cancelled_reservations"] == 1

        assert second_result["status"] == "ABORTED"
        assert second_result["already_aborted"] is True

        assert saved_transaction["status"] == "ABORTED"
        assert reservations == [(3, "CANCELLED")]

        # Verify that released resources can be reused.
        tm.begin_transaction("TX_REUSE")

        reuse_result = tm.reserve_resource(
            "TX_REUSE",
            "TEST_FLIGHT",
            10,
        )

        print("Reserve after ABORT:", reuse_result)

        assert reuse_result["quantity"] == 10
        assert reuse_result["status"] == "PENDING"

        # Verify ABORT before BEGIN.
        early_abort = tm.abort_transaction("TX_LATE")
        late_begin = tm.begin_transaction("TX_LATE")

        print("Early ABORT:", early_abort)
        print("Late BEGIN:", late_begin)

        assert early_abort["status"] == "ABORTED"
        assert late_begin["status"] == "ABORTED"
        assert late_begin["created"] is False

        print(
            "TEST PASSED: ABORT is idempotent, "
            "releases resources and prevents late BEGIN!"
        )


if __name__ == "__main__":
    main()
