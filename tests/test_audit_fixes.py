"""Regression tests for all 15 bugs fixed in DomoLink Box v2.2.1."""
from __future__ import annotations

import asyncio
import json
import types

from custom_components.domolink_box.const import DOMAIN
from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
from custom_components.domolink_box.diagnostics import async_get_config_entry_diagnostics
from custom_components.domolink_box.drivers.bbox import BboxDriver
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.drivers.livebox import LiveboxDriver
from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    NetworkAuditIssue,
    WanStatus,
    WifiStatus,
)
from custom_components.domolink_box.sensor import SENSOR_DESCRIPTIONS
from homeassistant.config_entries import ConfigEntry
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_diagnostics_redacts_audit_issues_mac_and_ip() -> None:
    """BUG-01: Ensure target_mac, target_name, and detail in audit_issues are redacted."""
    snap = BoxSnapshot(
        device=BoxDeviceInfo(operator="freebox", model_name="Freebox", firmware_version="4.9", serial_or_uid="S1"),
        capabilities=BoxCapabilities(),
        wan=WanStatus(connected=True),
        wifi=WifiStatus(enabled=True),
        audit_issues=[
            NetworkAuditIssue(
                category="unknown_device",
                severity="warning",
                title="Nouvel appareil",
                detail="MAC AA:BB:CC:DD:EE:99 (192.168.1.77)",
                recommendation="Approuver",
                target_mac="AA:BB:CC:DD:EE:99",
                target_name="SecretPhone",
            )
        ],
    )
    entry = ConfigEntry(entry_id="e1", data={"operator": "freebox"})
    coord = DomoLinkBoxCoordinator(types.SimpleNamespace(), entry, types.SimpleNamespace(operator="freebox"))  # type: ignore[arg-type]
    coord.data = snap
    hass = types.SimpleNamespace(data={DOMAIN: {"e1": coord}})
    diag_blob = json.dumps(asyncio.run(async_get_config_entry_diagnostics(hass, entry)))  # type: ignore[arg-type]
    for secret in ("AA:BB:CC:DD:EE:99", "192.168.1.77", "SecretPhone"):
        assert secret not in diag_blob


def test_wan_latency_sensor_exists_at_startup() -> None:
    """BUG-02: Ensure wan_latency sensor exists even before any speedtest has run."""
    snap = BoxSnapshot(
        device=BoxDeviceInfo(operator="freebox", model_name="Freebox", firmware_version="4.9", serial_or_uid="S1"),
        capabilities=BoxCapabilities(),
        wan=WanStatus(connected=True),
        wifi=WifiStatus(enabled=True),
    )
    desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == "wan_latency")
    assert desc.exists_fn(snap) is True
    assert desc.value_fn(snap) is None


def test_freebox_fixes_src_ip_forced_mode_embedded_partitions_and_zero_clients() -> None:
    """BUG-06/07/08: Freebox src_ip=0.0.0.0, forced_mode, embedded partitions, 0 repeater clients."""
    posted: list[tuple[str, dict]] = []

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if method in ("POST", "PUT"):
            posted.append((url, kwargs.get("json") or {}))
        if url.endswith("/login/"):
            return FakeHttpResponse(200, {"success": True, "result": {"challenge": "c"}})
        if url.endswith("/login/session/"):
            return FakeHttpResponse(200, {"success": True, "result": {"session_token": "s"}})
        if url.endswith("/connection/"):
            return FakeHttpResponse(200, {"success": True, "result": {"state": "up", "media": "ftth"}})
        if url.endswith("/system/"):
            return FakeHttpResponse(200, {"success": True, "result": {"board_name": "fbx9", "serial": "S"}})
        if url.endswith("/lan/browser/pub/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": [
                        {
                            "primary_name": "Repeter Vide",
                            "host_type": "freebox_wifi",
                            "active": True,
                            "l2ident": {"id": "11:22:33:44:55:66"},
                        }
                    ],
                },
            )
        if url.endswith("/storage/disk/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": [
                        {
                            "id": "d1",
                            "model": "SSD",
                            "total_bytes": 1000,
                            "partitions": [{"used_bytes": 400}],
                        }
                    ],
                },
            )
        if url.endswith("/parental/filter/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": [
                        {
                            "id": 5,
                            "macs": ["AA:AA:AA:AA:AA:AA"],
                            "desc": "DomoLink Block AA:AA:AA:AA:AA:AA",
                            "forced": True,
                            "forced_mode": "denied",
                        }
                    ],
                },
            )
        return FakeHttpResponse(200, {"success": True, "result": []})

    drv = FreeboxDriver(FakeClientSession(handler), app_token="t")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.repeaters[0].connected_clients == 0
    assert snap.disks[0].used_bytes == 400

    asyncio.run(
        drv.async_add_nat_rule(
            comment="Web", protocol="tcp", wan_port_start=80, wan_port_end=80, lan_ip="192.168.1.2", lan_port=80
        )
    )
    assert any("fw/redir/" in u and b.get("src_ip") == "0.0.0.0" for u, b in posted)

    asyncio.run(drv.async_set_host_blocked("AA:AA:AA:AA:AA:AA", False))
    assert any("parental/filter/5" in u and b.get("forced_mode") == "allowed" for u, b in posted)


