from pathlib import Path
from types import SimpleNamespace

import pytest

from chaos_injector.harness import Harness
from chaos_injector.trace import Trace, summarize_reply
from scenarios.context import ScenarioContext, ScenarioResult, _check_evidence, _verdict
from scenarios.catalog import BY_ID
from scenarios.invariants import Check, SystemState
from travel_client.config import load_config


@pytest.mark.parametrize("prefix", ["/transactions", "/api/2pc"])
def test_protocol_trace(prefix):
    trace = Trace()
    for action, message in [("prepare", "VOTE_REQUEST"), ("commit", "GLOBAL_COMMIT"),
                            ("abort", "GLOBAL_ABORT")]:
        record = trace.begin("hotel", "POST", f"{prefix}/{action}", b'{"transactionId":"t"}', None)
        assert (record.route, record.message, record.tx) == ("coordinator->hotel", message, "t")
    path = prefix + "/prepare"
    assert "VOTE_ABORT" in summarize_reply(path, 200, b'{"vote":"NO","status":"ABORTED"}')
    assert "VOTE_COMMIT" in summarize_reply(path, 200, b'{"vote":"YES","status":"PREPARED"}')
    assert "NO_RESPONSE" in summarize_reply(path, None, b"")
    assert "VOTE_ABORT" not in summarize_reply(path, 503, b'{"vote":"NO"}')
    assert "ACK" in summarize_reply(prefix + "/commit", 200, b'{"status":"COMMITTED"}')
    assert "ACK" not in summarize_reply(prefix + "/commit", 200, b'{"status":"ABORTED"}')


def test_unsettled_run_must_fail():
    result = ScenarioResult(BY_ID["S1"], settled=False, expectations=[Check("booking", True)],
                            invariants=[Check("atomicity", True)])
    assert not _verdict(result)


@pytest.mark.parametrize("mode,prefix", [("mock", "/transactions"), ("merged-chaos", "/api/2pc")])
def test_path_selection(tmp_path, mode, prefix):
    harness = Harness(load_config(f"config/{mode}.json"), tmp_path)
    for action in ("prepare", "commit", "abort"):
        assert harness.phase_path(action) == f"{prefix}/{action}"


def test_real_run_uses_fresh_databases(tmp_path):
    from scenarios.invariants import read_rm
    cfg = load_config("config/merged-chaos.json")
    for case, capacity in [("S2", 1), ("S8", 100), ("S10", 100)]:
        folder = tmp_path / case
        h = Harness(cfg, folder, seeds=BY_ID[case].seeds)
        h._prepare_inventory()
        for rm in ("airline", "hotel"):
            db = h.db_path(rm)
            assert db.is_relative_to(folder)
            assert Path(h.specs[rm].env["TRAVEL_RM_DB"]) == db
            assert h.specs["coordinator"].env["Participants__" + rm.capitalize()] == (
                f"http://127.0.0.1:{cfg['proxy']['listeners'][rm]}/")
        assert Path(h.specs["coordinator"].env["Coordinator__DataDirectory"]).is_relative_to(folder)
        hotel = read_rm(h.db_path("hotel"))[2]
        assert hotel[{"S2": "ROOM_SUITE", "S8": "ROOM_RACE", "S10": "ROOM_SOAK"}[case]] == capacity
        before = h.db_path("hotel").read_bytes()
        with pytest.raises(FileExistsError):
            h._prepare_inventory()
        assert h.db_path("hotel").read_bytes() == before


def test_refuse_inventory_outside_run(tmp_path):
    config = load_config("config/merged-chaos.json")
    db = tmp_path / "keep.db"
    db.write_bytes(b"existing")
    config["services"]["airline"]["db_path"] = str(db)
    with pytest.raises(ValueError):
        Harness(config, tmp_path / "run")._prepare_inventory()
    assert db.read_bytes() == b"existing"


@pytest.mark.parametrize("field", ["reset_db", "rm_schema", "env"])
def test_refuse_unsafe_config(tmp_path, field):
    config = load_config("config/merged-chaos.json")
    hotel = config["services"]["hotel"]
    if field == "reset_db":
        hotel["reset_db"] = True
    elif field == "rm_schema":
        del config["rm_schema"]
    else:
        hotel["env"]["TRAVEL_RM_DB"] = str(tmp_path / "outside.db")
    with pytest.raises(ValueError):
        Harness(config, tmp_path / "run")._prepare_inventory()
    assert not list(tmp_path.rglob("*.db"))


@pytest.mark.parametrize("case", ["S6", "S7", "S10"])
def test_booking_alone_does_not_prove_failure_injection(tmp_path, case):
    cfg = load_config("config/mock.json")
    harness = Harness(cfg, tmp_path)
    for _ in range(5 if case == "S10" else 1):
        harness.add_rule(action="delay", target="hotel", path="/unused")
    result = ScenarioResult(BY_ID[case], settled=True, invariants=[Check("atomicity", True)])
    result.bookings.append(SimpleNamespace(transaction_id="tx"))
    result.coordinator_logs["tx"] = ["DECISION_COMMIT", "ACK_AIRLINE", "ACK_HOTEL"]
    _check_evidence(ScenarioContext(harness, cfg, tmp_path, None, result),
                    SystemState(coordinator={"tx": "COMMITTED"}))
    failed = [c.name for c in result.expectations if not c.ok]
    assert "all required faults triggered" in failed
    if case != "S10":
        assert any("crashed and restarted" in name for name in failed)
    assert not _verdict(result)


@pytest.mark.parametrize("events", [
    ["DECISION_COMMIT", "ACK_AIRLINE"],
    ["ACK_HOTEL", "DECISION_COMMIT", "ACK_AIRLINE"],
    ["DECISION_ABORT", "ACK_AIRLINE", "ACK_HOTEL"],
    ["DECISION_COMMIT", "DECISION_COMMIT", "ACK_AIRLINE", "ACK_HOTEL"],
])
def test_reject_inconsistent_log(tmp_path, events):
    cfg = load_config("config/mock.json")
    result = ScenarioResult(BY_ID["S1"], settled=True, invariants=[Check("atomicity", True)])
    result.coordinator_logs["tx"] = events
    _check_evidence(ScenarioContext(Harness(cfg, tmp_path), cfg, tmp_path, None, result),
                    SystemState(coordinator={"tx": "COMMITTED"}))
    assert not _verdict(result)


def test_control_requires_exactly_the_expected_violation():
    result = ScenarioResult(BY_ID["S3B"], settled=True, expectations=[Check("second tx", True)],
                            invariants=[Check("atomicity", True)])
    assert not _verdict(result)
    result.invariants.append(Check("no_duplicate_booking", False))
    assert _verdict(result)
    result.invariants.append(Check("locks_released", False))
    assert not _verdict(result)
