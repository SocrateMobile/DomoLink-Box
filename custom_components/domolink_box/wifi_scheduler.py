"""Pure time-window, multi-slot, and weekday schedule helpers for DomoLink Box."""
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


def _slot_matches_today(slot: dict[str, Any], now_m: int) -> bool:
    """Check whether a slot belonging to today covers now_m (same-day or start before midnight)."""
    off_m = _parse_hhmm(str(slot.get("off") or slot.get("off_time") or ""), -1)
    on_m = _parse_hhmm(str(slot.get("on") or slot.get("on_time") or ""), -1)
    if off_m < 0 or on_m < 0 or off_m == on_m:
        return False
    if off_m < on_m:
        return off_m <= now_m < on_m
    # Midnight wrap: [off_m..24:00) belongs to today
    return now_m >= off_m


def _slot_matches_from_yesterday(slot: dict[str, Any], now_m: int) -> bool:
    """Check whether a midnight-wrapping slot from yesterday still covers now_m (< on_m)."""
    off_m = _parse_hhmm(str(slot.get("off") or slot.get("off_time") or ""), -1)
    on_m = _parse_hhmm(str(slot.get("on") or slot.get("on_time") or ""), -1)
    if off_m < 0 or on_m < 0 or off_m <= on_m:
        return False
    return now_m < on_m


def is_rule_in_quiet_window(rule: dict[str, Any], now: datetime | None = None) -> bool:
    """Evaluate a single-slot or multi-slot weekday schedule rule (handling midnight wrap)."""
    if not rule or not bool(rule.get("enabled", True)):
        return False
    dt = now or datetime.now()
    now_m = dt.hour * 60 + dt.minute
    today_key = WEEKDAY_KEYS[dt.weekday()]
    yesterday_key = WEEKDAY_KEYS[(dt.weekday() - 1) % 7]

    day_slots = rule.get("day_slots")
    if isinstance(day_slots, dict) and day_slots:
        for slot in day_slots.get(today_key) or []:
            if isinstance(slot, dict) and _slot_matches_today(slot, now_m):
                return True
        for slot in day_slots.get(yesterday_key) or []:
            if isinstance(slot, dict) and _slot_matches_from_yesterday(slot, now_m):
                return True
        return False

    # Legacy v4.7.0 single-slot format (days + off_time/on_time)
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

    if off_m < on_m:
        return today_key in days and (off_m <= now_m < on_m)
    if now_m >= off_m:
        return today_key in days
    if now_m < on_m:
        return yesterday_key in days
    return False
