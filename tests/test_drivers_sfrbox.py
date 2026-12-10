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
