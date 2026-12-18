from pathlib import Path

from common.application import create_app

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "airline.db"
app = create_app("airline", DB_PATH)
