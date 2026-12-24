"""Unit tests for Ubiquiti UniFi local driver (UniFi OS & Legacy Controller)."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from custom_components.domolink_box.const import OP_UNIFI
from custom_components.domolink_box.drivers import create_box_driver
from custom_components.domolink_box.drivers.unifi import UniFiDriver


def _mock_resp(status: int, payload: dict, headers: dict | None = None, cookies: dict | None = None):
    resp = MagicMock()
    resp.status = status
    resp.json = AsyncMock(return_value=payload)
    resp.headers = headers or {}
    resp.cookies = cookies or {}
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=resp)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm


def test_unifi_factory_and_snapshot_with_aps_and_firmware_update() -> None:
    session = MagicMock()
    driver = create_box_driver(
        session,
        {
            "operator": OP_UNIFI,
            "host": "192.168.1.1",
            "port": 443,
            "use_https": True,
            "username": "api",
            "password": "unifi-local-api-key",
        },
    )
    assert isinstance(driver, UniFiDriver)
    assert driver._use_api_key is True

    def fake_request(method, url, **kwargs):
        assert kwargs["headers"]["X-API-KEY"] == "unifi-local-api-key"
        if url.endswith("stat/health"):
            return _mock_resp(
                200,
                {
                    "data": [
                        {
                            "subsystem": "wan",
                            "status": "ok",
                            "wan_ip": "82.1.2.3",
                            "rx_bytes-r": 1250000,
                            "tx_bytes-r": 500000,
                        },
                        {"subsystem": "www", "latency": 4.2},
                    ]
                },
            )
        if url.endswith("stat/device"):
            return _mock_resp(
                200,
                {
                    "data": [
                        {
                            "type": "udm",
                            "name": "UDM Pro",
                            "model": "UDMPRO",
                            "mac": "AA:BB:CC:00:00:01",
                            "ip": "192.168.1.1",
                            "version": "4.0.21",
                            "upgradable": True,
                            "upgrade_to_firmware": "4.1.13",
                            "uptime": 86400,
                            "general_temperature": 46.5,
                            "state": 1,
                            "port_table": [
                                {"port_idx": 1, "name": "Port 1", "up": True, "speed": 1000, "full_duplex": True}
                            ],
                        },
                        {
                            "type": "uap",
                            "name": "AP Salon U6+",
                            "model": "U6+",
                            "mac": "AA:BB:CC:00:00:10",
                            "ip": "192.168.1.10",
                            "version": "6.6.77",
                            "upgradable": True,
                            "upgrade_to_firmware": "6.7.10",
                            "state": 1,
                            "num_sta": 1,
                            "uplink": {"type": "wire"},
                            "radio_table": [{"radio": "na", "channel": 44, "ht": 80}],
                        },
                    ]
                },
            )
        if url.endswith("stat/sta"):
            return _mock_resp(
                200,
                {
                    "data": [
                        {
                            "mac": "11:22:33:44:55:66",
                            "name": "iPhone Salon",
                            "ip": "192.168.10.25",
                            "is_wired": False,
                            "ap_mac": "AA:BB:CC:00:00:10",
                            "radio": "na",
                            "channel": 44,
                            "signal": -55,
                            "tx_rate": 866000,
                            "rx_bytes-r": 25000,
                            "tx_bytes-r": 12000,
                        },
                        {
                            "mac": "11:22:33:44:55:77",
                            "name": "NAS QNAP",
                            "ip": "192.168.20.10",
                            "is_wired": True,
                        },
                    ]
                },
            )
        if url.endswith("rest/wlanconf"):
            return _mock_resp(
                200,
                {
                    "data": [
                        {"_id": "w1", "name": "Maison-WiFi", "enabled": True, "is_guest": False},
                        {"_id": "w2", "name": "Maison-Invites", "enabled": False, "is_guest": True},
                    ]
                },
            )
        if url.endswith("rest/portforward"):
            return _mock_resp(
                200,
                {
                    "data": [
                        {
                            "_id": "pf1",
                            "name": "HA HTTPS",
                            "proto": "tcp",
                            "dst_port": "443",
                            "fwd": "192.168.20.20",
                            "fwd_port": "8123",
                            "enabled": True,
                        }
                    ]
                },
            )
        if url.endswith("rest/user"):
            return _mock_resp(
                200,
                {
                    "data": [
                        {"mac": "11:22:33:44:55:77", "name": "NAS QNAP", "use_fixedip": True, "fixed_ip": "192.168.20.10"}
                    ]
                },
            )
        return _mock_resp(200, {"data": []})

    session.request = MagicMock(side_effect=fake_request)

    asyncio.run(driver.async_authenticate())
    snap = asyncio.run(driver.async_fetch_snapshot())

    assert snap.device.model_name == "UDM Pro"
    assert snap.device.firmware_version == "4.0.21"
    assert snap.device.firmware_update_available is True
    assert snap.device.latest_firmware_version == "4.1.13"
    assert snap.wan.connected is True
    assert snap.wan.rate_down_kbps == 10000.0
    assert snap.wan.rate_up_kbps == 4000.0
    assert snap.wan.ping_ms == 4.2
    assert len(snap.repeaters) == 1
    assert snap.repeaters[0].name == "AP Salon U6+"
    assert snap.repeaters[0].connected_clients == 1
    assert snap.repeaters[0].firmware_update_available is True
    assert snap.repeaters[0].latest_firmware_version == "6.7.10"
    assert len(snap.hosts) == 2
    iphone = next(h for h in snap.hosts if h.hostname == "iPhone Salon")
    assert iphone.parent_node_name == "AP Salon U6+"
    assert iphone.wifi_band == "5GHz"
    assert len(snap.nat_rules) == 1
    assert len(snap.dhcp_leases) == 1
    assert len(snap.physical_ports) == 1
