"""Unit tests for SfrBoxDriver."""
from __future__ import annotations

import asyncio

from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver, compute_sfr_auth_hash
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_sfr_hmac_xml_auth_and_snapshot() -> None:
    """Verify SFR XML HMAC-SHA256 authentication, millidegree temp scaling, and snapshot."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        params = kwargs.get("params") or {}
        m = params.get("method")
        if m == "auth.getToken":
            return FakeHttpResponse(200, '<rsp stat="ok"><auth token="tok_sfr_1" method="all"/></rsp>')
        if m == "auth.checkToken":
            expected = compute_sfr_auth_hash("tok_sfr_1", "admin", "sfr_pwd", "all")
            assert params.get("hash") == expected
            return FakeHttpResponse(200, '<rsp stat="ok"><auth token="tok_sfr_valid"/></rsp>')
        if m == "system.getInfo":
            return FakeHttpResponse(
                200,
                '<rsp stat="ok"><system product_id="NB6VAC-FXC" version_mainfirmware="4.0.45" mac_addr="E4:5D:51:00:11:22" uptime="14400" temperature="47500"/></rsp>',
            )
        if m == "wan.getInfo":
            return FakeHttpResponse(200, '<rsp stat="ok"><wan status="up" infra="ftth" ip_addr="77.136.10.11"/></rsp>')
        if m == "ftth.getInfo":
            return FakeHttpResponse(200, '<rsp stat="ok"><ftth status="up"/></rsp>')
        if m == "dsl.getInfo":
            return FakeHttpResponse(200, '<rsp stat="fail"><err code="112" msg="Not DSL"/></rsp>')
        if m == "wlan.getInfo":
            assert params.get("token") == "tok_sfr_valid"
            return FakeHttpResponse(200, '<rsp stat="ok"><wlan active="on"><wl0 ssid="SFR_Fibre_Home"/></wlan></rsp>')
        if m == "lan.getHostsList":
            return FakeHttpResponse(200, '<rsp stat="ok"><host name="PC-Bureau" ip="192.168.1.30" mac="00:11:22:33:44:99" iface="lan1" status="online"/></rsp>')
        if m == "voip.getCallhistoryList":
            return FakeHttpResponse(200, '<rsp stat="ok"><calls><call direction="incoming" number="0612345678" length="0" date="1700000500"/></calls></rsp>')
        if m in ("wlan.disable", "system.reboot"):
            assert method == "POST"
            return FakeHttpResponse(200, '<rsp stat="ok"/>')
        return FakeHttpResponse(404, "")

    sess = FakeClientSession(handler)
    drv = SfrBoxDriver(sess, host="192.168.1.1", username="admin", password="sfr_pwd")  # type: ignore[arg-type]

    snap = asyncio.run(drv.async_fetch_snapshot())
    assert "NB6VAC" in snap.device.model_name
    assert snap.device.cpu_temp_c == 47.5
    assert snap.wan.connected is True
    assert snap.wan.link_type == "ftth"
    assert snap.wifi.enabled is True
    assert snap.active_ethernet_hosts_count == 1
    assert snap.missed_calls_count == 1

    asyncio.run(drv.async_set_wifi(False))
    asyncio.run(drv.async_reboot())


def test_sfr_box8_http_to_https_redirect_on_192_168_0_1() -> None:
    """SFR Box 8 redirecting HTTP -> HTTPS self-signed on 192.168.0.1 succeeds with ssl=False."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        assert kwargs.get("ssl") is False
        if url == "http://192.168.0.1/api/1.0/":
            return FakeHttpResponse(
                302,
                "",
                headers={"Location": "https://192.168.0.1:443/api/1.0/?method=system.getInfo"},
            )
        if url.startswith("https://192.168.0.1:443/api/1.0/"):
            return FakeHttpResponse(
                200,
                '<rsp stat="ok"><system product_id="SFR-Box-8" mac_addr="AA:BB:CC:DD:EE:FF" uptime="100"/></rsp>',
            )
        return FakeHttpResponse(404, "")

    sess = FakeClientSession(handler)
    drv = SfrBoxDriver(sess, host="192.168.0.1", port=80, use_https=False)  # type: ignore[arg-type]

    root = asyncio.run(drv._xml_call("system.getInfo", require_auth=False))
    assert root.attrib.get("stat") == "ok"
    assert drv.use_https is True
    assert drv.port == 443


