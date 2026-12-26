"""Loopback adapter for the Travel 2PC integration suite. Run one case at a time."""
import asyncio
import json
import os
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "student3_client_chaos"
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

from scenarios.catalog import SCENARIOS
from scenarios.context import run_scenario
from scenarios.report import to_json, write_report
from travel_client.config import load_config

CONFIG = "config/merged-chaos.json"
ROUTES = {"/run/" + s.id: s for s in SCENARIOS}


class Demo(BaseHTTPRequestHandler):
    def reply(self, status, body):
        raw = json.dumps(body, ensure_ascii=False, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"config": CONFIG, "cases": list(ROUTES)})
        self.reply(404, {"error": "Use /health"})

    def do_POST(self):
        if self.headers.get("Origin") or self.headers.get("X-Travel-Demo") != "postman":
            return self.reply(403, {"error": "Use Postman Desktop"})
        case = ROUTES.get(self.path)
        if not case:
            return self.reply(404, {"error": "Unknown scenario"})
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        print("Running", case.id, stamp)
        try:
            result = asyncio.run(run_scenario(case, load_config(CONFIG), ROOT / "runtime/runs" / stamp))
            report = write_report([result], ROOT / "runtime/reports" / stamp, CONFIG)
            data = to_json([result])[0]
            data.update(report=str(report), trace=result.trace, config=CONFIG)
        except Exception as exc:
            return self.reply(500, {"error": str(exc)})
        print(case.id, "PASS" if result.passed else "FAIL", report)
        self.reply(200, data)


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 18299), Demo) as server:
        print("Travel 2PC | http://127.0.0.1:18299/health | Ctrl+C to stop when idle")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
