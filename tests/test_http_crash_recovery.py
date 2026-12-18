"""Step 33. Kill only the isolated Uvicorn child, then reopen its database."""
import httpx

from rm_support import isolated_rm
from rm_server import server
from test_process_crash_recovery import read_state


def send_request(base_url, operation, payload):
    response = httpx.post(
        f"{base_url}/transactions/{operation}", json=payload, timeout=5, trust_env=False
    )
    assert response.status_code == 200, response.text
    return response.json()


def run_tests():
    payload = {"transaction_id": "TX_CRASH"}
    with isolated_rm() as tm:
        with server(tm) as url:
            print("PASS 01: HTTP server started")
            assert send_request(url, "begin", payload)["created"]
            assert send_request(url, "reserve", {
                **payload, "resource_id": "FL001", "quantity": 3,
            })["status"] == "PENDING"
            result = send_request(url, "prepare", payload)
            assert result["vote"] == "YES" and result["status"] == "PREPARED"
            print("PASS 02: Participant votes YES over HTTP")

        # Exiting server() kills and waits for the process before reading SQLite.
        assert read_state(tm.db_path) == (("PREPARED",), ("PENDING", 3))
        print("PASS 03: PREPARED state survives server kill")

        with server(tm) as url:
            result = send_request(url, "prepare", payload)
            assert result["vote"] == "YES" and result["status"] == "PREPARED"
            assert result["already_prepared"]
            print("PASS 04: Restarted server preserves YES vote")

            assert not send_request(url, "commit", payload)["already_committed"]
            assert read_state(tm.db_path) == (("COMMITTED",), ("CONFIRMED", 3))
            print("PASS 05: HTTP COMMIT succeeds after restart")

            assert send_request(url, "commit", payload)["already_committed"]
            assert read_state(tm.db_path) == (("COMMITTED",), ("CONFIRMED", 3))
            print("PASS 06: Duplicate HTTP COMMIT is idempotent")


if __name__ == "__main__":
    run_tests()
