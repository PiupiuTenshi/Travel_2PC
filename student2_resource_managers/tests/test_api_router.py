
import sys
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from common.transaction_manager import TransactionManager
from common.api_router import create_transaction_router


def main():
    print("=== STEP 27: API ROUTER TEST ===")

    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = Path(temp_dir) / "api_test.db"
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
                ("TEST_FLIGHT", "API Test Flight", 10),
            )

            conn.commit()

        tm = TransactionManager(db_path)

        # Create a temporary FastAPI application.
        app = FastAPI()

        app.include_router(
            create_transaction_router(
                tm,
                "test-airline",
            )
        )

        with TestClient(app) as client:

            # CASE 1: BEGIN
            response = client.post(
                "/transactions/begin",
                json={"transaction_id": "TX_API"},
            )

            assert response.status_code == 200
            assert response.json()["status"] == "ACTIVE"

            print("PASS: POST /transactions/begin")

            # CASE 2: RESERVE
            response = client.post(
                "/transactions/reserve",
                json={
                    "transaction_id": "TX_API",
                    "resource_id": "TEST_FLIGHT",
                    "quantity": 3,
                },
            )

            assert response.status_code == 200
            assert response.json()["status"] == "PENDING"

            print("PASS: POST /transactions/reserve")

            # CASE 3: PREPARE
            response = client.post(
                "/transactions/prepare",
                json={"transaction_id": "TX_API"},
            )

            assert response.status_code == 200
            assert response.json()["vote"] == "YES"
            assert response.json()["status"] == "PREPARED"

            print("PASS: POST /transactions/prepare")

            # CASE 4: COMMIT
            response = client.post(
                "/transactions/commit",
                json={"transaction_id": "TX_API"},
            )

            assert response.status_code == 200
            assert response.json()["status"] == "COMMITTED"

            print("PASS: POST /transactions/commit")

            # CASE 5: GET TRANSACTION STATUS
            response = client.get(
                "/transactions/TX_API"
            )

            assert response.status_code == 200
            assert response.json()["status"] == "COMMITTED"
            assert response.json()["service"] == "test-airline"

            print("PASS: GET /transactions/TX_API")

            # CASE 6: ABORT
            response = client.post(
                "/transactions/abort",
                json={"transaction_id": "TX_ABORT_API"},
            )

            assert response.status_code == 200
            assert response.json()["status"] == "ABORTED"

            print("PASS: POST /transactions/abort")

            # CASE 7: LIST TRANSACTIONS
            response = client.get("/transactions")

            assert response.status_code == 200
            assert response.json()["count"] == 2

            print("PASS: GET /transactions")

            # CASE 8: INVALID REQUEST (422)
            response = client.post(
                "/transactions/reserve",
                json={
                    "transaction_id": "TX_API",
                    "resource_id": "TEST_FLIGHT",
                    "quantity": 0,
                },
            )

            assert response.status_code == 422

            print("PASS: Invalid request returns HTTP 422")

            # CASE 9: UNKNOWN TRANSACTION (404)
            response = client.get(
                "/transactions/TX_UNKNOWN"
            )

            assert response.status_code == 404

            print("PASS: Unknown transaction returns HTTP 404")

            # CASE 10: INVALID STATE (409)
            response = client.post(
                "/transactions/abort",
                json={"transaction_id": "TX_API"},
            )

            assert response.status_code == 409

            print("PASS: Invalid state returns HTTP 409")

            # Verify the committed transaction is unchanged.
            response = client.get(
                "/transactions/TX_API"
            )

            assert response.status_code == 200
            assert response.json()["status"] == "COMMITTED"

        print()
        print("TEST PASSED: All 10 API router cases passed!")


if __name__ == "__main__":
    main()
