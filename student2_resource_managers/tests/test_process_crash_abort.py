
import sys
import sqlite3
import tempfile
import subprocess
from pathlib import Path
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.transaction_manager import TransactionManager

from test_process_crash_recovery import (
    ROOT_DIR,
    PARTICIPANT_CODE,
    read_state,
)


def run_tests():
    print("=== STEP 33: CRASH RECOVERY ABORT TEST ===")

    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = str(Path(temp_dir) / "test_crash_abort.db")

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

        # Case 1: Participant crashes after YES vote
        process = subprocess.run(
            [sys.executable, "-c", PARTICIPANT_CODE, db_path],
            cwd=ROOT_DIR,
            capture_output=True,
            text=True,
            timeout=15,
        )

        print(process.stdout.strip())

        assert process.returncode == 99, process.stderr

        print("PASS 01: Participant crashed after YES vote")

        # Case 2: Restart and verify state
        tm_restarted = TransactionManager(db_path)

        transaction, reservation = read_state(db_path)

        assert transaction == ("PREPARED",)
        assert reservation == ("PENDING", 3)

        resources = tm_restarted.list_resources_with_availability()

        assert resources[0]["available_capacity"] == 7

        print("PASS 02: PREPARED resources survive restart")

        # Case 3: Receive GLOBAL_ABORT
        tm_restarted.abort_transaction("TX_CRASH")

        transaction, reservation = read_state(db_path)

        assert transaction == ("ABORTED",)
        assert reservation == ("CANCELLED", 3)

        print("PASS 03: GLOBAL_ABORT succeeds after restart")

        # Case 4: Verify released capacity
        resources = tm_restarted.list_resources_with_availability()

        assert resources[0]["pending_capacity"] == 0
        assert resources[0]["confirmed_capacity"] == 0
        assert resources[0]["available_capacity"] == 10

        print("PASS 04: All reserved resources released")

        # Case 5: Duplicate GLOBAL_ABORT
        tm_restarted.abort_transaction("TX_CRASH")

        transaction, reservation = read_state(db_path)

        assert transaction == ("ABORTED",)
        assert reservation == ("CANCELLED", 3)

        resources = tm_restarted.list_resources_with_availability()

        assert resources[0]["available_capacity"] == 10

        print("PASS 05: Duplicate ABORT preserves consistency")

        # Case 6: Late PREPARE and COMMIT
        result = tm_restarted.vote_prepare("TX_CRASH")

        assert result["vote"] == "NO"
        assert result["status"] == "ABORTED"

        try:
            tm_restarted.commit_transaction("TX_CRASH")
        except ValueError:
            pass
        else:
            raise AssertionError(
                "COMMIT should be rejected after ABORT"
            )

        print("PASS 06: Late PREPARE votes NO and COMMIT rejected")

        print("\nTEST PASSED: All 6 crash recovery abort cases passed!")


if __name__ == "__main__":
    run_tests()
