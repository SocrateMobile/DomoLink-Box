"""Normalized data models for DomoLink Box across all supported ISPs."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

OperatorType = Literal["freebox", "livebox", "bbox", "sfr"]
CallDirection = Literal["missed", "incoming", "outgoing"]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class BoxCapabilities:
    """Feature flags supported by a specific ISP box model/driver."""

    supports_wifi_toggle: bool = True
    supports_guest_wifi: bool = False
    supports_guest_wifi_qr: bool = False
    supports_led_toggle: bool = False
    supports_wps: bool = False
    supports_call_log: bool = False
    supports_temperature: bool = False
    supports_host_block: bool = False


@dataclass(slots=True)
class BoxDeviceInfo:
    """Hardware & system metadata of the router."""

    operator: OperatorType
    model_name: str
    firmware_version: str
    serial_or_uid: str
    uptime_seconds: int = 0
    cpu_temp_c: float | None = None
    fan_rpm: int | None = None
    led_enabled: bool | None = None


@dataclass(slots=True)
class WanStatus:
    """WAN link & bandwidth metrics."""

    connected: bool
    link_type: str = "unknown"
    ipv4_address: str | None = None
    ipv6_address: str | None = None
    rate_down_kbps: float = 0.0
    rate_up_kbps: float = 0.0
    max_down_kbps: float | None = None
    max_up_kbps: float | None = None
    bytes_down_total: int | None = None
    bytes_up_total: int | None = None


@dataclass(slots=True)
class WifiStatus:
    """Primary & guest Wi-Fi state."""

    enabled: bool = True
    bands_active: list[str] = field(default_factory=list)
    ssid_primary: str | None = None
    guest_enabled: bool = False
    guest_ssid: str | None = None
    guest_key: str | None = None


@dataclass(slots=True)
class LanHost:
    """Discovered device on the local network."""

    mac: str
    hostname: str
    ipv4: str | None = None
    active: bool = False
    connection_type: str = "unknown"  # "wifi" | "ethernet" | "unknown"
    rssi_dbm: int | None = None
    vendor: str | None = None


@dataclass(slots=True)
class CallEntry:
    """Telephony call log record."""

    timestamp_iso: str
    direction: CallDirection
    number: str
    contact_name: str | None = None
    duration_seconds: int = 0


@dataclass(slots=True)
class BoxSnapshot:
    """Complete normalized snapshot of one ISP router."""

    device: BoxDeviceInfo
    capabilities: BoxCapabilities
    wan: WanStatus
    wifi: WifiStatus
    hosts: list[LanHost] = field(default_factory=list)
    calls: list[CallEntry] = field(default_factory=list)
    last_update_utc: str = field(default_factory=utc_now_iso)

    @property
    def active_hosts_count(self) -> int:
        """Count currently active LAN devices."""
        return sum(1 for h in self.hosts if h.active)

    @property
    def active_wifi_hosts_count(self) -> int:
        """Count currently active Wi-Fi LAN devices."""
        return sum(1 for h in self.hosts if h.active and h.connection_type == "wifi")

    @property
    def active_ethernet_hosts_count(self) -> int:
        """Count currently active Ethernet LAN devices."""
        return sum(1 for h in self.hosts if h.active and h.connection_type == "ethernet")

    @property
    def missed_calls_count(self) -> int:
        """Count missed calls in call log."""
        return sum(1 for c in self.calls if c.direction == "missed")

    def to_admin_dict(self) -> dict[str, Any]:
        """Serialize full snapshot for admin-only WebSocket endpoint."""
        return asdict(self)

    def to_card_dict(self) -> dict[str, Any]:
        """Serialize strictly non-sensitive summary for Lovelace dashboard cards.

        Excludes WAN IPs, serial/UID, MAC addresses, hostnames, SSIDs, Wi-Fi keys,
        and telephony numbers/contacts.
        """
        return {
            "operator": self.device.operator,
            "model_name": self.device.model_name,
            "firmware_version": self.device.firmware_version,
            "uptime_seconds": self.device.uptime_seconds,
            "cpu_temp_c": self.device.cpu_temp_c,
            "fan_rpm": self.device.fan_rpm,
            "wan": {
                "connected": self.wan.connected,
                "link_type": self.wan.link_type,
                "rate_down_kbps": round(self.wan.rate_down_kbps, 1),
                "rate_up_kbps": round(self.wan.rate_up_kbps, 1),
                "max_down_kbps": self.wan.max_down_kbps,
                "max_up_kbps": self.wan.max_up_kbps,
            },
            "wifi": {
                "enabled": self.wifi.enabled,
                "bands_active": list(self.wifi.bands_active),
                "guest_enabled": self.wifi.guest_enabled,
            },
            "counts": {
                "hosts_online": self.active_hosts_count,
                "hosts_total": len(self.hosts),
                "hosts_wifi": self.active_wifi_hosts_count,
                "hosts_ethernet": self.active_ethernet_hosts_count,
                "missed_calls": self.missed_calls_count,
            },
            "capabilities": asdict(self.capabilities),
            "last_update_utc": self.last_update_utc,
        }
