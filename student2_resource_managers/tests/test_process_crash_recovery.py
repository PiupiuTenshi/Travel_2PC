
import sys
import sqlite3
import tempfile
import subprocess
from pathlib import Path
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.transaction_manager import TransactionManager


ROOT_DIR = Path(__file__).resolve().parents[1]


# Code executed in a separate participant process
PARTICIPANT_CODE = """
import os
import sys
from common.transaction_manager import TransactionManager

tm = TransactionManager(sys.argv[1])

tm.begin_transaction("TX_CRASH")
tm.reserve_resource("TX_CRASH", "FL001", 3)

result = tm.vote_prepare("TX_CRASH")

assert result["vote"] == "YES"
assert result["status"] == "PREPARED"

print("Participant voted YES and persisted PREPARED", flush=True)

# Simulate abrupt process termination
os._exit(99)
"""


def read_state(db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        transaction = conn.execute(
            """
            SELECT status
            FROM transactions
            WHERE transaction_id = 'TX_CRASH'
            """
        ).fetchone()

        reservation = conn.execute(
            """
            SELECT status, quantity
            FROM reservations
            WHERE transaction_id = 'TX_CRASH'
            """
        ).fetchone()

        return transaction, reservation


def run_tests():
    print("=== STEP 33: PROCESS CRASH RECOVERY TEST ===")

    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = str(Path(temp_dir) / "test_crash.db")

        # Initialize temporary database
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

        # Case 1: Start participant and simulate crash
        process = subprocess.run(
            [sys.executable, "-c", PARTICIPANT_CODE, db_path],
            cwd=ROOT_DIR,
            capture_output=True,
            text=True,
            timeout=15,
        )

        print(process.stdout.strip())

        assert process.returncode == 99, process.stderr

        print("PASS 01: Participant process crashed after YES vote")

        # Case 2: Verify durable PREPARED state
        transaction, reservation = read_state(db_path)

        assert transaction == ("PREPARED",)
        assert reservation == ("PENDING", 3)

        print("PASS 02: PREPARED state survives process crash")

        # Case 3: Restart resource manager
        tm_restarted = TransactionManager(db_path)

        resources = tm_restarted.list_resources_with_availability()

        assert resources[0]["pending_capacity"] == 3
        assert resources[0]["available_capacity"] == 7

        print("PASS 03: Reserved resources remain held after restart")

        # Case 4: Duplicate PREPARE after restart
        result = tm_restarted.vote_prepare("TX_CRASH")

        assert result["vote"] == "YES"
        assert result["status"] == "PREPARED"

        print("PASS 04: Repeated PREPARE returns YES after recovery")

        # Case 5: Receive GLOBAL_COMMIT
        tm_restarted.commit_transaction("TX_CRASH")

        transaction, reservation = read_state(db_path)

        assert transaction == ("COMMITTED",)
        assert reservation == ("CONFIRMED", 3)

        print("PASS 05: GLOBAL_COMMIT succeeds after restart")

        # Case 6: Duplicate GLOBAL_COMMIT
        tm_restarted.commit_transaction("TX_CRASH")

        resources = tm_restarted.list_resources_with_availability()

        assert resources[0]["pending_capacity"] == 0
        assert resources[0]["confirmed_capacity"] == 3
        assert resources[0]["available_capacity"] == 7

        print("PASS 06: Duplicate COMMIT preserves consistency")

        print("\nTEST PASSED: All 6 process crash recovery cases passed!")


if __name__ == "__main__":
    run_tests()
