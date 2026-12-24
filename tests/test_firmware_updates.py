"""Tests for firmware & integration update detection (local + optional ISP)."""
from __future__ import annotations

from types import SimpleNamespace

from custom_components.domolink_box.firmware_checker import (
    apply_local_peer_firmware_checks,
    detect_integration_update,
    is_newer_version,
    parse_freebox_rss_versions,
)
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    TvPlayer,
    WanStatus,
    WifiRepeater,
    WifiStatus,
)


def _make_snapshot(
    *,
    operator: str = "freebox",
    fw: str = "4.9.10",
    repeaters: list[WifiRepeater] | None = None,
    players: list[TvPlayer] | None = None,
) -> BoxSnapshot:
    return BoxSnapshot(
        device=BoxDeviceInfo(
            operator=operator,
            model_name="Freebox Pop",
            firmware_version=fw,
            serial_or_uid="FBX123",
        ),
        wan=WanStatus(connected=True),
        wifi=WifiStatus(enabled=True),
        capabilities=BoxCapabilities(),
        repeaters=repeaters or [],
        players=players or [],
    )


def test_is_newer_version_variants() -> None:
    assert is_newer_version("4.9.10", "4.9.11") is True
    assert is_newer_version("4.9.11", "4.9.11") is False
    assert is_newer_version("4.9.12", "4.9.11") is False
    assert is_newer_version("4.9", "4.9.1") is True
    assert is_newer_version("SGFI-fr-G06.R06.C01_12", "SGFI-fr-G06.R06.C01_14") is True
    assert is_newer_version("unknown", "4.9.11") is False
    assert is_newer_version("", "1.0.0") is False


def test_local_peer_firmware_checks_flags_outdated_repeater_and_player() -> None:
    snap = _make_snapshot(
        repeaters=[
            WifiRepeater(id="r1", name="Répéteur Salon", model="Répéteur Wi-Fi Freebox", firmware_version="2.4.1"),
            WifiRepeater(id="r2", name="Répéteur Bureau", model="Répéteur Wi-Fi Freebox", firmware_version="2.4.3"),
            WifiRepeater(id="r3", name="Autre Modèle", model="Autre Répéteur", firmware_version="1.0.0"),
        ],
        players=[
            TvPlayer(id="p1", name="Player Salon", model="Freebox Player Pop", firmware_version="1.2.0"),
            TvPlayer(id="p2", name="Player Chambre", model="Freebox Player Pop", firmware_version="1.3.0"),
        ],
    )
    apply_local_peer_firmware_checks(snap)

    assert snap.repeaters[0].firmware_update_available is True
    assert snap.repeaters[0].latest_firmware_version == "2.4.3"
    assert snap.repeaters[1].firmware_update_available is False
    # Single unit of a different model must not be flagged
    assert snap.repeaters[2].firmware_update_available is False

    assert snap.players[0].firmware_update_available is True
    assert snap.players[0].latest_firmware_version == "1.3.0"
    assert snap.players[1].firmware_update_available is False


def test_parse_freebox_rss_versions() -> None:
    rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title><![CDATA[Mise à jour du Freebox Server 4.9.12]]></title>
        <link>https://dev.freebox.fr/blog/?p=11200</link>
      </item>
      <item>
        <title>Mise à jour du Répéteur Wi-Fi 2.5.0</title>
        <link>https://dev.freebox.fr/blog/?p=11190</link>
      </item>
      <item>
        <title>Mise à jour du Freebox Player 1.5.20</title>
        <link>https://dev.freebox.fr/blog/?p=11180</link>
      </item>
    </channel></rss>"""
    parsed = parse_freebox_rss_versions(rss)
    assert parsed["server"] == ("4.9.12", "https://dev.freebox.fr/blog/?p=11200")
    assert parsed["repeater"] == ("2.5.0", "https://dev.freebox.fr/blog/?p=11190")
    assert parsed["player"] == ("1.5.20", "https://dev.freebox.fr/blog/?p=11180")


def test_detect_integration_update_ignores_own_firmware_entity() -> None:
    fake_states = [
        SimpleNamespace(
            entity_id="update.freebox_pop_firmware",
            state="on",
            attributes={
                "title": "DomoLink Box Firmware",
                "installed_version": "4.9.10",
                "latest_version": "4.9.12",
                "domolink_box_firmware_entity": True,
            },
        ),
        SimpleNamespace(
            entity_id="update.domolink_box_update",
            state="on",
            attributes={
                "title": "DomoLink Box",
                "installed_version": "4.3.0",
                "latest_version": "4.4.0",
                "release_url": "https://github.com/SocrateMobile/DomoLink-Box/releases/tag/v4.4.0",
            },
        ),
    ]
    hass = SimpleNamespace(states=SimpleNamespace(async_all=lambda domain=None: fake_states))
    upd = detect_integration_update(hass, "4.3.0")
    assert upd is not None
    assert upd["available"] is True
    assert upd["latest_version"] == "4.4.0"
    assert upd["entity_id"] == "update.domolink_box_update"
