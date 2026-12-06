
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from common.transaction_manager import TransactionManager


def main():
    db_path = ROOT_DIR / "data" / "airline.db"
    tm = TransactionManager(db_path)

    print("=== STEP 21: PREPARE TEST ===")

    transaction_id = "TX001"

    print("Before:", tm.get_transaction(transaction_id))

    first_result = tm.prepare_transaction(transaction_id)
    print("First PREPARE:", first_result)

    second_result = tm.prepare_transaction(transaction_id)
    print("Second PREPARE:", second_result)

    saved_transaction = tm.get_transaction(transaction_id)
    print("Saved status:", saved_transaction["status"])

    if (
        first_result["vote"] == "YES"
        and first_result["status"] == "PREPARED"
        and first_result["already_prepared"] is False
        and second_result["vote"] == "YES"
        and second_result["already_prepared"] is True
        and saved_transaction["status"] == "PREPARED"
    ):
        print("TEST PASSED: PREPARE is durable and idempotent!")
    else:
        print("TEST FAILED: Unexpected PREPARE behavior!")


if __name__ == "__main__":
    main()
