"""DataUpdateCoordinator for DomoLink Box."""
from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ENABLE_SUBDEVICES,
    CONF_ENABLE_TRACKERS,
    CONF_HOST,
    CONF_MODEL_NAME,
    CONF_OPERATOR,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL,
    CONF_TRACKED_MACS,
    DEFAULT_ENABLE_SUBDEVICES,
    DEFAULT_ENABLE_TRACKERS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    SUPPORTED_OPERATORS,
)
from .drivers import BaseBoxDriver, BoxAuthError, BoxDriverError
from .models import BoxSnapshot, TvPlayer, WifiRepeater

_LOGGER = logging.getLogger(__name__)


class DomoLinkBoxCoordinator(DataUpdateCoordinator[BoxSnapshot]):
    """Coordinator managing periodic local polling of an ISP router."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        driver: BaseBoxDriver,
    ) -> None:
        self.entry = entry
        self.driver = driver
        interval = self._compute_interval(entry)
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(seconds=interval),
        )

    @staticmethod
    def _compute_interval(entry: ConfigEntry) -> int:
        raw = (entry.options or {}).get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        try:
            val = int(raw)
        except (TypeError, ValueError):
            val = DEFAULT_SCAN_INTERVAL
        return max(MIN_SCAN_INTERVAL, min(MAX_SCAN_INTERVAL, val))

    def apply_options(self) -> None:
        """Apply updated scan_interval from ConfigEntry options."""
        self.update_interval = timedelta(seconds=self._compute_interval(self.entry))

    @property
    def operator(self) -> str:
        """Return configured ISP operator slug."""
        return str(self.entry.data.get(CONF_OPERATOR) or self.driver.operator)

    @property
    def unique_box_id(self) -> str:
        """Stable unique prefix for entities of this router."""
        serial = str(self.entry.data.get(CONF_SERIAL) or "")
        if not serial and self.data:
            serial = self.data.device.serial_or_uid
        return serial or self.entry.entry_id

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for this ISP box."""
        snap = self.data
        op_label = SUPPORTED_OPERATORS.get(self.operator, "ISP Router")
        model = (
            snap.device.model_name
            if snap
            else str(self.entry.data.get(CONF_MODEL_NAME) or op_label)
        )
        sw_version = snap.device.firmware_version if snap else None
        host = str(self.entry.data.get(CONF_HOST) or "")
        scheme = "https" if self.driver.use_https else "http"
        cfg_url = f"{scheme}://{host}" if host else None

        return DeviceInfo(
            identifiers={(DOMAIN, self.unique_box_id)},
            name=model,
            manufacturer=op_label,
            model=model,
            sw_version=sw_version or None,
            configuration_url=cfg_url,
        )

    @property
    def trackers_enabled(self) -> bool:
        """Return True if LAN device_tracker creation is enabled in options."""
        return bool((self.entry.options or {}).get(CONF_ENABLE_TRACKERS, DEFAULT_ENABLE_TRACKERS))

    @property
    def subdevices_enabled(self) -> bool:
        """Return True if Wi-Fi repeater & TV player sub-devices are enabled."""
        return bool((self.entry.options or {}).get(CONF_ENABLE_SUBDEVICES, DEFAULT_ENABLE_SUBDEVICES))

    def repeater_device_info(self, repeater: WifiRepeater) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for a discovered Wi-Fi repeater."""
        op_label = SUPPORTED_OPERATORS.get(self.operator, "ISP Router")
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.unique_box_id}_rep_{repeater.id}")},
            via_device=(DOMAIN, self.unique_box_id),
            name=repeater.name,
            manufacturer=op_label,
            model=repeater.model,
            sw_version=repeater.firmware_version or None,
        )

    def player_device_info(self, player: TvPlayer) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for a discovered TV player/decoder."""
        op_label = SUPPORTED_OPERATORS.get(self.operator, "ISP Router")
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.unique_box_id}_stb_{player.id}")},
            via_device=(DOMAIN, self.unique_box_id),
            name=player.name,
            manufacturer=op_label,
            model=player.model,
        )

    @property
    def tracked_macs(self) -> set[str]:
        """Return upper-case MAC addresses explicitly selected for tracking."""
        raw: Any = (self.entry.options or {}).get(CONF_TRACKED_MACS) or []
        if isinstance(raw, list):
            return {str(m).strip().upper() for m in raw if str(m).strip()}
        return set()

    async def _async_update_data(self) -> BoxSnapshot:
        """Fetch latest router state from local driver."""
        try:
            return await self.driver.async_fetch_snapshot()
        except BoxAuthError as err:
            raise ConfigEntryAuthFailed(f"Authentication failed on {self.operator}: {err}") from err
        except BoxDriverError as err:
            raise UpdateFailed(f"Communication error with {self.operator}: {err}") from err
        except Exception as err:
            raise UpdateFailed(f"Unexpected error polling {self.operator}: {err}") from err
