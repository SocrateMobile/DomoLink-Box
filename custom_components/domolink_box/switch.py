"""Switch platform for DomoLink Box (Wi-Fi, Guest Wi-Fi, Front LEDs)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_ENABLE_WAN_ACCESS_SWITCHES,
    DEFAULT_ENABLE_WAN_ACCESS_SWITCHES,
    DOMAIN,
)
from .coordinator import DomoLinkBoxCoordinator
from .drivers import BaseBoxDriver
from .models import BoxSnapshot, LanHost, PortForwardRule


@dataclass(frozen=True, kw_only=True)
class DomoLinkBoxSwitchDescription(SwitchEntityDescription):
    """Describe a DomoLink Box switch."""

    exists_fn: Callable[[BoxSnapshot], bool]
    is_on_fn: Callable[[BoxSnapshot], bool | None]
    set_fn: Callable[[BaseBoxDriver, bool], Awaitable[None]]


SWITCH_DESCRIPTIONS: tuple[DomoLinkBoxSwitchDescription, ...] = (
    DomoLinkBoxSwitchDescription(
        key="wifi_main",
        name="Wi-Fi Principal",
        icon="mdi:wifi",
        entity_category=EntityCategory.CONFIG,
        exists_fn=lambda s: s.capabilities.supports_wifi_toggle,
        is_on_fn=lambda s: s.wifi.enabled,
        set_fn=lambda d, state: d.async_set_wifi(enabled=state, guest=False),
    ),
    DomoLinkBoxSwitchDescription(
        key="wifi_guest",
        name="Wi-Fi Invité",
        icon="mdi:wifi-star",
        entity_category=EntityCategory.CONFIG,
        exists_fn=lambda s: s.capabilities.supports_guest_wifi,
        is_on_fn=lambda s: s.wifi.guest_enabled,
        set_fn=lambda d, state: d.async_set_wifi(enabled=state, guest=True),
    ),
    DomoLinkBoxSwitchDescription(
        key="led_display",
        name="Voyants Façade",
        icon="mdi:led-on",
        entity_category=EntityCategory.CONFIG,
        exists_fn=lambda s: s.capabilities.supports_led_toggle,
        is_on_fn=lambda s: s.device.led_enabled,
        set_fn=lambda d, state: d.async_set_led(enabled=state),
    ),
    DomoLinkBoxSwitchDescription(
        key="mobile_data",
        name="Données Mobiles (4G/5G)",
        icon="mdi:cellular-data",
        entity_category=EntityCategory.CONFIG,
        exists_fn=lambda s: s.capabilities.supports_mobile_data_toggle,
        is_on_fn=lambda s: bool(s.cellular and s.cellular.mobile_data_enabled),
        set_fn=lambda d, state: d.async_set_mobile_data(enabled=state),
    ),
)


class DomoLinkBoxSwitch(CoordinatorEntity[DomoLinkBoxCoordinator], SwitchEntity):
    """Representation of a DomoLink Box control switch."""

    _attr_has_entity_name = True
    entity_description: DomoLinkBoxSwitchDescription

    def __init__(
        self,
        coordinator: DomoLinkBoxCoordinator,
        description: DomoLinkBoxSwitchDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.unique_box_id}_{description.key}"
        self._attr_device_info = coordinator.device_info

    @property
    def assumed_state(self) -> bool:
        if self.entity_description.key != "led_display":
            return False
        snap = self.coordinator.data
        if snap is None:
            return True
        return bool(snap.device.led_assumed or snap.device.led_enabled is None)

    @property
    def is_on(self) -> bool | None:
        snap = self.coordinator.data
        if snap is None:
            return None
        return self.entity_description.is_on_fn(snap)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.entity_description.set_fn(self.coordinator.driver, True)
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.entity_description.set_fn(self.coordinator.driver, False)
        await self.coordinator.async_request_refresh()


class DomoLinkBoxSidebarSwitch(
    CoordinatorEntity[DomoLinkBoxCoordinator], SwitchEntity
):
    """Config switch controlling visibility of the DomoLink Box sidebar panel."""

    _attr_has_entity_name = True
    _attr_name = "Panneau Barre Latérale"
    _attr_icon = "mdi:dock-left"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: DomoLinkBoxCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.unique_box_id}_sidebar_panel"
        self._attr_device_info = coordinator.device_info

    @property
    def is_on(self) -> bool:
        return self.coordinator.show_sidebar_panel

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_sidebar_panel(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_sidebar_panel(False)


class DomoLinkBoxHostWanSwitch(
    CoordinatorEntity[DomoLinkBoxCoordinator], SwitchEntity
):
    """Switch controlling Internet (WAN) access for a specific LAN host."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: DomoLinkBoxCoordinator, host: LanHost) -> None:
        super().__init__(coordinator)
        self._mac = host.mac
        mac_slug = host.mac.lower().replace(":", "")
        self._attr_unique_id = f"{coordinator.unique_box_id}_wan_access_{mac_slug}"
        self._attr_name = f"Accès Internet {host.hostname or host.mac}"
        self._attr_icon = "mdi:web-check"
        self._attr_device_info = coordinator.device_info

    @property
    def assumed_state(self) -> bool:
        if self.entity_description.key != "led_display":
            return False
        snap = self.coordinator.data
        if snap is None:
            return True
        return bool(snap.device.led_assumed or snap.device.led_enabled is None)

    @property
    def is_on(self) -> bool | None:
        snap = self.coordinator.data
        if snap is None:
            return None
        host = next((h for h in snap.hosts if h.mac == self._mac), None)
        if host is None:
            return None
        return not host.blocked

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.driver.async_set_host_blocked(self._mac, False)
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.driver.async_set_host_blocked(self._mac, True)
        await self.coordinator.async_request_refresh()


