"""The mock RM must behave like Student 2's RM for everything the client relies on."""

import pytest
from fastapi.testclient import TestClient

from mock_services.db import init_db
from mock_services.resource_manager import SCHEMA, create_app, seed


@pytest.fixture
def rm(tmp_path):
    db = tmp_path / "hotel.db"
    init_db(db, SCHEMA)
    seed(db, [["ROOM", "Room", 2]])
    with TestClient(create_app("hotel", db)) as client:
        yield client


def call(rm, step, tx, **extra):
    return rm.post(f"/transactions/{step}", json={"transaction_id": tx, **extra})


def reserve(rm, tx, quantity=1):
    call(rm, "begin", tx)
    return call(rm, "reserve", tx, resource_id="ROOM", quantity=quantity)


def test_full_commit_path(rm):
    assert reserve(rm, "t1").json()["status"] == "PENDING"
    assert call(rm, "prepare", "t1").json()["vote"] == "YES"
    assert call(rm, "commit", "t1").json()["status"] == "COMMITTED"
    assert rm.get("/transactions/t1").json()["status"] == "COMMITTED"


def test_begin_reserve_prepare_commit_are_idempotent(rm):
    assert call(rm, "begin", "t1").json()["created"] is True
    assert call(rm, "begin", "t1").json()["created"] is False
    call(rm, "reserve", "t1", resource_id="ROOM", quantity=1)
    again = call(rm, "reserve", "t1", resource_id="ROOM", quantity=1)
    assert again.status_code == 200 and again.json()["created"] is False
    call(rm, "prepare", "t1")
    assert call(rm, "prepare", "t1").json()["already_prepared"] is True
    call(rm, "commit", "t1")
    assert call(rm, "commit", "t1").json()["already_committed"] is True


def test_capacity_refusal_is_409(rm):
    assert reserve(rm, "t1", 2).status_code == 200
    refused = reserve(rm, "t2", 1)
    assert refused.status_code == 409
    assert "Insufficient capacity" in refused.json()["detail"]


def test_abort_releases_the_hold(rm):
    reserve(rm, "t1", 2)
    assert call(rm, "abort", "t1").json()["cancelled_reservations"] == 1
    assert reserve(rm, "t2", 2).status_code == 200


def test_late_prepare_after_abort_votes_no(rm):
    reserve(rm, "t1")
    call(rm, "abort", "t1")
    assert call(rm, "prepare", "t1").status_code == 409


def test_cannot_abort_after_commit(rm):
    reserve(rm, "t1")
    call(rm, "prepare", "t1")
    call(rm, "commit", "t1")
    assert call(rm, "abort", "t1").status_code == 409


def test_unknown_fields_are_rejected(rm):
    response = rm.post("/transactions/begin", json={"transactionId": "t1"})
    assert response.status_code == 422
