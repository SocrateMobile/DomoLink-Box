"""Regression tests for HACS PR #16287 review fixes (v4.8.3)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from custom_components.domolink_box.diagnostics import _sanitize_dyndns_status
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver
from custom_components.domolink_box.local_store import DomoLinkBoxLocalStore


def test_freebox_guest_key_ids_extracted_from_result_and_persisted() -> None:
    """Freebox guest key IDs must be read from res['result']['id'] and persisted across restarts."""
    persisted: list[list[int]] = []
    deleted_paths: list[str] = []

    class _FakeFreebox(FreeboxDriver):
        async def _raw_request(self, method: str, path: str, *, json_body: Any = None, **kwargs: Any) -> dict[str, Any]:
            if method == "POST" and path == "wifi/custom_key/":
                if json_body and "key" in (json_body.get("params") or {}):
                    return {"success": True, "result": {"id": 42}}
                return {"success": True, "result": {"id": 41}}
            if method == "DELETE":
                deleted_paths.append(path)
                return {"success": True}
            return {"success": True, "result": {}}

        async def _optional_get(self, path: str) -> Any:
            if path == "wifi/custom_key/":
                return [
                    {"id": 41, "params": {"access_type": "net_only"}},
                    {"id": 42, "params": {"access_type": "net_only"}},
                    {"id": 99, "params": {"description": "User Personal Key", "access_type": "full"}},
                ]
            return None

    async def _save_cb(ids: list[int]) -> None:
        persisted.append(list(ids))

    async def _run() -> None:
        drv = _FakeFreebox(None, host="mafreebox.freebox.fr")  # type: ignore[arg-type]
        drv.attach_guest_key_store([], _save_cb)

        await drv.async_set_wifi(enabled=True, guest=True)
        assert 41 in drv._domolink_guest_key_ids

        await drv.async_set_guest_wifi_password("SuperSecret123", duration_hours=2)
        assert 42 in drv._domolink_guest_key_ids
        assert persisted[-1] == [41, 42]

        # Simulate restart: fresh driver hydrated from persisted IDs
        drv2 = _FakeFreebox(None, host="mafreebox.freebox.fr")  # type: ignore[arg-type]
        drv2.attach_guest_key_store(persisted[-1], _save_cb)
        await drv2.async_set_wifi(enabled=False, guest=True)
        assert deleted_paths == ["wifi/custom_key/41", "wifi/custom_key/42"]
        assert drv2._domolink_guest_key_ids == set()
        assert persisted[-1] == []

    asyncio.run(_run())


def test_local_store_freebox_guest_key_ids_roundtrip() -> None:
    """DomoLinkBoxLocalStore must persist and reload freebox_guest_key_ids."""

    async def _run() -> None:
        store = DomoLinkBoxLocalStore(None, "entry_fbx")
        await store.async_set_freebox_guest_key_ids([10, 20, 10])
        assert store.get_freebox_guest_key_ids() == [10, 20]

    asyncio.run(_run())


def test_sfrbox_5ghz_and_guest_self_closing_xml_and_capability() -> None:
    """Self-closing <wlan .../> elements must be detected with `is not None`, and supports_guest_wifi must be False."""

    class _FakeSfr(SfrBoxDriver):
        async def _xml_call(self, method: str, **kwargs: Any) -> Any:
            import xml.etree.ElementTree as ET

            if method == "system.getInfo":
                return ET.fromstring('<rsp stat="ok"><system product_id="NB6VAC-FXC-r0" mac_addr="aa:bb:cc:dd:ee:ff" version_mainfirmware="NB6VAC-MAIN-R4.0.45d" uptime="100"/></rsp>')
            if method == "wan.getInfo":
                return ET.fromstring('<rsp stat="ok"><wan status="up" ip_addr="1.2.3.4" infra="ftth"/></rsp>')
            if method == "wlan.getInfo":
                return ET.fromstring('<rsp stat="ok"><wlan active="on" channel="6" ssid="SFR_24"/></rsp>')
            if method == "wlan.getWl5Info":
                return ET.fromstring('<rsp stat="ok"><wlan active="on" channel="36" ssid="SFR_5G"/></rsp>')
            if method == "wlan.getGuestInfo":
                return ET.fromstring('<rsp stat="ok"><wlan active="on" ssid="SFR_INVITE" wpakey="guest1234"/></rsp>')
            return None

    drv = _FakeSfr(None, host="192.168.1.1")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())
    assert "5GHz" in snap.wifi.bands_active
    assert snap.wifi.guest_enabled is True
    assert snap.wifi.guest_ssid == "SFR_INVITE"
    assert snap.capabilities.supports_guest_wifi is False


def test_diagnostics_anonymizes_dyndns_hostname_keys() -> None:
    """DynDNS hostname keys in device.dyndns_status must be replaced before returning diagnostics."""
    snap = {
        "device": {
            "dyndns_status": {
                "myhome.ddns.net": True,
                "backup.ovh.example": False,
            }
        }
    }
    _sanitize_dyndns_status(snap)
    ddns = snap["device"]["dyndns_status"]
    assert "myhome.ddns.net" not in ddns
    assert "backup.ovh.example" not in ddns
    assert ddns == {"dyndns_host_1": True, "dyndns_host_2": False}


def test_panel_js_uses_wan_uptime_and_players_and_no_duplicate_uptime_id() -> None:
    """Panel JS must use box.wan_uptime, box.players, and bind all uptime modal buttons without duplicate IDs."""
    panel_path = (
        Path(__file__).resolve().parent.parent
        / "custom_components"
        / "domolink_box"
        / "frontend"
        / "domolink-box-panel.js"
    )
    js = panel_path.read_text(encoding="utf-8")
    assert "box.uptime_summary" not in js
    assert "box.outages" not in js
    assert "box.tv_players" not in js
    assert js.count('id="btn-open-uptime-modal"') == 0
    assert 'querySelectorAll("[data-open-uptime-modal]")' in js
    # Review round 2 checks: event types, 48h ok_samples/total_samples, phone_number, rssi_dbm
    for ev_code in ("outage_start", "outage_end", "ip_change", "reboot"):
        assert ev_code in js
    assert "total_samples" in js and "ok_samples" in js
    assert "m.phone_number" in js
    assert 'h.connection_type === "wifi" && h.rssi_dbm !== null' in js


def test_freebox_wps_unwraps_result_envelope_and_reads_lcd_led_state() -> None:
    """Freebox WPS must unwrap res['result'] from wifi/bss/, and LED state must track lcd/config/ + fallback."""
    posted_wps: list[dict[str, Any]] = []

    class _FakeFreeboxWps(FreeboxDriver):
        async def _raw_request(self, method: str, path: str, *, json_body: Any = None, **kwargs: Any) -> dict[str, Any]:
            if method == "GET" and path == "wifi/bss/":
                return {
                    "success": True,
                    "result": [
                        {"id": "aa:bb:cc:dd:ee:01", "config": {"enabled": True}, "status": {"state": "active"}}
                    ],
                }
            if method == "POST" and path == "wifi/wps/start/":
                posted_wps.append(dict(json_body or {}))
                return {"success": True}
            if method == "PUT" and path == "lcd/config/":
                return {"success": True}
            return {"success": True, "result": {}}

    async def _run() -> None:
        drv = _FakeFreeboxWps(None, host="mafreebox.freebox.fr")  # type: ignore[arg-type]
        await drv.async_start_wps()
        assert posted_wps == [{"bssid": "aa:bb:cc:dd:ee:01"}]

        await drv.async_set_led(False)
        assert drv._last_led_enabled is False
        await drv.async_set_led(True)
        assert drv._last_led_enabled is True

    asyncio.run(_run())


def test_led_switch_assumed_state_property() -> None:
    """LED switch exposes assumed_state=True when led_assumed is True or led_enabled is None."""
    from types import SimpleNamespace
    from custom_components.domolink_box.models import BoxCapabilities, BoxDeviceInfo, BoxSnapshot, WanStatus, WifiStatus
    from custom_components.domolink_box.switch import DomoLinkBoxSwitch, SWITCH_DESCRIPTIONS

    led_desc = next(d for d in SWITCH_DESCRIPTIONS if d.key == "led_display")

    def _make_sw(led_enabled: bool | None, led_assumed: bool) -> DomoLinkBoxSwitch:
        snap = BoxSnapshot(
            device=BoxDeviceInfo(
                operator="freebox",
                model_name="Freebox",
                firmware_version="4.8",
                serial_or_uid="fbx1",
                led_enabled=led_enabled,
                led_assumed=led_assumed,
            ),
            capabilities=BoxCapabilities(supports_led_toggle=True),
            wan=WanStatus(connected=True),
            wifi=WifiStatus(enabled=True),
        )
        coord = SimpleNamespace(data=snap, unique_box_id="fbx1", device_info={})
        return DomoLinkBoxSwitch(coord, led_desc)  # type: ignore[arg-type]

    sw_known = _make_sw(True, False)
    assert sw_known.is_on is True
    assert sw_known.assumed_state is False

    sw_assumed = _make_sw(False, True)
    assert sw_assumed.is_on is False
    assert sw_assumed.assumed_state is True

    sw_unknown = _make_sw(None, False)
    assert sw_unknown.is_on is None
    assert sw_unknown.assumed_state is True
