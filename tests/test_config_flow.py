"""Unit tests for DomoLinkBoxConfigFlow and DomoLinkBoxOptionsFlow."""
from __future__ import annotations

import asyncio
import logging
import socket
import ssl
import types
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntry

from custom_components.domolink_box.config_flow import DomoLinkBoxConfigFlow
from custom_components.domolink_box.const import (
    CONF_HOST,
    CONF_OPERATOR,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USE_HTTPS,
    DEFAULT_HOSTS_BY_OP,
    OP_BBOX,
    OP_FREEBOX,
    OP_LIVEBOX,
    OP_SFR,
)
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


@pytest.mark.parametrize("operator", [OP_BBOX, OP_FREEBOX, OP_LIVEBOX, OP_SFR])
def test_manual_flow_prefills_defaults_per_operator(operator: str) -> None:
    """Selecting an operator in manual step pre-fills host, port, and use_https from DEFAULT_HOSTS_BY_OP."""
    expected_host, expected_port, expected_https = DEFAULT_HOSTS_BY_OP[operator]
    flow = DomoLinkBoxConfigFlow()
    flow.hass = _make_hass_with_session(FakeClientSession(lambda m, u, kw: FakeHttpResponse(404, "")))

    step1 = asyncio.run(flow.async_step_manual())
    assert step1["type"] == "form"
    assert step1["step_id"] == "manual"

    step2 = asyncio.run(flow.async_step_manual({CONF_OPERATOR: operator}))
    assert step2["type"] == "form"
    assert step2["step_id"] == "manual_connection"

    # Extract defaults from the voluptuous schema
    defaults = {
        key.schema: key.default()
        for key in step2["data_schema"].schema
    }
    assert defaults[CONF_HOST] == expected_host
    assert defaults[CONF_PORT] == expected_port
    assert defaults[CONF_USE_HTTPS] is expected_https


def test_manual_bbox_keeps_443_https_when_only_ip_is_changed() -> None:
    """Bbox manual config preserves port 443 and HTTPS=True when user only overrides host IP."""
    flow = DomoLinkBoxConfigFlow()
    flow.hass = _make_hass_with_session(FakeClientSession(lambda m, u, kw: FakeHttpResponse(404, "")))

    res = asyncio.run(flow.async_step_manual({CONF_OPERATOR: OP_BBOX, CONF_HOST: "192.168.1.254"}))
    assert res["type"] == "form"
    assert res["step_id"] == "credentials"
    assert flow._draft[CONF_HOST] == "192.168.1.254"
    assert flow._draft[CONF_PORT] == 443
    assert flow._draft[CONF_USE_HTTPS] is True


def test_config_flow_logs_and_classifies_dns_and_ssl_errors(caplog: pytest.LogCaptureFixture) -> None:
    """_validate_and_create_entry logs warnings and maps DNS/SSL/generic errors to distinct error keys."""

    def dns_fail_handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        raise socket.gaierror(-2, "Name or service not known")

    flow_dns = DomoLinkBoxConfigFlow()
    flow_dns.hass = _make_hass_with_session(FakeClientSession(dns_fail_handler))
    flow_dns._draft = {
        CONF_OPERATOR: OP_BBOX,
        CONF_HOST: "mabbox.bytel.fr",
        CONF_PORT: 443,
        CONF_USE_HTTPS: True,
    }
    with caplog.at_level(logging.WARNING):
        res_dns = asyncio.run(flow_dns.async_step_credentials({CONF_PASSWORD: "secret"}))
    assert res_dns["type"] == "form"
    assert res_dns["errors"]["base"] == "dns_resolution_failed"
    assert "Échec de connexion à la box (mabbox.bytel.fr:443)" in caplog.text

    caplog.clear()

    def ssl_fail_handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        raise ssl.SSLCertVerificationError("certificate verify failed")

    flow_ssl = DomoLinkBoxConfigFlow()
    flow_ssl.hass = _make_hass_with_session(FakeClientSession(ssl_fail_handler))
    flow_ssl._draft = {
        CONF_OPERATOR: OP_LIVEBOX,
        CONF_HOST: "192.168.1.1",
        CONF_PORT: 443,
        CONF_USE_HTTPS: True,
    }
    with caplog.at_level(logging.WARNING):
        res_ssl = asyncio.run(flow_ssl.async_step_credentials({CONF_PASSWORD: "secret"}))
    assert res_ssl["type"] == "form"
    assert res_ssl["errors"]["base"] == "ssl_error"
    assert "Échec de connexion à la box (192.168.1.1:443)" in caplog.text

    caplog.clear()

    def generic_fail_handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        raise ConnectionRefusedError("Connection refused")

    flow_gen = DomoLinkBoxConfigFlow()
    flow_gen.hass = _make_hass_with_session(FakeClientSession(generic_fail_handler))
    flow_gen._draft = {
        CONF_OPERATOR: OP_SFR,
        CONF_HOST: "192.168.1.1",
        CONF_PORT: 80,
        CONF_USE_HTTPS: False,
    }
    with caplog.at_level(logging.WARNING):
        res_gen = asyncio.run(flow_gen.async_step_credentials({CONF_PASSWORD: "secret"}))
    assert res_gen["type"] == "form"
    assert res_gen["errors"]["base"] == "cannot_connect"
    assert "Échec de connexion à la box (192.168.1.1:80)" in caplog.text


