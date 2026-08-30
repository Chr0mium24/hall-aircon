"""Small LAN-only web controller and thermostat monitor."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .client import HallAirconClient, HallAirconError, load_token


class AirconWebApp:
    def __init__(self, token_file: Path, data_dir: Path) -> None:
        self.token_file = token_file
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.readings_file = data_dir / "readings.jsonl"
        self.config_file = data_dir / "web-config.json"
        self.lock = threading.RLock()
        self.config = self._load_config()
        self.latest: dict[str, Any] = {"ok": False, "error": "尚未采集"}
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._monitor, daemon=True)

    def _load_config(self) -> dict[str, Any]:
        defaults = {
            "thermostat_enabled": False,
            "target": 28.0,
            "hysteresis": 1.0,
            "setpoint": 24.0,
            "interval": 60.0,
            "min_on_minutes": 5.0,
            "min_off_minutes": 10.0,
        }
        try:
            defaults.update(json.loads(self.config_file.read_text()))
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        return defaults

    def save_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            for key in ("thermostat_enabled", "target", "hysteresis", "setpoint", "interval", "min_on_minutes", "min_off_minutes"):
                if key in patch:
                    self.config[key] = bool(patch[key]) if key == "thermostat_enabled" else float(patch[key])
            self.config_file.write_text(json.dumps(self.config, indent=2))
            return dict(self.config)

    def client(self) -> HallAirconClient:
        token = load_token(self.token_file)
        if not token:
            raise HallAirconError(f"token not found: {self.token_file}")
        return HallAirconClient(token=token)

    def status(self) -> dict[str, Any]:
        with self.lock:
            return {"data": self.latest, "config": dict(self.config)}

    def control(self, action: str, value: Any = None) -> dict[str, Any]:
        c = self.client()
        if action == "power":
            result = c.power(str(value).lower() in ("on", "1", "true"))
        elif action == "temp":
            result = c.set_temperature(float(value))
        elif action == "fan":
            result = c.set_fanstep(int(value))
        elif action == "flap":
            result = c.set_flap(int(value))
        else:
            raise ValueError(f"unsupported action: {action}")
        return {"data": result}

    def readings(self, limit: int = 720) -> dict[str, Any]:
        if not self.readings_file.exists():
            return {"data": []}
        lines = self.readings_file.read_text().splitlines()[-limit:]
        return {"data": [json.loads(line) for line in lines]}

    def _monitor(self) -> None:
        while not self.stop_event.is_set():
            try:
                acs = self.client().get_aircons()
                ac = acs[0] if acs else {}
                sample = {
                    "time": datetime.now(timezone.utc).isoformat(),
                    "temperature": ac.get("current_temperature"),
                    "setpoint": ac.get("setpoint"),
                    "power": ac.get("power"),
                    "fanstep": ac.get("fanstep"),
                    "flap": ac.get("flap"),
                    "room": (ac.get("room") or {}).get("room_name"),
                }
                with self.lock:
                    self.latest = {"ok": True, **sample}
                    self.readings_file.open("a").write(json.dumps(sample) + "\n")
                    config = dict(self.config)
                if config["thermostat_enabled"]:
                    self._thermostat(ac, config)
            except Exception as exc:  # keep the LAN panel alive across API failures
                with self.lock:
                    self.latest = {"ok": False, "error": str(exc), "time": datetime.now(timezone.utc).isoformat()}
            self.stop_event.wait(float(self.config.get("interval", 60)))

    def _thermostat(self, ac: dict[str, Any], config: dict[str, Any]) -> None:
        current = ac.get("current_temperature")
        if current is None:
            return
        current = float(current)
        target = float(config["target"])
        hysteresis = float(config["hysteresis"])
        power_on = ac.get("power") == 1
        if not power_on and current > target + hysteresis:
            self.client().power_on()
            self.client().set_temperature(config["setpoint"])
        elif power_on and current < target - hysteresis:
            self.client().power_off()

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()


def serve(token_file: Path, data_dir: Path, host: str = "0.0.0.0", port: int = 8080) -> None:
    app = AirconWebApp(token_file, data_dir)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: Any, content_type: str = "application/json") -> None:
            body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            try:
                if path in ("/", "/index.html"):
                    self._send(200, (Path(__file__).parent / "web.html").read_bytes(), "text/html")
                elif path == "/api/status":
                    self._send(200, app.status())
                elif path == "/api/readings":
                    query = urlparse(self.path).query
                    params = dict(item.split("=", 1) for item in query.split("&") if "=" in item)
                    limit = max(1, min(int(params.get("limit", 720)), 2000))
                    self._send(200, app.readings(limit))
                else:
                    self._send(404, {"error": {"code": "NOT_FOUND", "message": "not found"}})
            except Exception as exc:
                self._send(500, {"error": {"code": "INTERNAL_ERROR", "message": str(exc)}})

        def do_POST(self) -> None:  # noqa: N802
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                path = urlparse(self.path).path
                if path == "/api/control":
                    result = app.control(payload["action"], payload.get("value"))
                elif path == "/api/config":
                    result = {"data": app.save_config(payload)}
                else:
                    self._send(404, {"error": {"code": "NOT_FOUND", "message": "not found"}})
                    return
                self._send(200, result)
            except (ValueError, KeyError, HallAirconError) as exc:
                self._send(400, {"error": {"code": "REQUEST_ERROR", "message": str(exc)}})

        def log_message(self, *_args: Any) -> None:
            return

    app.start()
    server = ThreadingHTTPServer((host, port), Handler)
    try:
        print(f"hall-aircon web listening on http://{host}:{port}", flush=True)
        server.serve_forever()
    finally:
        app.stop()
        server.server_close()