def test_sfr_box10_gwapi_enrichment() -> None:
    """SFR Box 10+ (BOX10H-SER-r0) enriches Wi-Fi 7 tri-band, ONT optical Rx/Tx, DHCP leases & phone via /gwapi/."""
    import asyncio
    import xml.etree.ElementTree as ET
    from unittest.mock import AsyncMock

    drv = SfrBoxDriver(session=None, host="192.168.1.1")  # type: ignore[arg-type]

    async def fake_xml(method: str, **kwargs):
        if method == "system.getInfo":
            return ET.fromstring(
                '<rsp stat="ok"><system product_id="BOX10H-SER-r0" mac_addr="aa:bb:cc:dd:ee:ff" '
                'net_infra="ftth" uptime="12345" version_mainfirmware="BOX10H-XbSP-1.10.8.7" temperature="56.1"/></rsp>'
            )
        if method == "wan.getInfo":
            return ET.fromstring(
                '<rsp stat="ok"><wan status="up" infra="ftth" ip_addr="84.1.2.3" ipv6_addr="2a02::1"/></rsp>'
            )
        if method == "ftth.getInfo":
            return ET.fromstring('<rsp stat="ok"><ftth status="up" wanfibre="in"/></rsp>')
        return None

    gw_map = {
        "device/info": {
            "model_name": "SFR Box 10+",
            "serial_number": "SN10",
            "software_info": {"firmware_version": "BOX10H-XbSP-1.10.8.7"},
        },
        "wan/info": {
            "internet_access": {"status": True},
            "infra": "ftth",
            "ip_address": {"v4": ["84.1.2.3"], "v6": ["2a02::1"]},
        },
        "ont/optical/info": {"rx": -18.4, "tx": 2.3},
        "ont/status": {"status": "up"},
        "lan/wifi/standard": {"standard": "7"},
        "lan/wifi/radio/configuration?frequency=2.4GHz": {
            "enable": True, "disabled_by_user": False, "channel": 6, "channel_bandwidth": "40MHz",
        },
        "lan/wifi/radio/configuration?frequency=5GHz": {
            "enable": True, "disabled_by_user": False, "channel": 36, "channel_bandwidth": "160MHz",
        },
        "lan/wifi/radio/configuration?frequency=6GHz": {
            "enable": True, "disabled_by_user": False, "channel": 69, "channel_bandwidth": "320MHz",
        },
        "lan/dhcp/v4/server/configuration?pool_type=PRIVATE": {
            "enable": True,
            "gateway": "192.168.1.1",
            "static_address": [
                {"enable": True, "ip_address": "192.168.1.50", "mac_address": "11:22:33:44:55:66", "device_name": "NAS", "comment": "Home"}
            ],
        },
        "phone/info": {"number": "0123456789", "status": "registered", "handset": "1"},
        "lan/wifi/power": {"enabled": True},
        "lan/wifi/unified/configuration?network_type=PRIVATE": {"ssid": "SFR_BOX10", "enable": True},
        "lan/wifi/unified/configuration?network_type=GUEST": {"ssid": "SFR_GUEST", "password": "guestpass", "enable": True},
        "lan/management/configuration?lan_type=PRIVATE": {"ip_address": "192.168.1.1", "upnp": True},
        "lan/ethernet/port": [
            {"id": "eth1", "enabled": True, "status": "up", "current_bitrate": 10000, "max_bitrate": 10000},
            {"id": "eth2", "enabled": True, "status": "up", "current_bitrate": 2500, "max_bitrate": 2500},
        ],
        "lan/connected_device": [
            {
                "name": "iPhone-Lbz",
                "device_type": "phone",
                "mac_address": "aa:11:22:33:44:55",
                "active": True,
                "ip_address": {"v4": ["192.168.1.25"]},
                "lan_connection": {"wifi": {"ssid": "SFR_BOX10", "frequency": "6GHz", "signal_strength": "-52"}},
            },
            {
                "name": "Serveur-HA",
                "device_type": "pc",
                "mac_address": "bb:11:22:33:44:55",
                "active": True,
                "ip_address": {"v4": ["192.168.1.10"]},
            },
        ],
    }

    async def fake_gwapi(path: str):
        return gw_map.get(path)

    drv._xml_call = AsyncMock(side_effect=fake_xml)  # type: ignore[method-assign]
    drv._optional_xml = AsyncMock(side_effect=fake_xml)  # type: ignore[method-assign]
    drv._optional_gwapi = AsyncMock(side_effect=fake_gwapi)  # type: ignore[method-assign]

    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.device.model_name == "SFR Box 10+"
    assert snap.device.lan_ip == "192.168.1.1"
    assert snap.wifi.enabled is True
    assert snap.wifi.ssid_primary == "SFR_BOX10"
    assert snap.wifi.guest_enabled is True
    assert snap.wifi.guest_ssid == "SFR_GUEST"
    assert snap.wifi.guest_key == "guestpass"
    assert snap.wifi.bands_active == ["2.4GHz", "5GHz", "6GHz"]
    assert len(snap.wifi.radios) == 3
    assert snap.wifi.radios[2].width_mhz == 320
    assert snap.wifi.radios[2].standard == "Wi-Fi 7"
    assert snap.line_diag.sfp_present is True
    assert snap.line_diag.sfp_rx_power_dbm == -18.4
    assert snap.line_diag.sfp_tx_power_dbm == 2.3
    assert snap.capabilities.supports_line_diagnostics is True
    assert snap.capabilities.supports_dhcp_static is True
    assert snap.capabilities.supports_guest_wifi is False
    assert snap.capabilities.supports_guest_wifi_qr is True
    assert snap.exposure is not None and snap.exposure.upnp_enabled is True
    assert len(snap.dhcp_leases) == 1
    assert snap.dhcp_leases[0].hostname == "NAS"
    assert len(snap.physical_ports) == 3  # 2 Ethernet + 1 Phone
    assert snap.physical_ports[0].port_type == "sfp+" and snap.physical_ports[0].speed_mbps == 10000
    assert snap.physical_ports[1].name == "Port ETH2 (2.5G)"
    assert snap.physical_ports[2].port_type == "phone" and snap.physical_ports[2].link_up is True
    assert len(snap.hosts) == 2
    assert snap.hosts[0].connection_type == "wifi" and snap.hosts[0].wifi_band == "6GHz" and snap.hosts[0].rssi_dbm == -52
    assert snap.hosts[1].connection_type == "ethernet" and snap.hosts[1].ipv4 == "192.168.1.10"


