from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from rm_support import isolated_rm
from common.application import create_app


@pytest.mark.parametrize("name", ["airline", "hotel"])
@pytest.mark.filterwarnings("error:Duplicate Operation ID")
def test_routes_and_openapi(name):
    with isolated_rm(name) as tm, TestClient(create_app(name, tm.db_path)) as client:
        spec = client.get("/openapi.json").json()
        paths = spec["paths"]
        expected = {"/", "/health", "/resources", "/transactions", "/transactions/{transaction_id}"}
        expected.update("/transactions/" + op for op in ("begin", "reserve", "prepare", "commit", "abort"))
        expected.update("/api/2pc/" + op for op in ("prepare", "commit", "abort"))
        assert set(paths) == expected
        ids = [method["operationId"] for route in paths.values() for method in route.values()]
        assert len(set(ids)) == len(ids) == len(expected)
        assert client.get("/").json()["service"] == f"{name.capitalize()} Resource Manager"
        assert client.get("/health").json() == {"service": name, "status": "healthy"}
        data = client.get("/resources").json()
        assert data == {"service": name, "count": 3, "resources": tm.list_resources_with_availability()}
        schemas = spec["components"]["schemas"]
        assert schemas["CoordinatorRequest"]["required"] == ["transactionId"]
        assert set(schemas["ReserveRequest"]["required"]) == {"transaction_id", "resource_id", "quantity"}


def test_coordinator_compatibility():
    with isolated_rm() as tm, TestClient(create_app("airline", tm.db_path)) as client:
        tid = str(uuid4())
        native = {"transaction_id": tid}
        wire = {"transactionId": tid}
        for payload in (native, {"transactionId": " "}, {"transactionId": "invalid"}, {**wire, "x": 0}):
            assert client.post("/api/2pc/prepare", json=payload).status_code == 422
        assert client.post("/transactions/begin", json=wire).status_code == 422
        assert tm.list_transactions() == []
        assert client.post("/api/2pc/commit", json=wire).status_code == 409
        assert client.post("/transactions/begin", json=native).json()["created"]
        hold = {**native, "resource_id": "FL001", "quantity": 2}
        for created in (True, False):
            assert client.post("/transactions/reserve", json=hold).json()["created"] is created
        assert client.post("/transactions/reserve", json={**hold, "quantity": 1}).status_code == 409
        for state in ("PREPARED", "COMMITTED"):
            vote = client.post("/api/2pc/prepare", json=wire)
            assert vote.status_code == 200
            assert vote.json() == {**wire, "vote": "YES", "status": state}
            ack = client.post("/api/2pc/commit", json=wire)
            assert ack.status_code == 200
            assert ack.json() == {**wire, "status": "COMMITTED"}
        assert client.post("/api/2pc/abort", json=wire).status_code == 409
        assert client.post("/transactions/prepare", json=native).json()["already_committed"]
        unknown = {"transactionId": str(uuid4())}
        assert client.post("/api/2pc/prepare", json=unknown).json() == {
            **unknown, "vote": "NO", "status": "ABORTED"
        }
        assert client.post("/api/2pc/abort", json=unknown).json() == {**unknown, "status": "ABORTED"}
        assert client.post("/api/2pc/commit", json=unknown).status_code == 409
