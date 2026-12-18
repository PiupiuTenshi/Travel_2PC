from rm_support import isolated_rm
from common.transaction_manager import TransactionManager


def test_recovery():
    with isolated_rm() as tm:
        tid = "restart"
        tm.begin_transaction(tid)
        tm.reserve_resource(tid, "FL001", 3)
        assert tm.prepare_transaction(tid)["vote"] == "YES"

        recovered = TransactionManager(tm.db_path)
        assert recovered.get_transaction(tid)["status"] == "PREPARED"
        with recovered.get_connection() as db:
            rows = db.execute(
                "SELECT resource_id, quantity, status FROM reservations WHERE transaction_id = ?",
                (tid,),
            ).fetchall()
            assert [tuple(row) for row in rows] == [("FL001", 3, "PENDING")]


if __name__ == "__main__":
    test_recovery()
    print("PASS: durable PREPARED")
