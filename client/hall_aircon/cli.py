"""Hall Aircon control + scheduler CLI.

Examples:
    # login (saves token to ~/.hall_aircon_token)
    hall-aircon login user@example.com --password '...' [--token-file PATH]

    # one-shot control
    hall-aircon power on
    hall-aircon power off
    hall-aircon temp 24
    hall-aircon fan 3
    hall-aircon flap 1
    hall-aircon me

    # schedule: run power on at 07:30 and off at 23:00, repeat daily
    hall-aircon schedule --at "07:30 on" --at "23:00 off"
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from .client import (
    HallAirconClient,
    HallAirconError,
    load_token,
    login_and_save,
    token_age_seconds,
)

DEFAULT_TOKEN_FILE = Path(os.environ.get("HALL_AIRCON_TOKEN_FILE", "~/.hall_aircon_token")).expanduser()
# Re-login if the saved token is older than this (be conservative; server TTL unknown)
TOKEN_MAX_AGE = 7 * 24 * 3600


def _client(token_file: Path) -> HallAirconClient:
    token = load_token(token_file)
    if not token:
        sys.exit("no token found — run 'hall-aircon login <email> --password ...' first")
    return HallAirconClient(token=token)


def cmd_login(args: argparse.Namespace) -> int:
    password = args.password or os.environ.get("HALL_AIRCON_PASSWORD")
    if not password:
        password = os.environ.get("HALL_AIRCON_PASSWORD") or _prompt_password()
    client = HallAirconClient()
    if args.password_channel:
        token = client.login(args.email, password)
    else:
        token = client.login_student(args.email, args.email, password)
    Path(args.token_file).write_text(token)
    print(f"logged in, token saved to {args.token_file} ({len(token)} chars)")
    return 0


def _prompt_password() -> str:
    import getpass

    return getpass.getpass("password: ")


def cmd_power(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    on = args.state.lower() in ("on", "1", "true", "yes")
    resp = client.power(on)
    print(f"power {'on' if on else 'off'} -> {resp}")
    return 0


def cmd_temp(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    resp = client.set_temperature(args.celsius)
    print(f"setpoint {args.celsius} -> {resp}")
    return 0


def cmd_fan(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    resp = client.set_fanstep(args.step)
    print(f"fanstep {args.step} -> {resp}")
    return 0


def cmd_flap(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    resp = client.set_flap(args.flap)
    print(f"flap {args.flap} -> {resp}")
    return 0


def cmd_me(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    resp = client.get_me()
    data = resp.get("data") or {}
    print(f"user: {data.get('firstname')} {data.get('lastname')} <{data.get('email')}>  balance={data.get('balance')}")
    for ac in client.get_aircons():
        hall = (ac.get("hall") or {}).get("hall_name")
        room = (ac.get("room") or {}).get("room_name")
        print(
            f"  aircon id={ac.get('id')} code={ac.get('aircon_code')} hall={hall} "
            f"room={room} power={ac.get('power')} mode={ac.get('mode')} setpoint={ac.get('setpoint')} "
            f"cur_temp={ac.get('current_temperature')} fanstep={ac.get('fanstep')} flap={ac.get('flap')} "
            f"default={ac.get('default_account')} status={ac.get('status')} comm={ac.get('comm_stat')}"
        )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Compact status: balance + per-aircon temps & power."""
    client = _client(args.token_file)
    data = (client.get_me().get("data")) or {}
    print(f"balance: {data.get('balance')}")
    for ac in client.get_aircons():
        room = (ac.get("room") or {}).get("room_name")
        print(
            f"  {room}: power={'ON' if ac.get('power') == 1 else 'OFF'} "
            f"mode={ac.get('mode')} setpoint={ac.get('setpoint')} "
            f"current_temp={ac.get('current_temperature')} "
            f"fanstep={ac.get('fanstep')} flap={ac.get('flap')} "
            f"comm_stat={ac.get('comm_stat')}"
        )
    return 0


