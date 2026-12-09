"""Sensor platform for DomoLink Box (strictly zero PII in state attributes)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfDataRate, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkBoxCoordinator
from .models import BoxSnapshot


@dataclass(frozen=True, kw_only=True)
class DomoLinkBoxSensorDescription(SensorEntityDescription):
    """Describe a DomoLink Box sensor."""

    value_fn: Callable[[BoxSnapshot], Any]
    exists_fn: Callable[[BoxSnapshot], bool] = lambda _: True
    attrs_fn: Callable[[BoxSnapshot], dict[str, Any]] | None = None


def _uptime_timestamp(snap: BoxSnapshot) -> datetime | None:
    if snap.device.uptime_seconds <= 0:
        return None
    boot_dt = datetime.now(timezone.utc) - timedelta(seconds=snap.device.uptime_seconds)
    # Round to nearest minute so state does not jitter on every poll
    return boot_dt.replace(second=0, microsecond=0)


SENSOR_DESCRIPTIONS: tuple[DomoLinkBoxSensorDescription, ...] = (
    DomoLinkBoxSensorDescription(
        key="down_rate",
        name="Débit Descendant",
        icon="mdi:download-network-outline",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda s: round(s.wan.rate_down_kbps, 1),
    ),
    DomoLinkBoxSensorDescription(
        key="up_rate",
        name="Débit Montant",
        icon="mdi:upload-network-outline",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda s: round(s.wan.rate_up_kbps, 1),
    ),
    DomoLinkBoxSensorDescription(
        key="connected_hosts",
        name="Appareils Connectés",
        icon="mdi:devices",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.active_hosts_count,
        attrs_fn=lambda s: {
            "wifi_count": s.active_wifi_hosts_count,
            "ethernet_count": s.active_ethernet_hosts_count,
            "known_total": len(s.hosts),
        },
    ),
    DomoLinkBoxSensorDescription(
        key="missed_calls",
        name="Appels Manqués",
        icon="mdi:phone-missed",
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda s: s.capabilities.supports_call_log,
        value_fn=lambda s: s.missed_calls_count,
    ),
    DomoLinkBoxSensorDescription(
        key="cpu_temperature",
        name="Température Box",
        icon="mdi:thermometer",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.capabilities.supports_temperature and s.device.cpu_temp_c is not None,
        value_fn=lambda s: s.device.cpu_temp_c,
    ),
    DomoLinkBoxSensorDescription(
        key="last_boot",
        name="Dernier Démarrage",
        icon="mdi:clock-check-outline",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: s.device.uptime_seconds > 0,
        value_fn=_uptime_timestamp,
    ),
)


class DomoLinkBoxSensor(CoordinatorEntity[DomoLinkBoxCoordinator], SensorEntity):
    """Representation of a DomoLink Box metric sensor."""

    _attr_has_entity_name = True
    entity_description: DomoLinkBoxSensorDescription

    def __init__(
        self,
        coordinator: DomoLinkBoxCoordinator,
        description: DomoLinkBoxSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.unique_box_id}_{description.key}"
        self._attr_device_info = coordinator.device_info

    @property
    def native_value(self) -> Any:
        snap = self.coordinator.data
        if snap is None:
            return None
        return self.entity_description.value_fn(snap)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        snap = self.coordinator.data
        if snap is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(snap)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Box sensors."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    snap = coord.data
    entities = [
        DomoLinkBoxSensor(coord, desc)
        for desc in SENSOR_DESCRIPTIONS
        if snap is not None and desc.exists_fn(snap)
    ]
    async_add_entities(entities)
