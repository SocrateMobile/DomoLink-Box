"""Unit tests for DomoLink Box v2.0 evolutions."""
from __future__ import annotations

import asyncio
import types

from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver
from custom_components.domolink_box.models import WifiRepeater
from custom_components.domolink_box.network_tools import build_wol_magic_packet
from custom_components.domolink_box.wifi_scheduler import is_in_quiet_window
from homeassistant.config_entries import ConfigEntry
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_build_wol_magic_packet_102_bytes() -> None:
    """Verify Wake-on-LAN magic packet is 6x0xFF + 16xMAC."""
    pkt = build_wol_magic_packet("AA:BB:CC:DD:EE:FF")
    assert len(pkt) == 102
    assert pkt[:6] == b"\xff" * 6
    assert pkt[6:12] == bytes.fromhex("AABBCCDDEEFF")


def test_wifi_scheduler_quiet_window_midnight_and_daytime() -> None:
    """Verify quiet window handles midnight wrap and daytime intervals."""
    assert is_in_quiet_window("23:30", "23:00", "07:00") is True
    assert is_in_quiet_window("03:15", "23:00", "07:00") is True
    assert is_in_quiet_window("07:00", "23:00", "07:00") is False
    assert is_in_quiet_window("14:00", "23:00", "07:00") is False
    assert is_in_quiet_window("13:30", "13:00", "15:00") is True
    assert is_in_quiet_window("16:00", "13:00", "15:00") is False


def test_freebox_optical_sfp_nat_dhcp_and_block() -> None:
    """Verify Freebox FTTH SFP RX/TX normalization, NAT rules, DHCP leases, and host block."""
    put_calls: list[tuple[str, dict]] = []

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if method in ("POST", "PUT"):
            put_calls.append((url, kwargs.get("json") or {}))
        if url.endswith("/login/"):
            return FakeHttpResponse(200, {"success": True, "result": {"challenge": "c"}})
        if url.endswith("/login/session/"):
            return FakeHttpResponse(200, {"success": True, "result": {"session_token": "s"}})
        if url.endswith("/connection/"):
            return FakeHttpResponse(200, {"success": True, "result": {"state": "up", "media": "ftth"}})
        if url.endswith("/system/"):
            return FakeHttpResponse(200, {"success": True, "result": {"board_name": "fbx9", "serial": "S"}})
        if url.endswith("/connection/ftth/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": {
                        "sfp_present": True,
                        "sfp_model": "F-SFP-10G",
                        "sfp_pwr_rx": -1840,
                        "sfp_pwr_tx": 210,
                    },
                },
            )
        if url.endswith("/fw/redir/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": [
                        {
                            "id": 1,
                            "comment": "HA",
                            "ip_proto": "tcp",
                            "wan_port_start": 8123,
                            "wan_port_end": 8123,
                            "lan_ip": "192.168.1.10",
                            "lan_port": 8123,
                            "enabled": True,
                        }
                    ],
                },
            )
        if url.endswith("/dhcp/static_lease/"):
            return FakeHttpResponse(
                200,
                {"success": True, "result": [{"mac": "11:22:33:44:55:66", "ip": "192.168.1.10", "hostname": "HA"}]},
            )
        if url.endswith("/parental/filter/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": [
                        {
                            "id": 9,
                            "macs": ["AA:BB:CC:DD:EE:FF"],
                            "desc": "DomoLink Block AA:BB:CC:DD:EE:FF",
                            "filter_state": "denied",
                        }
                    ],
                },
            )
        if url.endswith("/lan/browser/pub/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": [
                        {"primary_name": "KidPhone", "active": True, "l2ident": {"id": "AA:BB:CC:DD:EE:FF"}},
                    ],
                },
            )
        return FakeHttpResponse(200, {"success": True, "result": []})

    drv = FreeboxDriver(FakeClientSession(handler), app_token="t")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())

    assert snap.line_diag.sfp_rx_power_dbm == -18.4
    assert snap.line_diag.sfp_tx_power_dbm == 2.1
    assert len(snap.nat_rules) == 1
    assert snap.nat_rules[0].wan_port_start == 8123
    assert len(snap.dhcp_leases) == 1
    assert snap.hosts[0].blocked is True

    asyncio.run(drv.async_set_host_blocked("AA:BB:CC:DD:EE:FF", False))
    assert any(
        "parental/filter/9" in u
        and body.get("filter_state") == "allowed"
        and body.get("forced_mode") == "allowed"
        for u, body in put_calls
    )


def test_sfr_dsl_line_diagnostics_and_coordinator_history() -> None:
    """Verify SFR DSL noise/attenuation parsing and coordinator rolling history + offline alert."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        m = (kwargs.get("params") or {}).get("method")
        if m == "system.getInfo":
            return FakeHttpResponse(200, '<rsp stat="ok"><system product_id="NB6" mac_addr="00:11" uptime="10"/></rsp>')
        if m == "wan.getInfo":
            return FakeHttpResponse(200, '<rsp stat="ok"><wan status="up" infra="adsl"/></rsp>')
        if m == "dsl.getInfo":
            return FakeHttpResponse(
                200,
                '<rsp stat="ok"><dsl rate_down="15000" rate_up="1000" noise_down="6.2" noise_up="7.1" attenuation_down="18.5" attenuation_up="11.0"/></rsp>',
            )
        return FakeHttpResponse(200, '<rsp stat="ok"></rsp>')

    drv = SfrBoxDriver(FakeClientSession(handler), password="")  # type: ignore[arg-type]
    entry = ConfigEntry(entry_id="e1", data={"operator": "sfr"})
    coord = DomoLinkBoxCoordinator(types.SimpleNamespace(), entry, drv)  # type: ignore[arg-type]
    snap1 = asyncio.run(coord._async_update_data())
    snap2 = asyncio.run(coord._async_update_data())

    assert snap1.line_diag.dsl_noise_down_db == 6.2
    assert snap1.line_diag.dsl_attn_down_db == 18.5
    assert len(snap2.history) == 2

    snap2.repeaters = [WifiRepeater(id="r1", name="R1", online=False)]
    assert snap2.has_offline_repeater is True