class DomoLinkBoxShieldLockSwitch(
    CoordinatorEntity[DomoLinkBoxCoordinator], SwitchEntity
):
    """Switch controlling Shield NAT lockdown on the router."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: DomoLinkBoxCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.unique_box_id}_shield_lockdown"
        self._attr_name = "Bouclier : Verrouillage NAT"
        self._attr_icon = "mdi:shield-lock"
        self._attr_device_info = coordinator.device_info

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.store.get_shield_snapshot().get("locked", False))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_shield_lockdown(reason="switch", rule_filter="tagged")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_shield_release(reason="switch")


class DomoLinkBoxNatRuleSwitch(
    CoordinatorEntity[DomoLinkBoxCoordinator], SwitchEntity
):
    """Switch to enable or disable an individual NAT port forwarding rule."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: DomoLinkBoxCoordinator, rule: PortForwardRule) -> None:
        super().__init__(coordinator)
        self._rule_id = rule.id
        self._attr_unique_id = f"{coordinator.unique_box_id}_nat_rule_{rule.id}"
        label = rule.comment or f"{rule.protocol} {rule.wan_port_start}->{rule.lan_port}"
        self._attr_name = f"NAT : {label}"
        self._attr_icon = "mdi:router-network"
        self._attr_device_info = coordinator.device_info

    @property
    def assumed_state(self) -> bool:
        if self.entity_description.key != "led_display":
            return False
        snap = self.coordinator.data
        if snap is None:
            return True
        return bool(snap.device.led_assumed or snap.device.led_enabled is None)

    @property
    def is_on(self) -> bool | None:
        snap = self.coordinator.data
        if snap is None:
            return None
        rule = next((r for r in snap.nat_rules if r.id == self._rule_id), None)
        return rule.enabled if rule is not None else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_nat_rule_enabled(self._rule_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_nat_rule_enabled(self._rule_id, False)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Box switches."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    snap = coord.data
    entities: list[SwitchEntity] = [
        DomoLinkBoxSwitch(coord, desc)
        for desc in SWITCH_DESCRIPTIONS
        if snap is not None and desc.exists_fn(snap)
    ]
    entities.append(DomoLinkBoxSidebarSwitch(coord))
    if snap is not None and snap.capabilities.supports_nat_toggle:
        entities.append(DomoLinkBoxShieldLockSwitch(coord))
        for rule in snap.nat_rules:
            if rule.id:
                entities.append(DomoLinkBoxNatRuleSwitch(coord, rule))
    async_add_entities(entities)

    wan_switches_enabled = bool(
        (entry.options or {}).get(
            CONF_ENABLE_WAN_ACCESS_SWITCHES, DEFAULT_ENABLE_WAN_ACCESS_SWITCHES
        )
    )
    if not wan_switches_enabled or snap is None or not snap.capabilities.supports_host_block:
        return

    added_macs: set[str] = set()

    @callback
    def _discover_host_switches() -> None:
        cur = coord.data
        if cur is None:
            return
        new_entities: list[SwitchEntity] = []
        for host in cur.hosts:
            if not host.mac or host.mac in added_macs:
                continue
            added_macs.add(host.mac)
            new_entities.append(DomoLinkBoxHostWanSwitch(coord, host))
        if new_entities:
            async_add_entities(new_entities)

    _discover_host_switches()
    entry.async_on_unload(coord.async_add_listener(_discover_host_switches))
