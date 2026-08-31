"""Tests for thermostat_core: time windows, hysteresis decisions, debouncing."""

from __future__ import annotations

import datetime as dt
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # client/

from hall_aircon.thermostat_core import (  # noqa: E402
    Decision,  # noqa: F401
    ThermostatState,
    in_active_window,
    parse_hhmm,
    decide,
)


def at(hour: int, minute: int = 0) -> dt.datetime:
    """Fixed datetime on a tz-aware clock (window logic is zone-agnostic)."""
    return dt.datetime(2026, 8, 31, hour, minute, tzinfo=dt.timezone.utc)


class TestParseHhmm(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(parse_hhmm("00:00"), 0)
        self.assertEqual(parse_hhmm("08:30"), 510)
        self.assertEqual(parse_hhmm("23:59"), 1439)
        self.assertEqual(parse_hhmm(" 7:05 "), 425)
        self.assertEqual(parse_hhmm("0:0"), 0)

    def test_invalid(self):
        for bad in ("", "8", "24:00", "12:60", "abc", "12-30", "12:30:00", ""):
            with self.assertRaises(ValueError):
                parse_hhmm(bad)


class TestWindow(unittest.TestCase):
    def test_normal_range(self):
        s, e = "08:00", "23:00"
        self.assertTrue(in_active_window(at(8, 0), s, e))    # start inclusive
        self.assertTrue(in_active_window(at(12), s, e))
        self.assertFalse(in_active_window(at(23, 0), s, e))  # end exclusive
        self.assertFalse(in_active_window(at(5), s, e))

    def test_overnight_range(self):
        s, e = "22:00", "07:00"
        for hour, minute in ((22, 15), (23, 59), (0, 0), (3, 30), (6, 59)):
            self.assertTrue(in_active_window(at(hour, minute), s, e), (hour, minute))
        for hour, minute in ((7, 0), (12, 0), (21, 59)):
            self.assertFalse(in_active_window(at(hour, minute), s, e), (hour, minute))

    def test_equal_means_all_day(self):
        self.assertTrue(in_active_window(at(3, 21), "09:00", "09:00"))
        self.assertTrue(in_active_window(at(23), "09:00", "09:00"))


class TestDecide(unittest.TestCase):
    def base(self, **over):
        kwargs = dict(
            target=28.0,
            hysteresis=1.0,
            window_start="00:00",
            window_end="23:59",
            min_on_minutes=5.0,
            min_off_minutes=10.0,
            state=ThermostatState(),
        )
        kwargs.update(over)
        return kwargs

    def test_turn_on_over_band(self):
        d = decide(at(12), temp=29.0, power_on=False, **self.base())
        self.assertEqual(d.action, "on")
        self.assertEqual(d.reason, "over_band")

    def test_no_action_inside_band(self):
        d = decide(at(12), temp=28.0, power_on=False, **self.base())
        self.assertIsNone(d.action)
        d = decide(at(12), temp=27.5, power_on=True, **self.base())
        self.assertIsNone(d.action)

    def test_turn_off_under_band(self):
        d = decide(at(12), temp=26.9, power_on=True, **self.base())
        self.assertEqual(d.action, "off")

    def test_min_off_blocks_reon(self):
        st = ThermostatState(last_action="off", last_action_at=at(11, 55).timestamp())
        d = decide(at(12), temp=30.0, power_on=False, state=st, **{k: v for k, v in self.base().items() if k != "state"})
        self.assertIsNone(d.action)
        self.assertEqual(d.reason, "min_off_wait")

    def test_min_off_expires(self):
        st = ThermostatState(last_action="off", last_action_at=at(11, 49).timestamp())
        d = decide(at(12), temp=30.0, power_on=False, state=st, **{k: v for k, v in self.base().items() if k != "state"})
        self.assertEqual(d.action, "on")

    def test_min_on_blocks_off(self):
        st = ThermostatState(last_action="on", last_action_at=at(11, 58).timestamp())
        d = decide(at(12), temp=25.0, power_on=True, state=st, **{k: v for k, v in self.base().items() if k != "state"})
        self.assertIsNone(d.action)
        self.assertEqual(d.reason, "min_on_wait")

    def test_min_on_does_not_block_unknown_on_segment(self):
        st = ThermostatState(last_action="off", last_action_at=None)  # AC on, we didn't start it
        d = decide(at(12), temp=25.0, power_on=True, state=st, **{k: v for k, v in self.base().items() if k != "state"})
        self.assertEqual(d.action, "off")

    def test_outside_window_idle(self):
        d = decide(at(23, 30), temp=31.0, power_on=False, window_start="08:00", window_end="23:00",
                   state=ThermostatState(), **{k: v for k, v in self.base().items()
                                               if k not in ("window_start", "window_end", "state")})
        self.assertIsNone(d.action)
        self.assertEqual(d.reason, "outside_window")
        self.assertFalse(d.in_window)

    def test_window_end_shuts_down_own_session(self):
        over = {k: v for k, v in self.base().items() if k not in ("window_start", "window_end", "state")}
        st = ThermostatState(last_action="on", last_action_at=at(22, 50).timestamp())
        d = decide(at(23, 1), temp=26.0, power_on=True, window_start="08:00", window_end="23:00", state=st, **over)
        self.assertEqual(d.action, "off")
        self.assertEqual(d.reason, "window_end_off")

    def test_window_end_spares_manual_session(self):
        over = {k: v for k, v in self.base().items() if k not in ("window_start", "window_end", "state")}
        st = ThermostatState(last_action="on", last_action_at=at(22, 50).timestamp(), external_on=True)
        d = decide(at(23, 1), temp=26.0, power_on=True, window_start="08:00", window_end="23:00", state=st, **over)
        self.assertIsNone(d.action)

    def test_window_end_spares_manual_reon_after_own_off(self):
        """We turned it off earlier; a later (manual) on-session is not ours to kill."""
        over = {k: v for k, v in self.base().items() if k not in ("window_start", "window_end", "state")}
        st = ThermostatState(last_action="off", last_action_at=at(21).timestamp())
        d = decide(at(23, 1), temp=27.0, power_on=True, window_start="08:00", window_end="23:00", state=st, **over)
        self.assertIsNone(d.action)

    def test_none_temp_is_noop(self):
        d = decide(at(12), temp=None, power_on=False, **self.base())
        self.assertIsNone(d.action)
        self.assertEqual(d.reason, "no_temp")

    def test_window_end_off_instantly_after_late_start(self):
        over = {k: v for k, v in self.base().items() if k not in ("window_start", "window_end", "state")}
        st = ThermostatState(last_action="on", last_action_at=at(22, 59).timestamp())
        d = decide(at(23, 30), temp=27.0, power_on=True, window_start="08:00", window_end="23:00", state=st, **over)
        self.assertEqual((d.action, d.reason), ("off", "window_end_off"))


if __name__ == "__main__":
    unittest.main()