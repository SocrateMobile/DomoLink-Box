"""Binary sensor platform for DomoLink Box (WAN & Wi-Fi status, zero PII)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkBoxCoordinator
from .models import BoxSnapshot


@dataclass(frozen=True, kw_only=True)
class DomoLinkBoxBinarySensorDescription(BinarySensorEntityDescription):
    """Describe a DomoLink Box binary sensor."""

    is_on_fn: Callable[[BoxSnapshot], bool]
    exists_fn: Callable[[BoxSnapshot], bool] = lambda _: True
    attrs_fn: Callable[[BoxSnapshot], dict[str, Any]] | None = None


BINARY_DESCRIPTIONS: tuple[DomoLinkBoxBinarySensorDescription, ...] = (
    DomoLinkBoxBinarySensorDescription(
        key="wan_connected",
        name="Connexion Internet",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        icon="mdi:wan",
        is_on_fn=lambda s: s.wan.connected,
        attrs_fn=lambda s: {
            "link_type": s.wan.link_type,
            "operator": s.device.operator,
            "model": s.device.model_name,
        },
    ),
    DomoLinkBoxBinarySensorDescription(
        key="wifi_active",
        name="État Wi-Fi",
        device_class=BinarySensorDeviceClass.RUNNING,
        icon="mdi:wifi",
        is_on_fn=lambda s: s.wifi.enabled,
        attrs_fn=lambda s: {
            "bands_active": list(s.wifi.bands_active),
        },
    ),
    DomoLinkBoxBinarySensorDescription(
        key="repeater_offline_alert",
        name="Alerte Répéteur Hors Ligne",
        device_class=BinarySensorDeviceClass.PROBLEM,
        icon="mdi:wifi-alert",
        exists_fn=lambda s: bool(s.repeaters),
        is_on_fn=lambda s: s.has_offline_repeater,
    ),
    DomoLinkBoxBinarySensorDescription(
        key="unknown_device_alert",
        name="Nouvel Appareil Inconnu",
        device_class=BinarySensorDeviceClass.PROBLEM,
        icon="mdi:lan-pending",
        is_on_fn=lambda s: s.unknown_devices_count > 0,
        attrs_fn=lambda s: {"unknown_count": s.unknown_devices_count},
    ),
    DomoLinkBoxBinarySensorDescription(
        key="missed_calls",
        name="Appel Manqué",
        icon="mdi:phone-missed",
        exists_fn=lambda s: s.capabilities.supports_call_log,
        is_on_fn=lambda s: any(c.direction == "missed" for c in s.calls),
        attrs_fn=lambda s: {
            "missed_calls": [
                {
                    "timestamp": c.timestamp_iso,
                    "duration_seconds": c.duration_seconds,
                }
                for c in s.calls
                if c.direction == "missed"
            ]
        },
    ),
    DomoLinkBoxBinarySensorDescription(
        key="remote_access",
        name="Accès Distant",
        icon="mdi:remote-desktop",
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: s.device.remote_access_enabled is not None,
        is_on_fn=lambda s: bool(s.device.remote_access_enabled),
    ),
    DomoLinkBoxBinarySensorDescription(
        key="dns_ok",
        name="Résolution DNS",
        icon="mdi:dns",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: s.wan.dns_ok is not None,
        is_on_fn=lambda s: bool(s.wan.dns_ok),
    ),
    DomoLinkBoxBinarySensorDescription(
        key="dyndns_ok",
        name="DynDNS",
        icon="mdi:web-sync",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: bool(s.device.dyndns_status),
        is_on_fn=lambda s: all(s.device.dyndns_status.values()),
        attrs_fn=lambda s: {"services": dict(s.device.dyndns_status)},
    ),
)


class DomoLinkBoxBinarySensor(
    CoordinatorEntity[DomoLinkBoxCoordinator], BinarySensorEntity
):
    """Representation of a DomoLink Box binary sensor."""

    _attr_has_entity_name = True
    entity_description: DomoLinkBoxBinarySensorDescription

    def __init__(
        self,
        coordinator: DomoLinkBoxCoordinator,
        description: DomoLinkBoxBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.unique_box_id}_{description.key}"
        self._attr_device_info = coordinator.device_info

    @property
    def is_on(self) -> bool | None:
        snap = self.coordinator.data
        if snap is None:
            return None
        return self.entity_description.is_on_fn(snap)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        snap = self.coordinator.data
        if snap is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(snap)


class DomoLinkBoxSubdeviceConnectivity(
    CoordinatorEntity[DomoLinkBoxCoordinator], BinarySensorEntity
):
    """Connectivity binary sensor for a discovered repeater or TV player."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(
        self,
        coordinator: DomoLinkBoxCoordinator,
        kind: str,
        sub_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._kind = kind
        self._sub_id = sub_id
        self._attr_name = "Connexion"
        if kind == "repeater":
            self._attr_icon = "mdi:wifi-star"
            self._attr_unique_id = f"{coordinator.unique_box_id}_rep_{sub_id}_online"
            rep = next((r for r in (coordinator.data.repeaters if coordinator.data else []) if r.id == sub_id), None)
            if rep is not None:
                self._attr_device_info = coordinator.repeater_device_info(rep)
        else:
            self._attr_icon = "mdi:television-box"
            self._attr_unique_id = f"{coordinator.unique_box_id}_stb_{sub_id}_online"
            pl = next((p for p in (coordinator.data.players if coordinator.data else []) if p.id == sub_id), None)
            if pl is not None:
                self._attr_device_info = coordinator.player_device_info(pl)

    @property
    def is_on(self) -> bool | None:
        snap = self.coordinator.data
        if snap is None:
            return None
        if self._kind == "repeater":
            rep = next((r for r in snap.repeaters if r.id == self._sub_id), None)
            return rep.online if rep else None
        pl = next((p for p in snap.players if p.id == self._sub_id), None)
        return pl.online if pl else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Box binary sensors."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    snap = coord.data
    entities: list[BinarySensorEntity] = [
        DomoLinkBoxBinarySensor(coord, desc)
        for desc in BINARY_DESCRIPTIONS
        if snap is not None and desc.exists_fn(snap)
    ]
    async_add_entities(entities)

    if not coord.subdevices_enabled:
        return

    added_keys: set[str] = set()

    @callback
    def _discover_subdevices() -> None:
        cur = coord.data
        if cur is None:
            return
        new_entities: list[BinarySensorEntity] = []
        for rep in cur.repeaters:
            k = f"rep_{rep.id}"
            if k not in added_keys:
                added_keys.add(k)
                new_entities.append(DomoLinkBoxSubdeviceConnectivity(coord, "repeater", rep.id))
        for pl in cur.players:
            k = f"stb_{pl.id}"
            if k not in added_keys:
                added_keys.add(k)
                new_entities.append(DomoLinkBoxSubdeviceConnectivity(coord, "player", pl.id))
        if new_entities:
            async_add_entities(new_entities)

    _discover_subdevices()
    entry.async_on_unload(coord.async_add_listener(_discover_subdevices))