def test_reauth_flow_updates_entry_and_handles_invalid_auth(monkeypatch):
    """Verify async_step_reauth and async_step_reauth_confirm validate and update the entry."""
    from types import SimpleNamespace
    from homeassistant import config_entries
    from custom_components.domolink_box.drivers import BoxAuthError

    reauth_entry = ConfigEntry(
        entry_id="reauth_1",
        data={
            CONF_OPERATOR: OP_LIVEBOX,
            CONF_HOST: "192.168.1.1",
            CONF_PORT: 80,
            CONF_USE_HTTPS: False,
            "username": "admin",
            CONF_PASSWORD: "old_password",
        },
    )

    flow = DomoLinkBoxConfigFlow()
    flow.hass = _make_hass_with_session(FakeClientSession(lambda *a, **kw: FakeHttpResponse()))
    flow.context = {"source": "reauth"}
    flow._get_reauth_entry = lambda: reauth_entry
    updated_calls = []
    flow.async_update_reload_and_abort = lambda entry, data_updates=None, **kw: (
        updated_calls.append((entry, data_updates)) or {"type": "abort", "reason": "reauth_successful"}
    )

    res_form = asyncio.run(flow.async_step_reauth(reauth_entry.data))
    assert res_form["type"] == "form"
    assert res_form["step_id"] == "reauth_confirm"

    class FakeDriver:
        host = "192.168.1.1"
        port = 80
        use_https = False

        def __init__(self, should_fail: bool) -> None:
            self._should_fail = should_fail

        async def async_authenticate(self) -> None:
            if self._should_fail:
                raise BoxAuthError("bad password")

        async def async_fetch_snapshot(self):
            return SimpleNamespace(
                device=SimpleNamespace(serial_or_uid="LB123", model_name="Livebox 6")
            )

    monkeypatch.setattr(
        "custom_components.domolink_box.config_flow.create_box_driver",
        lambda session, cfg: FakeDriver(cfg.get(CONF_PASSWORD) == "wrong"),
    )

    res_err = asyncio.run(flow.async_step_reauth_confirm({CONF_PASSWORD: "wrong"}))
    assert res_err["type"] == "form"
    assert res_err["step_id"] == "reauth_confirm"
    assert res_err["errors"]["base"] == "invalid_auth"
    assert updated_calls == []

    res_ok = asyncio.run(flow.async_step_reauth_confirm({"username": "admin", CONF_PASSWORD: "new_password"}))
    assert res_ok["type"] == "abort"
    assert res_ok["reason"] == "reauth_successful"
    assert len(updated_calls) == 1
    assert updated_calls[0][0] is reauth_entry
    assert updated_calls[0][1][CONF_PASSWORD] == "new_password"
