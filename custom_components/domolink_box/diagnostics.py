"""Diagnostics support for DomoLink Box with full PII/secret redaction."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN, TO_REDACT
from .coordinator import DomoLinkBoxCoordinator


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return anonymized diagnostics for a DomoLink Box ConfigEntry."""
    coord: DomoLinkBoxCoordinator | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    snapshot_dict: dict[str, Any] = {}
    if isinstance(coord, DomoLinkBoxCoordinator) and coord.data is not None:
        snapshot_dict = coord.data.to_admin_dict()

    payload = {
        "entry_data": dict(entry.data),
        "entry_options": dict(entry.options),
        "snapshot": snapshot_dict,
    }
    return async_redact_data(payload, TO_REDACT)
