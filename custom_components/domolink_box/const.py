"""Constants for the DomoLink Box integration."""
from __future__ import annotations

DOMAIN = "domolink_box"
NAME = "DomoLink Box"
VERSION = "4.8.1"

PLATFORMS: list[str] = [
    "sensor",
    "binary_sensor",
    "switch",
    "button",
    "device_tracker",
    "media_player",
    "calendar",
    "update",
]

# Operators
OP_FREEBOX = "freebox"
OP_LIVEBOX = "livebox"
OP_BBOX = "bbox"
OP_SFR = "sfr"
OP_HUAWEI_LTE = "huawei_lte"
OP_ZTE_LTE = "zte_lte"
OP_TELTONIKA = "teltonika"
OP_GLINET = "glinet"
OP_MIKROTIK = "mikrotik"
OP_ALCATEL_TCL = "alcatel_tcl"
OP_NOKIA_FASTMILE = "nokia_fastmile"
OP_TPLINK_LTE = "tplink_lte"
OP_NETGEAR_LTE = "netgear_lte"
OP_UNIFI = "unifi"

CELLULAR_OPERATORS: set[str] = {
    OP_HUAWEI_LTE,
    OP_ZTE_LTE,
    OP_TELTONIKA,
    OP_GLINET,
    OP_MIKROTIK,
    OP_ALCATEL_TCL,
    OP_NOKIA_FASTMILE,
    OP_TPLINK_LTE,
    OP_NETGEAR_LTE,
}

SUPPORTED_OPERATORS: dict[str, str] = {
    OP_FREEBOX: "Freebox (Free)",
    OP_LIVEBOX: "Livebox (Orange)",
    OP_BBOX: "Bbox (Bouygues Telecom)",
    OP_SFR: "SFR Box (SFR / RED)",
    OP_HUAWEI_LTE: "Huawei / Brovi 4G/5G (Bouygues Box, SFR 4G+)",
    OP_ZTE_LTE: "ZTE 4G/5G (Flybox 5G, SFR Box 5G, Bouygues 5G)",
    OP_TELTONIKA: "Teltonika RutOS (RUT240 / RUT950 / RUTX50)",
    OP_GLINET: "GL.iNet (Spitz AX / Puli AX)",
    OP_MIKROTIK: "MikroTik RouterOS (Chateau LTE / 5G)",
    OP_ALCATEL_TCL: "Alcatel / TCL LinkHub (Orange Flybox 4G)",
    OP_NOKIA_FASTMILE: "Nokia FastMile (Free Box 5G)",
    OP_TPLINK_LTE: "TP-Link Archer MR/NX & Deco 5G",
    OP_NETGEAR_LTE: "Netgear Nighthawk 4G/5G",
    OP_UNIFI: "Ubiquiti UniFi (UDM / UCG / Express / Cloud Key)",
}

DEFAULT_HOSTS_BY_OP: dict[str, tuple[str, int, bool]] = {
    OP_FREEBOX: ("mafreebox.freebox.fr", 80, False),
    OP_LIVEBOX: ("192.168.1.1", 80, False),
    OP_BBOX: ("mabbox.bytel.fr", 443, True),
    OP_SFR: ("192.168.1.1", 80, False),
    OP_HUAWEI_LTE: ("192.168.8.1", 80, False),
    OP_ZTE_LTE: ("192.168.0.1", 80, False),
    OP_TELTONIKA: ("192.168.1.1", 443, True),
    OP_GLINET: ("192.168.8.1", 443, True),
    OP_MIKROTIK: ("192.168.88.1", 443, True),
    OP_ALCATEL_TCL: ("192.168.1.1", 80, False),
    OP_NOKIA_FASTMILE: ("192.168.1.1", 80, False),
    OP_TPLINK_LTE: ("192.168.0.1", 80, False),
    OP_NETGEAR_LTE: ("192.168.1.1", 80, False),
    OP_UNIFI: ("192.168.1.1", 443, True),
}

OPERATOR_ACCENTS: dict[str, str] = {
    OP_FREEBOX: "#ef4444",
    OP_LIVEBOX: "#f97316",
    OP_BBOX: "#06b6d4",
    OP_SFR: "#e11d48",
    OP_HUAWEI_LTE: "#e11d48",
    OP_ZTE_LTE: "#0ea5e9",
    OP_TELTONIKA: "#2563eb",
    OP_GLINET: "#14b8a6",
    OP_MIKROTIK: "#6366f1",
    OP_ALCATEL_TCL: "#0284c7",
    OP_NOKIA_FASTMILE: "#1d4ed8",
    OP_TPLINK_LTE: "#10b981",
    OP_NETGEAR_LTE: "#8b5cf6",
    OP_UNIFI: "#0559c9",
}

# Frontend Panel & Lovelace Card
FRONTEND_URL_PATH = "/domolink_box_panel"
PANEL_URL_PATH = "domolink-box"
PANEL_NAME = "domolink-box-panel"
PANEL_TITLE = "DomoLink Box"
PANEL_ICON = "mdi:router-wireless"
PANEL_FILE_NAME = "domolink-box-panel.js"
CARD_FILE_NAME = "domolink-box-card.js"
QR_FILE_NAME = "qrcode-local.js"

