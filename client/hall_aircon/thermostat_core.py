"""Pure thermostat decision logic — no I/O, no threads.

Shared decision core for the web panel (and reusable from elsewhere). The
control law is a hysteresis band around the room target, gated by a daily
active window and two-sided minimum-duration debouncing:

    inside the active window:
        AC off and temp > target + hysteresis -> power ON   (respects min_off)
        AC on  and temp < target - hysteresis -> power OFF  (respects min_on)
    outside the window:
        no cycling; if the thermostat itself started the AC (and no manual
        override happened since), the AC is shut down once at window end

`last_action` / `last_action_at` describe the thermostat's own most recent
action ("on"/"off"), persisted by the caller so debouncing survives restarts.
`external_on` means the AC switched on without the thermostat since the
thermostat's last off — manual sessions are never shut down at window end.

Timestamps are epoch seconds. `now` must be a timezone-aware datetime on the
server's local clock (the same one the window is compared against).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

DEFAULT_WINDOW_START = "00:00"  # inclusive
DEFAULT_WINDOW_END = "23:59"    # exclusive
# start == end means active all day


def parse_hhmm(value: str) -> int:
    """Parse "HH:MM" (or "H:MM") into minutes-of-day; raise ValueError otherwise."""
    text = str(value).strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"invalid time {value!r}, expected HH:MM")
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError(f"invalid time {value!r}, expected HH:MM") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"invalid time {value!r}")
    return hour * 60 + minute


def in_active_window(now: datetime, start: str, end: str) -> bool:
    """True if `now` falls inside the [start, end) daily window.

    start > end wraps past midnight (e.g. 22:00 -> 07:00); start == end is
    interpreted as active all day.
    """
    start_min, end_min = parse_hhmm(start), parse_hhmm(end)
    if start_min == end_min:
        return True
    now_min = now.hour * 60 + now.minute
    if start_min < end_min:
        return start_min <= now_min < end_min
    return now_min >= start_min or now_min < end_min


@dataclass
class ThermostatState:
    """Debounce/session bookkeeping, persisted by the caller."""

    last_action: str | None = None    # "on" | "off" | None — our own last action
    last_action_at: float | None = None  # epoch seconds
    external_on: bool = False         # AC switched on without us since our last off


@dataclass(frozen=True)
class Decision:
    action: str | None  # "on" | "off" | None
    reason: str = ""    # over_band / under_band / window_end_off / min_on_wait / ...
    in_window: bool = False


def decide(
    now: datetime,
    temp: float | None,
    power_on: bool,
    *,
    target: float,
    hysteresis: float,
    window_start: str,
    window_end: str,
    min_on_minutes: float,
    min_off_minutes: float,
    state: ThermostatState,
) -> Decision:
    """Return the control action (or None) for one control tick.

    Edge semantics match the CLI thermostat (integer °C sensor):
    ON at temp >= target + hysteresis, OFF at temp <= target - hysteresis.
    """
    window = in_active_window(now, window_start, window_end)
    if temp is None:
        return Decision(None, "no_temp", window)
    if not window:
        # Once per session: shut the AC down if the thermostat was the one
        # that started it. Manual sessions (external_on) are left alone.
        if power_on and not state.external_on and state.last_action == "on":
            return Decision("off", "window_end_off", False)
        return Decision(None, "outside_window", window)

    now_ts = now.timestamp()
    if not power_on:
        if temp >= target + hysteresis:
            if (
                state.last_action == "off"
                and state.last_action_at is not None
                and now_ts - state.last_action_at < min_off_minutes * 60
            ):
                return Decision(None, "min_off_wait", True)
            return Decision("on", "over_band", window)
    elif temp <= target - hysteresis:
        on_for_known = state.last_action == "on" and state.last_action_at is not None
        if on_for_known and now_ts - state.last_action_at < min_on_minutes * 60:
            return Decision(None, "min_on_wait", window)
        return Decision("off", "under_band", window)
    return Decision(None, "", window)