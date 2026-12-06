
import sys
import sqlite3
from pathlib import Path
from contextlib import closing

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from common.transaction_manager import TransactionManager


def main():
    print("=== STEP 22: RECOVERY TEST ===")

    db_path = ROOT_DIR / "data" / "airline.db"

    # Create a new TransactionManager instance.
    tm = TransactionManager(db_path)

    transaction_id = "TX001"
    resource_id = "FL001"

    # Recover transaction state from SQLite.
    transaction = tm.get_transaction(transaction_id)

    print("Recovered transaction:", transaction)

    if transaction is None:
        print("TEST FAILED: Transaction was lost!")
        return

    # Recover reservation data.
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row

        rows = conn.execute(
            """
            SELECT
                reservation_id,
                resource_id,
                quantity,
                status
            FROM reservations
            WHERE transaction_id = ?
              AND resource_id = ?
            """,
            (transaction_id, resource_id),
        ).fetchall()

        reservations = [dict(row) for row in rows]

    print("Recovered reservations:", reservations)

    # Verify that the prepared transaction and its
    # pending reservation survived the restart.
    if (
        transaction["status"] == "PREPARED"
        and len(reservations) == 1
        and reservations[0]["status"] == "PENDING"
        and reservations[0]["quantity"] == 3
    ):
        print("Recovered transaction status: PREPARED")
        print("Recovered reserved quantity: 3")
        print("TEST PASSED: Prepared transaction survived restart!")
    else:
        print("TEST FAILED: Recovery state is incorrect!")


if __name__ == "__main__":
    main()
