from pathlib import Path

from common.application import create_app

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "hotel.db"
app = create_app("hotel", DB_PATH)
