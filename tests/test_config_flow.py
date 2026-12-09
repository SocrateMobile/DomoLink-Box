"""Unit tests for DomoLinkBoxConfigFlow and DomoLinkBoxOptionsFlow."""
from __future__ import annotations

import asyncio
import types

from homeassistant.config_entries import ConfigEntry

from custom_components.domolink_box.config_flow import DomoLinkBoxConfigFlow
from custom_components.domolink_box.const import CONF_HOST, CONF_OPERATOR, CONF_PASSWORD, OP_LIVEBOX
from tests.conftest import FakeClientSession, FakeHttpResponse


def _make_hass_with_session(session: FakeClientSession) -> Any:
    hass = types.SimpleNamespace(data={}, _session=session)
    return hass


def test_config_flow_auto_detect_to_entry_creation() -> None:
    """Verify automatic Livebox detection -> credentials step -> ConfigEntry creation."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if method == "POST" and url == "http://192.168.1.1/ws":
            body = kwargs.get("json") or {}
            if body.get("method") == "createContext":
                return FakeHttpResponse(200, {"data": {"contextID": "ctx_ok"}})
            if body.get("service") == "DeviceInfo":
                return FakeHttpResponse(
                    200,
                    {"status": {"Manufacturer": "Sagemcom", "ProductClass": "Livebox 6", "SerialNumber": "SN_LB6"}},
                )
            return FakeHttpResponse(200, {"status": True})
        return FakeHttpResponse(404, "")

    flow = DomoLinkBoxConfigFlow()
    flow.hass = _make_hass_with_session(FakeClientSession(handler))

    # Step 1: auto-detect shows form with detected Livebox
    res1 = asyncio.run(flow.async_step_user())
    assert res1["type"] == "form"
    assert res1["step_id"] == "user"

    # Step 2: pick detected box index "0" -> routes to credentials
    res2 = asyncio.run(flow.async_step_user({"box_choice": "0"}))
    assert res2["type"] == "form"
    assert res2["step_id"] == "credentials"

    # Step 3: submit admin password -> creates entry
    res3 = asyncio.run(flow.async_step_credentials({CONF_PASSWORD: "my_admin_pwd"}))
    assert res3["type"] == "create_entry"
    assert res3["title"] == "Livebox 6"
    assert res3["data"][CONF_OPERATOR] == OP_LIVEBOX
    assert res3["data"][CONF_HOST] == "192.168.1.1"


def test_options_flow_does_not_overwrite_readonly_config_entry() -> None:
    """Ensure OptionsFlow works cleanly when config_entry is a read-only property (HA 2025/2026+)."""
    entry = ConfigEntry(entry_id="e1", data={CONF_OPERATOR: OP_LIVEBOX}, options={"scan_interval": 45})
    opt_flow = DomoLinkBoxConfigFlow.async_get_options_flow(entry)
    opt_flow._config_entry = entry  # Backing field used by HA Core property
    opt_flow.hass = types.SimpleNamespace(data={})

    form = asyncio.run(opt_flow.async_step_init())
    assert form["type"] == "form"
    assert form["step_id"] == "init"

    saved = asyncio.run(opt_flow.async_step_init({"scan_interval": 60, "enable_trackers": False, "tracked_macs": []}))
    assert saved["type"] == "create_entry"
    assert saved["data"]["scan_interval"] == 60
