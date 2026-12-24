"""Regression test for Orange Livebox 5 + SSW Wi-Fi 6 repeaters over Ethernet."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from custom_components.domolink_box.drivers.livebox import LiveboxDriver


def test_livebox_ssw_wifi6_repeaters_ethernet_client_mapping() -> None:
    """Clients with tag ssw_sta on eth0/eth2 map to the matching SSW repeater."""
    driver = LiveboxDriver(
        session=MagicMock(),
        host="192.168.1.1",
        port=80,
        use_https=False,
        username="admin",
        password="secret",
    )
    driver.context_id = "ctx_test"

    devices_payload = {
        "status": [
            {
                "Key": "2C:08:23:21:28:E0",
                "PhysAddress": "2C:08:23:21:28:E0",
                "Name": "repeteurwifi6-28E0",
                "DeviceType": "repeteurwifi6",
                "ProductClass": "WIFI6REPSERCOMM",
                "IPAddress": "192.168.1.11",
                "Active": True,
                "Layer2Interface": "eth2",
                "InterfaceName": "eth2",
                "Tags": "lan mac physical eth ipv4 ipv6 dhcp manageable ssw orange",
                "SSW": {
                    "State": "Synced",
                    "SoftwareVersion": "SR6R-fr-03.02.05.02",
                    "UplinkType": "Ethernet",
                },
            },
            {
                "Key": "2C:08:23:21:27:A0",
                "PhysAddress": "2C:08:23:21:27:A0",
                "Name": "repeteurwifi6-27A0",
                "DeviceType": "repeteurwifi6",
                "ProductClass": "WIFI6REPSERCOMM",
                "IPAddress": "192.168.1.16",
                "Active": True,
                "Layer2Interface": "eth0",
                "InterfaceName": "eth0",
                "Tags": "lan mac physical eth ipv4 ipv6 dhcp manageable ssw orange",
                "SSW": {
                    "State": "Synced",
                    "SoftwareVersion": "SR6R-fr-03.02.05.02",
                    "UplinkType": "Ethernet",
                },
            },
            {
                "PhysAddress": "AA:BB:CC:DD:DE:17",
                "Name": "Samsung-Refrigerator",
                "IPAddress": "192.168.1.30",
                "Active": True,
                "Layer2Interface": "eth0",
                "InterfaceName": "eth0",
                "Tags": "lan edev mac physical ipv4 ipv6 dhcp flowstats ssw_sta wifi events",
                "SignalStrength": -52,
            },
            {
                "PhysAddress": "AA:BB:CC:DD:C7:EC",
                "Name": "Netatmo-Presence",
                "IPAddress": "192.168.1.31",
                "Active": True,
                "Layer2Interface": "eth0",
                "InterfaceName": "eth0",
                "Tags": "lan edev mac physical ipv4 ipv6 dhcp flowstats ssw_sta wifi mdns events",
                "SignalStrength": -47,
            },
            {
                "PhysAddress": "AA:BB:CC:DD:BF:0E",
                "Name": "net_a1_BF0E",
                "IPAddress": "192.168.1.32",
                "Active": True,
                "Layer2Interface": "eth2",
                "InterfaceName": "eth2",
                "Tags": "lan edev mac physical ipv4 ipv6 dhcp flowstats ssw_sta wifi events",
                "SignalStrength": -69,
            },
            {
                "PhysAddress": "AA:BB:CC:DD:F7:2F",
                "Name": "Google-Home",
                "IPAddress": "192.168.1.33",
                "Active": True,
                "Layer2Interface": "eth2",
                "InterfaceName": "eth2",
                "Tags": "lan edev mac physical ipv4 ipv6 dhcp flowstats ssw_sta wifi mdns events",
                "SignalStrength": -48,
            },
            {
                "PhysAddress": "AA:BB:CC:DD:00:01",
                "Name": "NAS-Ethernet",
                "IPAddress": "192.168.1.50",
                "Active": True,
                "Layer2Interface": "eth0",
                "InterfaceName": "eth0",
                "Tags": "lan mac physical eth ipv4 ipv6 dhcp",
            },
        ]
    }

    async def fake_ws(service: str, method: str, params=None):
        if service == "DeviceInfo" and method == "get":
            return {
                "status": {
                    "ModelName": "SagemcomFast5656_OFR",
                    "ProductClass": "Livebox Fibre",
                    "SoftwareVersion": "SGFI-fr-G06.R06.C01_12",
                    "SerialNumber": "LB5SERIAL",
                    "UpTime": 7200,
                }
            }
        if service == "NMC" and method == "getWANStatus":
            return {"data": {"LinkState": "up", "LinkType": "gpon", "IPAddress": "1.2.3.4"}}
        if service == "Devices" and method == "get":
            return devices_payload
        if service == "TopologyDiagnostics" and method == "buildTopology":
            return {"status": [{"Name": "LIVEBOX", "Children": []}]}
        return {}

    driver._ws_call = AsyncMock(side_effect=fake_ws)
    driver._optional_ws = AsyncMock(side_effect=fake_ws)

    snap = asyncio.run(driver.async_fetch_snapshot())

    reps = {r.name: r for r in snap.repeaters}
    assert set(reps.keys()) == {"repeteurwifi6-28E0", "repeteurwifi6-27A0"}
    assert reps["repeteurwifi6-27A0"].connected_clients == 2
    assert reps["repeteurwifi6-28E0"].connected_clients == 2
    assert reps["repeteurwifi6-27A0"].firmware_version == "SR6R-fr-03.02.05.02"
    assert reps["repeteurwifi6-28E0"].firmware_version == "SR6R-fr-03.02.05.02"

    by_name = {h.hostname: h for h in snap.hosts}
    assert by_name["Samsung-Refrigerator"].parent_node_name == "repeteurwifi6-27A0"
    assert by_name["Netatmo-Presence"].parent_node_name == "repeteurwifi6-27A0"
    assert by_name["net_a1_BF0E"].parent_node_name == "repeteurwifi6-28E0"
    assert by_name["Google-Home"].parent_node_name == "repeteurwifi6-28E0"
    # Pure Ethernet device on eth0 must stay attached to gateway, not the Wi-Fi repeater
    assert by_name["NAS-Ethernet"].parent_node_id == "gateway"
