import json

import pytest

from chaos_injector.trace import Trace, summarize_reply

TX = "0a5e7ff5-f610-4832-a56e-bda66ff46e39"


@pytest.mark.parametrize("target, method, path, route, name", [
    ("coordinator", "POST", "/api/transactions", "client->coordinator", "BEGIN_TRANSACTION"),
    ("coordinator", "POST", f"/api/transactions/{TX}/end", "client->coordinator",
     "END_TRANSACTION"),
    ("coordinator", "POST", f"/api/transactions/{TX}/abort", "client->coordinator",
     "ABORT_TRANSACTION"),
    ("coordinator", "GET", f"/api/transactions/{TX}", "client->coordinator", "STATUS_QUERY"),
    ("hotel", "POST", "/transactions/prepare", "coordinator->hotel", "VOTE_REQUEST"),
    ("airline", "POST", "/transactions/commit", "coordinator->airline", "GLOBAL_COMMIT"),
    ("airline", "POST", "/transactions/abort", "coordinator->airline", "GLOBAL_ABORT"),
    ("hotel", "POST", "/transactions/reserve", "client->hotel", "RM_RESERVE"),
])
def test_http_calls_are_named_as_2pc_messages(target, method, path, route, name):
    trace = Trace()
    record = trace.begin(target, method, path, json.dumps({"transaction_id": TX}).encode(), None)
    assert (record.route, record.message) == (route, name)


def test_transaction_id_comes_from_path_or_body():
    trace = Trace()
    assert trace.begin("coordinator", "POST", f"/api/transactions/{TX}/end", b"", None).tx == TX
    body = json.dumps({"transaction_id": TX}).encode()
    assert trace.begin("hotel", "POST", "/transactions/prepare", body, None).tx == TX
    assert trace.begin("coordinator", "POST", "/api/transactions", b"", None).tx is None


def test_votes_are_summarised():
    yes = json.dumps({"vote": "YES", "status": "PREPARED"}).encode()
    no = json.dumps({"detail": "Insufficient capacity"}).encode()
    assert "VOTE_COMMIT" in summarize_reply("/transactions/prepare", 200, yes)
    assert "VOTE_ABORT" in summarize_reply("/transactions/prepare", 409, no)


def test_events_and_filtering():
    trace = Trace()
    trace.begin("hotel", "POST", "/transactions/prepare",
                json.dumps({"transaction_id": "aaa"}).encode(), None)
    trace.begin("hotel", "POST", "/transactions/prepare",
                json.dumps({"transaction_id": "bbb"}).encode(), None)
    trace.event("CRASH hotel")
    text = trace.format(tx_filter={"aaa"})
    assert "tx=aaa" in text and "tx=bbb" not in text and "CRASH hotel" in text
    assert [r["seq"] for r in trace.to_dicts(since=1)] == [2, 3]
