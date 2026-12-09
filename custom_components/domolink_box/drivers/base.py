"""Abstract driver interface and exceptions for DomoLink Box."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import aiohttp

from ..models import BoxSnapshot, OperatorType


class BoxDriverError(Exception):
    """Generic ISP router communication error."""


class BoxAuthError(BoxDriverError):
    """Authentication or permission failure against the ISP router."""


class BoxUnsupportedActionError(BoxDriverError):
    """Action not supported by this ISP router hardware/firmware."""


class BaseBoxDriver(ABC):
    """Abstract base driver implemented by each ISP router adapter."""

    operator: OperatorType

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int = 80,
        use_https: bool = False,
    ) -> None:
        self._session = session
        self.host = host
        self.port = port
        self.use_https = use_https

    @property
    def base_url(self) -> str:
        """Build origin URL for HTTP requests."""
        scheme = "https" if self.use_https else "http"
        default_port = 443 if self.use_https else 80
        if self.port and self.port != default_port:
            return f"{scheme}://{self.host}:{self.port}"
        return f"{scheme}://{self.host}"

    @abstractmethod
    async def async_authenticate(self) -> None:
        """Authenticate or refresh local router session."""

    @abstractmethod
    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch and normalize router state into a BoxSnapshot."""

    @abstractmethod
    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Enable or disable primary or guest Wi-Fi."""

    @abstractmethod
    async def async_reboot(self) -> None:
        """Trigger a router reboot."""

    async def async_set_led(self, enabled: bool) -> None:
        """Enable or disable front-panel LEDs (when supported)."""
        raise BoxUnsupportedActionError(
            f"Front-panel LED control is not supported on {self.operator}"
        )

    async def async_close(self) -> None:
        """Clean up driver-owned resources if any."""
        return None


def safe_float(val: Any, default: float = 0.0) -> float:
    """Convert raw API value to float safely."""
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def safe_int(val: Any, default: int = 0) -> int:
    """Convert raw API value to int safely."""
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default
