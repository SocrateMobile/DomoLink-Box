"""Optional LAN device_tracker platform for DomoLink Box (disabled by default)."""
from __future__ import annotations

try:
    from homeassistant.components.device_tracker import ScannerEntity, SourceType
except ImportError:
    from homeassistant.components.device_tracker import SourceType
    from homeassistant.components.device_tracker.config_entry import ScannerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkBoxCoordinator
from .models import LanHost


class DomoLinkBoxDeviceTracker(
    CoordinatorEntity[DomoLinkBoxCoordinator], ScannerEntity
):
    """Track presence of an explicitly selected LAN device via the ISP router."""

    def __init__(self, coordinator: DomoLinkBoxCoordinator, mac: str, initial_name: str) -> None:
        super().__init__(coordinator)
        self._mac = mac.upper()
        self._attr_name = initial_name or self._mac
        self._attr_unique_id = f"{coordinator.unique_box_id}_tracker_{self._mac.replace(':', '').lower()}"

    def _find_host(self) -> LanHost | None:
        snap = self.coordinator.data
        if snap is None:
            return None
        for h in snap.hosts:
            if h.mac.upper() == self._mac:
                return h
        return None

    @property
    def source_type(self) -> SourceType:
        return SourceType.ROUTER

    @property
    def is_connected(self) -> bool:
        host = self._find_host()
        return bool(host and host.active)

    @property
    def mac_address(self) -> str:
        return self._mac

    @property
    def ip_address(self) -> str | None:
        host = self._find_host()
        return host.ipv4 if host else None

    @property
    def hostname(self) -> str | None:
        host = self._find_host()
        return host.hostname if host else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up opt-in LAN device trackers when enabled in OptionsFlow."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    if not coord.trackers_enabled:
        return

    registered_macs: set[str] = set()

    @callback
    def _sync_trackers() -> None:
        if not coord.trackers_enabled or coord.data is None:
            return
        wanted = coord.tracked_macs
        new_entities: list[DomoLinkBoxDeviceTracker] = []
        for h in coord.data.hosts:
            mac_up = h.mac.upper()
            if mac_up in registered_macs:
                continue
            if wanted and mac_up not in wanted:
                continue
            if not wanted:
                # Safety guard: if trackers_enabled is True but no specific MAC was selected,
                # do not auto-create dozens of trackers.
                continue
            registered_macs.add(mac_up)
            new_entities.append(DomoLinkBoxDeviceTracker(coord, mac_up, h.hostname))

        if new_entities:
            async_add_entities(new_entities)

    _sync_trackers()
    entry.async_on_unload(coord.async_add_listener(_sync_trackers))