# Config Entry Keys
CONF_OPERATOR = "operator"
CONF_HOST = "host"
CONF_PORT = "port"
CONF_USE_HTTPS = "use_https"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_APP_ID = "app_id"
CONF_APP_TOKEN = "app_token"
CONF_API_VERSION = "api_version"
CONF_MODEL_NAME = "model_name"
CONF_SERIAL = "serial"

# Options Keys
CONF_SCAN_INTERVAL = "scan_interval"
CONF_ENABLE_TRACKERS = "enable_trackers"
CONF_TRACKED_MACS = "tracked_macs"
CONF_ENABLE_SUBDEVICES = "enable_subdevices"
CONF_FREEBOX_REMOTE_CODE = "freebox_remote_code"
CONF_WIFI_SCHEDULE_ENABLED = "wifi_schedule_enabled"
CONF_WIFI_SCHEDULE_TARGET = "wifi_schedule_target"
CONF_WIFI_SCHEDULE_OFF_TIME = "wifi_schedule_off_time"
CONF_WIFI_SCHEDULE_ON_TIME = "wifi_schedule_on_time"
CONF_SHOW_SIDEBAR_PANEL = "show_sidebar_panel"
CONF_ENABLE_WAN_ACCESS_SWITCHES = "enable_wan_access_switches"
CONF_SPEEDTEST_SCHEDULE_ENABLED = "speedtest_schedule_enabled"
CONF_SPEEDTEST_SCHEDULE_TIME = "speedtest_schedule_time"
CONF_SPEEDTEST_ALERT_MIN_DL_MBPS = "speedtest_alert_min_dl_mbps"
CONF_REBOOT_SCHEDULE_ENABLED = "reboot_schedule_enabled"
CONF_REBOOT_SCHEDULE_DAY = "reboot_schedule_day"
CONF_REBOOT_SCHEDULE_TIME = "reboot_schedule_time"
CONF_ENABLE_FIRMWARE_UPDATE_CHECK = "enable_firmware_update_check"

DEFAULT_SCAN_INTERVAL = 30
MIN_SCAN_INTERVAL = 15
MAX_SCAN_INTERVAL = 300
DEFAULT_ENABLE_TRACKERS = False
DEFAULT_ENABLE_SUBDEVICES = True
DEFAULT_SHOW_SIDEBAR_PANEL = True
DEFAULT_ENABLE_WAN_ACCESS_SWITCHES = False
DEFAULT_WIFI_SCHEDULE_ENABLED = False
DEFAULT_WIFI_SCHEDULE_TARGET = "guest"
DEFAULT_WIFI_SCHEDULE_OFF_TIME = "23:00"
DEFAULT_WIFI_SCHEDULE_ON_TIME = "07:00"
DEFAULT_SPEEDTEST_SCHEDULE_ENABLED = False
DEFAULT_SPEEDTEST_SCHEDULE_TIME = "04:00"
DEFAULT_SPEEDTEST_ALERT_MIN_DL_MBPS = 0.0
DEFAULT_REBOOT_SCHEDULE_ENABLED = False
DEFAULT_REBOOT_SCHEDULE_DAY = "sun"
DEFAULT_REBOOT_SCHEDULE_TIME = "04:30"
DEFAULT_ENABLE_FIRMWARE_UPDATE_CHECK = False

# Freebox App Identity
FREEBOX_APP_ID = "fr.domolink.box"
FREEBOX_APP_NAME = "DomoLink Box (Home Assistant)"
FREEBOX_APP_VERSION = VERSION
FREEBOX_DEVICE_NAME = "Home Assistant"

# Services
SERVICE_REBOOT = "reboot"
SERVICE_REFRESH = "refresh"
SERVICE_SET_GUEST_WIFI = "set_guest_wifi"
SERVICE_SEND_PLAYER_COMMAND = "send_player_command"
SERVICE_WAKE_ON_LAN = "wake_on_lan"
SERVICE_SET_HOST_BLOCK = "set_host_block"
SERVICE_RUN_SPEEDTEST = "run_speedtest"
SERVICE_SEND_SMS = "send_sms"
SERVICE_ACK_DEVICE = "ack_device"
SERVICE_SET_FAMILY_PROFILE_BLOCK = "set_family_profile_block"
SERVICE_SHIELD_LOCKDOWN = "shield_lockdown"
SERVICE_SHIELD_RELEASE = "shield_release"
SERVICE_SET_NAT_RULE_ENABLED = "set_nat_rule_enabled"

