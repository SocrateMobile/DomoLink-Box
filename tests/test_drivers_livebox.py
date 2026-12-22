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


def test_livebox_ftth_rate_computed_from_byte_counters() -> None:
    """On FTTH Livebox where DownstreamCurrRate is 0, throughput is computed from BytesReceived/BytesSent deltas."""
    import asyncio
    from unittest.mock import AsyncMock
    import pytest

    drv = LiveboxDriver(session=None, password="secret")  # type: ignore[arg-type]
    drv.context_id = "ctx-1"

    poll_idx = {"i": 0}

    async def fake_ws(service: str, method: str, params=None, **kwargs):
        if service == "DeviceInfo":
            return {"status": {"ProductClass": "Livebox 6", "SoftwareVersion": "1.0", "SerialNumber": "LB6", "UpTime": 1000}}
        if service == "NMC" and method == "getWANStatus":
            return {"data": {"WanState": "up", "LinkType": "gpon", "IPAddress": "80.1.2.3"}}
        if service == "HomeLan" and method == "getWANCounters":
            if poll_idx["i"] == 0:
                return {"status": {"BytesReceived": 1_000_000, "BytesSent": 500_000}}
            return {"status": {"BytesReceived": 2_250_000, "BytesSent": 750_000}}
        return {"status": {}}

    drv._ws_call = AsyncMock(side_effect=fake_ws)  # type: ignore[method-assign]

    snap1 = asyncio.run(drv.async_fetch_snapshot())
    assert snap1.wan.bytes_down_total == 1_000_000
    assert snap1.wan.bytes_up_total == 500_000

    # Simulate 10 seconds elapsed before next poll: +1,250,000 B RX = 1000.0 kb/s, +250,000 B TX = 200.0 kb/s
    drv._prev_stats_ts = (drv._prev_stats_ts or 0.0) - 10.0
    poll_idx["i"] = 1
    snap2 = asyncio.run(drv.async_fetch_snapshot())
    assert snap2.wan.rate_down_kbps == pytest.approx(1000.0, rel=0.05)
    assert snap2.wan.rate_up_kbps == pytest.approx(200.0, rel=0.05)


def test_livebox_optional_403_does_not_abort_snapshot_and_retries_empty_body() -> None:
    """Optional 403 on secondary Livebox service returns {} without breaking snapshot; empty body is retried."""
    import asyncio
    import json
    from unittest.mock import AsyncMock

    class _Resp:
        def __init__(self, status: int, body: str) -> None:
            self.status = status
            self._body = body

        async def text(self) -> str:
            return self._body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    attempts = {"empty": 0}

    class _Sess:
        def post(self, url: str, **kwargs):
            svc = (kwargs.get("json") or {}).get("service")
            if svc == "Firewall":
                return _Resp(403, '{"status": null}')
            if svc == "DeviceInfo":
                attempts["empty"] += 1
                if attempts["empty"] == 1:
                    return _Resp(200, "")
                return _Resp(200, json.dumps({"status": {"ProductClass": "Livebox 7"}}))
            return _Resp(200, '{"status": {}}')

    drv = LiveboxDriver(_Sess(), password="pw")  # type: ignore[arg-type]
    drv.context_id = "ctx-ok"

    # Empty body on DeviceInfo is retried cleanly
    res = asyncio.run(drv._ws_call("DeviceInfo", "get"))
    assert attempts["empty"] == 2
    assert res["status"]["ProductClass"] == "Livebox 7"

    # Optional 403 returns {} without raising BoxAuthError
    drv.async_authenticate = AsyncMock()  # type: ignore[method-assign]
    fw = asyncio.run(drv._optional_ws("Firewall", "getPortForwarding"))
    assert fw == {}


def test_livebox_maps_clients_to_wifi6_repeaters_via_topology_and_bssid() -> None:
    """Livebox Wi-Fi 6 repeaters attach clients from TopologyDiagnostics tree and BSSID prefix matching."""
    import asyncio
    from unittest.mock import AsyncMock

    drv = LiveboxDriver(session=None, password="secret")  # type: ignore[arg-type]
    drv.context_id = "ctx-1"

    async def fake_ws(service: str, method: str, params=None, **kwargs):
        if service == "DeviceInfo":
            return {"status": {"ProductClass": "Livebox 6", "SoftwareVersion": "1.0", "SerialNumber": "LB6", "UpTime": 1000}}
        if service == "NMC" and method == "getWANStatus":
            return {"data": {"WanState": "up", "LinkType": "gpon", "IPAddress": "80.1.2.3"}}
        if service == "Devices" and method == "get":
            return {
                "status": [
                    {
                        "Key": "2C:08:23:21:27:A0",
                        "PhysAddress": "2C:08:23:21:27:A0",
                        "Name": "repeteurwifi6-27A0",
                        "ProductClass": "WIFI6REPSERCOMM",
                        "InterfaceType": "Ethernet",
                        "Active": True,
                        "IPAddress": "192.168.1.16",
                    },
                    {
                        "Key": "AA:BB:CC:DD:EE:01",
                        "PhysAddress": "AA:BB:CC:DD:EE:01",
                        "Name": "iPhone-Salon",
                        "InterfaceType": "802.11",
                        "Active": True,
                        "IPAddress": "192.168.1.50",
                    },
                    {
                        "Key": "AA:BB:CC:DD:EE:02",
                        "PhysAddress": "AA:BB:CC:DD:EE:02",
                        "Name": "TV-Chambre",
                        "InterfaceType": "802.11",
                        "Active": True,
                        "IPAddress": "192.168.1.51",
                        "Master": "2C:08:23:21:27:A4",  # Repeater Wi-Fi BSSID (+4 offset)
                    },
                ]
            }
        if service == "TopologyDiagnostics" and method == "buildTopology":
            assert params == {"SendXmlFile": "false"}
            return {
                "status": [
                    {
                        "Key": "gateway",
                        "Children": [
                            {
                                "Key": "2C:08:23:21:27:A0",
                                "PhysAddress": "2C:08:23:21:27:A0",
                                "Children": [
                                    {
                                        "Key": "wl0",
                                        "Tags": "interface",
                                        "OperatingFrequencyBand": "5GHz",
                                        "Children": [
                                            {"Key": "AA:BB:CC:DD:EE:01", "PhysAddress": "AA:BB:CC:DD:EE:01"}
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        return {"status": {}}

    drv._ws_call = AsyncMock(side_effect=fake_ws)  # type: ignore[method-assign]
    snap = asyncio.run(drv.async_fetch_snapshot())

    assert len(snap.repeaters) == 1
    rep = snap.repeaters[0]
    assert rep.id == "2c08232127a0"
    assert rep.connected_clients == 2
    by_mac = {h.mac: h for h in snap.hosts}
    assert by_mac["AA:BB:CC:DD:EE:01"].parent_node_id == "2c08232127a0"
    assert by_mac["AA:BB:CC:DD:EE:01"].parent_node_name == "repeteurwifi6-27A0"
    assert by_mac["AA:BB:CC:DD:EE:01"].wifi_band == "5GHz"
    assert by_mac["AA:BB:CC:DD:EE:02"].parent_node_id == "2c08232127a0"
    assert by_mac["AA:BB:CC:DD:EE:02"].parent_node_name == "repeteurwifi6-27A0"



