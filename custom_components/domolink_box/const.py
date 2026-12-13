"""Constants for the DomoLink Box integration."""
from __future__ import annotations

DOMAIN = "domolink_box"
NAME = "DomoLink Box"
VERSION = "2.4.0"

PLATFORMS: list[str] = [
    "sensor",
    "binary_sensor",
    "switch",
    "button",
    "device_tracker",
    "media_player",
    "calendar",
]

# Operators
OP_FREEBOX = "freebox"
OP_LIVEBOX = "livebox"
OP_BBOX = "bbox"
OP_SFR = "sfr"

SUPPORTED_OPERATORS: dict[str, str] = {
    OP_FREEBOX: "Freebox (Free)",
    OP_LIVEBOX: "Livebox (Orange)",
    OP_BBOX: "Bbox (Bouygues Telecom)",
    OP_SFR: "SFR Box (SFR / RED)",
}

DEFAULT_HOSTS_BY_OP: dict[str, tuple[str, int, bool]] = {
    OP_FREEBOX: ("mafreebox.freebox.fr", 80, False),
    OP_LIVEBOX: ("192.168.1.1", 80, False),
    OP_BBOX: ("mabbox.bytel.fr", 443, True),
    OP_SFR: ("192.168.1.1", 80, False),
}

OPERATOR_ACCENTS: dict[str, str] = {
    OP_FREEBOX: "#ef4444",
    OP_LIVEBOX: "#f97316",
    OP_BBOX: "#06b6d4",
    OP_SFR: "#e11d48",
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

EVENT_NEW_DEVICE = f"{DOMAIN}_new_device"

# Diagnostics Redaction Keys
TO_REDACT: set[str] = {
    "password",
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
}