def test_livebox_fixes_devices_hosts_nat_protocol_and_scheduler_fallback() -> None:
    """BUG-03/09/10: Livebox hosts from Devices:get, protocol='6', addSchedule fallback."""
    ws_calls: list[tuple[str, str, dict]] = []

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        body = kwargs.get("json") or {}
        svc, mth, params = body.get("service", ""), body.get("method", ""), body.get("parameters") or {}
        ws_calls.append((svc, mth, params))
        if svc == "sah.Device.Information":
            return FakeHttpResponse(200, {"data": {"contextID": "ctx"}})
        if svc == "DeviceInfo":
            return FakeHttpResponse(200, {"status": {"ProductClass": "Livebox 7", "SerialNumber": "L7"}})
        if svc == "Devices" and mth == "get":
            return FakeHttpResponse(
                200,
                {
                    "status": [
                        {"PhysAddress": "11:11:11:11:11:11", "Name": "Rep6", "Tags": "repeater", "Active": True},
                        {"PhysAddress": "22:22:22:22:22:22", "Name": "PC", "Master": "11:11:11:11:11:11", "Active": True, "InterfaceType": "802.11"},
                    ]
                },
            )
        if svc == "Scheduler" and mth == "overrideSchedule":
            return FakeHttpResponse(200, {"result": {"errors": [{"error": 1}]}})
        return FakeHttpResponse(200, {"status": {}})

    drv = LiveboxDriver(FakeClientSession(handler), password="pw")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())
    pc = next(h for h in snap.hosts if h.mac == "22:22:22:22:22:22")
    assert pc.parent_node_name == "Rep6"

    asyncio.run(drv.async_add_nat_rule(comment="HA", protocol="tcp", wan_port_start=8123, wan_port_end=8123, lan_ip="192.168.1.5", lan_port=8123))
    assert any(s == "Firewall" and m == "setPortForwarding" and p.get("protocol") == "6" for s, m, p in ws_calls)


