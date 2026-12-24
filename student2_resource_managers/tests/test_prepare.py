import pytest

from rm_support import isolated_rm


def test_prepare():
    with isolated_rm() as tm:
        tid = "legacy-prepare"
        tm.begin_transaction(tid)
        with pytest.raises(ValueError, match="without a PENDING"):
            tm.prepare_transaction(tid)
        assert tm.get_transaction(tid)["status"] == "ACTIVE"
        tm.reserve_resource(tid, "FL001", 3)
        for repeated in (False, True):
            result = tm.prepare_transaction(tid)
            assert result == dict(transaction_id=tid, vote="YES", status="PREPARED",
                                  already_prepared=repeated)
        assert tm.get_transaction(tid)["status"] == "PREPARED"
        assert tm.vote_prepare(tid)["already_prepared"] is True


if __name__ == "__main__":
    test_prepare()
    print("PASS: legacy PREPARE")
