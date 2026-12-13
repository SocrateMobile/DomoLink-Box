"""Tests for v2.3.4 features: DynDNS, Ping/DNS probe, LAN IP, and panel UI."""
from __future__ import annotations

import asyncio
from pathlib import Path
import types
from typing import Any
from unittest.mock import AsyncMock, patch

from custom_components.domolink_box.binary_sensor import BINARY_DESCRIPTIONS
from custom_components.domolink_box.const import CONF_HOST, CONF_OPERATOR
from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
from custom_components.domolink_box.drivers.bbox import BboxDriver
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    WanStatus,
    WifiStatus,
)
from custom_components.domolink_box.sensor import SENSOR_DESCRIPTIONS


def test_freebox_lan_ip_and_dyndns() -> None:
    """Freebox driver extracts lan_ip and enabled ddns providers."""
    drv = FreeboxDriver(session=types.SimpleNamespace(), host="mafreebox.freebox.fr")  # type: ignore[arg-type]

    async def fake_raw(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if path == "connection/":
            return {"success": True, "result": {"state": "up", "rate_down": 1000, "rate_up": 500}}
        if path == "system/":
            return {"success": True, "result": {"board_name": "fbx", "firmware_version": "4.8", "serial": "123"}}
        return {"success": True, "result": {}}

    async def fake_opt(path: str) -> Any:
        if path == "lan/config/":
            return {"ip": "192.168.1.254"}
        if path == "ddns/ovh/":
            return {"enabled": True, "hostname": "my.ovh.net", "status": "ok"}
        if path == "ddns/noip/":
            return {"enabled": True, "hostname": "my.no-ip.org", "status": "error"}
        if path == "ddns/dyndns/":
            return {"enabled": False, "hostname": "off.dyndns.org", "status": "ok"}
        return None

    drv._raw_request = fake_raw  # type: ignore[method-assign]
    drv._optional_get = fake_opt  # type: ignore[method-assign]

    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.device.lan_ip == "192.168.1.254"
    assert snap.device.dyndns_status == {"my.ovh.net": True, "my.no-ip.org": False}


def test_bbox_lan_ip_and_dyndns() -> None:
    """Bbox driver extracts lan_ip and dyndns status."""
    drv = BboxDriver(session=types.SimpleNamespace(), host="mabbox.bytel.fr")  # type: ignore[arg-type]

    async def fake_api(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        return {"device": {"modelname": "Bbox Ultym", "serialnumber": "BBX1"}}

    async def fake_opt(path: str) -> dict[str, Any]:
        if path == "lan/ip":
            return {"lan": {"ip": {"address": "192.168.1.254"}}}
        if path == "services/dyndns":
            return {"dyndns": [{"service": "No-IP", "enable": 1, "status": "ok"}]}
        return {}

    drv._api_request = fake_api  # type: ignore[method-assign]
    drv._optional_get = fake_opt  # type: ignore[method-assign]

    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.device.lan_ip == "192.168.1.254"
    assert snap.device.dyndns_status == {"No-IP": True}


def test_sfrbox_lan_ip_and_dyndns() -> None:
    """SFR driver extracts lan_ip and ddns status from XML."""
    import xml.etree.ElementTree as ET

    drv = SfrBoxDriver(session=types.SimpleNamespace(), host="192.168.1.1")  # type: ignore[arg-type]

    async def fake_xml(method: str, **kwargs: Any) -> ET.Element:
        if method == "system.getInfo":
            return ET.fromstring('<rsp><system product_id="NB8" mac_addr="AA:BB"/></rsp>')
        if method == "wan.getInfo":
            return ET.fromstring('<rsp><wan status="up" infra="ftth" ip_addr="1.2.3.4"/></rsp>')
        return ET.fromstring("<rsp/>")

    async def fake_opt_xml(method: str, **kwargs: Any) -> ET.Element | None:
        if method == "lan.getInfo":
            return ET.fromstring('<rsp><lan ip_addr="192.168.1.1"/></rsp>')
        if method == "ddns.getInfo":
            return ET.fromstring('<rsp><ddns provider="OVH" active="on" status="up"/></rsp>')
        return None

    drv._xml_call = fake_xml  # type: ignore[method-assign]
    drv._optional_xml = fake_opt_xml  # type: ignore[method-assign]

    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.device.lan_ip == "192.168.1.1"
    assert snap.device.dyndns_status == {"OVH": True}


def test_coordinator_ping_dns_and_lan_ip_fallback() -> None:
    """Coordinator probes ping/dns when connected and falls back lan_ip from CONF_HOST."""
    entry = types.SimpleNamespace(
        entry_id="e1",
        data={CONF_OPERATOR: "freebox", CONF_HOST: "192.168.1.254"},
        options={},
    )
    snap = BoxSnapshot(
        device=BoxDeviceInfo(operator="freebox", model_name="Freebox", firmware_version="4.8", serial_or_uid="s1"),
        capabilities=BoxCapabilities(),
        wan=WanStatus(connected=True, rate_down_kbps=500000.0, max_down_kbps=1000000.0),
        wifi=WifiStatus(enabled=True),
    )

    class _FakeDrv:
        operator = "freebox"
        use_https = False

        async def async_fetch_snapshot(self) -> BoxSnapshot:
            return snap

    coord = DomoLinkBoxCoordinator(types.SimpleNamespace(), entry, _FakeDrv())  # type: ignore[arg-type]
    with patch(
        "custom_components.domolink_box.coordinator.async_probe_ping_and_dns",
        new=AsyncMock(return_value=(12.4, True)),
    ):
        res = asyncio.run(coord._async_update_data())

    assert res.device.lan_ip == "192.168.1.254"
    assert res.wan.ping_ms == 12.4
    assert res.wan.dns_ok is True
    assert res.history[-1].ping_ms == 12.4

    # Entities reflect new fields
    lat_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == "wan_latency")
    assert lat_desc.value_fn(res) == 12.4
    dns_desc = next(d for d in BINARY_DESCRIPTIONS if d.key == "dns_ok")
    assert dns_desc.exists_fn(res) is True
    assert dns_desc.is_on_fn(res) is True


def test_panel_contains_responsive_header_and_new_widgets() -> None:
    """Verify panel JS contains separate HA header, DNS pill, internal IP, rate bars, ping & DynDNS."""
    panel_path = Path(__file__).resolve().parents[1] / "custom_components" / "domolink_box" / "frontend" / "domolink-box-panel.js"
    js = panel_path.read_text(encoding="utf-8")
    for token in (
        "ha-header",
        "status-pills",
        "IP Interne",
        "_renderRateBar",
        "_renderPingSparkline",
        "DynDNS",
        "btn-ha-menu",
    ):
        assert token in js
