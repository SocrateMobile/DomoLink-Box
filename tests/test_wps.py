"""Tests for WPS Push-Button pairing across drivers, button platform, and SFR button auth."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.domolink_box.button import BUTTON_DESCRIPTIONS
from custom_components.domolink_box.config_flow import DomoLinkBoxConfigFlow
from custom_components.domolink_box.const import (
    CONF_APP_TOKEN,
    CONF_HOST,
    CONF_OPERATOR,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USE_HTTPS,
    OP_SFR,
)
from custom_components.domolink_box.drivers import create_box_driver
from custom_components.domolink_box.drivers.base import BoxDriverError, BoxUnsupportedActionError
from custom_components.domolink_box.drivers.bbox import BboxDriver
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.drivers.livebox import LiveboxDriver
from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver
from custom_components.domolink_box.models import BoxCapabilities


def test_freebox_start_wps_fetches_bssid_and_posts() -> None:
    async def _run() -> None:
        driver = FreeboxDriver(MagicMock(), host="mafreebox.freebox.fr", app_token="tok")
        calls: list[tuple[str, str, dict | None]] = []

        async def fake_raw(method: str, path: str, json_body=None):
            calls.append((method, path, json_body))
            if path == "wifi/bss/":
                return [
                    {
                        "id": "14:0c:76:aa:bb:cc",
                        "config": {"enabled": True},
                        "status": {"state": "active"},
                    }
                ]
            return {"id": 42}

        driver._raw_request = fake_raw  # type: ignore[method-assign]

        await driver.async_start_wps()

        assert calls == [
            ("GET", "wifi/bss/", None),
            ("POST", "wifi/wps/start/", {"bssid": "14:0c:76:aa:bb:cc"}),
        ]
        assert driver._primary_bssid == "14:0c:76:aa:bb:cc"

        # Second call reuses cached _primary_bssid without re-fetching wifi/bss/
        calls.clear()
        await driver.async_start_wps()
        assert calls == [("POST", "wifi/wps/start/", {"bssid": "14:0c:76:aa:bb:cc"})]

    asyncio.run(_run())


def test_livebox_start_wps_calls_nmc_wifi_start_pairing() -> None:
    async def _run() -> None:
        driver = LiveboxDriver(MagicMock(), host="192.168.1.1", password="secret")
        driver._ws_call = AsyncMock(return_value={"status": True})  # type: ignore[method-assign]

        await driver.async_start_wps()

        driver._ws_call.assert_awaited_once_with("NMC.Wifi", "startPairing", {})

    asyncio.run(_run())


def test_bbox_start_wps_post_and_put_fallback() -> None:
    async def _run() -> None:
        driver = BboxDriver(MagicMock(), host="192.168.1.254", password="secret")
        driver._fetch_btoken_params = AsyncMock(return_value={"btoken": "abc"})  # type: ignore[method-assign]
        driver._api_request = AsyncMock(return_value={})  # type: ignore[method-assign]

        await driver.async_start_wps()
        driver._api_request.assert_awaited_once_with("POST", "wireless/wps", params={"btoken": "abc"})

        # Fallback to PUT when POST fails
        driver._api_request = AsyncMock(side_effect=[BoxDriverError("405"), {}])  # type: ignore[method-assign]
        await driver.async_start_wps()
        assert driver._api_request.await_count == 2
        assert driver._api_request.await_args_list[1].args[:2] == ("PUT", "wireless/wps")

    asyncio.run(_run())


def test_sfrbox_start_wps_raises_unsupported() -> None:
    async def _run() -> None:
        driver = SfrBoxDriver(MagicMock(), host="192.168.1.1")
        with pytest.raises(BoxUnsupportedActionError):
            await driver.async_start_wps()

    asyncio.run(_run())


def test_button_description_start_wps() -> None:
    async def _run() -> None:
        desc = next(d for d in BUTTON_DESCRIPTIONS if d.key == "start_wps")
        assert desc.exists_fn is not None

        snap_ok = MagicMock(capabilities=BoxCapabilities(supports_wps=True))
        snap_no = MagicMock(capabilities=BoxCapabilities(supports_wps=False))
        assert desc.exists_fn(snap_ok) is True
        assert desc.exists_fn(snap_no) is False

        coord = MagicMock()
        coord.driver = MagicMock()
        coord.driver.async_start_wps = AsyncMock()
        await desc.press_fn(coord)
        coord.driver.async_start_wps.assert_awaited_once()

    asyncio.run(_run())


def test_sfrbox_button_pairing_and_token_auth() -> None:
    """Verify SFR Box passwordless WPS/service button pairing + token authentication."""

    class _FakeResp:
        def __init__(self, text: str) -> None:
            self.status = 200
            self.headers = {}
            self.cookies = {}
            self._text = text

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def text(self) -> str:
            return self._text

    state = {"pressed": False}

    class _FakeSession:
        def request(self, method: str, url: str, params=None, **kwargs):
            api_method = (params or {}).get("method", "")
            if api_method == "auth.getToken":
                return _FakeResp('<rsp stat="ok"><auth token="tok_init" method="button"/></rsp>')
            if api_method == "auth.checkToken":
                if not state["pressed"]:
                    return _FakeResp('<rsp stat="fail"><err code="115" msg="Button not pressed"/></rsp>')
                return _FakeResp('<rsp stat="ok"><auth token="tok_valid" method="button"/></rsp>')
            return _FakeResp('<rsp stat="ok"/>')

    async def _run() -> None:
        sess = _FakeSession()
        tok, method = await SfrBoxDriver.async_request_button_token(sess, "192.168.1.1")  # type: ignore[arg-type]
        assert tok == "tok_init"
        assert method == "button"

        status, validated = await SfrBoxDriver.async_check_button_token(
            sess, "192.168.1.1", token=tok  # type: ignore[arg-type]
        )
        assert status == "pending"
        assert validated is None

        state["pressed"] = True
        status, validated = await SfrBoxDriver.async_check_button_token(
            sess, "192.168.1.1", token=tok  # type: ignore[arg-type]
        )
        assert status == "granted"
        assert validated == "tok_valid"

        # Driver created with CONF_APP_TOKEN and empty password authenticates cleanly
        drv = create_box_driver(
            sess,  # type: ignore[arg-type]
            {
                CONF_OPERATOR: OP_SFR,
                CONF_HOST: "192.168.1.1",
                CONF_PORT: 80,
                CONF_USE_HTTPS: False,
                CONF_APP_TOKEN: "tok_valid",
                CONF_PASSWORD: "",
            },
        )
        assert isinstance(drv, SfrBoxDriver)
        await drv.async_authenticate()
        assert drv.token == "tok_valid"

        # ConfigFlow routes OP_SFR -> sfr_auth_method -> sfr_button_link
        flow = DomoLinkBoxConfigFlow()
        flow.hass = MagicMock()
        flow._draft = {
            CONF_OPERATOR: OP_SFR,
            CONF_HOST: "192.168.1.1",
            CONF_PORT: 80,
            CONF_USE_HTTPS: False,
        }
        res_method = await flow._route_auth_step()
        assert res_method["type"] == "form"
        assert res_method["step_id"] == "sfr_auth_method"

    asyncio.run(_run())
