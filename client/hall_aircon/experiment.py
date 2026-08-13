"""Temperature experiment: power on at a setpoint, sample current_temperature,
auto power off after N minutes, plot a curve.

Usage:
    hall-aircon experiment --minutes 10 --setpoint 22 --interval 30 --out /tmp/ac.png
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
import time
from pathlib import Path

from .client import HallAirconClient, HallAirconError, load_token


def run_experiment(
    token_file: Path,
    minutes: float,
    setpoint: float,
    interval: float,
    out_png: Path,
) -> int:
    client = HallAirconClient(token=load_token(token_file))
    out_csv = out_png.with_suffix(".csv")

    print(f"[{_now()}] setting setpoint {setpoint} and powering ON")
    client.set_temperature(setpoint)
    time.sleep(2)
    client.power_on()

    rows: list[dict] = []
    start = time.time()
    try:
        while time.time() - start < minutes * 60:
            me = client.get_me()
            ac = ((me.get("data") or {}).get("aircon")) or {}
            row = {
                "t": time.time(),
                "time": dt.datetime.now().strftime("%H:%M:%S"),
                "power": ac.get("power"),
                "current_temperature": ac.get("current_temperature"),
                "setpoint": ac.get("setpoint"),
                "comm_stat": ac.get("comm_stat"),
                "mode": ac.get("mode"),
            }
            rows.append(row)
            print(
                f"[{row['time']}] power={row['power']} temp={row['current_temperature']} "
                f"setpoint={row['setpoint']} comm={row['comm_stat']}",
                flush=True,
            )
            time.sleep(interval)
    finally:
        print(f"[{_now()}] powering OFF")
        try:
            client.power_off()
        except HallAirconError as e:
            print(f"power off failed: {e}")

    with open(out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    plot(rows, out_png)
    print(f"CSV: {out_csv}")
    print(f"PNG: {out_png}")
    return 0


def plot(rows: list[dict], out_png: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    times = [r["time"] for r in rows]
    temps = [r["current_temperature"] for r in rows]
    # only plot a label every ~5 points
    ticks = list(range(0, len(times), max(1, len(times) // 8)))

    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(range(len(temps)), temps, marker="o", ms=4, lw=1.5, label="current_temperature")
    ax.axhline(rows[0]["setpoint"], color="r", ls="--", lw=1, label=f"setpoint {rows[0]['setpoint']}")
    ax.set_xticks(ticks)
    ax.set_xticklabels([times[i] for i in ticks], rotation=30, fontsize=8)
    ax.set_xlabel("time")
    ax.set_ylabel("°C")
    ax.set_title("Hall Aircon: 10 min @ setpoint, 30s sampling")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(out_png, dpi=110)
    print(f"plotted {len(rows)} samples")


def _now() -> str:
    return dt.datetime.now().strftime("%H:%M:%S")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hall-aircon-experiment", description=__doc__)
    p.add_argument("--token-file", type=Path, default=Path.home() / ".hall_aircon_token")
    p.add_argument("--minutes", type=float, default=10)
    p.add_argument("--setpoint", type=float, default=22)
    p.add_argument("--interval", type=float, default=30)
    p.add_argument("--out", type=Path, default=Path("/tmp/hall_aircon_temp.png"))
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run_experiment(args.token_file, args.minutes, args.setpoint, args.interval, args.out)
    except HallAirconError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
