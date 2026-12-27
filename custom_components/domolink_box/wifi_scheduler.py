"""Pure time-window and weekday schedule helpers for DomoLink Box Wi-Fi & Port schedulers."""
from __future__ import annotations

from datetime import datetime
from typing import Any

WEEKDAY_KEYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _parse_hhmm(value: str, fallback: int) -> int:
    parts = str(value or "").strip().split(":")
    if len(parts) != 2:
        return fallback
    try:
        hh = int(parts[0])
        mm = int(parts[1])
    except ValueError:
        return fallback
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return fallback
    return hh * 60 + mm


def is_in_quiet_window(now_hhmm: str, off_hhmm: str, on_hhmm: str) -> bool:
    """Return True if now_hhmm falls inside [off_hhmm, on_hhmm) handling midnight wrap."""
    now_m = _parse_hhmm(now_hhmm, 0)
    off_m = _parse_hhmm(off_hhmm, 23 * 60)
    on_m = _parse_hhmm(on_hhmm, 7 * 60)

    if off_m == on_m:
        return False
    if off_m < on_m:
        return off_m <= now_m < on_m
    return now_m >= off_m or now_m < on_m


def is_rule_in_quiet_window(rule: dict[str, Any], now: datetime | None = None) -> bool:
    """Evaluate a weekday-aware schedule rule (handling midnight wrap across previous weekday)."""
    if not rule or not bool(rule.get("enabled", True)):
        return False
    dt = now or datetime.now()
    off_m = _parse_hhmm(str(rule.get("off_time") or "23:00"), 23 * 60)
    on_m = _parse_hhmm(str(rule.get("on_time") or "07:00"), 7 * 60)
    if off_m == on_m:
        return False

    raw_days = rule.get("days")
    days: set[str] = (
        {str(d).strip().lower() for d in raw_days if str(d).strip().lower() in WEEKDAY_KEYS}
        if isinstance(raw_days, list) and raw_days
        else set(WEEKDAY_KEYS)
    )
    now_m = dt.hour * 60 + dt.minute
    today_key = WEEKDAY_KEYS[dt.weekday()]
    yesterday_key = WEEKDAY_KEYS[(dt.weekday() - 1) % 7]

    if off_m < on_m:
        return today_key in days and (off_m <= now_m < on_m)

    # Midnight wrap: [off_m..24:00) belongs to today_key, [00:00..on_m) belongs to yesterday_key
    if now_m >= off_m:
        return today_key in days
    if now_m < on_m:
        return yesterday_key in days
    return False
