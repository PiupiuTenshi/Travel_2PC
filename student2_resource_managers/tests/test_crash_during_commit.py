
import sys
import sqlite3
import tempfile
import subprocess
from pathlib import Path
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.transaction_manager import TransactionManager
from test_process_crash_recovery import ROOT_DIR, read_state


CRASH_CODE = """
import os
import sys
from contextlib import contextmanager
from common.transaction_manager import TransactionManager


class CrashTransactionManager(TransactionManager):

    @contextmanager
    def get_connection(self):
        with super().get_connection() as conn:

            updates = set()

            def trace_callback(statement):
                sql = " ".join(statement.upper().split())

                if sql.startswith("UPDATE RESERVATIONS"):
                    updates.add("reservations")

                if sql.startswith("UPDATE TRANSACTIONS"):
                    updates.add("transactions")

                if sql.startswith("COMMIT"):
                    if updates == {"reservations", "transactions"}:
                        print(
                            "Simulated crash before SQLite COMMIT",
                            flush=True
                        )
                        os._exit(98)
                    else:
                        os._exit(97)

            conn.set_trace_callback(trace_callback)

            yield conn


tm = CrashTransactionManager(sys.argv[1])
if sys.argv[2:] == ["abort"]:
    tm.abort_transaction("TX_CRASH")
else:
    tm.commit_transaction("TX_CRASH")
"""


def run_tests():
    print("=== STEP 33: CRASH DURING COMMIT TEST ===")

    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = str(Path(temp_dir) / "test_atomicity.db")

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

        # Case 1: Prepare transaction
        tm = TransactionManager(db_path)

        tm.begin_transaction("TX_CRASH")
        tm.reserve_resource("TX_CRASH", "FL001", 3)

        result = tm.vote_prepare("TX_CRASH")

        assert result["vote"] == "YES"

        print("PASS 01: Transaction is PREPARED")

        # Case 2: Crash during local COMMIT
        process = subprocess.run(
            [sys.executable, "-c", CRASH_CODE, db_path],
            cwd=ROOT_DIR,
            capture_output=True,
            text=True,
            timeout=15,
        )

        print(process.stdout.strip())

        assert process.returncode == 98, (
            f"Unexpected exit code: {process.returncode}\n"
            f"{process.stderr}"
        )

        print("PASS 02: Process crashed before local COMMIT")

        # Case 3: Verify atomic rollback
        transaction, reservation = read_state(db_path)

        assert transaction == ("PREPARED",)
        assert reservation == ("PENDING", 3)

        print("PASS 03: Uncommitted updates rolled back atomically")

        # Case 4: Verify resources remain reserved
        tm_restarted = TransactionManager(db_path)

        resources = tm_restarted.list_resources_with_availability()

        assert resources[0]["pending_capacity"] == 3
        assert resources[0]["confirmed_capacity"] == 0
        assert resources[0]["available_capacity"] == 7

        print("PASS 04: Resource capacity remains consistent")

        # Case 5: Retry GLOBAL_COMMIT
        tm_restarted.commit_transaction("TX_CRASH")

        transaction, reservation = read_state(db_path)

        assert transaction == ("COMMITTED",)
        assert reservation == ("CONFIRMED", 3)

        print("PASS 05: COMMIT retry succeeds after recovery")

        print("\nTEST PASSED: All 5 crash during commit cases passed!")


if __name__ == "__main__":
    run_tests()
