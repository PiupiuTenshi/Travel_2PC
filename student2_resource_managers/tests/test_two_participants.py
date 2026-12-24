"""Two real HTTP RMs. Decisions are supplied by the test, with no coordinator log."""
from uuid import uuid4

import httpx
import pytest

from rm_server import server
from rm_support import isolated_rm, check_db


def stage(client, url, tid, resource, quantity=2, expected=200):
    body = {"transaction_id": tid}
    begin = client.post(url + "/transactions/begin", json=body)
    assert begin.status_code == 200 and begin.json()["created"]
    result = client.post(url + "/transactions/reserve",
                         json={**body, "resource_id": resource, "quantity": quantity})
    assert result.status_code == expected, result.text
    if expected == 200:
        assert result.json()["status"] == "PENDING"
    else:
        assert "Insufficient capacity" in result.json()["detail"]


def send(client, url, tid, action):
    response = client.post(url + "/api/2pc/" + action, json={"transactionId": tid})
    assert response.status_code == 200, response.text
    reply = response.json()
    assert reply["transactionId"] == tid
    return reply


def verify(tm, tid, decision, reserved=True):
    committed = decision == "commit"
    assert tm.get_transaction(tid)["status"] == ("COMMITTED" if committed else "ABORTED")
    with tm.get_connection() as db:
        rows = db.execute("SELECT quantity, status FROM reservations WHERE transaction_id=?", (tid,))
        expected = [(2, "CONFIRMED" if committed else "CANCELLED")] if reserved else []
        assert [tuple(r) for r in rows] == expected
    assert all(row["available_capacity"] == row["total_capacity"] -
               (2 if committed and row["resource_id"] in ("FL001", "ROOM_STANDARD") else 0)
               for row in tm.list_resources_with_availability())
    check_db(tm)


@pytest.mark.parametrize("scenario", ["happy", "no", "offline_commit", "offline_abort",
                                      "lost_commit_ack", "lost_abort_ack", "lost_yes"])
def test_two_rms(scenario):
    tid = str(uuid4())
    drop = {"lost_commit_ack": "/api/2pc/commit", "lost_abort_ack": "/api/2pc/abort",
            "lost_yes": "/api/2pc/prepare"}.get(scenario)
    with isolated_rm() as air, isolated_rm("hotel") as hotel, httpx.Client(trust_env=False) as client:
        with server(air) as a:
            with server(hotel, lose_ack=drop) as h:
                air_no = scenario in ("offline_abort", "lost_abort_ack")
                if air_no:
                    stage(client, a, tid, "FL001", quantity=11, expected=409)
                else:
                    stage(client, a, tid, "FL001")
                if scenario == "no":
                    stage(client, h, tid, "ROOM_STANDARD", quantity=6, expected=409)
                else:
                    stage(client, h, tid, "ROOM_STANDARD")
                air_vote = send(client, a, tid, "prepare")["vote"]
                assert air_vote == ("NO" if air_no else "YES")
                if scenario == "lost_yes":
                    with pytest.raises(httpx.TransportError):
                        send(client, h, tid, "prepare")
                    # Missing response: no unanimous YES. The harness chooses ABORT.
                    hotel_vote = None
                else:
                    hotel_vote = send(client, h, tid, "prepare")["vote"]
                    assert hotel_vote == ("NO" if scenario == "no" else "YES")
                decision = "commit" if air_vote == hotel_vote == "YES" else "abort"
                final = "COMMITTED" if decision == "commit" else "ABORTED"
                print(f"{scenario}: {air_vote}/{hotel_vote or 'no reply'} -> GLOBAL_{decision.upper()}")
                if scenario in ("happy", "no"):
                    assert send(client, h, tid, decision)["status"] == final
                elif scenario.endswith("_ack"):
                    with pytest.raises(httpx.TransportError):
                        send(client, h, tid, decision)
                    verify(hotel, tid, decision)

            # Hotel offline. The decision for this ID is fixed across all retries.
            assert send(client, a, tid, decision)["status"] == final
            assert send(client, a, tid, decision)["status"] == final
            verify(air, tid, decision, reserved=not air_no)
            with server(hotel) as restarted:
                discovery = client.get(restarted + "/transactions?status=PREPARED").json()
                in_doubt = scenario.startswith("offline") or scenario == "lost_yes"
                assert [r["transaction_id"] for r in discovery["transactions"]] == ([tid] if in_doubt else [])
                if in_doubt:
                    resource = next(r for r in client.get(restarted + "/resources").json()["resources"]
                                    if r["resource_id"] == "ROOM_STANDARD")
                    assert resource["pending_capacity"] == 2 and resource["available_capacity"] == 3
                if scenario == "no":
                    assert send(client, restarted, tid, "prepare")["vote"] == "NO"
                for _ in range(2):
                    assert send(client, restarted, tid, decision)["status"] == final
                late = send(client, restarted, tid, "prepare")
                assert late["status"] == final
                assert late["vote"] == ("YES" if decision == "commit" else "NO")
                assert client.get(restarted + "/transactions?status=PREPARED").json()["count"] == 0
                verify(hotel, tid, decision, reserved=scenario != "no")
                verify(air, tid, decision, reserved=not air_no)