def cmd_balance(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    data = (client.get_me().get("data")) or {}
    print(f"balance: {data.get('balance')}")
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    resp = client.usage_history(limit=args.limit, offset=args.offset)
    data = resp.get("data") or []
    if isinstance(data, dict):
        data = data.get("usage") or data.get("history") or []
    if not data:
        print("no usage records")
        return 0
    for row in data:
        dur = row.get("duration")
        print(
            f"  {row.get('starttime','?')[:16]}  dur={dur}m  amount={row.get('amount')}  "
            f"rate={row.get('rate')}  aircon={row.get('aircon_name')}"
        )
    return 0


def cmd_logout(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    resp = client.logout()
    print(f"logout -> {resp}")
    # token is now invalid server-side; drop the local copy
    try:
        args.token_file.unlink()
        print(f"removed local token {args.token_file}")
    except FileNotFoundError:
        pass
    return 0


def cmd_pair(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    resp = client.pair(args.code)
    print(f"pair -> {resp}")
    return 0


def cmd_default(args: argparse.Namespace) -> int:
    client = _client(args.token_file)
    resp = client.set_default(args.code)
    print(f"set default -> {resp}")
    return 0


# ------------------------------------------------------------------ schedule

async def _schedule_loop(token_file: Path, schedule: list[tuple[str, str]]) -> int:
    """schedule: list of (HH:MM, action) with action in {on, off, temp:N, fan:N, flap:N}."""
    client = HallAirconClient(token=load_token(token_file))
    while True:
        now = asyncio.get_event_loop().time()
        # compute seconds until next minute boundary, check every 30s
        import datetime as dt

        cur = dt.datetime.now()
        for hhmm, action in schedule:
            h, m = map(int, hhmm.split(":"))
            target = cur.replace(hour=h, minute=m, second=0, microsecond=0)
            if target <= cur < target + dt.timedelta(seconds=35):
                if token_age_seconds(token_file) > TOKEN_MAX_AGE:
                    print("token too old, refresh via 'hall-aircon login'")
                try:
                    _run_action(client, action)
                except HallAirconError as e:
                    print(f"scheduled action {action} failed: {e}")
        await asyncio.sleep(30)


def _run_action(client: HallAirconClient, action: str) -> None:
    if action in ("on", "off"):
        resp = client.power(action == "on")
        print(f"[{_now()}] power {action} -> {resp}")
    elif action.startswith("temp:"):
        resp = client.set_temperature(float(action.split(":", 1)[1]))
        print(f"[{_now()}] {action} -> {resp}")
    elif action.startswith("fan:"):
        resp = client.set_fanstep(int(action.split(":", 1)[1]))
        print(f"[{_now()}] {action} -> {resp}")
    elif action.startswith("flap:"):
        resp = client.set_flap(int(action.split(":", 1)[1]))
        print(f"[{_now()}] {action} -> {resp}")
    else:
        print(f"[{_now()}] unknown action: {action}")


def _now() -> str:
    import datetime as dt

    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def cmd_schedule(args: argparse.Namespace) -> int:
    token_file = args.token_file
    schedule = []
    for item in args.at:
        if " " not in item:
            sys.exit(f"bad --at '{item}', use 'HH:MM action' e.g. '07:30 on'")
        hhmm, action = item.split(" ", 1)
        schedule.append((hhmm, action))
    print(f"scheduling {schedule}; press Ctrl+C to stop")
    try:
        asyncio.run(_schedule_loop(token_file, schedule))
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hall-aircon", description="NTU Hall Aircon HTTP client (reversed from the app)")
    p.add_argument("--token-file", type=Path, default=DEFAULT_TOKEN_FILE)
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("login", help="login (student AD chain by default), save token")
    sp.add_argument("email")
    sp.add_argument("--password", default=None)
    sp.add_argument(
        "--password-channel",
        action="store_true",
        help="use auth/login password channel instead of the student AD flow",
    )
    sp.set_defaults(fn=cmd_login)

    sp = sub.add_parser("power", help="power on/off")
    sp.add_argument("state", choices=["on", "off"])
    sp.set_defaults(fn=cmd_power)

    sp = sub.add_parser("temp", help="set temperature (setpoint)")
    sp.add_argument("celsius", type=float)
    sp.set_defaults(fn=cmd_temp)

    sp = sub.add_parser("fan", help="set fan speed (fanstep)")
    sp.add_argument("step", type=int)
    sp.set_defaults(fn=cmd_fan)

    sp = sub.add_parser("flap", help="set swing (flap)")
    sp.add_argument("flap", type=int)
    sp.set_defaults(fn=cmd_flap)

    sp = sub.add_parser("me", help="show user + aircon list")
    sp.set_defaults(fn=cmd_me)

    sp = sub.add_parser("status", help="compact status: balance + temps + power")
    sp.set_defaults(fn=cmd_status)

    sp = sub.add_parser("balance", help="show wallet balance")
    sp.set_defaults(fn=cmd_balance)

    sp = sub.add_parser("history", help="show usage history")
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--offset", type=int, default=0)
    sp.set_defaults(fn=cmd_history)

    sp = sub.add_parser("logout", help="logout (invalidates the token)")
    sp.set_defaults(fn=cmd_logout)

    sp = sub.add_parser("pair", help="bind an aircon by code")
    sp.add_argument("code")
    sp.set_defaults(fn=cmd_pair)

    sp = sub.add_parser("default", help="set default aircon by code")
    sp.add_argument("code")
    sp.set_defaults(fn=cmd_default)

    sp = sub.add_parser("schedule", help="repeating daily schedule, e.g. --at '07:30 on' --at '23:00 off'")
    sp.add_argument("--at", action="append", required=True, metavar="HH:MM ACTION")
    sp.set_defaults(fn=cmd_schedule)

    from .experiment import run_experiment as _run_experiment

    sp = sub.add_parser(
        "experiment",
        help="temp experiment: power on at setpoint, sample temperature, auto power off, plot curve",
    )
    sp.add_argument("--minutes", type=float, default=10)
    sp.add_argument("--setpoint", type=float, default=22)
    sp.add_argument("--interval", type=float, default=30)
    sp.add_argument("--out", type=Path, default=Path("/tmp/hall_aircon_temp.png"))
    sp.set_defaults(fn=lambda a: _run_experiment(a.token_file, a.minutes, a.setpoint, a.interval, a.out))

    from .thermostat import run_thermostat as _run_thermostat

    sp = sub.add_parser(
        "thermostat",
        help="hysteresis thermostat: keep room at target by cycling AC, min on/off constraints, CSV log",
    )
    sp.add_argument("--target", type=float, default=28.0)
    sp.add_argument("--hysteresis", type=float, default=2.0)
    sp.add_argument("--min-on", type=float, default=5.0)
    sp.add_argument("--min-off", type=float, default=10.0)
    sp.add_argument("--setpoint", type=float, default=22.0)
    sp.add_argument("--until", default=None)
    sp.add_argument("--hours", type=float, default=None)
    sp.add_argument("--interval", type=float, default=60.0)
    sp.add_argument("--csv", type=Path, default=Path("data/thermostat.csv"))
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--integral-on", type=float, default=2.0)
    sp.add_argument("--integral-off", type=float, default=None)
    sp.add_argument("--max-on", type=float, default=None)
    sp.set_defaults(fn=lambda a: _run_thermostat(
        a.token_file, a.target, a.hysteresis, a.min_on, a.min_off,
        a.setpoint, a.until, a.hours, a.interval, a.csv, a.dry_run,
        integral_on=a.integral_on, integral_off=a.integral_off, max_on=a.max_on,
    ))

    from .plot import plot as _plot

    sp = sub.add_parser("plot", help="plot a thermostat CSV")
    sp.add_argument("csv", type=Path)
    sp.add_argument("--out", type=Path, default=None)
    sp.set_defaults(fn=lambda a: _plot(a.csv, a.out or a.csv.with_suffix(".png")))

    from .web_app import serve as _serve_web

    sp = sub.add_parser("web", help="start LAN web controller and temperature monitor")
    sp.add_argument("--host", default="0.0.0.0")
    sp.add_argument("--port", type=int, default=8080)
    sp.add_argument("--data-dir", type=Path, default=Path("~/.hall-aircon-web").expanduser())
    sp.set_defaults(fn=lambda a: _serve_web(a.token_file, a.data_dir, a.host, a.port))

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except HallAirconError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
