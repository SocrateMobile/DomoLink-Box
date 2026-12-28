"""Tests for DomoLink Box v4.6.0 features (all 11 roadmap items + SFR Box Plus bonuses)."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.domolink_box.drivers.freebox import FreeboxDriver
from custom_components.domolink_box.drivers.livebox import LiveboxDriver
from custom_components.domolink_box.drivers.sfrbox import SfrBoxDriver
from custom_components.domolink_box.drivers.unifi import UniFiDriver
from custom_components.domolink_box.local_store import DomoLinkBoxLocalStore
from custom_components.domolink_box.models import WifiRadioInfo
from custom_components.domolink_box.network_tools import (
    async_scan_lan_ports,
    classify_wan_ipv4,
    compute_wifi_channel_advice,
    extract_ipv6_prefix,
    is_arcep_spam_number,
)


def test_cgnat_and_ipv6_prefix_classification() -> None:
    assert classify_wan_ipv4("82.64.55.70") == (False, "full_stack")
    assert classify_wan_ipv4("100.64.12.34") == (True, "cgnat")
    assert classify_wan_ipv4("100.127.255.1") == (True, "cgnat")
    assert classify_wan_ipv4("192.168.1.1") == (True, "private")
    assert classify_wan_ipv4("not-an-ip") == (None, None)

    assert extract_ipv6_prefix("2a01:e0a:123:4560::1") == "2a01:e0a:123:4560::/64"
    assert extract_ipv6_prefix("fe80::1") is None


def test_arcep_spam_detection_100_percent_local() -> None:
    is_spam, reason = is_arcep_spam_number("01 62 12 34 56")
    assert is_spam is True
    assert "0162" in (reason or "")

    is_spam2, _ = is_arcep_spam_number("+33 9 48 00 11 22")
    assert is_spam2 is True

    is_spam3, _ = is_arcep_spam_number("0947512345")
    assert is_spam3 is True

    assert is_arcep_spam_number("06 12 34 56 78") == (False, None)
    assert is_arcep_spam_number("01 42 68 50 00") == (False, None)


def test_wifi_channel_advice_24_and_5ghz() -> None:
    radios = [
        WifiRadioInfo(band="2.4 GHz", channel=3, width_mhz=20),
        WifiRadioInfo(band="5 GHz", channel=100, width_mhz=80),
    ]
    advice = compute_wifi_channel_advice(radios, neighbors=[{"channel": 1}, {"channel": 11}])
    assert len(advice) == 2
    assert advice[0]["status"] == "warning"
    assert advice[0]["recommended_channel"] == 6
    assert advice[1]["status"] == "info"
    assert "DFS" in advice[1]["detail"]


def test_scan_lan_ports_rejects_public_ips() -> None:
    async def _run() -> None:
        with pytest.raises(ValueError, match="private LAN"):
            await async_scan_lan_ports("8.8.8.8")

    asyncio.run(_run())


def test_local_store_alerts_outages_ip_changes_and_pause() -> None:
    async def _run() -> None:
        store = DomoLinkBoxLocalStore(MagicMock(), "entry_v46")
        store._store = None

        saved = await store.async_save_alert_settings(
            {
                "notify_service": "notify.mobile_app_test",
                "alert_new_device": True,
                "alert_overheat": True,
                "overheat_temp_c": 78,
                "wan_watchdog_enabled": True,
                "wan_watchdog_minutes": 10,
            }
        )
        assert saved["notify_service"] == "notify.mobile_app_test"
        assert saved["overheat_temp_c"] == 78.0
        assert saved["wan_watchdog_minutes"] == 10

        # Track IP changes
        assert await store.async_track_host_ips({"AA:BB:CC:DD:EE:FF": "192.168.1.10"}) == {}
        changed = await store.async_track_host_ips({"AA:BB:CC:DD:EE:FF": "192.168.1.25"})
        assert changed == {"AA:BB:CC:DD:EE:FF": "192.168.1.10"}

        # Outage stats & reset
        await store.async_append_wan_event(
            {"ts_iso": "2026-12-27T10:00:00+00:00", "event_type": "outage_start", "detail": "down"}
        )
        await store.async_append_wan_event(
            {"ts_iso": "2026-12-27T10:02:00+00:00", "event_type": "outage_end", "detail": "up", "duration_s": 120}
        )
        stats = store.get_outage_stats()
        assert stats["outages_total"] == 1
        assert stats["last_outage_duration_s"] == 120

        await store.async_reset_outages()
        assert store.get_outage_stats()["outages_total"] == 0

        # Family profile temporary pause
        prof = await store.async_save_family_profile({"name": "Enfants", "macs": ["AA:BB:CC:DD:EE:FF"]})
        paused = await store.async_set_family_profile_pause(prof["id"], "2026-12-27T20:00:00+00:00", True)
        assert paused is not None
        assert paused["blocked"] is True
        assert paused["pause_until_iso"] == "2026-12-27T20:00:00+00:00"

        # Forget known hosts
        await store.async_process_hosts(["AA:BB:CC:DD:EE:FF"])
        assert store.data["seeded"] is True
        await store.async_forget_known_hosts()
        assert store.data["seeded"] is False
        assert store.data["known_macs"] == []

    asyncio.run(_run())


def test_driver_actions_led_guest_pw_poe_locate_and_sfr_readonly() -> None:
    async def _run() -> None:
        # Freebox LED & Guest Wi-Fi password rotation
        fbx = FreeboxDriver(MagicMock(), host="mafreebox.freebox.fr", app_token="tok")
        fbx._raw_request = AsyncMock(return_value={})  # type: ignore[method-assign]
        await fbx.async_set_led(False)
        fbx._raw_request.assert_awaited_with("PUT", "lcd/config/", json_body={"brightness": 0})
        await fbx.async_set_guest_wifi_password("SuperGuest2026", duration_hours=2)
        assert fbx._raw_request.await_args.args[:2] == ("POST", "wifi/custom_key/")

        # Livebox LED & Guest Wi-Fi password rotation
        lbx = LiveboxDriver(MagicMock(), host="192.168.1.1", password="secret")
        lbx._ws_call = AsyncMock(return_value={})  # type: ignore[method-assign]
        await lbx.async_set_guest_wifi_password("LiveboxGuest2026", duration_hours=24)
        lbx._ws_call.assert_awaited_with(
            "NMC.Guest", "set", {"Enable": True, "KeyPassPhrase": "LiveboxGuest2026", "ActivationTimer": 86400}
        )

        # UniFi PoE cycle & Locate
        uni = UniFiDriver(MagicMock(), host="192.168.1.1", password="secret")
        uni._gateway_mac = "AA:BB:CC:11:22:33"
        uni._api_request = AsyncMock(return_value={})  # type: ignore[method-assign]
        await uni.async_power_cycle_poe("", 4)
        uni._api_request.assert_awaited_with(
            "POST", "cmd/devmgr", json_body={"cmd": "power-cycle", "mac": "aa:bb:cc:11:22:33", "port_idx": 4}
        )
        await uni.async_locate_device("11:22:33:44:55:66", True)
        uni._api_request.assert_awaited_with(
            "POST", "cmd/devmgr", json_body={"cmd": "set-locate", "mac": "11:22:33:44:55:66"}
        )

        # SFR Box read-only mode without password or token
        sfr = SfrBoxDriver(MagicMock(), host="192.168.1.1", username="__readonly__", password="")
        sfr._xml_call = AsyncMock(return_value=MagicMock())  # type: ignore[method-assign]
        await sfr.async_authenticate()
        sfr._xml_call.assert_awaited_once_with("system.getInfo", require_auth=False)

    asyncio.run(_run())


def test_weekday_hw_scheduler_and_unifi_port_control() -> None:
    """Verify weekday-aware midnight-wrapping scheduler + UniFi RJ45/SFP+ port toggle."""
    from datetime import datetime
    from custom_components.domolink_box.wifi_scheduler import is_rule_in_quiet_window

    rule = {
        "enabled": True,
        "days": ["mon", "tue"],
        "off_time": "23:00",
        "on_time": "07:00",
    }
    # Monday 23:30 -> quiet
    assert is_rule_in_quiet_window(rule, datetime(2026, 12, 28, 23, 30)) is True
    # Tuesday 02:00 (belongs to Monday night) -> quiet
    assert is_rule_in_quiet_window(rule, datetime(2026, 12, 29, 2, 0)) is True
    # Wednesday 02:00 (belongs to Tuesday night) -> quiet
    assert is_rule_in_quiet_window(rule, datetime(2026, 12, 30, 2, 0)) is True
    # Thursday 02:00 (belongs to Wednesday night, not in days) -> NOT quiet
    assert is_rule_in_quiet_window(rule, datetime(2026, 12, 31, 2, 0)) is False

    async def _run() -> None:
        import pytest
        from custom_components.domolink_box.drivers.base import BoxUnsupportedActionError
        from custom_components.domolink_box.models import WifiRepeater

        uni = UniFiDriver(MagicMock(), host="192.168.1.1", password="secret")
        uni._gateway_id = "gw_abc123"
        uni._rep_id_to_mac["ap_1"] = "aa:bb:cc:dd:ee:01"
        uni._api_request = AsyncMock(return_value={})  # type: ignore[method-assign]

        # Port toggle intentionally disabled on UniFi until op_mode="off" is verified on real hardware
        with pytest.raises(BoxUnsupportedActionError):
            await uni.async_set_port_enabled("port_3", False)

        # UniFi host block & AP reboot match BaseBoxDriver signatures
        await uni.async_set_host_blocked("AA:BB:CC:DD:EE:FF", True)
        uni._api_request.assert_awaited_with(
            "POST", "cmd/stamgr", json_body={"cmd": "block-sta", "mac": "aa:bb:cc:dd:ee:ff"}
        )
        await uni.async_reboot_repeater(WifiRepeater(id="ap_1", name="U6+", mac="aa:bb:cc:dd:ee:01"))
        uni._api_request.assert_awaited_with(
            "POST", "cmd/devmgr", json_body={"cmd": "restart", "mac": "aa:bb:cc:dd:ee:01"}
        )

        # Store save & delete hw_schedule
        store = DomoLinkBoxLocalStore(MagicMock(), "entry_v47")
        store._store = None
        saved = await store.async_save_hw_schedule(
            {
                "name": "Port SFP+ Nuit",
                "target_type": "port",
                "port_id": "port_3",
                "port_label": "SFP+ 1",
                "days": ["mon", "tue", "wed", "thu", "fri"],
                "off_time": "23:00",
                "on_time": "07:00",
            }
        )
        assert len(store.get_hw_schedules()) == 1
        assert saved["target_type"] == "port"
        assert await store.async_delete_hw_schedule(saved["id"]) is True
        assert store.get_hw_schedules() == []

    asyncio.run(_run())


def test_multi_slot_multi_target_hw_scheduler() -> None:
    """Verify multi-slot day_slots evaluation (same-day + midnight wrap) and multi-target persistence."""
    from datetime import datetime
    from custom_components.domolink_box.wifi_scheduler import is_rule_in_quiet_window

    rule = {
        "enabled": True,
        "schedule_mode": "daily_weekly",
        "targets": ["wifi_all", "rj_all", "sfp_all", "port:port_2"],
        "day_slots": {
            "mon": [
                {"off": "13:00", "on": "14:00"},
                {"off": "23:00", "on": "07:00"},
            ],
            "tue": [],
            "wed": [],
            "thu": [],
            "fri": [],
            "sat": [{"off": "01:00", "on": "09:00"}],
            "sun": [],
        },
    }
    # Monday 13:30 -> quiet (slot 1)
    assert is_rule_in_quiet_window(rule, datetime(2026, 12, 28, 13, 30)) is True
    # Monday 15:00 -> NOT quiet
    assert is_rule_in_quiet_window(rule, datetime(2026, 12, 28, 15, 0)) is False
    # Tuesday 03:00 -> quiet (Monday midnight wrap slot 2)
    assert is_rule_in_quiet_window(rule, datetime(2026, 12, 29, 3, 0)) is True
    # Tuesday 08:00 -> NOT quiet
    assert is_rule_in_quiet_window(rule, datetime(2026, 12, 29, 8, 0)) is False
    # Saturday 05:00 -> quiet
    assert is_rule_in_quiet_window(rule, datetime(2026, 12, 26, 5, 0)) is True

    async def _run() -> None:
        store = DomoLinkBoxLocalStore(MagicMock(), "entry_v48")
        store._store = None
        saved = await store.async_save_hw_schedule(
            {
                "name": "Global Nuit + Midi",
                "schedule_mode": "daily_weekly",
                "targets": ["all", "sfp_all"],
                "day_slots": rule["day_slots"],
            }
        )
        assert saved["targets"] == ["all", "sfp_all"]
        assert len(saved["day_slots"]["mon"]) == 2
        assert saved["schedule_mode"] == "daily_weekly"

    asyncio.run(_run())
