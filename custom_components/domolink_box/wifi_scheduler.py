"""Pure time-window helpers for DomoLink Box Wi-Fi Night / Eco scheduler."""
from __future__ import annotations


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
