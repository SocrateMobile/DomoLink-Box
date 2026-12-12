"""Tests for HTTP->HTTPS fallback, Livebox v2.3.0 parity, calendar, and new entities."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import types
from typing import Any

import aiohttp

from custom_components.domolink_box.binary_sensor import (
    BINARY_DESCRIPTIONS,
    DomoLinkBoxBinarySensor,
)
from custom_components.domolink_box.button import (
    BUTTON_DESCRIPTIONS,
    DomoLinkBoxButton,
)
from custom_components.domolink_box.calendar import (
    DomoLinkBoxCallCalendar,
    async_setup_entry as calendar_async_setup_entry,
)
from custom_components.domolink_box.const import (
    CONF_ENABLE_WAN_ACCESS_SWITCHES,
    DOMAIN,
    PLATFORMS,
    VERSION,
)
from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
from custom_components.domolink_box.drivers.bbox import BboxDriver
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.drivers.livebox import LiveboxDriver
from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    CallEntry,
    LanHost,
    LineDiagnostics,
    PortForwardRule,
    StaticDhcpLease,
    WanStatus,
    WifiStatus,
)
from custom_components.domolink_box.sensor import (
    SENSOR_DESCRIPTIONS,
    DomoLinkBoxSensor,
)
from custom_components.domolink_box.switch import (
    DomoLinkBoxHostWanSwitch,
    async_setup_entry as switch_async_setup_entry,
)
from homeassistant.config_entries import ConfigEntry
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_version_and_calendar_platform_registered() -> None:
    """Verify v2.3.0 version bump and calendar platform registration."""
    assert tuple(int(p) for p in VERSION.split(".")) >= (2, 3, 0)
    assert "calendar" in PLATFORMS


def test_http_to_https_fallback_all_drivers() -> None:
    """Verify HTTP:80 -> HTTPS:443 fallback on Livebox, Freebox, Bbox, and SFR drivers."""

    # 1. LiveboxDriver
    def lb_handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        if url.startswith("http://"):
            raise aiohttp.ClientConnectionError("Connection refused on port 80")
        return FakeHttpResponse(200, {"status": 0, "data": {"contextID": "ctx_443"}})

    lb = LiveboxDriver(FakeClientSession(lb_handler), host="192.168.1.1", port=80, use_https=False, password="pw")  # type: ignore[arg-type]
    asyncio.run(lb.async_authenticate())
    assert lb.use_https is True
    assert lb.port == 443
    assert lb.context_id == "ctx_443"

    # Verify Livebox session cookie with '/' (e.g. 'aef696ac/sessid') is sent via Cookie header, not cookies=
    seen_kwargs: list[dict[str, Any]] = []

    class _CookieResp(FakeHttpResponse):
        def __init__(self) -> None:
            super().__init__(200, {"status": 0, "data": {"contextID": "ctx_cookie"}})
            self.cookies = {"aef696ac/sessid": "tok_xyz"}

    def cookie_handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        seen_kwargs.append(kwargs)
        if kwargs.get("json", {}).get("method") == "createContext":
            return _CookieResp()
        return FakeHttpResponse(200, {"status": {"ModelName": "Livebox 6"}})

    lb_cookie = LiveboxDriver(FakeClientSession(cookie_handler), host="192.168.1.1", port=80, use_https=False, password="pw")  # type: ignore[arg-type]
    asyncio.run(lb_cookie._ws_call("DeviceInfo", "get"))
    assert "cookies" not in seen_kwargs[-1]
    assert seen_kwargs[-1]["headers"]["Cookie"] == "aef696ac/sessid=tok_xyz"

    # 2. FreeboxDriver
    def fbx_handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        if url.startswith("http://"):
            raise aiohttp.ClientConnectionError("Connection refused on port 80")
        if url.endswith("/login/"):
            return FakeHttpResponse(200, {"success": True, "result": {"challenge": "ch"}})
        if url.endswith("/login/session/"):
            return FakeHttpResponse(200, {"success": True, "result": {"session_token": "tok_443"}})
        return FakeHttpResponse(200, {"success": True, "result": {}})

    fbx = FreeboxDriver(FakeClientSession(fbx_handler), host="mafreebox.freebox.fr", port=80, use_https=False, app_token="app_tok")  # type: ignore[arg-type]
    asyncio.run(fbx.async_authenticate())
    assert fbx.use_https is True
    assert fbx.port == 443
    assert fbx.session_token == "tok_443"

    # 3. BboxDriver
    def bbox_handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        if url.startswith("http://"):
            raise aiohttp.ClientConnectionError("Connection refused on port 80")
        return FakeHttpResponse(200, {}, cookies={"BBOX_ID": "bbox_443"})

    bbox = BboxDriver(FakeClientSession(bbox_handler), host="mabbox.bytel.fr", port=80, use_https=False, password="pw")  # type: ignore[arg-type]
    asyncio.run(bbox.async_authenticate())
    assert bbox.use_https is True
    assert bbox.port == 443

    # 4. SfrBoxDriver
    def sfr_handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        if url.startswith("http://"):
            raise aiohttp.ClientConnectionError("Connection refused on port 80")
        api_mth = (kwargs.get("params") or {}).get("method", "")
        if api_mth == "auth.getToken":
            return FakeHttpResponse(200, '<rsp stat="ok"><auth token="sfr_tok" /></rsp>')
        if api_mth == "auth.checkToken":
            return FakeHttpResponse(200, '<rsp stat="ok"><auth token="sfr_tok" /></rsp>')
        return FakeHttpResponse(200, '<rsp stat="ok" />')

    sfr = SfrBoxDriver(FakeClientSession(sfr_handler), host="192.168.1.1", port=80, use_https=False, password="pw")  # type: ignore[arg-type]
    asyncio.run(sfr.async_authenticate())
    assert sfr.use_https is True
    assert sfr.port == 443


def test_livebox_parity_ring_clear_sfp_reboot_remote() -> None:
    """Verify LiveboxDriver ring_phone, clear_calls, sfp_rx/tx, last_reboot_reason, remote_access_enabled."""
    ws_calls: list[tuple[str, str]] = []

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        body = kwargs.get("json") or {}
        svc = body.get("service", "")
        mth = body.get("method", "")
        ws_calls.append((svc, mth))
        if svc == "sah.Device.Information" and mth == "createContext":
            return FakeHttpResponse(200, {"status": 0, "data": {"contextID": "ctx_lb"}})
        if svc == "DeviceInfo" and mth == "get":
            return FakeHttpResponse(200, {"status": {"ProductClass": "Livebox 7", "SoftwareVersion": "1.0", "SerialNumber": "SN1", "UpTime": 1200}})
        if svc == "NMC" and mth == "getWANStatus":
            return FakeHttpResponse(200, {"data": {"WanState": "up", "LinkType": "gpon"}})
        if svc == "NMC" and mth == "getRebootReason":
            return FakeHttpResponse(200, {"status": {"reason": "GUI"}})
        if svc == "RemoteAccess" and mth == "get":
            return FakeHttpResponse(200, {"status": {"Enable": True}})
        if svc == "NeMo.Intf.veip0" and mth == "getMIBs":
            return FakeHttpResponse(
                200,
                {
                    "status": {
                        "veip0": {
                            "SignalRxPower": -17500,
                            "SignalTxPower": 2100,
                        }
                    }
                },
            )
        return FakeHttpResponse(200, {"status": {}})

    drv = LiveboxDriver(FakeClientSession(handler), host="192.168.1.1", password="pw")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.device.last_reboot_reason == "GUI"
    assert snap.device.remote_access_enabled is True
    assert snap.line_diag.sfp_rx_power_dbm is not None
    assert snap.line_diag.sfp_tx_power_dbm is not None
    assert snap.capabilities.supports_ring_phone is True
    assert snap.capabilities.supports_clear_calls is True

    asyncio.run(drv.async_ring_phone())
    asyncio.run(drv.async_clear_calls())
    assert ("VoiceService.VoiceApplication", "ring") in ws_calls
    assert ("VoiceService.VoiceApplication", "clearCallList") in ws_calls


def _make_rich_snapshot() -> BoxSnapshot:
    now_iso = datetime.now(timezone.utc).isoformat()
    return BoxSnapshot(
        device=BoxDeviceInfo(
            operator="livebox",
            model_name="Livebox 7",
            firmware_version="1.0",
            serial_or_uid="LB7",
            uptime_seconds=3600,
            last_reboot_reason="PowerLoss",
            remote_access_enabled=True,
        ),
        capabilities=BoxCapabilities(
            supports_call_log=True,
            supports_host_block=True,
            supports_dhcp_static=True,
            supports_nat_rules=True,
            supports_ring_phone=True,
            supports_clear_calls=True,
        ),
        wan=WanStatus(connected=True, link_type="ftth"),
        wifi=WifiStatus(enabled=True),
        line_diag=LineDiagnostics(sfp_rx_power_dbm=-18.2, sfp_tx_power_dbm=2.3),
        calls=[
            CallEntry(
                timestamp_iso=now_iso,
                direction="missed",
                number="0601020304",
                contact_name="Alice",
                duration_seconds=0,
            ),
            CallEntry(
                timestamp_iso=now_iso,
                direction="incoming",
                number="0102030405",
                duration_seconds=95,
            ),
        ],
        hosts=[
            LanHost(mac="AA:BB:CC:DD:EE:01", hostname="PC-Bureau", blocked=False, active=True),
            LanHost(mac="AA:BB:CC:DD:EE:02", hostname="Console", blocked=True, active=False),
        ],
        dhcp_leases=[StaticDhcpLease(mac="AA:BB:CC:DD:EE:01", ip="192.168.1.10")],
        nat_rules=[PortForwardRule(id="1", comment="SSH", protocol="tcp", wan_port_start=22, wan_port_end=22, lan_ip="192.168.1.10", lan_port=22)],
    )


def _make_coord(snap: BoxSnapshot, options: dict[str, Any] | None = None) -> tuple[DomoLinkBoxCoordinator, list[tuple[str, Any]]]:
    calls: list[tuple[str, Any]] = []

    class FakeDriver:
        operator = snap.device.operator
        use_https = False
        _session = None

        async def async_fetch_snapshot(self) -> BoxSnapshot:
            return snap

        async def async_ring_phone(self) -> None:
            calls.append(("ring_phone", None))

        async def async_clear_calls(self) -> None:
            calls.append(("clear_calls", None))

        async def async_set_host_blocked(self, mac: str, blocked: bool) -> None:
            calls.append(("set_host_blocked", (mac, blocked)))

    hass = types.SimpleNamespace(data={}, bus=None)
    entry = ConfigEntry(entry_id="e_v23", data={"operator": snap.device.operator}, options=options or {})
    coord = DomoLinkBoxCoordinator(hass, entry, FakeDriver())  # type: ignore[arg-type]
    coord.data = snap
    hass.data[DOMAIN] = {entry.entry_id: coord}
    return coord, calls


def test_new_sensors_binary_sensors_and_buttons() -> None:
    """Verify new v2.3.0 sensors, binary sensors, and telephony buttons."""
    snap = _make_rich_snapshot()
    coord, calls = _make_coord(snap)

    # Sensors
    s_by_key = {d.key: DomoLinkBoxSensor(coord, d) for d in SENSOR_DESCRIPTIONS if d.exists_fn(snap)}
    assert s_by_key["last_reboot_reason"].native_value == "PowerLoss"
    assert s_by_key["sfp_rx_power"].native_value == -18.2
    assert s_by_key["sfp_tx_power"].native_value == 2.3
    assert s_by_key["callers_count"].native_value == 2
    assert s_by_key["dhcp_leases_count"].native_value == 1
    assert s_by_key["port_forwards_count"].native_value == 1

    # Binary sensors
    b_by_key = {d.key: DomoLinkBoxBinarySensor(coord, d) for d in BINARY_DESCRIPTIONS if d.exists_fn(snap)}
    assert b_by_key["missed_calls"].is_on is True
    attrs = b_by_key["missed_calls"].extra_state_attributes
    assert attrs is not None and isinstance(attrs["missed_calls"], list) and len(attrs["missed_calls"]) == 1
    assert b_by_key["remote_access"].is_on is True

    # Buttons
    btn_by_key = {d.key: DomoLinkBoxButton(coord, d) for d in BUTTON_DESCRIPTIONS if d.exists_fn is None or d.exists_fn(snap)}
    assert "ring_phone" in btn_by_key
    assert "clear_calls" in btn_by_key
    asyncio.run(btn_by_key["ring_phone"].async_press())
    asyncio.run(btn_by_key["clear_calls"].async_press())
    assert ("ring_phone", None) in calls
    assert ("clear_calls", None) in calls


def test_calendar_entity_exposes_call_log() -> None:
    """Verify DomoLinkBoxCallCalendar exposes call_log as CalendarEvent items."""
    snap = _make_rich_snapshot()
    coord, _ = _make_coord(snap)

    added: list[Any] = []
    asyncio.run(calendar_async_setup_entry(coord.hass, coord.entry, lambda ents: added.extend(ents)))
    assert len(added) == 1
    cal: DomoLinkBoxCallCalendar = added[0]
    assert cal.event is not None

    now = datetime.now(timezone.utc)
    events = asyncio.run(cal.async_get_events(coord.hass, now - timedelta(hours=1), now + timedelta(hours=1)))
    assert len(events) == 2
    assert any("Alice" in e.summary for e in events)
    assert any("0102030405" in e.summary for e in events)


def test_host_wan_access_switches_option_gated() -> None:
    """Verify DomoLinkBoxHostWanSwitch is created only when option is enabled and toggles host block."""
    snap = _make_rich_snapshot()

    # Disabled by default
    coord_off, _ = _make_coord(snap, options={})
    added_off: list[Any] = []
    asyncio.run(switch_async_setup_entry(coord_off.hass, coord_off.entry, lambda ents: added_off.extend(ents)))
    assert not any(isinstance(e, DomoLinkBoxHostWanSwitch) for e in added_off)

    # Enabled via option
    coord_on, calls = _make_coord(snap, options={CONF_ENABLE_WAN_ACCESS_SWITCHES: True})
    added_on: list[Any] = []
    asyncio.run(switch_async_setup_entry(coord_on.hass, coord_on.entry, lambda ents: added_on.extend(ents)))
    wan_switches = [e for e in added_on if isinstance(e, DomoLinkBoxHostWanSwitch)]
    assert len(wan_switches) == 2

    pc_sw = next(s for s in wan_switches if s._mac == "AA:BB:CC:DD:EE:01")
    console_sw = next(s for s in wan_switches if s._mac == "AA:BB:CC:DD:EE:02")
    assert pc_sw.is_on is True
    assert console_sw.is_on is False

    asyncio.run(pc_sw.async_turn_off())
    asyncio.run(console_sw.async_turn_on())
    assert ("set_host_blocked", ("AA:BB:CC:DD:EE:01", True)) in calls
    assert ("set_host_blocked", ("AA:BB:CC:DD:EE:02", False)) in calls
