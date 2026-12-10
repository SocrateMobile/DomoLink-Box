"""Media player platform for DomoLink Box discovered ISP TV players/decoders."""
from __future__ import annotations

from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkBoxCoordinator
from .models import TvPlayer


def _find_player(coord: DomoLinkBoxCoordinator, player_id: str) -> TvPlayer | None:
    snap = coord.data
    if snap is None:
        return None
    for p in snap.players:
        if p.id == player_id:
            return p
    return None


class DomoLinkBoxTvPlayer(
    CoordinatorEntity[DomoLinkBoxCoordinator], MediaPlayerEntity
):
    """Media player entity representing an ISP TV decoder / player."""

    _attr_has_entity_name = True
    _attr_device_class = MediaPlayerDeviceClass.RECEIVER
    _attr_name = None

    def __init__(self, coordinator: DomoLinkBoxCoordinator, player: TvPlayer) -> None:
        super().__init__(coordinator)
        self._player_id = player.id
        self._attr_unique_id = f"{coordinator.unique_box_id}_stb_{player.id}_media"
        self._attr_device_info = coordinator.player_device_info(player)

    @property
    def _player(self) -> TvPlayer | None:
        return _find_player(self.coordinator, self._player_id)

    @property
    def available(self) -> bool:
        return super().available and self._player is not None

    @property
    def state(self) -> MediaPlayerState | None:
        p = self._player
        if p is None:
            return None
        if not p.online or p.power_state == "off":
            return MediaPlayerState.OFF
        if p.power_state == "standby":
            return MediaPlayerState.STANDBY
        if p.power_state == "on":
            return MediaPlayerState.ON
        return MediaPlayerState.IDLE

    @property
    def app_name(self) -> str | None:
        p = self._player
        return p.current_app if p else None

    @property
    def media_title(self) -> str | None:
        p = self._player
        if not p:
            return None
        return p.current_channel or p.current_app

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        p = self._player
        if not p or not p.supports_remote:
            return MediaPlayerEntityFeature(0)
        features = (
            MediaPlayerEntityFeature.PLAY
            | MediaPlayerEntityFeature.PAUSE
            | MediaPlayerEntityFeature.NEXT_TRACK
            | MediaPlayerEntityFeature.PREVIOUS_TRACK
        )
        if p.supports_power_toggle:
            features |= (
                MediaPlayerEntityFeature.TURN_ON | MediaPlayerEntityFeature.TURN_OFF
            )
        if p.supports_volume:
            features |= (
                MediaPlayerEntityFeature.VOLUME_STEP
                | MediaPlayerEntityFeature.VOLUME_MUTE
            )
        return features

    async def _send_cmd(self, command: Any) -> None:
        p = self._player
        if p is None:
            return
        await self.coordinator.driver.async_send_player_command(p, command)
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self) -> None:
        p = self._player
        if p and p.power_state != "on":
            await self._send_cmd("power")

    async def async_turn_off(self) -> None:
        p = self._player
        if p and p.power_state == "on":
            await self._send_cmd("power")

    async def async_volume_up(self) -> None:
        await self._send_cmd("vol_up")

    async def async_volume_down(self) -> None:
        await self._send_cmd("vol_down")

    async def async_mute_volume(self, mute: bool) -> None:
        await self._send_cmd("mute")

    async def async_media_play(self) -> None:
        await self._send_cmd("play_pause")

    async def async_media_pause(self) -> None:
        await self._send_cmd("play_pause")

    async def async_media_next_track(self) -> None:
        await self._send_cmd("ch_up")

    async def async_media_previous_track(self) -> None:
        await self._send_cmd("ch_down")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Box TV player entities with dynamic discovery."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    if not coord.subdevices_enabled:
        return

    added_ids: set[str] = set()

    @callback
    def _discover_new_players() -> None:
        snap = coord.data
        if snap is None:
            return
        new_entities = []
        for p in snap.players:
            if p.id not in added_ids:
                added_ids.add(p.id)
                new_entities.append(DomoLinkBoxTvPlayer(coord, p))
        if new_entities:
            async_add_entities(new_entities)

    _discover_new_players()
    entry.async_on_unload(coord.async_add_listener(_discover_new_players))
