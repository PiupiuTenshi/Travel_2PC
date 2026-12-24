"""Isolated SQLite fixtures shared by pytest and executable tests."""
import sqlite3
import sys
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common.transaction_manager import TransactionManager
from seed_data import AIRLINE_RESOURCES, HOTEL_RESOURCES


@contextmanager
def isolated_rm(service="airline"):
    rows = {"airline": AIRLINE_RESOURCES, "hotel": HOTEL_RESOURCES}[service]
    with TemporaryDirectory() as directory:
        path = Path(directory) / f"{service}.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript((ROOT / "common/schema.sql").read_text(encoding="utf-8"))
            db.executemany("INSERT INTO resources VALUES (?, ?, ?)", rows)
        yield TransactionManager(path)


def check_db(tm):
    with tm.get_connection() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert not db.execute("""
            SELECT t.transaction_id FROM transactions t
            LEFT JOIN reservations r USING (transaction_id)
            WHERE (t.status IN ('COMMITTED', 'PREPARED') AND r.reservation_id IS NULL)
               OR r.status != CASE t.status
                    WHEN 'COMMITTED' THEN 'CONFIRMED'
                    WHEN 'ABORTED' THEN 'CANCELLED'
                    ELSE 'PENDING' END
        """).fetchall()
    for r in tm.list_resources_with_availability():
        assert 0 <= r["available_capacity"] <= r["total_capacity"]
        assert r["pending_capacity"] + r["confirmed_capacity"] <= r["total_capacity"]
