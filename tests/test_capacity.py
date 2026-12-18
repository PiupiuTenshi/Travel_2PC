import pytest

from rm_support import isolated_rm


def test_capacity():
    with isolated_rm() as tm:
        tm.begin_transaction("hold")
        tm.reserve_resource("hold", "FL001", 3)
        tm.begin_transaction("overbook")
        with pytest.raises(ValueError, match="Insufficient capacity: requested=8, available=7"):
            tm.reserve_resource("overbook", "FL001", 8)
        with tm.get_connection() as db:
            assert db.execute(
                "SELECT COUNT(*) FROM reservations WHERE transaction_id = 'overbook'"
            ).fetchone()[0] == 0
        assert tm.list_resources_with_availability()[0]["available_capacity"] == 7


if __name__ == "__main__":
    test_capacity()
    print("PASS: capacity")
