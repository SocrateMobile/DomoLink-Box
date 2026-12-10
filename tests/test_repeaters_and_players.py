"""Unit tests for Wi-Fi repeaters and TV players across all 4 ISP drivers + media_player."""
from __future__ import annotations

import asyncio
import json
import types

from custom_components.domolink_box.const import DOMAIN
from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
from custom_components.domolink_box.drivers.bbox import BboxDriver
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.drivers.livebox import LiveboxDriver
from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver
from custom_components.domolink_box.media_player import (
    DomoLinkBoxTvPlayer,
    async_setup_entry as media_player_setup_entry,
)
from homeassistant.config_entries import ConfigEntry
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_freebox_discovers_repeaters_players_and_sends_remote_command() -> None:
    """Verify Freebox repeater + player discovery and HTTP remote_control command."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url.endswith("/login/"):
            return FakeHttpResponse(200, {"success": True, "result": {"challenge": "ch"}})
        if url.endswith("/login/session/"):
            return FakeHttpResponse(200, {"success": True, "result": {"session_token": "tok"}})
        if url.endswith("/connection/"):
            return FakeHttpResponse(200, {"success": True, "result": {"state": "up", "media": "ftth"}})
        if url.endswith("/system/"):
            return FakeHttpResponse(200, {"success": True, "result": {"board_name": "fbx8", "serial": "S1"}})
        if url.endswith("/wifi/ap/"):
            return FakeHttpResponse(200, {"success": True, "result": []})
        if url.endswith("/lan/browser/pub/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": [
                        {
                            "id": "ether-11:22:33:44:55:66",
                            "primary_name": "Répéteur Pop Salon",
                            "vendor_name": "Freebox Repeater",
                            "host_type": "repeater",
                            "active": True,
                            "l2ident": {"id": "11:22:33:44:55:66"},
                            "l3connectivities": [{"af": "ipv4", "addr": "192.168.1.30", "reachable": True}],
                            "access_point": {"connectivity_type": "wifi", "wifi_information": {"signal": -52}},
                        },
                        {
                            "id": "ether-11:22:33:44:55:77",
                            "primary_name": "Repeter Wifi Chambre",
                            "vendor_name": "Freebox Sas",
                            "host_type": "freebox_wifi",
                            "active": True,
                            "l2ident": {"id": "11:22:33:44:55:77"},
                            "l3connectivities": [{"af": "ipv4", "addr": "192.168.1.31", "reachable": True}],
                            "access_point": {"connectivity_type": "ethernet"},
                        },
                        {
                            "id": "ether-AA:BB:CC:DD:EE:01",
                            "primary_name": "Phone",
                            "host_type": "smartphone",
                            "active": True,
                            "l2ident": {"id": "AA:BB:CC:DD:EE:01"},
                            "access_point": {
                                "type": "repeater",
                                "connectivity_type": "wifi",
                                "mac": "11:22:33:44:55:66",
                                "wifi_information": {"standard": "be", "band": "6g", "signal": -55},
                            },
                        },
                        {
                            "id": "ether-AA:BB:CC:DD:EE:02",
                            "primary_name": "Direct-WiFi-Laptop",
                            "host_type": "laptop",
                            "active": True,
                            "l2ident": {"id": "AA:BB:CC:DD:EE:02"},
                            "access_point": {
                                "type": "gateway",
                                "connectivity_type": "wifi",
                                "wifi_information": {"standard": "ax", "band": "5g", "signal": -49},
                            },
                        },
                        {
                            "id": "ether-AA:BB:CC:DD:EE:03",
                            "primary_name": "NAS-10G",
                            "host_type": "nas",
                            "active": True,
                            "l2ident": {"id": "AA:BB:CC:DD:EE:03"},
                            "access_point": {
                                "type": "gateway",
                                "connectivity_type": "ethernet",
                                "ethernet_information": {"speed": 10000, "max_port_speed": 10000},
                            },
                        },
                        {
                            "id": "ether-66:55:44:33:22:11",
                            "primary_name": "Freebox Player Pop",
                            "host_type": "freebox_player",
                            "active": True,
                            "l2ident": {"id": "66:55:44:33:22:11"},
                            "l3connectivities": [{"af": "ipv4", "addr": "192.168.1.40", "reachable": True}],
                        },
                    ],
                },
            )
        if url.endswith("/player/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": [
                        {
                            "id": 1,
                            "device_name": "Player Pop",
                            "device_model": "fbxpop",
                            "mac": "66:55:44:33:22:11",
                            "reachable": True,
                        }
                    ],
                },
            )
        if url.endswith("/player/1/api/v6/status/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": {
                        "power_state": "running",
                        "foreground_app": {"package": "fr.freebox.tv"},
                    },
                },
            )
        if "/pub/remote_control" in url:
            return FakeHttpResponse(200, "ok")
        return FakeHttpResponse(200, {"success": True, "result": []})

    sess = FakeClientSession(handler)
    drv = FreeboxDriver(sess, app_token="tok123", remote_code="12345678")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())

    assert len(snap.repeaters) == 2
    assert snap.repeaters[0].name == "Répéteur Pop Salon"
    assert snap.repeaters[0].online is True
    assert snap.repeaters[0].signal_dbm == -52
    assert snap.repeaters[0].connected_clients == 1
    assert snap.repeaters[1].name == "Repeter Wifi Chambre"
    assert snap.repeaters[1].model == "Répéteur Wi-Fi Freebox"

    assert snap.direct_wifi_hosts_count == 2
    assert snap.direct_ethernet_hosts_count == 2
    phone = next(h for h in snap.hosts if h.hostname == "Phone")
    assert phone.wifi_standard == "Wi-Fi 7"
    assert phone.wifi_band == "6 GHz"
    assert phone.parent_node_name == "Répéteur Pop Salon"
    nas = next(h for h in snap.hosts if h.hostname == "NAS-10G")
    assert nas.port_type == "sfp+"
    assert nas.link_speed_mbps == 10000

    assert len(snap.players) == 1
    assert snap.players[0].id == "player_1"
    assert snap.players[0].power_state == "on"
    assert snap.players[0].current_app == "fr.freebox.tv"
    assert snap.players[0].ipv4 == "192.168.1.40"

    asyncio.run(drv.async_send_player_command(snap.players[0], "vol_up"))
    remote_calls = [c for c in sess.calls if "/pub/remote_control" in c[1]]
    assert len(remote_calls) == 1
    assert remote_calls[0][2]["params"] == {"code": "12345678", "key": "vol_inc"}


def test_livebox_discovers_repeater_and_orange_tv_8080() -> None:
    """Verify Orange Livebox repeater + TV decoder :8080 probe & remote command."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if ":8080/remoteControl/cmd" in url:
            op = (kwargs.get("params") or {}).get("operation")
            if op == "10":
                return FakeHttpResponse(
                    200,
                    {"result": {"data": {"activeStandbyState": "0", "osdContext": "LIVE"}}},
                )
            return FakeHttpResponse(200, {"result": {"responseCode": "0"}})

        body = kwargs.get("json") or {}
        svc = body.get("service")
        mth = body.get("method")
        if svc == "sah.Device.Information":
            return FakeHttpResponse(200, {"data": {"contextID": "ctx1"}})
        if svc == "DeviceInfo":
            return FakeHttpResponse(200, {"status": {"ProductClass": "Livebox 6", "SerialNumber": "LB6"}})
        if svc == "Devices" and mth == "get":
            return FakeHttpResponse(
                200,
                {
                    "status": [
                        {
                            "PhysAddress": "AA:11:22:33:44:55",
                            "Name": "Répéteur Wifi 6",
                            "ProductClass": "WifiRepeater6",
                            "Tags": "repeater",
                            "IPAddress": "192.168.1.20",
                            "InterfaceType": "802.11",
                            "SignalStrength": -48,
                            "Active": True,
                        },
                        {
                            "PhysAddress": "BB:11:22:33:44:55",
                            "Name": "Décodeur TV UHD",
                            "ProductClass": "TVUHD",
                            "Tags": "stb",
                            "IPAddress": "192.168.1.25",
                            "Active": True,
                        },
                    ]
                },
            )
        return FakeHttpResponse(200, {"status": {}})

    sess = FakeClientSession(handler)
    drv = LiveboxDriver(sess, password="secret")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())

    assert len(snap.repeaters) == 1
    assert snap.repeaters[0].link_type == "wifi"
    assert snap.repeaters[0].signal_dbm == -48

    assert len(snap.players) == 1
    assert snap.players[0].power_state == "on"
    assert snap.players[0].current_app == "LIVE"
    assert snap.players[0].supports_remote is True

    asyncio.run(drv.async_send_player_command(snap.players[0], "power"))
    cmd_calls = [c for c in sess.calls if ":8080/remoteControl/cmd" in c[1] and (c[2].get("params") or {}).get("operation") == "01"]
    assert len(cmd_calls) == 1
    assert cmd_calls[0][2]["params"]["key"] == "116"


