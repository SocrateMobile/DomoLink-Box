"""Abstract driver interface and exceptions for DomoLink Box."""
from __future__ import annotations

from abc import ABC, abstractmethod
import socket
import ssl
from typing import Any

import aiohttp

from ..models import BoxExposure, BoxSnapshot, OperatorType, RemoteCommand, TvPlayer, WifiRepeater
from ..network_tools import async_send_wol


class BoxDriverError(Exception):
    """Generic ISP router communication error."""


class BoxAuthError(BoxDriverError):
    """Authentication or permission failure against the ISP router."""


class BoxDnsError(BoxDriverError):
    """DNS resolution failure for a local ISP router hostname."""


class BoxSslError(BoxDriverError):
    """SSL/TLS handshake or certificate error against the ISP router."""


class BoxUnsupportedActionError(BoxDriverError):
    """Action not supported by this ISP router hardware/firmware."""


def _iter_exception_chain(err: BaseException) -> list[BaseException]:
    """Walk __cause__, __context__, and aiohttp ClientConnectorError.os_error."""
    seen: set[int] = set()
    chain: list[BaseException] = []
    stack: list[BaseException] = [err]
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        chain.append(cur)
        os_err = getattr(cur, "os_error", None)
        if isinstance(os_err, BaseException):
            stack.append(os_err)
        if cur.__cause__ is not None:
            stack.append(cur.__cause__)
        if cur.__context__ is not None:
            stack.append(cur.__context__)
    return chain


def is_dns_error(err: BaseException) -> bool:
    """Return True if the exception (or its cause chain) is a DNS resolution failure."""
    dns_aiohttp_cls = getattr(aiohttp, "ClientConnectorDNSError", None)
    for exc in _iter_exception_chain(err):
        if isinstance(exc, (BoxDnsError, socket.gaierror)):
            return True
        if dns_aiohttp_cls is not None and isinstance(exc, dns_aiohttp_cls):
            return True
        if isinstance(exc, (aiohttp.ClientError, OSError, BoxDriverError)):
            msg = str(exc).lower()
            if any(
                marker in msg
                for marker in (
                    "name or service not known",
                    "nodename nor servname",
                    "temporary failure in name resolution",
                    "getaddrinfo failed",
                    "could not resolve",
                    "dns",
                )
            ):
                return True
    return False


def is_ssl_error(err: BaseException) -> bool:
    """Return True if the exception (or its cause chain) is an SSL/TLS error."""
    ssl_aiohttp_types = tuple(
        cls
        for name in (
            "ClientSSLError",
            "ClientConnectorSSLError",
            "ClientConnectorCertificateError",
            "ServerFingerprintMismatch",
        )
        if (cls := getattr(aiohttp, name, None)) is not None
    )
    for exc in _iter_exception_chain(err):
        if isinstance(exc, (BoxSslError, ssl.SSLError)):
            return True
        if ssl_aiohttp_types and isinstance(exc, ssl_aiohttp_types):
            return True
    return False


