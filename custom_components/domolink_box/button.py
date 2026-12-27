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
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkBoxCoordinator
from .models import BoxSnapshot


@dataclass(frozen=True, kw_only=True)
class DomoLinkBoxButtonDescription(ButtonEntityDescription):
    """Describe a DomoLink Box button."""

    press_fn: Callable[[DomoLinkBoxCoordinator], Awaitable[None]]
    exists_fn: Callable[[BoxSnapshot], bool] | None = None


async def _do_reboot(coord: DomoLinkBoxCoordinator) -> None:
    await coord.driver.async_reboot()


async def _do_refresh(coord: DomoLinkBoxCoordinator) -> None:
    await coord.async_request_refresh()


async def _do_speedtest(coord: DomoLinkBoxCoordinator) -> None:
    await coord.async_run_speedtest()


async def _do_ring_phone(coord: DomoLinkBoxCoordinator) -> None:
    await coord.driver.async_ring_phone()


async def _do_clear_calls(coord: DomoLinkBoxCoordinator) -> None:
    await coord.driver.async_clear_calls()
    await coord.async_request_refresh()


async def _do_start_wps(coord: DomoLinkBoxCoordinator) -> None:
    await coord.driver.async_start_wps()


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
    DomoLinkBoxButtonDescription(
        key="run_speedtest",
        name="Tester Latence & Débit WAN",
        icon="mdi:speedometer",
        entity_category=EntityCategory.DIAGNOSTIC,
        press_fn=_do_speedtest,
    ),
    DomoLinkBoxButtonDescription(
        key="ring_phone",
        name="Faire Sonner le Téléphone",
        icon="mdi:phone-ring",
        entity_category=EntityCategory.CONFIG,
        press_fn=_do_ring_phone,
        exists_fn=lambda s: s.capabilities.supports_ring_phone,
    ),
    DomoLinkBoxButtonDescription(
        key="clear_calls",
        name="Effacer le Journal d'Appels",
        icon="mdi:phone-remove",
        entity_category=EntityCategory.CONFIG,
        press_fn=_do_clear_calls,
        exists_fn=lambda s: s.capabilities.supports_clear_calls,
    ),
    DomoLinkBoxButtonDescription(
        key="start_wps",
        name="Appairage WPS (2 min)",
        icon="mdi:wifi-sync",
        entity_category=EntityCategory.CONFIG,
        press_fn=_do_start_wps,
        exists_fn=lambda s: s.capabilities.supports_wps,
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


class DomoLinkBoxRepeaterRebootButton(
    CoordinatorEntity[DomoLinkBoxCoordinator], ButtonEntity
):
    """Reboot button for a discovered Wi-Fi repeater (when supported)."""

    _attr_has_entity_name = True
    _attr_name = "Redémarrer"
    _attr_icon = "mdi:restart"
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: DomoLinkBoxCoordinator, repeater_id: str) -> None:
        super().__init__(coordinator)
        self._repeater_id = repeater_id
        self._attr_unique_id = f"{coordinator.unique_box_id}_rep_{repeater_id}_reboot"
        rep = next((r for r in (coordinator.data.repeaters if coordinator.data else []) if r.id == repeater_id), None)
        if rep is not None:
            self._attr_device_info = coordinator.repeater_device_info(rep)

    async def async_press(self) -> None:
        snap = self.coordinator.data
        if snap is None:
            return
        rep = next((r for r in snap.repeaters if r.id == self._repeater_id), None)
        if rep is not None:
            await self.coordinator.driver.async_reboot_repeater(rep)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Box buttons."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    snap = coord.data
    async_add_entities(
        [
            DomoLinkBoxButton(coord, desc)
            for desc in BUTTON_DESCRIPTIONS
            if desc.exists_fn is None or (snap is not None and desc.exists_fn(snap))
        ]
    )

    if not coord.subdevices_enabled:
        return

    added_rep_ids: set[str] = set()

    @callback
    def _discover_repeater_buttons() -> None:
        cur = coord.data
        if cur is None:
            return
        new_entities = []
        for rep in cur.repeaters:
            if rep.can_reboot and rep.id not in added_rep_ids:
                added_rep_ids.add(rep.id)
                new_entities.append(DomoLinkBoxRepeaterRebootButton(coord, rep.id))
        if new_entities:
            async_add_entities(new_entities)

    _discover_repeater_buttons()
    entry.async_on_unload(coord.async_add_listener(_discover_repeater_buttons))
