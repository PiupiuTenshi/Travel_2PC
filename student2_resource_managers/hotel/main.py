import os
from pathlib import Path

from common.application import create_app

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "hotel.db"
DB_PATH = Path(os.environ.get("TRAVEL_RM_DB", DEFAULT_DB)).resolve()
app = create_app("hotel", DB_PATH)
