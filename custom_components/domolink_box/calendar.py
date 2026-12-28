"""Calendar platform for DomoLink Box telephony call log."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkBoxCoordinator
from .models import CallEntry

_DIRECTION_LABELS: dict[str, str] = {
    "missed": "Appel manqué",
    "incoming": "Appel entrant",
    "outgoing": "Appel sortant",
}


def _call_to_event(call: CallEntry, *, redact_pii: bool = False) -> CalendarEvent | None:
    """Convert a normalized CallEntry into a Home Assistant CalendarEvent."""
    try:
        start = datetime.fromisoformat(call.timestamp_iso)
    except ValueError:
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    duration_sec = max(60, int(call.duration_seconds or 0))
    end = start + timedelta(seconds=duration_sec)
    label = _DIRECTION_LABELS.get(call.direction, call.direction)
    if redact_pii:
        # HA exposes CalendarEntity.event in state attributes (visible to all users & recorder)
        summary = label
        description = f"Direction: {call.direction} | Durée: {call.duration_seconds}s"
    else:
        caller = call.contact_name or call.number or "Inconnu"
        summary = f"{label} : {caller}"
        description = (
            f"Direction: {call.direction} | Numéro: {call.number or 'N/A'} | "
            f"Durée: {call.duration_seconds}s"
        )
    return CalendarEvent(
        start=start,
        end=end,
        summary=summary,
        description=description,
    )


class DomoLinkBoxCallCalendar(
    CoordinatorEntity[DomoLinkBoxCoordinator], CalendarEntity
):
    """Calendar entity exposing router telephony call log entries."""

    _attr_has_entity_name = True
    _attr_name = "Journal d'Appels"
    _attr_icon = "mdi:phone-log"

    def __init__(self, coordinator: DomoLinkBoxCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.unique_box_id}_call_calendar"
        self._attr_device_info = coordinator.device_info

    @property
    def event(self) -> CalendarEvent | None:
        """Return the latest call event without PII (safe for HA state attributes & recorder)."""
        snap = self.coordinator.data
        if snap is None or not snap.calls:
            return None
        events = [ev for c in snap.calls if (ev := _call_to_event(c, redact_pii=True)) is not None]
        if not events:
            return None
        return max(events, key=lambda e: e.start)

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return call log events falling within [start_date, end_date]."""
        snap = self.coordinator.data
        if snap is None:
            return []
        s_cmp = start_date if start_date.tzinfo else start_date.replace(tzinfo=timezone.utc)
        e_cmp = end_date if end_date.tzinfo else end_date.replace(tzinfo=timezone.utc)
        results: list[CalendarEvent] = []
        for call in snap.calls:
            ev = _call_to_event(call)
            if ev is None:
                continue
            if ev.end >= s_cmp and ev.start <= e_cmp:
                results.append(ev)
        return results


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Box calendar entity when telephony call log is supported."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    snap = coord.data
    if snap is not None and snap.capabilities.supports_call_log:
        async_add_entities([DomoLinkBoxCallCalendar(coord)])
