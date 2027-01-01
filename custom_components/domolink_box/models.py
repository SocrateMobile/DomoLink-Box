"""Normalized data models for DomoLink Box across all supported ISPs."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

OperatorType = Literal[
    "freebox",
    "livebox",
    "bbox",
    "sfr",
    "huawei_lte",
    "zte_lte",
    "teltonika",
    "glinet",
    "mikrotik",
    "alcatel_tcl",
    "nokia_fastmile",
    "tplink_lte",
    "netgear_lte",
    "unifi",
]
CallDirection = Literal["missed", "incoming", "outgoing"]
RepeaterLinkType = Literal["ethernet", "wifi", "freeplug", "unknown"]
PlayerPowerState = Literal["on", "standby", "off", "unknown"]
AuditSeverity = Literal["warning", "info"]
AuditCategory = Literal[
    "weak_wifi",
    "slow_ethernet",
    "offline_repeater",
    "high_temp",
    "unknown_device",
    "weak_cellular_signal",
    "high_data_quota",
]
RemoteCommand = Literal[
    "power",
    "ok",
    "up",
    "down",
    "left",
    "right",
    "back",
    "home",
    "vol_up",
    "vol_down",
    "mute",
    "ch_up",
    "ch_down",
    "play_pause",
    "0",
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
    "9",
]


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
    supports_repeaters: bool = False
    supports_tv_players: bool = False
    supports_player_remote: bool = False
    supports_repeater_reboot: bool = False
    supports_wol: bool = True
    supports_line_diagnostics: bool = False
    supports_nat_rules: bool = False
    supports_dhcp_static: bool = False
    supports_wifi_schedule: bool = True
    supports_nat_write: bool = False
    supports_dhcp_write: bool = False
    supports_storage: bool = False
    supports_host_rename_native: bool = False
    supports_ring_phone: bool = False
    supports_clear_calls: bool = False
    supports_cellular: bool = False
    supports_sms: bool = False
    supports_sms_send: bool = False
    supports_mobile_data_toggle: bool = False
    supports_band_info: bool = False
    supports_nat_toggle: bool = False
    supports_exposure_audit: bool = False
    supports_poe_cycle: bool = False
    supports_locate: bool = False
    supports_guest_password_write: bool = False
    supports_wifi_channel_advice: bool = False
    supports_port_control: bool = False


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
    led_assumed: bool = False
    last_reboot_reason: str | None = None
    remote_access_enabled: bool | None = None
    dyndns_status: dict[str, bool] = field(default_factory=dict)
    lan_ip: str | None = None
    firmware_update_available: bool = False
    latest_firmware_version: str | None = None
    firmware_release_url: str | None = None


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
    dns_ok: bool | None = None
    ping_ms: float | None = None
    is_cgnat: bool | None = None
    ipv4_type: str | None = None  # "full_stack" | "cgnat" | "private"
    ipv6_prefix: str | None = None


@dataclass(slots=True)
class WifiRadioInfo:
    """Per-radio Wi-Fi channel and bandwidth metadata."""

    band: str
    channel: int | None = None
    width_mhz: int | None = None
    standard: str | None = None


@dataclass(slots=True)
class WifiStatus:
    """Primary & guest Wi-Fi state."""

    enabled: bool = True
    bands_active: list[str] = field(default_factory=list)
    ssid_primary: str | None = None
    guest_enabled: bool = False
    guest_ssid: str | None = None
    guest_key: str | None = None
    primary_key: str | None = None
    radios: list[WifiRadioInfo] = field(default_factory=list)
    channel_advice: list[dict[str, Any]] = field(default_factory=list)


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
    wifi_standard: str | None = None
    wifi_band: str | None = None
    link_speed_mbps: int | None = None
    port_type: str | None = None  # "wifi" | "rj45" | "sfp" | "sfp+"
    parent_node_id: str | None = None
    parent_node_name: str | None = None
    blocked: bool = False
    custom_tag: str | None = None
    is_new_unknown: bool = False
    rx_rate_kbps: float | None = None
    tx_rate_kbps: float | None = None
    rx_bytes_24h: int | None = None
    tx_bytes_24h: int | None = None
    last_seen_iso: str | None = None
    presence_24h: list[int] = field(default_factory=list)
    vlan: str | None = None
    ip_changed: bool = False
    previous_ipv4: str | None = None


@dataclass(slots=True)
class CallEntry:
    """Telephony call log record."""

    timestamp_iso: str
    direction: CallDirection
    number: str
    contact_name: str | None = None
    duration_seconds: int = 0
    is_new: bool = True
    is_spam: bool = False
    spam_reason: str | None = None


@dataclass(slots=True)
class WifiRepeater:
    """Normalized Wi-Fi repeater / mesh satellite node."""

    id: str
    name: str
    model: str = "Répéteur Wi-Fi"
    mac: str | None = None
    ipv4: str | None = None
    online: bool = False
    link_type: RepeaterLinkType = "unknown"
    signal_dbm: int | None = None
    connected_clients: int | None = None
    firmware_version: str | None = None
    firmware_update_available: bool = False
    latest_firmware_version: str | None = None
    uptime_seconds: int | None = None
    can_reboot: bool = False
    wifi_channel: int | None = None
    wifi_width_mhz: int | None = None
    cpu_pct: float | None = None
    mem_pct: float | None = None
    tx_retries_pct: float | None = None
    can_locate: bool = False


@dataclass(slots=True)
class TvPlayer:
    """Normalized ISP TV decoder / player."""

    id: str
    name: str
    model: str = "Player TV"
    mac: str | None = None
    ipv4: str | None = None
    online: bool = False
    power_state: PlayerPowerState = "unknown"
    current_app: str | None = None
    current_channel: str | None = None
    supports_remote: bool = False
    supports_power_toggle: bool = False
    supports_volume: bool = False
    api_id: str | None = None
    firmware_version: str | None = None
    firmware_update_available: bool = False
    latest_firmware_version: str | None = None


@dataclass(slots=True)
class LineDiagnostics:
    """Optical FTTH (SFP) or xDSL physical line diagnostics."""

    sfp_present: bool | None = None
    sfp_model: str | None = None
    sfp_vendor: str | None = None
    sfp_rx_power_dbm: float | None = None
    sfp_tx_power_dbm: float | None = None
    sfp_temp_c: float | None = None
    dsl_noise_down_db: float | None = None
    dsl_noise_up_db: float | None = None
    dsl_attn_down_db: float | None = None
    dsl_attn_up_db: float | None = None


@dataclass(slots=True)
class BoxExposure:
    """Router WAN exposure & remote access posture (admin-only)."""

    remote_access_enabled: bool | None = None
    remote_access_port: int | None = None
    vpn_server_wireguard_enabled: bool | None = None
    vpn_server_openvpn_enabled: bool | None = None
    ping_wan_enabled: bool | None = None
    upnp_enabled: bool | None = None
    exposed_ports: list[int] = field(default_factory=list)


@dataclass(slots=True)
class PortForwardRule:
    """NAT / Port Forwarding rule (admin-only)."""

    id: str
    comment: str
    protocol: str
    wan_port_start: int
    wan_port_end: int
    lan_ip: str
    lan_port: int
    enabled: bool = True


@dataclass(slots=True)
class StaticDhcpLease:
    """Static DHCP IP reservation (admin-only)."""

    mac: str
    ip: str
    hostname: str = ""
    comment: str = ""


@dataclass(slots=True)
class BandwidthSample:
    """Single WAN rate sample for local 24h sparkline."""

    ts_iso: str
    down_kbps: float
    up_kbps: float
    ping_ms: float | None = None


@dataclass(slots=True)
class SpeedTestServer:
    """Ookla-style speedtest server descriptor."""

    id: str
    name: str
    sponsor: str
    country: str
    cc: str
    distance_km: float
    host: str
    url: str
    ping_ms: float | None = None
    operator_match: bool = False


@dataclass(slots=True)
class SpeedTestResult:
    """On-demand WAN latency / throughput diagnostic."""

    ts_iso: str
    latency_ms: float | None = None
    download_mbps: float | None = None
    target: str = ""
    ok: bool = False
    upload_mbps: float | None = None
    jitter_ms: float | None = None
    loaded_latency_dl_ms: float | None = None
    loaded_latency_ul_ms: float | None = None
    packet_loss_pct: float | None = None
    server_id: str | None = None
    server_name: str | None = None
    server_sponsor: str | None = None
    server_distance_km: float | None = None
    bufferbloat_grade: str | None = None


@dataclass(slots=True)
class NetworkAuditIssue:
    """Single actionable network health finding."""

    category: AuditCategory
    severity: AuditSeverity
    title: str
    detail: str
    recommendation: str
    target_mac: str | None = None
    target_name: str | None = None


@dataclass(slots=True)
class StorageDisk:
    """Normalized internal, USB, NVMe, or RAID storage volume on the router."""

    id: str
    name: str
    model: str = "Disque Box"
    disk_type: str = "internal"
    total_bytes: int = 0
    used_bytes: int = 0
    temp_c: float | None = None
    state: str = "active"

    @property
    def used_percent(self) -> float | None:
        if self.total_bytes <= 0:
            return None
        return round((self.used_bytes / self.total_bytes) * 100.0, 1)


@dataclass(slots=True)
class CellularDiagnostics:
    """Normalized 4G/5G radio, SIM, and mobile quota telemetry."""

    network_type: str = "unknown"          # "5G SA", "5G NSA", "4G+", "4G", "3G", "offline"
    operator_name: str | None = None       # e.g. "Free", "Orange F", "Bouygues Telecom", "F SFR"
    plmn: str | None = None                # e.g. "20815", "20801", "20820", "20810"
    sim_status: str = "unknown"            # "ready", "pin_required", "puk_required", "absent"
    mobile_data_enabled: bool | None = None
    signal_bars: int | None = None         # 0..5
    rsrp_dbm: float | None = None          # 4G LTE RSRP (or primary RSRP)
    rsrq_db: float | None = None           # 4G LTE RSRQ
    sinr_db: float | None = None           # 4G LTE SINR
    rssi_dbm: float | None = None          # RSSI
    nr_rsrp_dbm: float | None = None       # 5G NR SS-RSRP (when NSA/SA)
    nr_rsrq_db: float | None = None        # 5G NR SS-RSRQ
    nr_sinr_db: float | None = None        # 5G NR SS-SINR
    band: str | None = None                # e.g. "B3+B7+n78"
    bandwidth_mhz: float | None = None
    cell_id: str | None = None
    pci: int | None = None
    earfcn: int | None = None
    data_used_month_bytes: int | None = None
    data_limit_month_bytes: int | None = None
    unread_sms_count: int = 0
    imei: str | None = None                # Redacted in diagnostics, never in public entity attrs


@dataclass(slots=True)
class SmsMessage:
    """Normalized SMS message stored on the 4G/5G router (admin-only snapshot)."""

    id: str
    direction: Literal["inbox", "sent"]
    phone_number: str
    content: str
    timestamp_iso: str
    unread: bool = False


@dataclass(slots=True)
class PhysicalPort:
    """Normalized physical Ethernet/SFP/DSL port state on the router."""

    id: str
    name: str
    port_type: str = "rj45"
    link_up: bool = False
    speed_mbps: int | None = None
    duplex: str | None = None
    rx_bytes: int | None = None
    tx_bytes: int | None = None
    poe_enabled: bool | None = None
    poe_power_w: float | None = None
    port_idx: int | None = None
    can_poe_cycle: bool = False
    admin_enabled: bool | None = None
    can_toggle: bool = False


@dataclass(slots=True)
class WanUptimeBucket:
    """Hourly WAN availability sample bucket."""

    hour_iso: str
    ok_samples: int = 0
    total_samples: int = 0


@dataclass(slots=True)
class WanEvent:
    """Recorded WAN connectivity or router lifecycle event."""

    ts_iso: str
    event_type: str
    detail: str = ""
    duration_s: int | None = None


@dataclass(slots=True)
class WanUptimeSummary:
    """Aggregated WAN uptime metrics and recent outage/change events."""

    pct_24h: float | None = None
    pct_7d: float | None = None
    pct_30d: float | None = None
    buckets_48h: list[dict[str, Any]] = field(default_factory=list)
    recent_events: list[WanEvent] = field(default_factory=list)


@dataclass(slots=True)
class FamilyProfile:
    """Parental/family device group profile with optional block & schedule."""

    id: str
    name: str
    icon: str = "👨‍👩‍👧‍👦"
    macs: list[str] = field(default_factory=list)
    blocked: bool = False
    schedule_enabled: bool = False
    off_time: str = "22:00"
    on_time: str = "07:00"


@dataclass(slots=True)
class BoxSnapshot:
    """Complete normalized snapshot of one ISP router."""

    device: BoxDeviceInfo
    capabilities: BoxCapabilities
    wan: WanStatus
    wifi: WifiStatus
    hosts: list[LanHost] = field(default_factory=list)
    calls: list[CallEntry] = field(default_factory=list)
    repeaters: list[WifiRepeater] = field(default_factory=list)
    players: list[TvPlayer] = field(default_factory=list)
    line_diag: LineDiagnostics = field(default_factory=LineDiagnostics)
    nat_rules: list[PortForwardRule] = field(default_factory=list)
    dhcp_leases: list[StaticDhcpLease] = field(default_factory=list)
    disks: list[StorageDisk] = field(default_factory=list)
    cellular: CellularDiagnostics | None = None
    sms_messages: list[SmsMessage] = field(default_factory=list)
    audit_score: int = 100
    audit_issues: list[NetworkAuditIssue] = field(default_factory=list)
    history: list[BandwidthSample] = field(default_factory=list)
    last_speedtest: SpeedTestResult | None = None
    physical_ports: list[PhysicalPort] = field(default_factory=list)
    wan_uptime: WanUptimeSummary | None = None
    exposure: BoxExposure | None = None
    freebox_extras: dict[str, Any] = field(default_factory=dict)
    outage_stats: dict[str, Any] = field(default_factory=dict)
    alert_settings: dict[str, Any] = field(default_factory=dict)
    hw_schedules: list[dict[str, Any]] = field(default_factory=list)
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
    def direct_wifi_hosts_count(self) -> int:
        """Count active Wi-Fi devices connected directly to the main router."""
        return sum(
            1
            for h in self.hosts
            if h.active
            and h.connection_type == "wifi"
            and h.parent_node_id in (None, "", "gateway")
        )

    @property
    def direct_ethernet_hosts_count(self) -> int:
        """Count active Ethernet/SFP devices connected directly to the main router."""
        return sum(
            1
            for h in self.hosts
            if h.active
            and h.connection_type == "ethernet"
            and h.parent_node_id in (None, "", "gateway")
        )

    @property
    def missed_calls_count(self) -> int:
        """Count unread missed calls in call log."""
        return sum(1 for c in self.calls if c.direction == "missed" and c.is_new)

    @property
    def online_repeaters_count(self) -> int:
        """Count currently online Wi-Fi repeaters."""
        return sum(1 for r in self.repeaters if r.online)

    @property
    def online_players_count(self) -> int:
        """Count currently reachable TV players."""
        return sum(1 for p in self.players if p.online)

    @property
    def has_offline_repeater(self) -> bool:
        """Return True if at least one known Wi-Fi repeater is offline."""
        return any(not r.online for r in self.repeaters)

    @property
    def unknown_devices_count(self) -> int:
        """Count newly discovered unacknowledged LAN devices."""
        return sum(1 for h in self.hosts if h.is_new_unknown)

    @property
    def max_storage_used_percent(self) -> float | None:
        """Return highest disk usage percentage across router storage volumes."""
        vals = [d.used_percent for d in self.disks if d.used_percent is not None]
        return max(vals) if vals else None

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
            "firmware_update_available": self.device.firmware_update_available,
            "latest_firmware_version": self.device.latest_firmware_version,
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
                "dns_ok": self.wan.dns_ok,
                "ping_ms": self.wan.ping_ms,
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
                "hosts_direct_wifi": self.direct_wifi_hosts_count,
                "hosts_direct_ethernet": self.direct_ethernet_hosts_count,
                "missed_calls": self.missed_calls_count,
                "repeaters_online": self.online_repeaters_count,
                "repeaters_total": len(self.repeaters),
                "repeaters_updates": sum(1 for r in self.repeaters if r.firmware_update_available),
                "players_online": self.online_players_count,
                "players_total": len(self.players),
                "players_updates": sum(1 for p in self.players if p.firmware_update_available),
                "nat_rules_count": len(self.nat_rules),
                "dhcp_leases_count": len(self.dhcp_leases),
            },
            "exposure": asdict(self.exposure) if self.exposure is not None else None,
            "line_diag": {
                "sfp_rx_power_dbm": self.line_diag.sfp_rx_power_dbm,
                "dsl_noise_down_db": self.line_diag.dsl_noise_down_db,
            },
            "cellular": (
                {
                    "network_type": self.cellular.network_type,
                    "operator_name": self.cellular.operator_name,
                    "sim_status": self.cellular.sim_status,
                    "mobile_data_enabled": self.cellular.mobile_data_enabled,
                    "signal_bars": self.cellular.signal_bars,
                    "rsrp_dbm": self.cellular.rsrp_dbm,
                    "rsrq_db": self.cellular.rsrq_db,
                    "sinr_db": self.cellular.sinr_db,
                    "band": self.cellular.band,
                    "data_used_month_bytes": self.cellular.data_used_month_bytes,
                    "data_limit_month_bytes": self.cellular.data_limit_month_bytes,
                    "unread_sms_count": self.cellular.unread_sms_count,
                }
                if self.cellular is not None
                else None
            ),
            "has_offline_repeater": self.has_offline_repeater,
            "audit_score": self.audit_score,
            "audit_issues_count": len(self.audit_issues),
            "unknown_devices_count": self.unknown_devices_count,
            "storage_used_percent": self.max_storage_used_percent,
            "last_speedtest": (
                {
                    "latency_ms": self.last_speedtest.latency_ms,
                    "download_mbps": self.last_speedtest.download_mbps,
                    "ts_iso": self.last_speedtest.ts_iso,
                }
                if self.last_speedtest
                else None
            ),
            "capabilities": asdict(self.capabilities),
            "last_update_utc": self.last_update_utc,
        }
