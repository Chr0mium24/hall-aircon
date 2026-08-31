"""LAN-only web controller, temperature monitor and hysteresis thermostat.

The thermostat decision logic lives in thermostat_core (pure, testable); this
module only handles config persistence, sampling and executing decisions.

web-config.json layout:
    {<config keys>, "thermostat_state": {last_action, last_action_at, external_on}}
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .client import HallAirconClient, HallAirconError, load_token
from . import thermostat_core as core

DEFAULTS: dict[str, Any] = {
    "thermostat_enabled": False,
    "target": 28.0,
    "hysteresis": 1.0,
    "setpoint": 24.0,
    "interval": 60.0,
    "min_on_minutes": 5.0,
    "min_off_minutes": 10.0,
    "active_start": core.DEFAULT_WINDOW_START,
    "active_end": core.DEFAULT_WINDOW_END,
}
FLOAT_KEYS = ("target", "hysteresis", "setpoint", "interval", "min_on_minutes", "min_off_minutes")
FLOAT_LIMITS = {
    "target": (16.0, 35.0),
    "hysteresis": (0.5, 8.0),
    "setpoint": (16.0, 30.0),
    "interval": (15.0, 3600.0),
    "min_on_minutes": (0.0, 720.0),
    "min_off_minutes": (0.0, 720.0),
}
TIME_KEYS = ("active_start", "active_end")


def _coerce(key: str, value: Any) -> Any:
    if key == "thermostat_enabled":
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        raise ValueError(f"{key} must be a boolean")
    if key in FLOAT_KEYS:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} must be a number") from exc
        low, high = FLOAT_LIMITS[key]
        return min(high, max(low, number))
    if key in TIME_KEYS:
        core.parse_hhmm(value)  # raises ValueError on bad format
        return str(value).strip()
    raise ValueError(f"unknown config key: {key}")


class AirconWebApp:
    def __init__(self, token_file: Path, data_dir: Path) -> None:
        self.token_file = token_file
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.readings_file = data_dir / "readings.jsonl"
        self.config_file = data_dir / "web-config.json"
        self.lock = threading.RLock()
        self.config, self.tstate = self._load_config()
        self.latest: dict[str, Any] = {"ok": False, "error": "尚未采集"}
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._monitor, daemon=True)
        self._prev_power: bool | None = None
        self._acted_prev = False

    # ---------- config ----------

    def _load_config(self) -> tuple[dict[str, Any], core.ThermostatState]:
        config = dict(DEFAULTS)
        state = core.ThermostatState()
        try:
            raw = json.loads(self.config_file.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            raw = {}
        nested = raw.pop("thermostat_state", None) or {}
        for key in DEFAULTS:
            if key not in raw:
                continue
            try:
                config[key] = _coerce(key, raw[key])
            except ValueError:
                config[key] = DEFAULTS[key]  # fall back rather than crash on stale data
        state.last_action = (nested.get("last_action") or None) if nested.get("last_action") in ("on", "off") else None
        state.last_action_at = float(nested["last_action_at"]) if isinstance(nested.get("last_action_at"), (int, float)) else None
        state.external_on = bool(nested.get("external_on", False))
        return config, state

    def _write_config(self) -> None:
        self.config_file.write_text(json.dumps(
            {**self.config, "thermostat_state": asdict(self.tstate)}, indent=2,
        ))

    def save_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        clean: dict[str, Any] = {}
        with self.lock:
            for key, value in patch.items():
                clean[key] = _coerce(key, value)  # raises -> HTTP 400
            self.config.update(clean)
            self._write_config()
            return dict(self.config)

    # ---------- API helpers ----------

    def client(self) -> HallAirconClient:
        token = load_token(self.token_file)
        if not token:
            raise HallAirconError(f"token not found: {self.token_file}")
        return HallAirconClient(token=token)

    def status(self) -> dict[str, Any]:
        with self.lock:
            state = asdict(self.tstate)
            config = dict(self.config)
            try:
                in_window = core.in_active_window(datetime.now().astimezone(), config["active_start"], config["active_end"])
            except ValueError:
                in_window = True
            thermostat = {
                "enabled": config["thermostat_enabled"],
                "in_window": in_window,
                "window": f'{config["active_start"]}–{config["active_end"]}',
                "last_action": state["last_action"],
                "last_action_at": (
                    datetime.fromtimestamp(state["last_action_at"], tz=timezone.utc).isoformat()
                    if state["last_action_at"] is not None else None
                ),
            }
            return {"data": self.latest, "config": config, "thermostat": thermostat}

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

    def readings(self, limit: int = 720, since: str | None = None, until: str | None = None) -> dict[str, Any]:
        if not self.readings_file.exists():
            return {"data": []}
        lines = self.readings_file.read_text().splitlines()
        if since or until:
            start = _parse_iso(since) if since else None
            end = _parse_iso(until) if until else None
            out: list[dict[str, Any]] = []
            for line in lines:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = _parse_iso(row.get("time"))
                if ts is None:
                    continue
                if (start and ts < start) or (end and ts >= end):
                    continue
                out.append(row)
            return {"data": out[-20000:]}
        return {"data": [json.loads(line) for line in lines[-limit:]]}

    # ---------- monitor loop ----------

    def _monitor(self) -> None:
        """Sample current state; optionally run one thermostat tick."""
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
                power_on = ac.get("power") == 1
                acted = False
                if config["thermostat_enabled"]:
                    acted = self._tick(ac, config)
                # detect a manual 0 -> 1 transition (not caused by us) so that
                # window-end shutdown never touches manual sessions
                if self._prev_power is None:
                    self.tstate.external_on = power_on and self.tstate.last_action != "on"
                elif power_on and self._prev_power is False and not acted:
                    self.tstate.external_on = True
                self._prev_power = power_on
                self._acted_prev = acted
            except Exception as exc:  # keep the LAN panel alive across API failures
                self._prev_power = None
                with self.lock:
                    self.latest = {"ok": False, "error": str(exc), "time": datetime.now(timezone.utc).isoformat()}
            self.stop_event.wait(float(self.config.get("interval", 60)))

    def _tick(self, ac: dict[str, Any], config: dict[str, Any]) -> bool:
        """Run one control decision and execute it if any. Returns True on action."""
        decision = core.decide(
            now=datetime.now().astimezone(),
            temp=ac.get("current_temperature"),
            power_on=ac.get("power") == 1,
            target=config["target"],
            hysteresis=config["hysteresis"],
            window_start=config["active_start"],
            window_end=config["active_end"],
            min_on_minutes=config["min_on_minutes"],
            min_off_minutes=config["min_off_minutes"],
            state=self.tstate,
        )
        if decision.action is None:
            return False
        c = self.client()
        if decision.action == "on":
            c.power_on()
            c.set_temperature(config["setpoint"])
        else:
            c.power_off()
        with self.lock:
            self.tstate.last_action = decision.action
            self.tstate.last_action_at = datetime.now().astimezone().timestamp()
            if decision.action == "on":
                self.tstate.external_on = False
            self._write_config()
        return True

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()


def _parse_iso(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp; naive values are read as UTC."""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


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
                    if "from" in params or "to" in params:
                        self._send(200, app.readings(since=params.get("from"), until=params.get("to")))
                    else:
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