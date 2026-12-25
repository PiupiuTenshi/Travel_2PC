import os
from pathlib import Path

from common.application import create_app

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "airline.db"
DB_PATH = Path(os.environ.get("TRAVEL_RM_DB", DEFAULT_DB)).resolve()
app = create_app("airline", DB_PATH)
