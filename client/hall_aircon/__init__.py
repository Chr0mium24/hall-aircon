"""Hall Aircon API client for NTU dorm aircon (reversed from the app)."""

from .client import (
    BASE_URL,
    POWER_OFF,
    POWER_ON,
    HallAirconClient,
    HallAirconError,
    load_token,
    login_and_save,
    token_age_seconds,
)

__all__ = [
    "BASE_URL",
    "POWER_ON",
    "POWER_OFF",
    "HallAirconClient",
    "HallAirconError",
    "login_and_save",
    "load_token",
    "token_age_seconds",
]