def test_sfr_auth_error_classification_and_cookie_forwarding() -> None:
    """SFR auth.checkToken code 112 raises BoxAuthError (not cannot_connect), and Set-Cookie is forwarded to /gwapi/."""
    import asyncio
    import pytest
    from custom_components.domolink_box.drivers.base import BoxAuthError

    class _FakeResp:
        def __init__(self, status: int, body: str, cookies=None) -> None:
            self.status = status
            self._body = body
            self.cookies = cookies or {}
            self.headers = {}

        async def text(self) -> str:
            return self._body

        async def json(self, content_type=None):
            import json
            return json.loads(self._body)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    seen_headers: dict = {}

    class _FakeSession:
        def request(self, method: str, url: str, **kwargs):
            m = (kwargs.get("params") or {}).get("method")
            if m == "auth.getToken":
                return _FakeResp(200, '<rsp stat="ok"><auth token="tok123" method="passwd"/></rsp>', cookies={"sid": "abc"})
            return _FakeResp(200, '<rsp stat="fail"><err code="112" msg="Invalid login"/></rsp>')

        def get(self, url: str, **kwargs):
            seen_headers.update(kwargs.get("headers") or {})
            return _FakeResp(200, '{"result":{"status":"SUCCESS"},"data":{"ok":true}}')

    drv = SfrBoxDriver(_FakeSession(), host="192.168.1.1", password="wrong")  # type: ignore[arg-type]
    with pytest.raises(BoxAuthError):
        asyncio.run(drv.async_authenticate())
    assert drv._cookies.get("sid") == "abc"

    drv.token = "tok123"
    data = asyncio.run(drv._optional_gwapi("device/info"))
    assert data == {"ok": True}
    assert "sid=abc" in seen_headers.get("Cookie", "")
    assert seen_headers.get("X-Auth-Token") == "tok123"


def test_sfr_box10_xml_116_falls_back_to_gwapi_login() -> None:
    """When SFR Box 10+ rejects legacy XML auth.checkToken with code 116, driver falls back to POST /gwapi/auth/login."""
    import asyncio
    import json

    class _FakeResp:
        def __init__(self, status: int, body: str) -> None:
            self.status = status
            self._body = body
            self.cookies = {}
            self.headers = {}

        async def text(self) -> str:
            return self._body

        async def json(self, content_type=None):
            return json.loads(self._body)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    class _Box10Session:
        def request(self, method: str, url: str, **kwargs):
            m = (kwargs.get("params") or {}).get("method")
            if m == "auth.getToken":
                return _FakeResp(200, '<rsp stat="ok"><auth token="tok123" method="passwd"/></rsp>')
            return _FakeResp(200, '<rsp stat="fail"><err code="116" msg="Invalid authentification"/></rsp>')

        def post(self, url: str, **kwargs):
            assert url.endswith("/gwapi/auth/login")
            return _FakeResp(200, '{"result":{"status":"SUCCESS"},"data":{"token":"gw_jwt_123"}}')

    drv = SfrBoxDriver(_Box10Session(), host="192.168.1.1", password="admin_password")  # type: ignore[arg-type]
    asyncio.run(drv.async_authenticate())
    assert drv._use_gwapi_only is True
    assert drv._gwapi_token == "gw_jwt_123"