def classify_network_error(err: BaseException, context: str = "") -> BoxDriverError:
    """Wrap a network exception into BoxDnsError, BoxSslError, or BoxDriverError."""
    if isinstance(err, (BoxAuthError, BoxDnsError, BoxSslError)):
        return err
    msg = f"{context}: {err}" if context else str(err)
    if is_dns_error(err):
        return BoxDnsError(msg)
    if is_ssl_error(err):
        return BoxSslError(msg)
    if isinstance(err, BoxDriverError):
        return err
    return BoxDriverError(msg)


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

    def _alternate_endpoints(self) -> list[tuple[bool, int]]:
        """Return fallback (use_https, port) pairs for automatic HTTP/HTTPS retry."""
        if not self.use_https and self.port == 80:
            return [(True, 443)]
        if self.use_https and self.port == 443:
            return [(False, 80)]
        return [(not self.use_https, 443 if not self.use_https else 80)]

    @abstractmethod
    async def async_authenticate(self) -> None:
        """Authenticate or refresh local router session."""

    @abstractmethod
    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch and normalize router state into a BoxSnapshot."""

    @abstractmethod
    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Enable or disable primary or guest Wi-Fi."""

    async def async_start_wps(self) -> None:
        """Start a WPS Push-Button (PBC) pairing window (~120s) when supported."""
        raise BoxUnsupportedActionError(
            f"WPS pairing is not supported on {self.operator}"
        )

    @abstractmethod
    async def async_reboot(self) -> None:
        """Trigger a router reboot."""

    async def async_set_led(self, enabled: bool) -> None:
        """Enable or disable front-panel LEDs (when supported)."""
        raise BoxUnsupportedActionError(
            f"Front-panel LED control is not supported on {self.operator}"
        )

    async def async_set_guest_wifi_password(
        self, password: str, duration_hours: int = 0
    ) -> None:
        """Rotate or customize the guest Wi-Fi passphrase (when supported)."""
        raise BoxUnsupportedActionError(
            f"Guest Wi-Fi password rotation is not supported on {self.operator}"
        )

    async def async_power_cycle_poe(self, device_mac: str, port_idx: int) -> None:
        """Power-cycle a PoE switch/gateway port (when supported)."""
        raise BoxUnsupportedActionError(
            f"PoE power cycle is not supported on {self.operator}"
        )

    async def async_locate_device(self, device_mac: str, enabled: bool = True) -> None:
        """Toggle physical LED locate mode on a router/AP/switch (when supported)."""
        raise BoxUnsupportedActionError(
            f"Device locate mode is not supported on {self.operator}"
        )

    async def async_set_port_enabled(self, port_id: str, enabled: bool) -> None:
        """Enable or disable a physical Ethernet/SFP port administratively (when supported)."""
        raise BoxUnsupportedActionError(
            f"Physical port enable/disable is not supported on {self.operator}"
        )

    async def async_send_player_command(
        self, player: TvPlayer, command: RemoteCommand
    ) -> None:
        """Send a normalized remote control command to a discovered TV player."""
        raise BoxUnsupportedActionError(
            f"TV player remote control is not supported on {self.operator}"
        )

    async def async_reboot_repeater(self, repeater: WifiRepeater) -> None:
        """Reboot a discovered Wi-Fi repeater (when supported)."""
        raise BoxUnsupportedActionError(
            f"Wi-Fi repeater reboot is not supported on {self.operator}"
        )

    async def async_set_host_blocked(self, mac: str, blocked: bool) -> None:
        """Block or unblock internet access for a LAN host by MAC."""
        raise BoxUnsupportedActionError(
            f"LAN host blocking is not supported on {self.operator}"
        )

    async def async_wake_on_lan(self, mac: str) -> None:
        """Send a Wake-on-LAN magic packet to a LAN host MAC."""
        await async_send_wol(mac)

    async def async_add_static_lease(
        self, mac: str, ip: str, comment: str = ""
    ) -> None:
        """Create a static DHCP reservation (when supported)."""
        raise BoxUnsupportedActionError(
            f"Static DHCP reservation is not supported on {self.operator}"
        )

    async def async_delete_static_lease(self, mac: str) -> None:
        """Delete a static DHCP reservation (when supported)."""
        raise BoxUnsupportedActionError(
            f"Static DHCP deletion is not supported on {self.operator}"
        )

    async def async_rename_host(self, mac: str, new_name: str) -> None:
        """Rename a LAN host natively on the ISP router (when supported)."""
        raise BoxUnsupportedActionError(
            f"Native host rename is not supported on {self.operator}"
        )

    async def async_add_nat_rule(
        self,
        *,
        comment: str,
        protocol: str,
        wan_port_start: int,
        wan_port_end: int,
        lan_ip: str,
        lan_port: int,
    ) -> None:
        """Create a NAT port forwarding rule (when supported)."""
        raise BoxUnsupportedActionError(
            f"NAT rule creation is not supported on {self.operator}"
        )

    async def async_delete_nat_rule(self, rule_id: str) -> None:
        """Delete a NAT port forwarding rule (when supported)."""
        raise BoxUnsupportedActionError(
            f"NAT rule deletion is not supported on {self.operator}"
        )

    async def async_set_nat_rule_enabled(self, rule_id: str, enabled: bool) -> None:
        """Enable or disable a NAT port forwarding rule without deleting it."""
        raise BoxUnsupportedActionError(
            f"NAT rule toggle is not supported on {self.operator}"
        )

    async def async_fetch_exposure(self) -> BoxExposure | None:
        """Fetch router WAN exposure posture (VPN, remote access, UPnP)."""
        return None

    async def async_ring_phone(self) -> None:
        """Ring the DECT / landline phone (when supported)."""
        raise BoxUnsupportedActionError(
            f"Phone ring is not supported on {self.operator}"
        )

    async def async_clear_calls(self) -> None:
        """Clear the telephony call log (when supported)."""
        raise BoxUnsupportedActionError(
            f"Call log clearing is not supported on {self.operator}"
        )

    async def async_set_mobile_data(self, enabled: bool) -> None:
        """Enable or disable cellular mobile data connection (when supported)."""
        raise BoxUnsupportedActionError(
            f"Mobile data toggle is not supported on {self.operator}"
        )

    async def async_send_sms(self, phone: str, message: str) -> None:
        """Send an SMS via the 4G/5G router SIM card (when supported)."""
        raise BoxUnsupportedActionError(
            f"SMS sending is not supported on {self.operator}"
        )

    async def async_delete_sms(self, sms_id: str) -> None:
        """Delete an SMS from router memory (when supported)."""
        raise BoxUnsupportedActionError(
            f"SMS deletion is not supported on {self.operator}"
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
