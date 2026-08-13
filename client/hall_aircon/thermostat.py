"""Thermostat: keep the room near a target temp by cycling the aircon,
with hysteresis and min on/off constraints, logging everything to CSV.

Control law (temp granularity is 1°C):
    temp >= target + hyst   -> power ON  (cooling to setpoint)
    temp <= target - hyst   -> power OFF
    otherwise               -> keep state

Every control action is verified: after sending the command we sleep a few
seconds, read the aircon state back from the API and log the result.

Constraints:
    min_on : a power-on segment must last at least this long before off
    min_off: after power off, at least this long before the next power on

Usage:
    hall-aircon thermostat --target 28 --hysteresis 2 --min-on 5 --min-off 10 \
        --setpoint 22 --until 06:00 --csv data/thermostat.csv
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
import time
from pathlib import Path

from .client import HallAirconClient, HallAirconError, load_token

RATE_PER_MIN = 0.0065  # observed from usage history
VERIFY_DELAY = 6.0     # seconds between command and read-back


def run_thermostat(
    token_file: Path,
    target: float,
    hysteresis: float,
    min_on: float,
    min_off: float,
    setpoint: float,
    until: str | None,
    hours: float | None,
    interval: float,
    csv_path: Path,
    dry_run: bool,
    integral_on: float = 2.0,
    integral_off: float | None = None,
    max_on: float | None = None,
) -> int:
    client = HallAirconClient(token=load_token(token_file))
    end_time = _resolve_end(until, hours)

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path = csv_path.with_suffix(".summary.txt")

    state = None  # None until first read
    last_on = None   # when current ON segment started (epoch)
    last_off = None  # when last OFF action happened (epoch)
    total_on_min = 0.0
    cycles = 0
    errors = 0
    last_tick = None
    excess = 0.0  # integral of (temp - target) while temp > target [deg*min]
    deficit = 0.0  # integral of (target - temp) while temp < target [deg*min]

    # set the cooling setpoint once at start
    if not dry_run:
        try:
            client.set_temperature(setpoint)
        except HallAirconError as e:
            print(f"warn: setpoint {setpoint} failed: {e}")

    fieldnames = [
        "time", "unix", "temp", "target", "power", "action", "verify",
        "total_on_min", "cost_est", "balance", "note",
    ]

    def log_row(w: csv.DictWriter, temp, power, action, verify, balance, note):
        row = {
            "time": dt.datetime.now().strftime("%H:%M:%S"),
            "unix": round(time.time(), 1),
            "temp": temp,
            "target": target,
            "power": power,
            "action": action,
            "verify": verify,
            "total_on_min": round(total_on_min, 1),
            "cost_est": round(total_on_min * RATE_PER_MIN, 4),
            "balance": balance,
            "note": note,
        }
        w.writerow(row)
        f.flush()
        print(
            f"[{row['time']}] temp={temp} power={power} {action or 'hold'}"
            f"{(' ' + verify) if verify else ''} on={row['total_on_min']}min "
            f"cost={row['cost_est']}",
            flush=True,
        )

    def read_state():
        me = client.get_me()
        data = me.get("data") or {}
        ac = data.get("aircon") or {}
        return ac, data.get("balance")

    def act(on: bool, w: csv.DictWriter):
        """Send command, wait, read back, log verify row. Returns (ok, temp, balance)."""
        nonlocal state, last_on, last_off, total_on_min, cycles
        want = "ON" if on else "OFF"
        if dry_run:
            print(f"[{_now()}] DRY-RUN would power {want}", flush=True)
            return True, None, None
        try:
            client.power(on)
        except HallAirconError as e:
            ac, bal = read_state()
            log_row(w, ac.get("current_temperature"), ac.get("power"),
                    want + "-FAIL", "fail", bal, f"cmd error: {e}")
            return False, ac.get("current_temperature"), bal
        time.sleep(VERIFY_DELAY)
        ac, bal = read_state()
        actual = ac.get("power")
        ok = actual == (1 if on else 0)
        # bookkeeping on success (or even if state matches target)
        if on and actual == 1:
            state, last_on, cycles = "ON", time.time(), cycles + 1
            action, verify, note = "ON", "ok", ""
        elif not on and actual == 0:
            if state == "ON" and last_on is not None:
                total_on_min += (time.time() - last_on) / 60
            state, last_on, last_off = "OFF", None, time.time()
            action, verify, note = "OFF", "ok", ""
        else:
            action = want + "-FAIL"
            verify = "fail"
            note = f"power readback={actual}, expected {1 if on else 0}"
            state = "ON" if actual == 1 else "OFF"
            if actual == 1:
                last_on = time.time()
        log_row(w, ac.get("current_temperature"), actual, action, verify, bal, note)
        return ok, ac.get("current_temperature"), bal

    with open(csv_path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        if csv_path.stat().st_size == 0:
            w.writeheader()
        try:
            while time.time() < end_time:
                t = time.time()
                try:
                    ac, bal = read_state()
                    errors = 0
                except HallAirconError as e:
                    errors += 1
                    print(f"[{_now()}] read error: {e} (retrying)", flush=True)
                    if errors > 10:
                        print("too many errors, aborting", flush=True)
                        return 1
                    time.sleep(interval)
                    continue

                temp = ac.get("current_temperature")
                power = ac.get("power")
                if state is None:
                    state = "ON" if power == 1 else "OFF"
                    if state == "ON":
                        last_on = t
                        if (
                            temp is not None
                            and isinstance(temp, (int, float))
                            and temp <= target - hysteresis
                        ):
                            # resumed with AC already on AND temp already at/below
                            # the hard-off threshold -> it has clearly been on for
                            # a while, switch off immediately instead of waiting
                            # out min_on from zero
                            log_row(w, temp, power, "", "", bal, "init(resume, force-off)")
                            act(False, w)
                            continue
                    log_row(w, temp, power, "", "", bal, "init")

                # --- integral of over/under target (deg*min) ---
                if temp is not None and isinstance(temp, (int, float)):
                    dt_min = (t - last_tick) / 60 if last_tick else 0
                    last_tick = t
                    if temp > target:
                        excess += (temp - target) * dt_min
                    else:
                        excess = 0.0
                    if temp < target:
                        deficit += (target - temp) * dt_min
                    else:
                        deficit = 0.0

                acted = False
                if temp is not None and isinstance(temp, (int, float)):
                    if state == "OFF" and (
                        temp >= target + hysteresis or excess >= integral_on
                    ):
                        if last_off is None or t - last_off >= min_off * 60:
                            acted = True
                            excess = 0.0
                            act(True, w)
                    elif state == "ON":
                        on_for = (t - last_on) / 60 if last_on else 0.0
                        if temp is not None and temp <= target - hysteresis:
                            if on_for >= min_on:
                                acted = True
                                deficit = 0.0
                                act(False, w)
                        elif integral_off and deficit >= integral_off:
                            if on_for >= min_on:
                                acted = True
                                deficit = 0.0
                                act(False, w)
                        elif max_on and on_for >= max_on:
                            # hard cap: never let a single segment exceed max_on
                            acted = True
                            deficit = 0.0
                            act(False, w)
                if not acted:
                    note = ""
                    if state == "OFF" and temp and temp > target:
                        note = f"excess={excess:.1f}"
                    log_row(w, temp, power, "", "", bal, note)
                time.sleep(interval)
        except KeyboardInterrupt:
            print("interrupted", flush=True)
        finally:
            if state == "ON" and last_on is not None:
                total_on_min += (time.time() - last_on) / 60
            if not dry_run and state == "ON":
                try:
                    client.power_off()
                    time.sleep(VERIFY_DELAY)
                    ac, _ = read_state()
                    print(f"[{_now()}] final power OFF (readback={ac.get('power')})", flush=True)
                except HallAirconError as e:
                    print(f"final power off failed: {e}", flush=True)

            summary = (
                f"ended={dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"target={target}C hysteresis={hysteresis} -> ON>={target+hysteresis}C, OFF<={target-hysteresis}C\n"
                f"min_on={min_on}m min_off={min_off}m setpoint={setpoint}C\n"
                f"total_on={total_on_min:.1f} min  cycles={cycles}  "
                f"cost_est={total_on_min * RATE_PER_MIN:.3f} (rate {RATE_PER_MIN}/min)\n"
            )
            print(summary, flush=True)
            summary_path.write_text(summary)

    return 0


def _resolve_end(until: str | None, hours: float | None) -> float:
    if until:
        hh, mm = map(int, until.split(":"))
        end = dt.datetime.now().replace(hour=hh, minute=mm, second=0, microsecond=0)
        if end <= dt.datetime.now():
            end += dt.timedelta(days=1)
        return end.timestamp()
    if hours:
        return time.time() + hours * 3600
    raise SystemExit("give --until HH:MM or --hours N")


def _now() -> str:
    return dt.datetime.now().strftime("%H:%M:%S")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hall-aircon-thermostat", description=__doc__)
    p.add_argument("--token-file", type=Path, default=Path.home() / ".hall_aircon_token")
    p.add_argument("--target", type=float, default=28.0, help="room temp to maintain")
    p.add_argument("--hysteresis", type=float, default=2.0, help="+/- band around target")
    p.add_argument("--min-on", type=float, default=5.0, help="min minutes per ON segment")
    p.add_argument("--min-off", type=float, default=10.0, help="min minutes between power actions")
    p.add_argument("--setpoint", type=float, default=22.0, help="AC cooling setpoint")
    p.add_argument("--until", default=None, help="end at HH:MM (e.g. 06:00)")
    p.add_argument("--hours", type=float, default=None, help="run for N hours")
    p.add_argument("--interval", type=float, default=60.0, help="control loop period (s)")
    p.add_argument(
        "--integral-on", type=float, default=2.0,
        help="deg*min of over-target before forcing ON (e.g. 29C for 2 min = 2)",
    )
    p.add_argument(
        "--integral-off", type=float, default=None,
        help="optional: deg*min of under-target before forcing OFF",
    )
    p.add_argument(
        "--max-on", type=float, default=None,
        help="hard cap: max minutes per single ON segment",
    )
    p.add_argument("--csv", type=Path, default=Path("data/thermostat.csv"))
    p.add_argument("--dry-run", action="store_true", help="log decisions without controlling")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.until and not args.hours:
        print("give --until HH:MM or --hours N", file=sys.stderr)
        return 2
    return run_thermostat(
        args.token_file, args.target, args.hysteresis, args.min_on, args.min_off,
        args.setpoint, args.until, args.hours, args.interval, args.csv, args.dry_run,
        integral_on=args.integral_on, integral_off=args.integral_off, max_on=args.max_on,
    )


if __name__ == "__main__":
    raise SystemExit(main())