# WebSocket Commands
WS_GET_SNAPSHOT = f"{DOMAIN}/get_snapshot"
WS_GET_CARD_DATA = f"{DOMAIN}/get_card_data"
WS_SET_WIFI = f"{DOMAIN}/set_wifi"
WS_SET_LED = f"{DOMAIN}/set_led"
WS_REBOOT = f"{DOMAIN}/reboot"
WS_REFRESH_NOW = f"{DOMAIN}/refresh_now"
WS_PLAYER_COMMAND = f"{DOMAIN}/player_command"
WS_REBOOT_REPEATER = f"{DOMAIN}/reboot_repeater"
WS_WOL = f"{DOMAIN}/wol"
WS_SET_HOST_BLOCK = f"{DOMAIN}/set_host_block"
WS_ADD_STATIC_LEASE = f"{DOMAIN}/add_static_lease"
WS_RUN_SPEEDTEST = f"{DOMAIN}/run_speedtest"
WS_GET_SPEEDTEST_SERVERS = f"{DOMAIN}/get_speedtest_servers"
WS_GET_SPEEDTEST_STATUS = f"{DOMAIN}/get_speedtest_status"
WS_ACK_DEVICE = f"{DOMAIN}/ack_device"
WS_SET_HOST_ALIAS = f"{DOMAIN}/set_host_alias"
WS_ADD_NAT_RULE = f"{DOMAIN}/add_nat_rule"
WS_DELETE_NAT_RULE = f"{DOMAIN}/delete_nat_rule"
WS_DELETE_STATIC_LEASE = f"{DOMAIN}/delete_static_lease"
WS_SET_MOBILE_DATA = f"{DOMAIN}/set_mobile_data"
WS_SEND_SMS = f"{DOMAIN}/send_sms"
WS_DELETE_SMS = f"{DOMAIN}/delete_sms"
WS_RUN_NETWORK_DIAG = f"{DOMAIN}/run_network_diag"
WS_SAVE_FAMILY_PROFILE = f"{DOMAIN}/save_family_profile"
WS_DELETE_FAMILY_PROFILE = f"{DOMAIN}/delete_family_profile"
WS_SET_FAMILY_PROFILE_BLOCK = f"{DOMAIN}/set_family_profile_block"
WS_SAVE_SCHEDULES = f"{DOMAIN}/save_schedules"
WS_SHIELD_LOCKDOWN = f"{DOMAIN}/shield_lockdown"
WS_SHIELD_RELEASE = f"{DOMAIN}/shield_release"
WS_SET_NAT_RULE_ENABLED = f"{DOMAIN}/set_nat_rule_enabled"
WS_PAUSE_FAMILY_PROFILE = f"{DOMAIN}/pause_family_profile"
WS_SCAN_HOST_PORTS = f"{DOMAIN}/scan_host_ports"
WS_EXPORT_NETWORK_CONFIG = f"{DOMAIN}/export_network_config"
WS_POE_CYCLE = f"{DOMAIN}/poe_cycle"
WS_LOCATE_DEVICE = f"{DOMAIN}/locate_device"
WS_SET_GUEST_WIFI_PASSWORD = f"{DOMAIN}/set_guest_wifi_password"
WS_SAVE_ALERT_SETTINGS = f"{DOMAIN}/save_alert_settings"
WS_RESET_OUTAGES = f"{DOMAIN}/reset_outages"
WS_FORGET_KNOWN_HOSTS = f"{DOMAIN}/forget_known_hosts"
WS_SET_PORT_ENABLED = f"{DOMAIN}/set_port_enabled"
WS_SAVE_HW_SCHEDULE = f"{DOMAIN}/save_hw_schedule"
WS_DELETE_HW_SCHEDULE = f"{DOMAIN}/delete_hw_schedule"

EVENT_NEW_DEVICE = f"{DOMAIN}_new_device"
EVENT_WAN_FAILOVER = f"{DOMAIN}_wan_failover"
EVENT_WAN_OUTAGE = f"{DOMAIN}_wan_outage"
EVENT_WAN_RESTORED = f"{DOMAIN}_wan_restored"
EVENT_OVERHEAT = f"{DOMAIN}_overheat"
EVENT_MISSED_CALL = f"{DOMAIN}_missed_call"
EVENT_IP_CHANGED = f"{DOMAIN}_ip_changed"
EVENT_SIM_QUOTA_WARNING = f"{DOMAIN}_sim_quota_warning"
EVENT_SPEEDTEST_DEGRADED = f"{DOMAIN}_speedtest_degraded"
EVENT_SHIELD_STATE = f"{DOMAIN}_shield_state"

# Diagnostics Redaction Keys
TO_REDACT: set[str] = {
    "password",
    "username",
    "hostname",
    "previous_ipv4",
    "content",
    "app_token",
    "session_token",
    "token",
    "context_id",
    "ipv4_address",
    "ipv6_address",
    "ipv4",
    "mac",
    "serial",
    "serial_or_uid",
    "uid",
    "guest_key",
    "primary_key",
    "ssid_primary",
    "guest_ssid",
    "number",
    "contact_name",
    "tracked_macs",
    "freebox_remote_code",
    "lan_ip",
    "ip",
    "comment",
    "target_mac",
    "target_name",
    "detail",
    "imei",
    "imsi",
    "iccid",
    "msisdn",
    "sms_content",
    "phone_number",
}
