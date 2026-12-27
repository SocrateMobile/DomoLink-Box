"""Tests for WPS Push-Button pairing across drivers and button platform."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.domolink_box.button import BUTTON_DESCRIPTIONS
from custom_components.domolink_box.drivers.base import BoxDriverError, BoxUnsupportedActionError
from custom_components.domolink_box.drivers.bbox import BboxDriver
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.drivers.livebox import LiveboxDriver
from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver
from custom_components.domolink_box.models import BoxCapabilities, BoxSnapshot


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