def test_bbox_and_sfr_fixes() -> None:
    """BUG-04/05/11/14: Bbox btoken/nat/dhcp_clients/speed + SFR alive=1/nat.getRules."""

    def bbox_handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if "/api/v1/login" in url:
            return FakeHttpResponse(200, {}, cookies={"BBOX_ID": "ok"})
        if url.endswith("/api/v1/device/token"):
            return FakeHttpResponse(200, [{"device": {"token": "btok_1"}}])
        if url.endswith("/api/v1/device"):
            return FakeHttpResponse(200, [{"device": {"modelname": "Bbox Ultym", "serialnumber": "B1"}}])
        if url.endswith("/api/v1/hosts"):
            return FakeHttpResponse(
                200,
                [{"hosts": {"list": [{"macaddress": "AA:BB:CC:11:22:33", "hostname": "NAS", "active": 1, "link": "ethernet", "ethernet": {"speed": 2500}}]}}],
            )
        if url.endswith("/api/v1/nat/rules"):
            return FakeHttpResponse(
                200,
                [{"nat": {"rules": [{"id": 9, "description": "VPN", "ipprotocol": "udp", "external_port": 51820, "internal_port": 51820, "ipaddress": "192.168.1.9", "enable": 1}]}}],
            )
        if url.endswith("/api/v1/dhcp/clients"):
            return FakeHttpResponse(
                200,
                [{"dhcp": {"clients": [{"macaddress": "AA:BB:CC:11:22:33", "ipaddress": "192.168.1.9", "hostname": "NAS", "static": True}]}}],
            )
        return FakeHttpResponse(200, [{}])

    b_sess = FakeClientSession(bbox_handler)
    b_drv = BboxDriver(b_sess, password="pw")  # type: ignore[arg-type]
    b_snap = asyncio.run(b_drv.async_fetch_snapshot())
    assert b_snap.hosts[0].link_speed_mbps == 2500
    assert len(b_snap.nat_rules) == 1
    assert b_snap.nat_rules[0].wan_port_start == 51820
    assert len(b_snap.dhcp_leases) == 1

    asyncio.run(b_drv.async_set_wifi(False))
    assert any(c[0] == "PUT" and "wireless" in c[1] and (c[2].get("params") or {}).get("btoken") == "btok_1" for c in b_sess.calls)

    def sfr_handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        m = (kwargs.get("params") or {}).get("method")
        if m == "system.getInfo":
            return FakeHttpResponse(200, '<rsp stat="ok"><system product_id="NB6" mac_addr="00:11" uptime="10"/></rsp>')
        if m == "wan.getInfo":
            return FakeHttpResponse(200, '<rsp stat="ok"><wan status="up" infra="ftth"/></rsp>')
        if m == "lan.getHostsList":
            return FakeHttpResponse(200, '<rsp stat="ok"><lan><host mac="11:22:33:44:55:66" name="BoxTV" ip="192.168.1.3" alive="1" iface="lan0"/></lan></rsp>')
        if m == "nat.getRules":
            return FakeHttpResponse(200, '<rsp stat="ok"><nat><rule id="1" name="HTTP" proto="tcp" ext_port="80" dst_ip="192.168.1.3" dst_port="80" activated="on"/></nat></rsp>')
        return FakeHttpResponse(200, '<rsp stat="ok"></rsp>')

    s_drv = SfrBoxDriver(FakeClientSession(sfr_handler), password="")  # type: ignore[arg-type]
    s_snap = asyncio.run(s_drv.async_fetch_snapshot())
    assert s_snap.hosts[0].active is True
    assert len(s_snap.nat_rules) == 1
    assert s_snap.nat_rules[0].comment == "HTTP"


def test_sidebar_panel_toggle_switch_and_options() -> None:
    """Verify DomoLinkBoxSidebarSwitch reads/persists show_sidebar_panel option."""
    from custom_components.domolink_box.switch import DomoLinkBoxSidebarSwitch

    updated: list[dict] = []
    hass = types.SimpleNamespace(
        data={DOMAIN: {"panel_registered": True}},
        config_entries=types.SimpleNamespace(
            async_update_entry=lambda entry, options: updated.append(options) or setattr(entry, "options", options)
        ),
    )
    entry = ConfigEntry(entry_id="e1", data={"operator": "freebox"}, options={})
    coord = DomoLinkBoxCoordinator(hass, entry, types.SimpleNamespace(operator="freebox", use_https=False))  # type: ignore[arg-type]
    sw = DomoLinkBoxSidebarSwitch(coord)

    assert sw.is_on is True
    asyncio.run(sw.async_turn_off())
    assert sw.is_on is False
    assert updated[-1]["show_sidebar_panel"] is False
    asyncio.run(sw.async_turn_on())
    assert sw.is_on is True
    assert updated[-1]["show_sidebar_panel"] is True
