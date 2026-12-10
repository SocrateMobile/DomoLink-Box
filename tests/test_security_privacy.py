"""Security, privacy, and HACS/Hassfest compliance tests for DomoLink Box."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import struct
import types

from homeassistant.config_entries import ConfigEntry

from custom_components.domolink_box import _async_register_frontend, _register_websocket_commands
from custom_components.domolink_box.binary_sensor import BINARY_DESCRIPTIONS
from custom_components.domolink_box.const import DOMAIN
from custom_components.domolink_box.diagnostics import async_get_config_entry_diagnostics
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    CallEntry,
    LanHost,
    PortForwardRule,
    StaticDhcpLease,
    TvPlayer,
    WanStatus,
    WifiRepeater,
    WifiStatus,
)
from custom_components.domolink_box.sensor import SENSOR_DESCRIPTIONS

REPO_ROOT = Path(__file__).resolve().parent.parent
COMP_DIR = REPO_ROOT / "custom_components" / "domolink_box"


def _sample_sensitive_snapshot() -> BoxSnapshot:
    return BoxSnapshot(
        device=BoxDeviceInfo(
            operator="freebox",
            model_name="Freebox Ultra",
            firmware_version="4.8.15",
            serial_or_uid="SECRET_SERIAL_999",
            uptime_seconds=3600,
            cpu_temp_c=49.0,
        ),
        capabilities=BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=True,
            supports_guest_wifi_qr=True,
            supports_call_log=True,
            supports_temperature=True,
            supports_repeaters=True,
            supports_tv_players=True,
        ),
        wan=WanStatus(
            connected=True,
            link_type="ftth",
            ipv4_address="82.64.99.101",
            ipv6_address="2a01:e0a:99::1",
            rate_down_kbps=150000.0,
            rate_up_kbps=45000.0,
        ),
        wifi=WifiStatus(
            enabled=True,
            bands_active=["2.4GHz", "5GHz"],
            ssid_primary="PrivateHomeSSID",
            guest_enabled=True,
            guest_ssid="PrivateGuestSSID",
            guest_key="SuperSecretWifiKey!",
        ),
        hosts=[
            LanHost(
                mac="AA:BB:CC:DD:EE:FF",
                hostname="Secret-Laptop",
                ipv4="192.168.1.50",
                active=True,
                connection_type="wifi",
            )
        ],
        calls=[
            CallEntry(
                timestamp_iso="2026-12-09T10:00:00+00:00",
                direction="missed",
                number="0699887766",
                contact_name="Jean Dupont",
                duration_seconds=0,
            )
        ],
        repeaters=[
            WifiRepeater(
                id="112233445566",
                name="Répéteur Salon Secret",
                mac="11:22:33:44:55:66",
                ipv4="192.168.1.91",
                online=True,
                link_type="wifi",
                signal_dbm=-54,
                connected_clients=4,
            )
        ],
        players=[
            TvPlayer(
                id="player_1",
                name="Player TV Secret",
                mac="66:55:44:33:22:11",
                ipv4="192.168.1.92",
                online=True,
                power_state="on",
                current_app="SecretTVApp",
                current_channel="SecretChannel",
            )
        ],
        nat_rules=[
            PortForwardRule(
                id="1",
                comment="SecretHomeLab",
                protocol="tcp",
                wan_port_start=8443,
                wan_port_end=8443,
                lan_ip="192.168.1.250",
                lan_port=443,
            )
        ],
        dhcp_leases=[
            StaticDhcpLease(
                mac="AA:AA:AA:BB:BB:BB",
                ip="192.168.1.250",
                hostname="SecretNAS",
            )
        ],
    )


def test_panel_and_websocket_commands_enforce_require_admin() -> None:
    """Verify panel has require_admin=True and all admin WS commands carry @require_admin."""
    hass = types.SimpleNamespace(
        data={},
        http=types.SimpleNamespace(async_register_static_paths=lambda _: asyncio.sleep(0)),
        async_add_executor_job=lambda fn, *a: asyncio.sleep(0, result=fn(*a)),
    )
    asyncio.run(_async_register_frontend(hass))  # type: ignore[arg-type]
    _register_websocket_commands(hass)  # type: ignore[arg-type]

    panels = hass.data.get("_panels", [])
    assert len(panels) == 1
    assert panels[0]["require_admin"] is True

    ws_cmds = {fn.__name__: fn for fn in hass.data.get("_ws_cmds", [])}
    for admin_fn in (
        "ws_get_snapshot",
        "ws_set_wifi",
        "ws_set_led",
        "ws_reboot",
        "ws_refresh_now",
        "ws_player_command",
        "ws_reboot_repeater",
        "ws_wol",
        "ws_set_host_block",
        "ws_add_static_lease",
        "ws_run_speedtest",
        "ws_ack_device",
        "ws_set_host_alias",
        "ws_add_nat_rule",
        "ws_delete_nat_rule",
        "ws_delete_static_lease",
    ):
        assert getattr(ws_cmds[admin_fn], "_ws_require_admin", False) is True, f"{admin_fn} missing @require_admin"

    # Card endpoint is intentionally non-admin and strictly sanitized
    assert getattr(ws_cmds["ws_get_card_data"], "_ws_require_admin", False) is False


def test_no_pii_leaked_in_card_data_or_recorder_attributes() -> None:
    """Ensure WAN IPs, MACs, Wi-Fi keys, serials, and phone numbers never leak outside admin snapshot."""
    snap = _sample_sensitive_snapshot()
    forbidden_values = [
        "82.64.99.101",
        "2a01:e0a:99::1",
        "SECRET_SERIAL_999",
        "SuperSecretWifiKey!",
        "PrivateHomeSSID",
        "PrivateGuestSSID",
        "AA:BB:CC:DD:EE:FF",
        "Secret-Laptop",
        "0699887766",
        "Jean Dupont",
        "11:22:33:44:55:66",
        "192.168.1.91",
        "Répéteur Salon Secret",
        "66:55:44:33:22:11",
        "192.168.1.92",
        "Player TV Secret",
        "SecretTVApp",
        "SecretChannel",
        "SecretHomeLab",
        "192.168.1.250",
        "AA:AA:AA:BB:BB:BB",
        "SecretNAS",
    ]

    card_blob = json.dumps(snap.to_card_dict())
    for secret in forbidden_values:
        assert secret not in card_blob, f"Leaked {secret} in get_card_data!"

    for desc in SENSOR_DESCRIPTIONS:
        if desc.attrs_fn:
            attr_blob = json.dumps(desc.attrs_fn(snap))
            for secret in forbidden_values:
                assert secret not in attr_blob, f"Leaked {secret} in sensor {desc.key} attributes!"

    for bdesc in BINARY_DESCRIPTIONS:
        if bdesc.attrs_fn:
            attr_blob = json.dumps(bdesc.attrs_fn(snap))
            for secret in forbidden_values:
                assert secret not in attr_blob, f"Leaked {secret} in binary_sensor {bdesc.key} attributes!"


def test_diagnostics_redacts_all_secrets_and_identifiers() -> None:
    """Ensure diagnostics output redacts tokens, passwords, IPs, MACs, SSIDs, and phone numbers."""
    snap = _sample_sensitive_snapshot()
    entry = ConfigEntry(
        entry_id="e1",
        data={"operator": "freebox", "app_token": "APP_TOK_SECRET", "password": "PWD_SECRET", "serial": "SECRET_SERIAL_999"},
        options={"tracked_macs": ["AA:BB:CC:DD:EE:FF"]},
    )
    fake_coord = types.SimpleNamespace(data=snap)
    # Give fake_coord isinstance compatibility via monkey-free dict check in diagnostics
    from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator

    coord = object.__new__(DomoLinkBoxCoordinator)
    coord.data = snap

    hass = types.SimpleNamespace(data={DOMAIN: {"e1": coord}})
    diag = asyncio.run(async_get_config_entry_diagnostics(hass, entry))  # type: ignore[arg-type]
    blob = json.dumps(diag)

    for secret in (
        "APP_TOK_SECRET",
        "PWD_SECRET",
        "SECRET_SERIAL_999",
        "82.64.99.101",
        "SuperSecretWifiKey!",
        "AA:BB:CC:DD:EE:FF",
        "0699887766",
    ):
        assert secret not in blob, f"Diagnostics leaked {secret}"


def test_hassfest_brand_image_dimensions_and_zero_external_cdn() -> None:
    """Verify exact Hassfest PNG dimensions and zero external CDN references in frontend."""
    expected_dims = {
        "icon.png": (256, 256),
        "icon@2x.png": (512, 512),
        "logo.png": (750, 240),
        "logo@2x.png": (1500, 480),
    }
    brand_dir = COMP_DIR / "brand"
    assert {p.name for p in brand_dir.iterdir() if not p.name.startswith(".")} == set(expected_dims.keys())

    for fname, (exp_w, exp_h) in expected_dims.items():
        data = (brand_dir / fname).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        w, h = struct.unpack(">II", data[16:24])
        assert (w, h) == (exp_w, exp_h), f"{fname} has {w}x{h}, expected {exp_w}x{exp_h}"

    for js_file in (COMP_DIR / "frontend").glob("*.js"):
        txt = js_file.read_text(encoding="utf-8")
        for cdn in ("jsdelivr", "unpkg.com", "cdnjs.cloudflare.com", "https://", "http://"):
            if cdn in ("https://", "http://"):
                # Only allow standard SVG namespace http://www.w3.org/2000/svg
                cleaned = txt.replace("http://www.w3.org/2000/svg", "")
                assert cdn not in cleaned, f"External URL found in {js_file.name}"
            else:
                assert cdn not in txt, f"External CDN {cdn} found in {js_file.name}"
