"""Diagnostics support for DomoLink Box with full PII/secret redaction."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN, TO_REDACT
from .coordinator import DomoLinkBoxCoordinator


def _sanitize_audit_issues(snapshot_dict: dict[str, Any]) -> None:
    """Redact hostnames / personal identifiers embedded in audit issue titles and details."""
    issues = snapshot_dict.get("audit_issues")
    if not isinstance(issues, list):
        return
    host_names: list[str] = []
    for h in snapshot_dict.get("hosts") or []:
        if isinstance(h, dict):
            for k in ("name", "hostname", "ipv4", "mac"):
                v = str(h.get(k) or "").strip()
                if len(v) >= 3:
                    host_names.append(v)
    host_names.sort(key=len, reverse=True)
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        for field_k in ("title", "detail"):
            txt = issue.get(field_k)
            if not isinstance(txt, str):
                continue
            for hn in host_names:
                if hn in txt:
                    txt = txt.replace(hn, "**REDACTED**")
            issue[field_k] = txt


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return anonymized diagnostics for a DomoLink Box ConfigEntry."""
    coord: DomoLinkBoxCoordinator | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    snapshot_dict: dict[str, Any] = {}
    if isinstance(coord, DomoLinkBoxCoordinator) and coord.data is not None:
        snapshot_dict = coord.data.to_admin_dict()
        _sanitize_audit_issues(snapshot_dict)

    payload = {
        "entry_data": dict(entry.data),
        "entry_options": dict(entry.options),
        "snapshot": snapshot_dict,
    }
    return async_redact_data(payload, TO_REDACT)
