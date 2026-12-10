"""Unit tests for LiveboxDriver."""
from __future__ import annotations

import asyncio

from custom_components.domolink_box.drivers.livebox import LiveboxDriver
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_livebox_ws_context_and_snapshot() -> None:
    """Verify SoftAtHome createContext, X-Context header, and snapshot normalization."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        body = kwargs.get("json") or {}
        svc = body.get("service")
        mth = body.get("method")
        if svc == "sah.Device.Information" and mth == "createContext":
            return FakeHttpResponse(200, {"status": 0, "data": {"contextID": "ctx_livebox_77"}}, cookies={"sessid": "lb_cookie"})

        assert (kwargs.get("headers") or {}).get("X-Context") == "ctx_livebox_77"

        if svc == "DeviceInfo" and mth == "get":
            return FakeHttpResponse(200, {"status": {"ProductClass": "Livebox 7", "SoftwareVersion": "SG70_1.2", "SerialNumber": "LB7SN", "UpTime": 3600}})
        if svc == "NMC" and mth == "getWANStatus":
            return FakeHttpResponse(200, {"data": {"WanState": "up", "LinkType": "gpon", "IPAddress": "90.1.2.3"}})
        if svc == "HomeLan" and mth == "getWANCounters":
            return FakeHttpResponse(200, {"status": {"DownstreamCurrRate": 45200, "UpstreamCurrRate": 12400}})
        if svc == "NMC.Wifi" and mth == "get":
            return FakeHttpResponse(200, {"status": {"Enable": True, "SSID": "Livebox-Fibre"}})
        if svc == "NMC.Guest" and mth == "get":
            return FakeHttpResponse(200, {"status": {"Enable": True, "SSID": "Livebox-Guest", "KeyPassPhrase": "OrangeGuest!"}})
        if svc == "Hosts" and mth == "getDevices":
            return FakeHttpResponse(
                200,
                {
                    "status": [
                        {"PhysAddress": "11:22:33:44:55:66", "HostName": "TV-Salon", "IPAddress": "192.168.1.22", "Active": True, "InterfaceType": "Ethernet"}
                    ]
                },
            )
        if svc == "VoiceService.VoiceApplication" and mth == "getCallList":
            return FakeHttpResponse(200, {"status": [{"callType": "missed", "remoteNumber": "0140506070", "duration": 0}]})
        return FakeHttpResponse(200, {"status": True})

    sess = FakeClientSession(handler)
    drv = LiveboxDriver(sess, host="192.168.1.1", password="admin_password")  # type: ignore[arg-type]

    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.device.model_name == "Livebox 7"
    assert snap.wan.connected is True
    assert snap.wan.link_type == "ftth"
    assert snap.wan.rate_down_kbps == 45200.0
    assert snap.wifi.guest_enabled is True
    assert snap.capabilities.supports_guest_wifi_qr is True
    assert snap.active_ethernet_hosts_count == 1
    assert snap.missed_calls_count == 1

    asyncio.run(drv.async_set_wifi(False, guest=True))
    asyncio.run(drv.async_reboot())


def test_livebox_http_to_https_redirect_upgrades_and_disables_ssl_verify() -> None:
    """Livebox forcing HTTPS redirect on POST /ws preserves POST payload and uses ssl=False."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        assert kwargs.get("ssl") is False
        if url == "http://192.168.1.1/ws":
            return FakeHttpResponse(302, "", headers={"Location": "https://192.168.1.1:443/ws"})
        if url == "https://192.168.1.1:443/ws":
            return FakeHttpResponse(200, {"status": 0, "data": {"contextID": "ctx_https"}})
        return FakeHttpResponse(404, {})

    sess = FakeClientSession(handler)
    drv = LiveboxDriver(sess, host="192.168.1.1", port=80, use_https=False, password="admin_password")  # type: ignore[arg-type]

    asyncio.run(drv.async_authenticate())
    assert drv.context_id == "ctx_https"
    assert drv.use_https is True
    assert drv.port == 443
