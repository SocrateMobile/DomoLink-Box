"""Unit tests for DomoLink Box V4.0.0 features."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import types
from typing import Any
from unittest.mock import patch

import pytest

from custom_components.domolink_box import _register_websocket_commands
from custom_components.domolink_box.const import (
    CONF_SPEEDTEST_ALERT_MIN_DL_MBPS,
    CONF_SPEEDTEST_SCHEDULE_ENABLED,
    CONF_SPEEDTEST_SCHEDULE_TIME,
    DOMAIN,
    VERSION,
    WS_GET_SNAPSHOT,
)
from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.local_store import DomoLinkBoxLocalStore
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    CellularDiagnostics,
    LanHost,
    WanStatus,
    WifiStatus,
)
from custom_components.domolink_box.network_tools import (
    _validate_diag_target,
    async_diag_dns,
    async_diag_ping,
    async_diag_port_scan,
)
from custom_components.domolink_box.sensor import SENSOR_DESCRIPTIONS


def test_local_store_wan_uptime_speedtest_presence_and_profiles() -> None:
    """LocalStore persists WAN uptime buckets/events, speedtest history, 24h presence, and family profiles."""
    store = DomoLinkBoxLocalStore(None, "test_v4")

    async def _run() -> None:
        from datetime import datetime, timezone
        now_h = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0).isoformat()
        await store.async_record_wan_sample(True, hour_iso=now_h, save_now=True)
        await store.async_record_wan_sample(False, hour_iso=now_h, save_now=True)
        await store.async_append_wan_event({"ts_iso": "2026-12-15T20:05:00Z", "event_type": "outage_start", "detail": "WAN down"})
        summary = store.get_wan_uptime_summary()
        assert summary["pct_24h"] == 50.0
        assert summary["pct_7d"] == 50.0
        assert summary["pct_30d"] == 50.0
        assert len(summary["recent_events"]) == 1

        # Speedtest history cap at 120
        for i in range(130):
            await store.async_append_speedtest({"ts_iso": f"2026-12-15T00:{i:02d}", "download_mbps": float(i)})
        hist = store.get_speedtest_history()
        assert len(hist) == 120
        assert hist[-1]["download_mbps"] == 129.0

        # Host presence 24h
        await store.async_update_presence(["AA:BB:CC:DD:EE:01"], hour_iso=now_h)
        pres = store.get_host_presence("aa:bb:cc:dd:ee:01")
        assert pres is not None
        assert len(pres["presence_24h"]) == 24
        assert pres["presence_24h"][-1] == 1

        # Family profiles CRUD
        await store.async_save_family_profile({"id": "kids", "name": "Enfants", "macs": ["aa:bb:cc:dd:ee:01"], "blocked": False})
        profs = store.get_family_profiles()
        assert len(profs) == 1 and profs[0]["id"] == "kids"
        assert profs[0]["macs"] == ["AA:BB:CC:DD:EE:01"]
        await store.async_delete_family_profile("kids")
        assert store.get_family_profiles() == []

    asyncio.run(_run())


def test_diag_target_validation_and_tools() -> None:
    """Network diagnostic target validation rejects shell injection and runs DNS/port/ping safely."""
    assert VERSION.startswith("4.")
    assert _validate_diag_target("192.168.1.1") == "192.168.1.1"
    assert _validate_diag_target("one.one.one.one") == "one.one.one.one"

    for bad in ("", "1.1.1.1; rm -rf /", "-c 1 1.1.1.1", "host$(whoami)", "a b", "host|cat"):
        with pytest.raises(ValueError):
            _validate_diag_target(bad)

    async def _run() -> None:
        with patch("custom_components.domolink_box.network_tools.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("1.1.1.1", 0))]):
            dns_res = await async_diag_dns("one.one.one.one")
            assert dns_res["ok"] is True
            assert "1.1.1.1" in dns_res["addresses"]

        async def _fake_open_conn(host: str, port: int) -> tuple[Any, Any]:
            class _Writer:
                def close(self) -> None:
                    return None

                async def wait_closed(self) -> None:
                    return None

            if port == 80:
                return object(), _Writer()
            raise OSError("closed")

        with patch("custom_components.domolink_box.network_tools.asyncio.open_connection", side_effect=_fake_open_conn):
            ps_res = await async_diag_port_scan("192.168.1.1", ports=[80, 443])
            assert ps_res["ok"] is True
            assert 80 in ps_res["open_ports"]
            assert 443 not in ps_res["open_ports"]

        with patch("custom_components.domolink_box.network_tools.shutil.which", return_value=None):
            ping_res = await async_diag_ping("192.168.1.1", count=2)
            assert ping_res["ok"] is False
            assert ping_res["error"] == "ping_unavailable"

    asyncio.run(_run())


def test_coordinator_wan_transitions_and_family_profile_block() -> None:
    """Coordinator tracks WAN outage/IP/reboot events, updates uptime sensors, and blocks family profiles."""
    events_fired: list[tuple[str, dict[str, Any]]] = []
    blocked_calls: list[tuple[str, bool]] = []

    class _FakeBus:
        def async_fire(self, event_type: str, data: dict[str, Any]) -> None:
            events_fired.append((event_type, data))

    snaps = [
        BoxSnapshot(
            device=BoxDeviceInfo(operator="freebox", model_name="Freebox Ultra", firmware_version="4.8", serial_or_uid="FB1", uptime_seconds=5000),
            capabilities=BoxCapabilities(supports_host_block=True),
            wan=WanStatus(connected=True, link_type="ftth", ipv4_address="82.1.1.1"),
            wifi=WifiStatus(enabled=True),
            hosts=[LanHost(mac="AA:BB:CC:DD:EE:10", hostname="Tablet", ipv4="192.168.1.10", active=True)],
        ),
        BoxSnapshot(
            device=BoxDeviceInfo(operator="freebox", model_name="Freebox Ultra", firmware_version="4.8", serial_or_uid="FB1", uptime_seconds=120),
            capabilities=BoxCapabilities(supports_host_block=True),
            wan=WanStatus(connected=False, link_type="ftth", ipv4_address=None),
            wifi=WifiStatus(enabled=True),
            hosts=[],
        ),
    ]

    class _FakeDriver:
        async def async_fetch_snapshot(self) -> BoxSnapshot:
            return snaps.pop(0) if len(snaps) > 1 else snaps[0]

        async def async_set_host_blocked(self, mac: str, blocked: bool) -> None:
            blocked_calls.append((mac, blocked))

    hass = types.SimpleNamespace(bus=_FakeBus(), data={}, config_entries=types.SimpleNamespace())
    entry = types.SimpleNamespace(
        entry_id="e_v4",
        data={"operator": "freebox", "host": "192.168.1.254"},
        options={
            CONF_SPEEDTEST_SCHEDULE_ENABLED: False,
            CONF_SPEEDTEST_SCHEDULE_TIME: "04:00",
            CONF_SPEEDTEST_ALERT_MIN_DL_MBPS: 0.0,
        },
    )
    coord = DomoLinkBoxCoordinator(hass, entry, _FakeDriver())  # type: ignore[arg-type]

    async def _run() -> None:
        s1 = await coord._async_update_data()
        assert s1.wan_uptime is not None and s1.wan_uptime.pct_24h == 100.0
        assert s1.hosts[0].last_seen_iso is not None

        s2 = await coord._async_update_data()
        assert s2.wan_uptime is not None
        assert s2.wan_uptime.pct_24h == 50.0
        ev_types = {e.event_type for e in s2.wan_uptime.recent_events}
        assert "outage_start" in ev_types
        assert "reboot" in ev_types

        # Uptime sensors
        uptime_keys = {d.key for d in SENSOR_DESCRIPTIONS if d.key.startswith("wan_uptime_")}
        assert uptime_keys == {"wan_uptime_24h", "wan_uptime_7d", "wan_uptime_30d"}

        # Family profile save & block
        coord.data = s1
        await coord.async_save_family_profile({"id": "kids", "name": "Enfants", "macs": ["AA:BB:CC:DD:EE:10"]})
        await coord.async_set_family_profile_block("kids", True)
        assert ("AA:BB:CC:DD:EE:10", True) in blocked_calls

    asyncio.run(_run())


def test_multi_wan_summary_and_freebox_ports_radios() -> None:
    """Multi-WAN comparator summarizes Fibre + 4G/5G and Freebox parses switch ports & Wi-Fi radios."""
    fibre = BoxSnapshot(
        device=BoxDeviceInfo(operator="freebox", model_name="Freebox Ultra", firmware_version="4.8", serial_or_uid="FB1"),
        capabilities=BoxCapabilities(),
        wan=WanStatus(connected=False, link_type="ftth", ping_ms=None),
        wifi=WifiStatus(enabled=True),
    )
    lte = BoxSnapshot(
        device=BoxDeviceInfo(operator="huawei_lte", model_name="B535", firmware_version="11.0", serial_or_uid="HW1"),
        capabilities=BoxCapabilities(supports_cellular=True),
        wan=WanStatus(connected=True, link_type="5g_nsa", ping_ms=28.0, rate_down_kbps=150_000.0),
        wifi=WifiStatus(enabled=True),
        cellular=CellularDiagnostics(
            network_type="5G NSA",
            operator_name="Free",
            data_used_month_bytes=90_000_000_000,
            data_limit_month_bytes=100_000_000_000,
        ),
    )

    c1 = DomoLinkBoxCoordinator(
        types.SimpleNamespace(bus=None, data={}, config_entries=types.SimpleNamespace()),
        types.SimpleNamespace(entry_id="1", data={"operator": "freebox", "host": "192.168.1.254"}, options={}),
        types.SimpleNamespace(),  # type: ignore[arg-type]
    )
    c1.data = fibre
    c2 = DomoLinkBoxCoordinator(
        types.SimpleNamespace(bus=None, data={}, config_entries=types.SimpleNamespace()),
        types.SimpleNamespace(entry_id="2", data={"operator": "huawei_lte", "host": "192.168.8.1"}, options={}),
        types.SimpleNamespace(),  # type: ignore[arg-type]
    )
    c2.data = lte
    handlers: dict[str, Any] = {}
    hass = types.SimpleNamespace(
        data={DOMAIN: {"1": c1, "2": c2}},
        components=types.SimpleNamespace(
            websocket_api=types.SimpleNamespace(
                async_register_command=lambda h, fn: handlers.setdefault(fn._ws_command, fn)
            )
        ),
    )
    # Register WS handlers or inspect snapshot directly via registered handler
    with patch("homeassistant.components.websocket_api.async_register_command", side_effect=lambda h, fn: handlers.setdefault(getattr(fn, "__name__", str(len(handlers))), fn)):
        _register_websocket_commands(hass)
    sent: list[tuple[int, dict[str, Any]]] = []
    conn = types.SimpleNamespace(send_result=lambda mid, res: sent.append((mid, res)), send_error=lambda *a: None)
    ws_fn = handlers["ws_get_snapshot"]
    asyncio.run(ws_fn(hass, conn, {"id": 1, "type": WS_GET_SNAPSHOT}))
    assert sent and "multi_wan" in sent[0][1]
    assert sent[0][1]["multi_wan"]["total_boxes"] == 2
    assert sent[0][1]["multi_wan"]["online_boxes"] == 1
    assert sent[0][1]["multi_wan"]["primary_entry_id"] == "2"

    # Freebox physical_ports + WifiRadioInfo parsing
    class _Resp:
        def __init__(self, payload: Any) -> None:
            self.status = 200
            self._payload = payload

        async def text(self) -> str:
            return json.dumps(self._payload)

        async def json(self, content_type: Any = None) -> Any:
            return self._payload

        async def __aenter__(self) -> _Resp:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _Sess:
        def request(self, method: str, url: str, **kwargs: Any) -> _Resp:
            if "connection/" in url and "ftth" not in url and "xdsl" not in url:
                return _Resp({"success": True, "result": {"state": "up", "media": "ftth", "ipv4": "1.2.3.4"}})
            if "system/" in url:
                return _Resp({"success": True, "result": {"board_name": "fbxgw9r", "firmware_version": "4.8", "serial": "S1", "uptime_val": 100}})
            if "switch/status" in url:
                return _Resp({"success": True, "result": [{"id": 1, "name": "Port 1", "link": "up", "speed": "2500", "duplex": "full"}]})
            if "wifi/ap" in url and "stations" not in url:
                return _Resp({"success": True, "result": [{"id": 0, "name": "AP 5GHz", "config": {"band": "5g", "channel_width": 160}, "status": {"primary_channel": 36, "state": "active"}}]})
            if "lan/browser/pub" in url:
                return _Resp({"success": True, "result": [{"l2ident": {"id": "AA:BB:CC:DD:EE:01"}, "primary_name": "NAS", "active": True, "access_point": {"connectivity_type": "ethernet", "rx_rate": 120000, "tx_rate": 40000}}]})
            return _Resp({"success": True, "result": []})

    drv = FreeboxDriver(_Sess(), "mafreebox.freebox.fr", 80, False, app_token="tok")  # type: ignore[arg-type]
    drv.session_token = "sess"
    snap = asyncio.run(drv.async_fetch_snapshot())
    assert any(p.speed_mbps == 2500 and p.link_up for p in snap.physical_ports)
    assert any(r.channel == 36 and r.width_mhz == 160 for r in snap.wifi.radios)
    assert snap.hosts[0].rx_rate_kbps is not None and snap.hosts[0].rx_rate_kbps > 0


def test_blueprint_yaml_exists_and_valid() -> None:
    """Actionable new-device notification blueprint exists and contains required triggers/services."""
    bp_path = Path(__file__).resolve().parent.parent / "custom_components" / "domolink_box" / "blueprints" / "automation" / "domolink_box_new_device.yaml"
    assert bp_path.is_file()
    raw = bp_path.read_text(encoding="utf-8")
    assert "domolink_box_new_device" in raw
    assert "domolink_box.ack_device" in raw
    assert "domolink_box.set_host_block" in raw


def test_tools_schedules_backend_and_panel_wiring(tmp_path: Path) -> None:
    """Verify schedules config, reboot scheduler, WS command, and Outils & Famille panel UI."""
    from datetime import datetime
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.domolink_box.const import (
        CONF_REBOOT_SCHEDULE_DAY,
        CONF_REBOOT_SCHEDULE_ENABLED,
        CONF_REBOOT_SCHEDULE_TIME,
        CONF_SPEEDTEST_SCHEDULE_ENABLED,
        CONF_SPEEDTEST_SCHEDULE_TIME,
        CONF_WIFI_SCHEDULE_ENABLED,
        CONF_WIFI_SCHEDULE_OFF_TIME,
        CONF_WIFI_SCHEDULE_ON_TIME,
        CONF_WIFI_SCHEDULE_TARGET,
        WS_SAVE_SCHEDULES,
    )
    from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
    from custom_components.domolink_box.models import (
        BoxCapabilities,
        BoxDeviceInfo,
        BoxSnapshot,
        WanStatus,
        WifiStatus,
    )

    now = datetime.now()
    now_hhmm = now.strftime("%H:%M")
    entry = MagicMock()
    entry.entry_id = "entry_sched_1"
    entry.data = {"operator": "freebox", "host": "192.168.1.254", "serial": "S99"}
    entry.options = {
        CONF_SPEEDTEST_SCHEDULE_ENABLED: True,
        CONF_SPEEDTEST_SCHEDULE_TIME: "03:30",
        CONF_WIFI_SCHEDULE_ENABLED: True,
        CONF_WIFI_SCHEDULE_TARGET: "primary",
        CONF_WIFI_SCHEDULE_OFF_TIME: "23:15",
        CONF_WIFI_SCHEDULE_ON_TIME: "06:45",
        CONF_REBOOT_SCHEDULE_ENABLED: True,
        CONF_REBOOT_SCHEDULE_DAY: "daily",
        CONF_REBOOT_SCHEDULE_TIME: now_hhmm,
    }
    driver = MagicMock()
    driver.operator = "freebox"
    driver.use_https = False
    driver.async_reboot = AsyncMock()
    hass = MagicMock()
    hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    created_coros: list[Any] = []
    hass.async_create_task = lambda coro: created_coros.append(coro)

    coord = DomoLinkBoxCoordinator(hass, entry, driver)
    cfg = coord.get_schedules_config()
    assert cfg["speedtest_enabled"] is True
    assert cfg["speedtest_time"] == "03:30"
    assert cfg["wifi_target"] == "primary"
    assert cfg["reboot_enabled"] is True
    assert cfg["reboot_day"] == "daily"

    snap = BoxSnapshot(
        device=BoxDeviceInfo(
            operator="freebox",
            model_name="Freebox Pop",
            firmware_version="4.8",
            serial_or_uid="S99",
        ),
        capabilities=BoxCapabilities(),
        wan=WanStatus(connected=True, link_type="ftth"),
        wifi=WifiStatus(enabled=True),
    )
    coord.data = snap
    admin_snap = coord.get_admin_snapshot()
    assert admin_snap is not None and admin_snap["schedules"] == cfg

    # Reboot scheduler fires once today when due
    asyncio.run(coord._evaluate_reboot_schedule(snap))
    assert len(created_coros) == 1
    asyncio.run(created_coros[0])
    driver.async_reboot.assert_awaited_once()
    # Second evaluation same day does not re-trigger
    asyncio.run(coord._evaluate_reboot_schedule(snap))
    assert len(created_coros) == 1

    # Panel JS contains Outils & Famille controls and WS command
    panel_js = (
        Path(__file__).resolve().parent.parent
        / "custom_components"
        / "domolink_box"
        / "frontend"
        / "domolink-box-panel.js"
    ).read_text(encoding="utf-8")
    assert WS_SAVE_SCHEDULES in panel_js
    assert "btn-save-schedules" in panel_js
    assert "chk-sched-speedtest" in panel_js
    assert "chk-sched-wifi" in panel_js
    assert "chk-sched-reboot" in panel_js

