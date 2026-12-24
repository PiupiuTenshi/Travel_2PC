"""Step 33.8. Reopen the database before querying the shared HTTP router."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from rm_support import isolated_rm
from common.api_router import create_transaction_router
from common.transaction_manager import TransactionManager

STATES = ("ACTIVE", "PREPARED", "COMMITTED", "ABORTED")


@pytest.fixture
def recovered():
    with isolated_rm() as original:
        for status in STATES:
            original.begin_transaction("TX_" + status)
        for tid, quantity in [("TX_PREPARED", 3), ("TX_COMMITTED", 2)]:
            original.reserve_resource(tid, "FL001", quantity)
            assert original.vote_prepare(tid)["vote"] == "YES"
        original.commit_transaction("TX_COMMITTED")
        original.abort_transaction("TX_ABORTED")

        tm = TransactionManager(original.db_path)
        app = FastAPI()
        app.include_router(create_transaction_router(tm, "airline"))
        with TestClient(app) as client:
            yield client, tm


def query(client, status=None):
    params = {} if status is None else {"status": status}
    response = client.get("/transactions", params=params)
    assert response.status_code == 200
    data = response.json()
    assert data["service"] == "airline"
    assert data["count"] == len(data["transactions"])
    return [(row["transaction_id"], row["status"]) for row in data["transactions"]]


def test_all(recovered):
    rows = query(recovered[0])
    assert len(rows) == 4
    assert set(rows) == {("TX_" + state, state) for state in STATES}


@pytest.mark.parametrize("state", STATES)
def test_filter(recovered, state):
    assert query(recovered[0], state) == [("TX_" + state, state)]


def test_invalid(recovered):
    client, tm = recovered
    assert client.get("/transactions?status=INVALID").status_code == 422
    with pytest.raises(ValueError, match="Invalid transaction status"):
        tm.list_transactions("INVALID")


def deliver_commit(client):
    assert query(client, "PREPARED") == [("TX_PREPARED", "PREPARED")]
    response = client.post("/transactions/commit", json={"transaction_id": "TX_PREPARED"})
    assert response.status_code == 200
    assert response.json()["status"] == "COMMITTED"


def test_resolved_disappears(recovered):
    client, _ = recovered
    deliver_commit(client)
    assert query(client, "PREPARED") == []


def test_capacity(recovered):
    client, tm = recovered

    def capacity():
        row = next(r for r in tm.list_resources_with_availability() if r["resource_id"] == "FL001")
        return tuple(row[k + "_capacity"] for k in ("total", "pending", "confirmed", "available"))

    assert capacity() == (10, 3, 2, 5)
    deliver_commit(client)
    assert capacity() == (10, 0, 5, 5)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
