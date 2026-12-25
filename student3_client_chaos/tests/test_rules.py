import pytest

from chaos_injector.rules import FaultRule, RuleEngine

END = "/api/transactions/*/end"


def test_rule_matches_target_method_and_glob_path():
    rule = FaultRule(action="drop_response", target="coordinator", method="post", path=END)
    assert rule.matches("coordinator", "POST", "/api/transactions/abc/end")
    assert not rule.matches("coordinator", "GET", "/api/transactions/abc/end")
    assert not rule.matches("hotel", "POST", "/api/transactions/abc/end")
    assert not rule.matches("coordinator", "POST", "/api/transactions/abc/abort")


def test_skip_then_fire_times_then_exhausted():
    engine = RuleEngine(seed=1)
    rule = engine.add(FaultRule(action="error", target="hotel", path="/transactions/reserve",
                                skip=1, times=2))
    picks = [engine.pick("hotel", "POST", "/transactions/reserve") for _ in range(5)]
    assert picks == [None, rule, rule, None, None]
    assert rule.fired == 2 and rule.exhausted


def test_unlimited_rule_never_exhausts():
    engine = RuleEngine(seed=1)
    rule = engine.add(FaultRule(action="delay", delay_ms=1, times=None))
    assert all(engine.pick("airline", "POST", "/x") is rule for _ in range(50))
    assert not rule.exhausted


def test_probability_is_reproducible_with_a_seed():
    def run(seed):
        engine = RuleEngine(seed=seed)
        engine.add(FaultRule(action="error", probability=0.3, times=None))
        return [engine.pick("hotel", "POST", "/p") is not None for _ in range(200)]

    first, second = run(2026), run(2026)
    assert first == second
    assert 30 < sum(first) < 90       # about 30 % of 200


def test_first_matching_rule_wins_and_others_are_untouched():
    engine = RuleEngine(seed=1)
    specific = engine.add(FaultRule(action="error", target="hotel", path="/transactions/prepare"))
    generic = engine.add(FaultRule(action="delay", delay_ms=5, times=None))
    assert engine.pick("hotel", "POST", "/transactions/prepare") is specific
    assert engine.pick("hotel", "POST", "/transactions/prepare") is generic


def test_crash_rule_defaults_to_its_target():
    assert FaultRule(action="crash_after_reply", target="hotel").crash == "hotel"
    assert FaultRule(action="crash_before", target="airline", crash="coordinator").crash \
        == "coordinator"
    with pytest.raises(ValueError):
        FaultRule(action="crash_before")          # target "*" -> which process?


@pytest.mark.parametrize("fields", [
    {"action": "explode"},
    {"action": "delay", "probability": 1.5},
    {"action": "delay", "times": 0},
    {"action": "error", "status": 200},
    {"action": "delay", "path": "D:/App_data/Git/transactions/prepare"},   # Git Bash mangling
])
def test_invalid_rules_are_rejected(fields):
    with pytest.raises(ValueError):
        FaultRule(**fields)


def test_from_dict_round_trip_and_unknown_fields():
    rule = FaultRule(action="delay", target="hotel", delay_ms=250, note="slow")
    copy = FaultRule.from_dict(rule.to_dict())
    assert (copy.action, copy.target, copy.delay_ms, copy.note) == ("delay", "hotel", 250, "slow")
    with pytest.raises(ValueError):
        FaultRule.from_dict({"action": "delay", "colour": "red"})


def test_seed_is_stable_across_concurrent_endpoints():
    def samples(interleave):
        engine = RuleEngine(seed=2026)
        for target in ("hotel", "airline"):
            engine.add(FaultRule(action="error", target=target, probability=0.3, times=None))
        results = []
        for _ in range(30):
            if interleave:
                engine.pick("airline", "POST", "/prepare")
            results.append(bool(engine.pick("hotel", "POST", "/prepare")))
        return results

    assert samples(True) == samples(False)
