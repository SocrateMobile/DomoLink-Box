"""Update platform for DomoLink Box (router & repeater firmware updates)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.update import UpdateDeviceClass, UpdateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkBoxCoordinator
from .models import WifiRepeater


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Box firmware update entities."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[UpdateEntity] = [DomoLinkBoxFirmwareUpdateEntity(coord)]

    if coord.subdevices_enabled and coord.data:
        for rep in coord.data.repeaters:
            if rep.firmware_version:
                entities.append(DomoLinkRepeaterFirmwareUpdateEntity(coord, rep))

    async_add_entities(entities)


class DomoLinkBoxFirmwareUpdateEntity(
    CoordinatorEntity[DomoLinkBoxCoordinator], UpdateEntity
):
    """Home Assistant UpdateEntity representing the router's firmware status."""

    _attr_has_entity_name = True
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_name = "Firmware"

    def __init__(self, coordinator: DomoLinkBoxCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.unique_box_id}_firmware_update"

    @property
    def device_info(self) -> DeviceInfo:
        return self.coordinator.device_info

    @property
    def title(self) -> str | None:
        snap = self.coordinator.data
        return f"Firmware {snap.device.model_name}" if snap else "Firmware Box"

    @property
    def installed_version(self) -> str | None:
        snap = self.coordinator.data
        if not snap or not snap.device.firmware_version:
            return None
        ver = snap.device.firmware_version.strip()
        return None if ver.lower() in ("unknown", "none", "—", "-") else ver

    @property
    def latest_version(self) -> str | None:
        snap = self.coordinator.data
        if not snap:
            return None
        if snap.device.firmware_update_available and snap.device.latest_firmware_version:
            return snap.device.latest_firmware_version
        return self.installed_version

    @property
    def release_url(self) -> str | None:
        snap = self.coordinator.data
        return snap.device.firmware_release_url if snap else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "domolink_box_firmware_entity": True,
            "optional_online_check_enabled": self.coordinator.firmware_update_check_enabled,
        }


class DomoLinkRepeaterFirmwareUpdateEntity(
    CoordinatorEntity[DomoLinkBoxCoordinator], UpdateEntity
):
    """Home Assistant UpdateEntity representing a Wi-Fi repeater's firmware status."""

    _attr_has_entity_name = True
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_name = "Firmware"

    def __init__(
        self, coordinator: DomoLinkBoxCoordinator, repeater: WifiRepeater
    ) -> None:
        super().__init__(coordinator)
        self._repeater_id = repeater.id
        self._initial = repeater
        self._attr_unique_id = (
            f"{coordinator.unique_box_id}_rep_{repeater.id}_firmware_update"
        )

    def _current(self) -> WifiRepeater | None:
        snap = self.coordinator.data
        if not snap:
            return self._initial
        for rep in snap.repeaters:
            if rep.id == self._repeater_id:
                return rep
        return self._initial

    @property
    def device_info(self) -> DeviceInfo:
        rep = self._current() or self._initial
        return self.coordinator.repeater_device_info(rep)

    @property
    def title(self) -> str | None:
        rep = self._current() or self._initial
        return f"Firmware {rep.name}"

    @property
    def installed_version(self) -> str | None:
        rep = self._current()
        if not rep or not rep.firmware_version:
            return None
        ver = rep.firmware_version.strip()
        return None if ver.lower() in ("unknown", "none", "—", "-") else ver

    @property
    def latest_version(self) -> str | None:
        rep = self._current()
        if not rep:
            return None
        if rep.firmware_update_available and rep.latest_firmware_version:
            return rep.latest_firmware_version
        return self.installed_version

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "domolink_box_firmware_entity": True,
            "repeater_id": self._repeater_id,
        }
