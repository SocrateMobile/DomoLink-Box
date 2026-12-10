"""Unit tests for DomoLink Box v2.2.0 features."""
from __future__ import annotations

import asyncio
import types

from custom_components.domolink_box.const import EVENT_NEW_DEVICE
from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.local_store import DomoLinkBoxLocalStore
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    LanHost,
    WanStatus,
    WifiRepeater,
    WifiStatus,
)
from custom_components.domolink_box.network_audit import compute_network_audit
from homeassistant.config_entries import ConfigEntry
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_network_audit_scores_and_flags_issues() -> None:
    """Verify network audit penalizes offline repeaters, high temp, weak Wi-Fi, and 100M Ethernet."""
    snap = BoxSnapshot(
        device=BoxDeviceInfo(
            operator="freebox",
            model_name="Freebox Ultra",
            firmware_version="4.9",
            serial_or_uid="S1",
            cpu_temp_c=80.5,
        ),
        capabilities=BoxCapabilities(),
        wan=WanStatus(connected=True),
        wifi=WifiStatus(enabled=True),
        repeaters=[WifiRepeater(id="r1", name="Répéteur Salon", online=False)],
        hosts=[
            LanHost(
                mac="AA:BB:CC:DD:EE:01",
                hostname="Cam-Jardin",
                active=True,
                connection_type="wifi",
                rssi_dbm=-82,
            ),
            LanHost(
                mac="AA:BB:CC:DD:EE:02",
                hostname="Switch-Bureau",
                active=True,
                connection_type="ethernet",
                link_speed_mbps=100,
            ),
            LanHost(
                mac="AA:BB:CC:DD:EE:03",
                hostname="Unknown-Phone",
                active=True,
                is_new_unknown=True,
            ),
        ],
    )
    score, issues = compute_network_audit(snap)
    # 100 - 15 (offline rep) - 10 (temp) - 4 (weak wifi) - 3 (100M eth) - 5 (unknown) = 63
    assert score == 63
    cats = {i.category for i in issues}
    assert cats == {"offline_repeater", "high_temp", "weak_wifi", "slow_ethernet", "unknown_device"}


def test_local_store_seeds_then_fires_event_and_acknowledges() -> None:
    """Verify silent initial seed, subsequent new device event, ack, and alias."""
    fired_events: list[tuple[str, dict]] = []

    class FakeBus:
        def async_fire(self, event_type: str, data: dict) -> None:
            fired_events.append((event_type, data))

    hass = types.SimpleNamespace(bus=FakeBus())

    call_count = {"n": 0}

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url.endswith("/login/"):
            return FakeHttpResponse(200, {"success": True, "result": {"challenge": "c"}})
        if url.endswith("/login/session/"):
            return FakeHttpResponse(200, {"success": True, "result": {"session_token": "s"}})
        if url.endswith("/connection/"):
            return FakeHttpResponse(200, {"success": True, "result": {"state": "up", "media": "ftth"}})
        if url.endswith("/system/"):
            return FakeHttpResponse(200, {"success": True, "result": {"board_name": "fbx9", "serial": "S"}})
        if url.endswith("/lan/browser/pub/"):
            call_count["n"] += 1
            hosts = [{"primary_name": "KnownPC", "active": True, "l2ident": {"id": "11:22:33:44:55:66"}}]
            if call_count["n"] >= 2:
                hosts.append({"primary_name": "Intruder", "active": True, "l2ident": {"id": "AA:BB:CC:DD:EE:99"}})
            return FakeHttpResponse(200, {"success": True, "result": hosts})
        return FakeHttpResponse(200, {"success": True, "result": []})

    drv = FreeboxDriver(FakeClientSession(handler), app_token="t")  # type: ignore[arg-type]
    entry = ConfigEntry(entry_id="e1", data={"operator": "freebox"})
    coord = DomoLinkBoxCoordinator(hass, entry, drv)  # type: ignore[arg-type]
    coord.store = DomoLinkBoxLocalStore(hass, "e1")

    asyncio.run(coord.async_request_refresh())
    assert coord.data is not None
    assert coord.data.unknown_devices_count == 0
    assert len(fired_events) == 0

    asyncio.run(coord.async_request_refresh())
    assert coord.data.unknown_devices_count == 1
    assert len(fired_events) == 1
    assert fired_events[0][0] == EVENT_NEW_DEVICE
    assert fired_events[0][1]["mac"] == "AA:BB:CC:DD:EE:99"

    asyncio.run(coord.async_ack_device("AA:BB:CC:DD:EE:99"))
    assert coord.data.unknown_devices_count == 0

    asyncio.run(coord.async_set_host_alias("11:22:33:44:55:66", "Mon NAS", "nas"))
    assert coord.data is not None
    nas = next(h for h in coord.data.hosts if h.mac == "11:22:33:44:55:66")
    assert nas.hostname == "Mon NAS"
    assert nas.custom_tag == "nas"


def test_freebox_storage_and_nat_dhcp_crud() -> None:
    """Verify Freebox disk/partition aggregation and NAT/DHCP write/delete calls."""
    calls: list[tuple[str, str, dict | None]] = []

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        calls.append((method, url, kwargs.get("json")))
        if url.endswith("/login/"):
            return FakeHttpResponse(200, {"success": True, "result": {"challenge": "c"}})
        if url.endswith("/login/session/"):
            return FakeHttpResponse(200, {"success": True, "result": {"session_token": "s"}})
        if url.endswith("/connection/"):
            return FakeHttpResponse(200, {"success": True, "result": {"state": "up", "media": "ftth"}})
        if url.endswith("/system/"):
            return FakeHttpResponse(200, {"success": True, "result": {"board_name": "fbx9", "serial": "S"}})
        if url.endswith("/storage/disk/"):
            return FakeHttpResponse(
                200,
                {"success": True, "result": [{"id": "d1", "model": "NVMe 1TB", "type": "nvme", "total_bytes": 1000, "temp": 42, "state": "active"}]},
            )
        if url.endswith("/storage/partition/"):
            return FakeHttpResponse(
                200,
                {"success": True, "result": [{"disk_id": "d1", "used_bytes": 250}]},
            )
        return FakeHttpResponse(200, {"success": True, "result": []})

    drv = FreeboxDriver(FakeClientSession(handler), app_token="t")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())

    assert len(snap.disks) == 1
    assert snap.disks[0].disk_type == "nvme"
    assert snap.disks[0].used_bytes == 250
    assert snap.disks[0].used_percent == 25.0
    assert snap.disks[0].temp_c == 42.0

    asyncio.run(
        drv.async_add_nat_rule(
            comment="SSH",
            protocol="tcp",
            wan_port_start=2222,
            wan_port_end=2222,
            lan_ip="192.168.1.50",
            lan_port=22,
        )
    )
    asyncio.run(drv.async_delete_nat_rule("42"))
    asyncio.run(drv.async_delete_static_lease("AA:BB:CC:DD:EE:FF"))

    assert any(m == "POST" and u.endswith("/fw/redir/") for m, u, _ in calls)
    assert any(m == "DELETE" and u.endswith("/fw/redir/42") for m, u, _ in calls)
    assert any(m == "DELETE" and u.endswith("/dhcp/static_lease/AA:BB:CC:DD:EE:FF") for m, u, _ in calls)
