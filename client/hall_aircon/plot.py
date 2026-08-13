"""Plot a thermostat CSV (data/thermostat-*.csv): temp curve, target band,
power-state shading, ON/OFF action markers.

Usage: hall-aircon plot <csv> [--out out.png]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from pathlib import Path


def plot(csv_path: Path, out: Path) -> int:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    rows: list[tuple[dt.datetime, int, int, str, str, float]] = []
    target = 28.0
    with open(csv_path) as f:
        for r in csv.DictReader(f):
            try:
                temp = int(r["temp"])
                power = int(r["power"])
                target = float(r["target"])
            except (ValueError, KeyError, TypeError):
                continue
            rows.append((dt.datetime.strptime(r["time"], "%H:%M:%S"), temp, power, r["action"], r["verify"], target))
    if not rows:
        print("no valid rows", file=sys.stderr)
        return 1

    t0 = rows[0][0]
    x = [t for t, *_ in rows]  # datetime axis (crosses midnight fine)
    temps = [r[1] for r in rows]
    powers = [r[2] for r in rows]
    target = rows[0][5]

    fig, ax = plt.subplots(figsize=(13, 5.5))
    ax.set_facecolor("#f7f7f7")

    # AC-on shading
    i = 0
    while i < len(x):
        if powers[i] == 1:
            j = i
            while j + 1 < len(x) and powers[j + 1] == 1:
                j += 1
            ax.axvspan(x[i], x[min(j + 1, len(x) - 1)], color="#4dabf7", alpha=0.25, lw=0)
            i = j + 1
        else:
            i += 1

    ax.plot(x, temps, marker=".", ms=4, lw=1.2, color="#d6336c", label="room temp")
    ax.axhline(target, color="black", lw=1, alpha=0.7, label=f"target {target:g}°C")
    ax.axhspan(target - 2, target + 2, color="green", alpha=0.05, label="hard band ±2")

    for i, (_, temp, _, act, verify, _) in enumerate(rows):
        if act in ("ON", "OFF") or "FAIL" in act:
            color = "green" if act == "ON" else "red"
            dy = 12 if act == "ON" else -14
            ax.annotate(
                f"{act} {verify or ''}".strip(),
                (x[i], temp),
                xytext=(0, dy),
                textcoords="offset points",
                color=color,
                fontsize=8,
                ha="center",
                fontweight="bold",
            )

    ax.set_xlabel("time")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax.xaxis.set_major_locator(mdates.AutoDateLocator())
    ax.set_ylabel("°C")
    ax.set_ylim(min(temps) - 1, max(temps) + 1)
    ax.set_title(f"Thermostat night run {csv_path.name} (blue = AC on)")
    ax.legend(loc="upper right")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out, dpi=120)
    print(f"saved {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hall-aircon-plot")
    p.add_argument("csv", type=Path)
    p.add_argument("--out", type=Path, default=None)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = args.out or args.csv.with_suffix(".png")
    return plot(args.csv, out)


if __name__ == "__main__":
    raise SystemExit(main())
