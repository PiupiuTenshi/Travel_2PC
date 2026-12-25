"""Run init and seed only inside a fresh copy with no real data directory."""
import os
import shutil
import subprocess
import sys

from rm_support import ROOT


def test_fresh_install(tmp_path, monkeypatch):
    monkeypatch.delenv('TRAVEL_RM_DB', raising=False)
    for folder in ("airline", "hotel", "common"):
        shutil.copytree(ROOT / folder, tmp_path / folder, ignore=shutil.ignore_patterns("__pycache__"))
    for script in ("init_db.py", "seed_data.py"):
        shutil.copyfile(ROOT / script, tmp_path / script)
        subprocess.run([sys.executable, script], cwd=tmp_path, check=True, timeout=15)
    subprocess.run([sys.executable, "-c", """
from pathlib import Path
from fastapi.testclient import TestClient
from airline import main as airline
from hotel import main as hotel

for module, name, ids in [(airline, "airline", {"FL001", "FL002", "FL003"}),
                          (hotel, "hotel", {"ROOM_STANDARD", "ROOM_DELUXE", "ROOM_SUITE"})]:
    assert module.DB_PATH == Path.cwd() / "data" / (name + ".db")
    with TestClient(module.app) as client:
        assert client.get("/health").json()["service"] == name
        assert client.get("/docs").status_code == 200
        assert client.get("/transactions").json()["count"] == 0
        assert {r["resource_id"] for r in client.get("/resources").json()["resources"]} == ids
"""], cwd=tmp_path, check=True, timeout=20)

    for name in ("airline", "hotel"):
        override = tmp_path / (name + "-isolated.db")
        shutil.copyfile(tmp_path / "data" / (name + ".db"), override)
        subprocess.run([sys.executable, "-c", f"""
from pathlib import Path
import os
from fastapi.testclient import TestClient
from {name} import main

assert main.DB_PATH == Path(os.environ["TRAVEL_RM_DB"])
with TestClient(main.app) as client:
    assert client.get("/health").json()["service"] == "{name}"
    assert client.get("/transactions").json()["count"] == 0
"""], cwd=tmp_path, env={**os.environ, "TRAVEL_RM_DB": str(override)},
                       check=True, timeout=20)
