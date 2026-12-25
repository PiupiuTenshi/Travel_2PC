"""The invariant checker must catch each kind of broken system state."""

from types import SimpleNamespace

from scenarios.invariants import InvariantChecker, SystemState
from travel_client.contracts import Outcome


class FakeJournal:
    def __init__(self, entries=(), attempts=None):
        self._entries = list(entries)
        self._attempts = attempts or {}

    def entries(self):
        return self._entries

    def attempts(self):
        return self._attempts


def entry(key, tx, outcome):
    return SimpleNamespace(idem_key=key, tx_id=tx, outcome=outcome)


def state(airline_tx, hotel_tx, coordinator, *, reservations=None, capacity=None):
    reservations = reservations or {"airline": [], "hotel": []}
    capacity = capacity or {"airline": {"FL": 10}, "hotel": {"RM": 10}}
    return SystemState(rm_tx={"airline": airline_tx, "hotel": hotel_tx},
                       reservations=reservations, capacity=capacity, coordinator=coordinator)


def run(checker_state, journal=None):
    checker = InvariantChecker({}, coordinator=None, journal=journal or FakeJournal())
    return {c.name: c for c in checker.check(checker_state)}


def test_healthy_state_passes_everything():
    s = state({"t1": "COMMITTED", "t2": "ABORTED"}, {"t1": "COMMITTED", "t2": "ABORTED"},
              {"t1": "COMMITTED", "t2": "ABORTED"},
              reservations={name: [{"transaction_id": "t1", "resource_id": rid,
                                    "quantity": 1, "status": "CONFIRMED"}]
                            for name, rid in [("airline", "FL"), ("hotel", "RM")]})
    journal = FakeJournal([entry("k1", "t1", Outcome.COMMITTED),
                           entry("k2", "t2", Outcome.ABORTED)],
                          {"k1": ["t1"], "k2": ["t2"]})
    assert all(c.ok for c in run(s, journal).values())


def test_partial_commit_breaks_atomicity_and_agreement():
    s = state({"t1": "COMMITTED"}, {"t1": "ABORTED"}, {"t1": "COMMITTED"})
    checks = run(s)
    assert not checks["atomicity"].ok
    assert not checks["coordinator_agreement"].ok


def test_rm_committing_an_aborted_decision_is_caught():
    s = state({"t1": "COMMITTED"}, {"t1": "COMMITTED"}, {"t1": "ABORTED"})
    assert not run(s)["coordinator_agreement"].ok


def test_client_lying_to_the_customer_is_caught():
    s = state({"t1": "ABORTED"}, {"t1": "ABORTED"}, {"t1": "ABORTED"})
    journal = FakeJournal([entry("k1", "t1", Outcome.COMMITTED)], {"k1": ["t1"]})
    assert not run(s, journal)["client_agreement"].ok


def test_double_booking_one_key_is_caught():
    s = state({"t1": "COMMITTED", "t2": "COMMITTED"}, {"t1": "COMMITTED", "t2": "COMMITTED"},
              {"t1": "COMMITTED", "t2": "COMMITTED"})
    journal = FakeJournal([entry("k1", "t2", Outcome.COMMITTED)], {"k1": ["t1", "t2"]})
    check = run(s, journal)["no_duplicate_booking"]
    assert not check.ok and "2 times" in check.details


def test_overbooking_counts_pending_and_confirmed():
    rows = [{"transaction_id": f"t{i}", "resource_id": "FL", "quantity": 1, "status": status}
            for i, status in enumerate(["CONFIRMED", "CONFIRMED", "PENDING", "CANCELLED"])]
    s = state({}, {}, {}, reservations={"airline": rows, "hotel": []},
              capacity={"airline": {"FL": 2}, "hotel": {}})
    check = run(s)["no_overbooking"]
    assert not check.ok and "3/2" in check.details


def test_leftover_holds_and_open_decisions_are_reported():
    rows = [{"transaction_id": "t1", "resource_id": "FL", "quantity": 1, "status": "PENDING"}]
    s = state({"t1": "PREPARED"}, {}, {"t1": "COMMIT_DECIDED"},
              reservations={"airline": rows, "hotel": []})
    check = run(s)["locks_released"]
    assert not check.ok
    assert "PENDING" in check.details and "PREPARED" in check.details


def test_unknown_outcome_and_missing_reservation_are_violations():
    s = state({"t": "COMMITTED"}, {"t": "COMMITTED"}, {"t": "COMMITTED"})
    checks = run(s, FakeJournal([entry("k", "t", Outcome.UNKNOWN)]))
    assert not checks["client_agreement"].ok
    assert not checks["reservation_agreement"].ok


def test_unreachable_coordinator_cannot_settle():
    assert InvariantChecker.open_items(state({}, {}, {"t": "UNREACHABLE"}))
