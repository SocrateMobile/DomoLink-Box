"""Button platform for DomoLink Box (Reboot & Manual Refresh)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkBoxCoordinator


@dataclass(frozen=True, kw_only=True)
class DomoLinkBoxButtonDescription(ButtonEntityDescription):
    """Describe a DomoLink Box button."""

    press_fn: Callable[[DomoLinkBoxCoordinator], Awaitable[None]]


async def _do_reboot(coord: DomoLinkBoxCoordinator) -> None:
    await coord.driver.async_reboot()


async def _do_refresh(coord: DomoLinkBoxCoordinator) -> None:
    await coord.async_request_refresh()


BUTTON_DESCRIPTIONS: tuple[DomoLinkBoxButtonDescription, ...] = (
    DomoLinkBoxButtonDescription(
        key="reboot_box",
        name="Redémarrer la Box",
        icon="mdi:restart-alert",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
        press_fn=_do_reboot,
    ),
    DomoLinkBoxButtonDescription(
        key="refresh_now",
        name="Actualiser",
        icon="mdi:refresh",
        entity_category=EntityCategory.DIAGNOSTIC,
        press_fn=_do_refresh,
    ),
)


class DomoLinkBoxButton(CoordinatorEntity[DomoLinkBoxCoordinator], ButtonEntity):
    """Representation of a DomoLink Box action button."""

    _attr_has_entity_name = True
    entity_description: DomoLinkBoxButtonDescription

    def __init__(
        self,
        coordinator: DomoLinkBoxCoordinator,
        description: DomoLinkBoxButtonDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.unique_box_id}_{description.key}"
        self._attr_device_info = coordinator.device_info

    async def async_press(self) -> None:
        await self.entity_description.press_fn(self.coordinator)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Box buttons."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([DomoLinkBoxButton(coord, desc) for desc in BUTTON_DESCRIPTIONS])