def test_bbox_discovers_repeater_and_bbox_tv_with_timeout_resilience() -> None:
    """Verify Bbox repeater + STB discovery even when STB :8080 probe fails."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if "/api/v1/login" in url:
            return FakeHttpResponse(200, {}, cookies={"BBOX_ID": "ok"})
        if url.endswith("/api/v1/device"):
            return FakeHttpResponse(200, [{"device": {"modelname": "Bbox Ultym", "serialnumber": "BB1"}}])
        if url.endswith("/api/v1/hosts"):
            return FakeHttpResponse(
                200,
                [
                    {
                        "hosts": {
                            "list": [
                                {
                                    "macaddress": "CC:11:22:33:44:55",
                                    "hostname": "Bbox-Repeater-1",
                                    "ipaddress": "192.168.1.31",
                                    "active": 1,
                                    "link": "ethernet",
                                },
                                {
                                    "macaddress": "DD:11:22:33:44:55",
                                    "hostname": "Bbox-TV-4K",
                                    "devicetype": "stb",
                                    "ipaddress": "192.168.1.32",
                                    "active": 1,
                                },
                            ]
                        }
                    }
                ],
            )
        if ":8080/api.bbox.lan/v0/media" in url:
            return FakeHttpResponse(503, {})
        return FakeHttpResponse(200, [{}])

    sess = FakeClientSession(handler)
    drv = BboxDriver(sess, password="secret")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())

    assert len(snap.repeaters) == 1
    assert snap.repeaters[0].link_type == "ethernet"
    assert len(snap.players) == 1
    assert snap.players[0].name == "Bbox-TV-4K"
    assert snap.players[0].online is True


def test_sfr_discovers_repeater_and_stb_websocket_7682() -> None:
    """Verify SFR Smart Wi-Fi repeater + STB7/STB8 WS 7682 discovery and ButtonEvent."""
    sent_ws: list[str] = []

    class FakeWs:
        async def __aenter__(self) -> FakeWs:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def send_str(self, data: str) -> None:
            sent_ws.append(data)

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if method == "WS":
            return FakeWs()  # type: ignore[return-value]
        params = kwargs.get("params") or {}
        m = params.get("method")
        if m == "auth.getToken":
            return FakeHttpResponse(200, '<rsp stat="ok"><auth token="t1" method="all"/></rsp>')
        if m == "auth.checkToken":
            return FakeHttpResponse(200, '<rsp stat="ok"><auth token="t2"/></rsp>')
        if m == "system.getInfo":
            return FakeHttpResponse(200, '<rsp stat="ok"><system product_id="NB8" mac_addr="00:11:22:33:44:55" uptime="100"/></rsp>')
        if m == "wan.getInfo":
            return FakeHttpResponse(200, '<rsp stat="ok"><wan status="up" infra="ftth"/></rsp>')
        if m == "lan.getHostsList":
            return FakeHttpResponse(
                200,
                '<rsp stat="ok"><lan>'
                '<host mac="EE:11:22:33:44:55" name="SFR-Smart-Wifi-Repeater" ip="192.168.1.41" status="online" iface="wl0"/>'
                '<host mac="FF:11:22:33:44:55" name="Decodeur-STB8" ip="192.168.1.42" status="online" iface="lan0"/>'
                "</lan></rsp>",
            )
        return FakeHttpResponse(200, '<rsp stat="ok"></rsp>')

    sess = FakeClientSession(handler)
    drv = SfrBoxDriver(sess, password="secret")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())

    assert len(snap.repeaters) == 1
    assert snap.repeaters[0].model == "Répéteur Smart Wi-Fi SFR"
    assert len(snap.players) == 1
    assert snap.players[0].power_state == "on"
    assert snap.players[0].supports_remote is True

    asyncio.run(drv.async_send_player_command(snap.players[0], "ok"))
    assert len(sent_ws) >= 2
    last_payload = json.loads(sent_ws[-1])
    assert last_payload["Params"]["Action"] == "ButtonEvent"
    assert last_payload["Params"]["Press"] == ["OK"]


def test_media_player_platform_creates_entities_dynamically() -> None:
    """Verify media_player setup creates DomoLinkBoxTvPlayer entities for discovered players."""
    from custom_components.domolink_box.models import (
        BoxCapabilities,
        BoxDeviceInfo,
        BoxSnapshot,
        TvPlayer,
        WanStatus,
        WifiStatus,
    )

    snap = BoxSnapshot(
        device=BoxDeviceInfo(operator="freebox", model_name="Freebox Pop", firmware_version="4.8", serial_or_uid="POP1"),
        capabilities=BoxCapabilities(supports_tv_players=True, supports_player_remote=True),
        wan=WanStatus(connected=True),
        wifi=WifiStatus(enabled=True),
        players=[
            TvPlayer(
                id="player_1",
                name="Player Pop",
                online=True,
                power_state="on",
                current_app="fr.freebox.tv",
                supports_remote=True,
                supports_power_toggle=True,
                supports_volume=True,
            )
        ],
    )
    entry = ConfigEntry(entry_id="e1", data={"operator": "freebox", "serial": "POP1"}, options={"enable_subdevices": True})
    fake_driver = types.SimpleNamespace(operator="freebox", use_https=False)
    coord = DomoLinkBoxCoordinator(types.SimpleNamespace(), entry, fake_driver)  # type: ignore[arg-type]
    coord.data = snap

    hass = types.SimpleNamespace(data={DOMAIN: {"e1": coord}})
    added: list[DomoLinkBoxTvPlayer] = []
    asyncio.run(media_player_setup_entry(hass, entry, added.extend))  # type: ignore[arg-type]

    assert len(added) == 1
    assert added[0].state == "on"
    assert added[0].app_name == "fr.freebox.tv"
