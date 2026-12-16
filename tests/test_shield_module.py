"""Tests for the DomoLink-Box Shield NAT actuator and exposure audit."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from custom_components.domolink_box.const import EVENT_SHIELD_STATE
from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxExposure,
    BoxSnapshot,
    PortForwardRule,
    WanStatus,
    WifiStatus,
)


def _make_snap(rules: list[PortForwardRule]) -> BoxSnapshot:
    return BoxSnapshot(
        device=BoxDeviceInfo(
            operator="freebox",
            model_name="Freebox Ultra",
            firmware_version="4.9",
            serial_or_uid="FBX-U1",
        ),
        capabilities=BoxCapabilities(supports_nat_rules=True, supports_nat_toggle=True),
        wan=WanStatus(connected=True, link_type="ftth"),
        wifi=WifiStatus(enabled=True),
        nat_rules=rules,
        exposure=BoxExposure(
            remote_access_enabled=False,
            vpn_server_wireguard_enabled=True,
            upnp_enabled=False,
            exposed_ports=[443],
        ),
    )


def test_shield_lockdown_tagged_only_and_selective_release(tmp_path: Path) -> None:
    """Lockdown disables only [shield]-tagged active rules; release re-enables only those."""
    entry = MagicMock()
    entry.entry_id = "e_shield"
    entry.data = {"operator": "freebox", "host": "192.168.1.254", "serial": "FBX-U1"}
    entry.options = {}

    driver = MagicMock()
    driver.operator = "freebox"
    driver.use_https = False
    driver.async_set_nat_rule_enabled = AsyncMock()

    fired_events: list[tuple[str, dict[str, Any]]] = []
    hass = MagicMock()
    hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    hass.bus.async_fire = lambda ev, data: fired_events.append((ev, data))

    rules = [
        PortForwardRule("1", "HA [shield]", "TCP", 443, 443, "192.168.1.10", 443, True),
        PortForwardRule("2", "VoIP critical", "UDP", 5060, 5060, "192.168.1.20", 5060, True),
        PortForwardRule("3", "Old [shield] disabled", "TCP", 8443, 8443, "192.168.1.10", 8443, False),
    ]
    coord = DomoLinkBoxCoordinator(hass, entry, driver)
    coord.data = _make_snap(rules)
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]

    disabled = asyncio.run(coord.async_shield_lockdown(reason="distributed_attack", rule_filter="tagged"))
    assert disabled == ["1"]
    driver.async_set_nat_rule_enabled.assert_awaited_once_with("1", False)
    assert coord.store.get_shield_snapshot()["locked"] is True
    assert fired_events[-1][0] == EVENT_SHIELD_STATE
    assert fired_events[-1][1]["locked"] is True

    # Calling lockdown again while locked is idempotent
    driver.async_set_nat_rule_enabled.reset_mock()
    disabled_again = asyncio.run(coord.async_shield_lockdown(reason="repeat", rule_filter="tagged"))
    assert disabled_again == ["1"]
    driver.async_set_nat_rule_enabled.assert_not_awaited()

    # Release re-enables only rule "1"
    reenabled = asyncio.run(coord.async_shield_release(reason="manual"))
    assert reenabled == ["1"]
    driver.async_set_nat_rule_enabled.assert_awaited_once_with("1", True)
    assert coord.store.get_shield_snapshot()["locked"] is False
    assert fired_events[-1][1]["locked"] is False


def test_shield_lockdown_driver_error_emits_failure_event(tmp_path: Path) -> None:
    """When router fails during lockdown, shield emits locked=False with error."""
    entry = MagicMock()
    entry.entry_id = "e_err"
    entry.data = {"operator": "freebox", "host": "192.168.1.254", "serial": "FBX-E"}
    entry.options = {}

    driver = MagicMock()
    driver.operator = "freebox"
    driver.use_https = False
    driver.async_set_nat_rule_enabled = AsyncMock(side_effect=RuntimeError("Box unreachable"))

    fired_events: list[tuple[str, dict[str, Any]]] = []
    hass = MagicMock()
    hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    hass.bus.async_fire = lambda ev, data: fired_events.append((ev, data))

    coord = DomoLinkBoxCoordinator(hass, entry, driver)
    coord.data = _make_snap(
        [PortForwardRule("10", "HA [shield]", "TCP", 6969, 6969, "192.168.1.10", 8123, True)]
    )
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]

    res = asyncio.run(coord.async_shield_lockdown(reason="test_fail", rule_filter="tagged"))
    assert res == []
    assert coord.store.get_shield_snapshot()["locked"] is False
    assert fired_events[-1][0] == EVENT_SHIELD_STATE
    assert fired_events[-1][1]["locked"] is False
    assert "Box unreachable" in fired_events[-1][1]["error"]


def test_freebox_build_exposure_and_nat_toggle() -> None:
    """Freebox _build_exposure parses remote_access, wireguard, upnp, and active NAT ports."""
    rules = [
        PortForwardRule("1", "HA", "TCP", 6969, 6969, "192.168.1.10", 8123, True),
        PortForwardRule("2", "Off", "TCP", 8080, 8080, "192.168.1.10", 8080, False),
    ]
    exp = FreeboxDriver._build_exposure(
        {"remote_access": False, "remote_access_port": 443, "ping": True},
        {"enabled": True},
        {"enabled": False},
        rules,
    )
    assert exp.remote_access_enabled is False
    assert exp.vpn_server_wireguard_enabled is True
    assert exp.upnp_enabled is False
    assert exp.ping_wan_enabled is True
    assert exp.exposed_ports == [6969]
