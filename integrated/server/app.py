"""
IoT Server — Part 1 compatible HTTP server.
Stores readings in /data/iot_readings.jsonl and exposes
the same API endpoints as the full Part 1 server.
"""

import csv
import json
import os
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

DATA_DIR = Path(os.environ.get("IOT_DATA_DIR", "/data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

CSV_PATH  = DATA_DIR / "received_requests.csv"
JSONL_PATH = DATA_DIR / "received_requests.jsonl"

HOST = os.environ.get("IOT_SERVER_HOST", "0.0.0.0")
PORT = int(os.environ.get("IOT_SERVER_PORT", "8000"))

# Thread-safe state
_lock = threading.Lock()
_state = {
    "total": 0,
    "invalid": 0,
    "last_seq": None,
    "last_ts": None,
    "latest": None,
    "history": [],
    "start_time": time.time(),
}

VALID_RANGES = {
    "temperature": (-10, 80),
    "humidity": (0, 100),
    "gas": (0, 10_000),
}

EXPECTED_UNITS = {
    "temperature": "C",
    "humidity": "%",
    "gas": "ppm",
}


def validate(payload: dict) -> list[str]:
    errors = []
    for field in ("device_id", "site", "sequence_id"):
        if not payload.get(field):
            errors.append(f"Missing or empty: {field}")
    readings = payload.get("readings", {})
    for sensor in ("temperature", "humidity", "gas"):
        if sensor not in readings:
            errors.append(f"Missing reading: {sensor}")
            continue
        r = readings[sensor]
        unit = r.get("unit", "")
        if unit != EXPECTED_UNITS[sensor]:
            errors.append(f"{sensor}.unit must be '{EXPECTED_UNITS[sensor]}'")
        val = r.get("value")
        if val is None or str(val) in ("nan", "NaN", "-999"):
            errors.append(f"{sensor}.value is null or invalid")
            continue
        lo, hi = VALID_RANGES[sensor]
        if not (lo <= float(val) <= hi):
            readings[sensor]["quality"] = "invalid_range"
    return errors


def write_csv(payload: dict, server_ts: str):
    readings = payload.get("readings", {})
    with open(CSV_PATH, "a", newline="") as f:
        w = csv.writer(f)
        for sensor, rdata in readings.items():
            w.writerow([
                payload.get("timestamp", ""),
                payload.get("timestamp_ms", ""),
                server_ts,
                payload.get("site", ""),
                payload.get("device_id", ""),
                payload.get("sequence_id", ""),
                sensor,
                rdata.get("value", ""),
                rdata.get("unit", ""),
                rdata.get("quality", "ok"),
                payload.get("anomaly_local", False),
                payload.get("anomaly_reason", ""),
            ])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[IOT] {self.address_string()} {fmt % args}")

    def _send(self, code: int, body: dict):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        with _lock:
            if path in ("/api/iot/health", "/health"):
                self._send(200, {
                    "status": "ok",
                    "uptime_s": round(time.time() - _state["start_time"], 1),
                    "csv": str(CSV_PATH),
                    "jsonl": str(JSONL_PATH),
                })
            elif path in ("/api/iot/stats", "/stats"):
                elapsed = time.time() - _state["start_time"]
                mpm = (_state["total"] / elapsed * 60) if elapsed > 0 else 0
                self._send(200, {
                    "total_messages": _state["total"],
                    "invalid_messages": _state["invalid"],
                    "last_sequence_id": _state["last_seq"],
                    "last_received_at": _state["last_ts"],
                    "messages_per_minute": round(mpm, 2),
                    "uptime_s": round(elapsed, 1),
                })
            elif path in ("/api/iot/latest", "/latest"):
                if _state["latest"]:
                    self._send(200, _state["latest"])
                else:
                    self._send(404, {"error": "no data yet"})
            elif path in ("/api/iot/history", "/history"):
                self._send(200, {"history": _state["history"][-80:]})
            elif path == "/dashboard":
                self._send(200, {"note": "Use the Streamlit dashboard on port 8501"})
            else:
                self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if path not in ("/api/iot/readings", "/readings"):
            self._send(404, {"error": "endpoint not found"})
            return

        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            self._send(400, {"status": "rejected", "errors": ["invalid JSON"]})
            return

        errors = validate(payload)
        server_ts = datetime.now(timezone.utc).isoformat()

        with _lock:
            _state["total"] += 1
            if errors:
                _state["invalid"] += 1
                self._send(400, {
                    "status": "rejected",
                    "sequence_id": payload.get("sequence_id"),
                    "errors": errors,
                })
                return

            _state["last_seq"] = payload.get("sequence_id")
            _state["last_ts"] = server_ts
            _state["latest"] = payload

            hist_entry = {**payload, "server_received_at": server_ts}
            _state["history"].append(hist_entry)
            if len(_state["history"]) > 200:
                _state["history"] = _state["history"][-200:]

        # Write to disk outside lock
        write_csv(payload, server_ts)
        with open(JSONL_PATH, "a") as f:
            f.write(json.dumps({**payload, "server_received_at": server_ts}) + "\n")

        readings = payload.get("readings", {})
        self._send(200, {
            "status": "accepted",
            "server_received_at": server_ts,
            "quality_summary": {s: r.get("quality", "ok") for s, r in readings.items()},
        })


if __name__ == "__main__":
    print(f"[IOT] Server starting on {HOST}:{PORT}")
    print(f"[IOT] Data dir: {DATA_DIR}")
    server = HTTPServer((HOST, PORT), Handler)
    server.serve_forever()
