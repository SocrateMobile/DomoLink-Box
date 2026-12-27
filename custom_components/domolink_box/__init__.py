"""DomoLink Box integration setup, panel registration, and WebSocket API."""
from __future__ import annotations

from dataclasses import asdict
import logging
import os
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CARD_FILE_NAME,
    CONF_REBOOT_SCHEDULE_DAY,
    CONF_REBOOT_SCHEDULE_ENABLED,
    CONF_REBOOT_SCHEDULE_TIME,
    CONF_SPEEDTEST_SCHEDULE_ENABLED,
    CONF_SPEEDTEST_SCHEDULE_TIME,
    CONF_WIFI_SCHEDULE_ENABLED,
    CONF_WIFI_SCHEDULE_OFF_TIME,
    CONF_WIFI_SCHEDULE_ON_TIME,
    CONF_WIFI_SCHEDULE_TARGET,
    DOMAIN,
    FRONTEND_URL_PATH,
    PANEL_FILE_NAME,
    PANEL_ICON,
    PANEL_NAME,
    PANEL_TITLE,
    PANEL_URL_PATH,
    PLATFORMS,
    SERVICE_ACK_DEVICE,
    SERVICE_REBOOT,
    SERVICE_REFRESH,
    SERVICE_RUN_SPEEDTEST,
    SERVICE_SEND_PLAYER_COMMAND,
    SERVICE_SEND_SMS,
    SERVICE_SET_FAMILY_PROFILE_BLOCK,
    SERVICE_SET_GUEST_WIFI,
    SERVICE_SET_HOST_BLOCK,
    SERVICE_SET_NAT_RULE_ENABLED,
    SERVICE_SHIELD_LOCKDOWN,
    SERVICE_SHIELD_RELEASE,
    SERVICE_WAKE_ON_LAN,
    VERSION,
    WS_ACK_DEVICE,
    WS_ADD_NAT_RULE,
    WS_ADD_STATIC_LEASE,
    WS_DELETE_FAMILY_PROFILE,
    WS_DELETE_HW_SCHEDULE,
    WS_DELETE_NAT_RULE,
    WS_DELETE_SMS,
    WS_DELETE_STATIC_LEASE,
    WS_EXPORT_NETWORK_CONFIG,
    WS_FORGET_KNOWN_HOSTS,
    WS_GET_CARD_DATA,
    WS_GET_SNAPSHOT,
    WS_GET_SPEEDTEST_SERVERS,
    WS_GET_SPEEDTEST_STATUS,
    WS_LOCATE_DEVICE,
    WS_PAUSE_FAMILY_PROFILE,
    WS_PLAYER_COMMAND,
    WS_POE_CYCLE,
    WS_REBOOT,
    WS_REBOOT_REPEATER,
    WS_REFRESH_NOW,
    WS_RESET_OUTAGES,
    WS_RUN_NETWORK_DIAG,
    WS_RUN_SPEEDTEST,
    WS_SAVE_ALERT_SETTINGS,
    WS_SAVE_FAMILY_PROFILE,
    WS_SAVE_HW_SCHEDULE,
    WS_SAVE_SCHEDULES,
    WS_SCAN_HOST_PORTS,
    WS_SEND_SMS,
    WS_SET_FAMILY_PROFILE_BLOCK,
    WS_SET_GUEST_WIFI_PASSWORD,
    WS_SET_HOST_ALIAS,
    WS_SET_HOST_BLOCK,
    WS_SET_LED,
    WS_SET_MOBILE_DATA,
    WS_SET_NAT_RULE_ENABLED,
    WS_SET_PORT_ENABLED,
    WS_SET_WIFI,
    WS_SHIELD_LOCKDOWN,
    WS_SHIELD_RELEASE,
    WS_WOL,
)
from .coordinator import DomoLinkBoxCoordinator
from .drivers import BoxDriverError, create_box_driver
from .firmware_checker import detect_integration_update
from .network_tools import (
    async_diag_dns,
    async_diag_ping,
    async_diag_port_scan,
    async_diag_traceroute,
)

_LOGGER = logging.getLogger(__name__)


def _iter_coordinators(
    hass: HomeAssistant, target_entry_id: str | None = None
) -> list[tuple[str, DomoLinkBoxCoordinator]]:
    """Return active DomoLinkBoxCoordinator instances."""
    items: list[tuple[str, DomoLinkBoxCoordinator]] = []
    for eid, val in hass.data.get(DOMAIN, {}).items():
        if isinstance(val, DomoLinkBoxCoordinator):
            if target_entry_id and eid != target_entry_id:
                continue
            items.append((eid, val))
    return items


async def async_sync_sidebar_panel(hass: HomeAssistant, show: bool) -> None:
    """Register or remove the DomoLink Box sidebar panel dynamically."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    try:
        from homeassistant.components import frontend
    except ImportError:
        return

    if show:
        if not domain_data.get("panel_registered"):
            frontend.async_register_built_in_panel(
                hass,
                component_name="custom",
                sidebar_title=PANEL_TITLE,
                sidebar_icon=PANEL_ICON,
                frontend_url_path=PANEL_URL_PATH,
                config={
                    "_panel_custom": {
                        "name": PANEL_NAME,
                        "module_url": f"{FRONTEND_URL_PATH}/{PANEL_FILE_NAME}?v={VERSION}",
                    }
                },
                require_admin=True,
                update=True,
            )
            domain_data["panel_registered"] = True
    else:
        if domain_data.get("panel_registered") and hasattr(frontend, "async_remove_panel"):
            frontend.async_remove_panel(hass, PANEL_URL_PATH)
        domain_data["panel_registered"] = False


async def _async_register_frontend(
    hass: HomeAssistant, show_panel: bool = True
) -> None:
    """Register static frontend assets, admin-only sidebar panel, and Lovelace card."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get("static_registered"):
        await async_sync_sidebar_panel(hass, show_panel)
        return

    frontend_dir = os.path.join(os.path.dirname(__file__), "frontend")
    if not await hass.async_add_executor_job(os.path.isdir, frontend_dir):
        return

    try:
        from homeassistant.components import frontend
        from homeassistant.components.http import StaticPathConfig
    except ImportError:
        return

    try:
        if not domain_data.get("static_registered"):
            if hasattr(hass.http, "async_register_static_paths"):
                await hass.http.async_register_static_paths(
                    [StaticPathConfig(FRONTEND_URL_PATH, frontend_dir, cache_headers=False)]
                )
            if hasattr(frontend, "add_extra_js_url"):
                frontend.add_extra_js_url(
                    hass, f"{FRONTEND_URL_PATH}/{CARD_FILE_NAME}?v={VERSION}"
                )
            domain_data["static_registered"] = True

        await async_sync_sidebar_panel(hass, show_panel)
    except Exception as err:
        _LOGGER.debug("DomoLink Box frontend registration notice: %s", err)


def _register_websocket_commands(hass: HomeAssistant) -> None:
    """Register admin-gated WebSocket commands and non-sensitive card data command."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get("ws_registered"):
        return

    try:
        from homeassistant.components import websocket_api
    except ImportError:
        return

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_GET_SNAPSHOT,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_get_snapshot(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        boxes = []
        for _, coord in _iter_coordinators(hass, msg.get("entry_id")):
            snap_dict = coord.get_admin_snapshot()
            if snap_dict is not None:
                boxes.append(snap_dict)
        multi_wan: dict[str, Any] | None = None
        if len(boxes) >= 2:
            online_boxes = [b for b in boxes if (b.get("wan") or {}).get("connected")]
            primary = online_boxes[0] if online_boxes else boxes[0]
            multi_wan = {
                "total_boxes": len(boxes),
                "online_boxes": len(online_boxes),
                "primary_entry_id": primary.get("entry_id"),
                "boxes": [
                    {
                        "entry_id": b.get("entry_id"),
                        "operator": (b.get("device") or {}).get("operator"),
                        "model_name": (b.get("device") or {}).get("model_name"),
                        "connected": (b.get("wan") or {}).get("connected"),
                        "link_type": (b.get("wan") or {}).get("link_type"),
                        "rate_down_kbps": (b.get("wan") or {}).get("rate_down_kbps"),
                        "rate_up_kbps": (b.get("wan") or {}).get("rate_up_kbps"),
                        "ping_ms": (b.get("wan") or {}).get("ping_ms"),
                        "uptime_24h": (b.get("wan_uptime") or {}).get("pct_24h"),
                    }
                    for b in boxes
                ],
            }
        payload: dict[str, Any] = {"version": VERSION, "boxes": boxes}
        integ_upd = detect_integration_update(hass, VERSION)
        if integ_upd is not None:
            payload["integration_update"] = integ_upd
        if multi_wan is not None:
            payload["multi_wan"] = multi_wan
        connection.send_result(msg["id"], payload)

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_GET_CARD_DATA,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.async_response
    async def ws_get_card_data(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        boxes = []
        for eid, coord in _iter_coordinators(hass, msg.get("entry_id")):
            if coord.data is not None:
                boxes.append({"entry_id": eid, **coord.data.to_card_dict()})
        connection.send_result(msg["id"], {"version": VERSION, "boxes": boxes})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_WIFI,
            vol.Optional("entry_id"): str,
            vol.Required("enabled"): bool,
            vol.Optional("guest", default=False): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_wifi(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            for _, coord in coords:
                await coord.driver.async_set_wifi(
                    enabled=bool(msg["enabled"]), guest=bool(msg.get("guest", False))
                )
                await coord.async_request_refresh()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_LED,
            vol.Optional("entry_id"): str,
            vol.Required("enabled"): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_led(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            for _, coord in coords:
                await coord.driver.async_set_led(enabled=bool(msg["enabled"]))
                await coord.async_request_refresh()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_REBOOT,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_reboot(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            for _, coord in coords:
                await coord.driver.async_reboot()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"rebooting": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_REFRESH_NOW,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_refresh_now(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        refreshed = 0
        for _, coord in _iter_coordinators(hass, msg.get("entry_id")):
            await coord.async_request_refresh()
            refreshed += 1
        connection.send_result(msg["id"], {"refreshed": refreshed})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_PLAYER_COMMAND,
            vol.Optional("entry_id"): str,
            vol.Required("player_id"): str,
            vol.Required("command"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_player_command(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        player_id = str(msg["player_id"])
        command: Any = str(msg["command"])
        for _, coord in coords:
            snap = coord.data
            if snap is None:
                continue
            player = next((p for p in snap.players if p.id == player_id), None)
            if player is not None:
                try:
                    await coord.driver.async_send_player_command(player, command)
                    await coord.async_request_refresh()
                except BoxDriverError as err:
                    connection.send_error(msg["id"], "driver_error", str(err))
                    return
                connection.send_result(msg["id"], {"ok": True})
                return
        connection.send_error(msg["id"], "not_found", f"Player {player_id} not found")

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_REBOOT_REPEATER,
            vol.Optional("entry_id"): str,
            vol.Required("repeater_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_reboot_repeater(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        rep_id = str(msg["repeater_id"])
        for _, coord in coords:
            snap = coord.data
            if snap is None:
                continue
            rep = next((r for r in snap.repeaters if r.id == rep_id), None)
            if rep is not None:
                try:
                    await coord.driver.async_reboot_repeater(rep)
                except BoxDriverError as err:
                    connection.send_error(msg["id"], "driver_error", str(err))
                    return
                connection.send_result(msg["id"], {"rebooting": True})
                return
        connection.send_error(msg["id"], "not_found", f"Repeater {rep_id} not found")

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_WOL,
            vol.Optional("entry_id"): str,
            vol.Required("mac"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_wol(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            for _, coord in coords:
                await coord.driver.async_wake_on_lan(str(msg["mac"]))
                break
        except (BoxDriverError, ValueError) as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_HOST_BLOCK,
            vol.Optional("entry_id"): str,
            vol.Required("mac"): str,
            vol.Required("blocked"): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_host_block(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            for _, coord in coords:
                await coord.driver.async_set_host_blocked(str(msg["mac"]), bool(msg["blocked"]))
                await coord.async_request_refresh()
                break
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_ADD_STATIC_LEASE,
            vol.Optional("entry_id"): str,
            vol.Required("mac"): str,
            vol.Required("ip"): str,
            vol.Optional("comment", default=""): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_add_static_lease(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            for _, coord in coords:
                await coord.driver.async_add_static_lease(
                    str(msg["mac"]), str(msg["ip"]), str(msg.get("comment") or "")
                )
                await coord.async_request_refresh()
                break
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_RUN_SPEEDTEST,
            vol.Optional("entry_id"): str,
            vol.Optional("server_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_run_speedtest(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        res = await coords[0][1].async_run_speedtest(server_id=msg.get("server_id"))
        connection.send_result(msg["id"], asdict(res))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_GET_SPEEDTEST_SERVERS,
            vol.Optional("entry_id"): str,
            vol.Optional("refresh", default=False): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_get_speedtest_servers(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        servers = await coords[0][1].async_get_speedtest_servers(
            refresh=bool(msg.get("refresh", False))
        )
        connection.send_result(
            msg["id"],
            {"servers": [asdict(s) for s in servers]},
        )

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_GET_SPEEDTEST_STATUS,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_get_speedtest_status(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        coord = coords[0][1]
        connection.send_result(
            msg["id"],
            {
                "progress": dict(coord.speedtest_progress),
                "last_speedtest": (
                    asdict(coord._last_speedtest) if coord._last_speedtest else None
                ),
                "history": [asdict(r) for r in coord.speedtest_history],
            },
        )

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_ACK_DEVICE,
            vol.Optional("entry_id"): str,
            vol.Required("mac"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_ack_device(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        await coords[0][1].async_ack_device(str(msg["mac"]))
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_HOST_ALIAS,
            vol.Optional("entry_id"): str,
            vol.Required("mac"): str,
            vol.Optional("name", default=""): str,
            vol.Optional("tag", default=""): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_host_alias(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        await coords[0][1].async_set_host_alias(
            str(msg["mac"]), str(msg.get("name") or ""), str(msg.get("tag") or "")
        )
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_ADD_NAT_RULE,
            vol.Optional("entry_id"): str,
            vol.Required("comment"): str,
            vol.Required("protocol"): str,
            vol.Required("wan_port_start"): int,
            vol.Optional("wan_port_end"): int,
            vol.Required("lan_ip"): str,
            vol.Required("lan_port"): int,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_add_nat_rule(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].driver.async_add_nat_rule(
                comment=str(msg["comment"]),
                protocol=str(msg["protocol"]),
                wan_port_start=int(msg["wan_port_start"]),
                wan_port_end=int(msg.get("wan_port_end") or msg["wan_port_start"]),
                lan_ip=str(msg["lan_ip"]),
                lan_port=int(msg["lan_port"]),
            )
            await coords[0][1].async_request_refresh()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_DELETE_NAT_RULE,
            vol.Optional("entry_id"): str,
            vol.Required("rule_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_delete_nat_rule(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].driver.async_delete_nat_rule(str(msg["rule_id"]))
            await coords[0][1].async_request_refresh()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_DELETE_STATIC_LEASE,
            vol.Optional("entry_id"): str,
            vol.Required("mac"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_delete_static_lease(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].driver.async_delete_static_lease(str(msg["mac"]))
            await coords[0][1].async_request_refresh()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): f"{DOMAIN}/ring_phone",
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_ring_phone(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured DomoLink Box entry")
            return
        try:
            await coords[0][1].driver.async_ring_phone()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): f"{DOMAIN}/start_wps",
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_start_wps(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured DomoLink Box entry")
            return
        try:
            await coords[0][1].driver.async_start_wps()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True, "duration_seconds": 120})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): f"{DOMAIN}/clear_calls",
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_clear_calls(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured DomoLink Box entry")
            return
        try:
            await coords[0][1].driver.async_clear_calls()
            await coords[0][1].async_request_refresh()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_MOBILE_DATA,
            vol.Optional("entry_id"): str,
            vol.Required("enabled"): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_mobile_data(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].async_set_mobile_data(bool(msg["enabled"]))
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SEND_SMS,
            vol.Optional("entry_id"): str,
            vol.Required("phone_number"): str,
            vol.Required("message"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_send_sms(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].async_send_sms(
                str(msg["phone_number"]), str(msg["message"])
            )
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_DELETE_SMS,
            vol.Optional("entry_id"): str,
            vol.Required("sms_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_delete_sms(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].async_delete_sms(str(msg["sms_id"]))
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_RUN_NETWORK_DIAG,
            vol.Optional("entry_id"): str,
            vol.Required("tool"): vol.In(["ping", "dns", "port_scan", "traceroute"]),
            vol.Required("target"): str,
            vol.Optional("count", default=4): int,
            vol.Optional("ports"): [int],
            vol.Optional("max_hops", default=12): int,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_run_network_diag(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        tool = str(msg["tool"])
        target = str(msg["target"])
        try:
            if tool == "ping":
                res = await async_diag_ping(target, count=int(msg.get("count", 4)))
            elif tool == "dns":
                res = await async_diag_dns(target)
            elif tool == "port_scan":
                res = await async_diag_port_scan(target, ports=msg.get("ports"))
            else:
                res = await async_diag_traceroute(target, max_hops=int(msg.get("max_hops", 12)))
        except ValueError as err:
            connection.send_error(msg["id"], "invalid_target", str(err))
            return
        connection.send_result(msg["id"], res)

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SAVE_FAMILY_PROFILE,
            vol.Optional("entry_id"): str,
            vol.Optional("id"): str,
            vol.Required("name"): str,
            vol.Optional("icon", default="👨‍👩‍👧‍👦"): str,
            vol.Optional("macs", default=list): [str],
            vol.Optional("blocked", default=False): bool,
            vol.Optional("schedule_enabled", default=False): bool,
            vol.Optional("off_time", default="22:00"): str,
            vol.Optional("on_time", default="07:00"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_save_family_profile(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        profile = {
            "id": msg.get("id"),
            "name": msg["name"],
            "icon": msg.get("icon", "👨‍👩‍👧‍👦"),
            "macs": msg.get("macs", []),
            "blocked": msg.get("blocked", False),
            "schedule_enabled": msg.get("schedule_enabled", False),
            "off_time": msg.get("off_time", "22:00"),
            "on_time": msg.get("on_time", "07:00"),
        }
        saved = await coords[0][1].async_save_family_profile(profile)
        connection.send_result(msg["id"], {"ok": True, "profile": saved})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SAVE_SCHEDULES,
            vol.Optional("entry_id"): str,
            vol.Optional("speedtest_enabled"): bool,
            vol.Optional("speedtest_time"): str,
            vol.Optional("wifi_enabled"): bool,
            vol.Optional("wifi_target"): vol.In(["guest", "primary"]),
            vol.Optional("wifi_off_time"): str,
            vol.Optional("wifi_on_time"): str,
            vol.Optional("reboot_enabled"): bool,
            vol.Optional("reboot_day"): vol.In(
                ["daily", "mon", "tue", "wed", "thu", "fri", "sat", "sun"]
            ),
            vol.Optional("reboot_time"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_save_schedules(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        coord = coords[0][1]
        new_opts = dict(coord.entry.options or {})
        key_map = {
            "speedtest_enabled": CONF_SPEEDTEST_SCHEDULE_ENABLED,
            "speedtest_time": CONF_SPEEDTEST_SCHEDULE_TIME,
            "wifi_enabled": CONF_WIFI_SCHEDULE_ENABLED,
            "wifi_target": CONF_WIFI_SCHEDULE_TARGET,
            "wifi_off_time": CONF_WIFI_SCHEDULE_OFF_TIME,
            "wifi_on_time": CONF_WIFI_SCHEDULE_ON_TIME,
            "reboot_enabled": CONF_REBOOT_SCHEDULE_ENABLED,
            "reboot_day": CONF_REBOOT_SCHEDULE_DAY,
            "reboot_time": CONF_REBOOT_SCHEDULE_TIME,
        }
        for msg_key, opt_key in key_map.items():
            if msg_key in msg:
                new_opts[opt_key] = msg[msg_key]
        hass.config_entries.async_update_entry(coord.entry, options=new_opts)
        if coord.data is not None:
            coord.async_set_updated_data(coord.data)
        connection.send_result(msg["id"], {"ok": True, "schedules": coord.get_schedules_config()})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SHIELD_LOCKDOWN,
            vol.Optional("entry_id"): str,
            vol.Optional("reason", default="panel"): str,
            vol.Optional("rule_filter", default="tagged"): vol.In(["all", "tagged"]),
            vol.Optional("duration_minutes"): vol.Coerce(int),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_shield_lockdown(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        disabled = await coords[0][1].async_shield_lockdown(
            reason=str(msg.get("reason") or "panel"),
            rule_filter=str(msg.get("rule_filter") or "tagged"),
            duration_minutes=msg.get("duration_minutes"),
        )
        connection.send_result(msg["id"], {"ok": True, "disabled_rule_ids": disabled})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SHIELD_RELEASE,
            vol.Optional("entry_id"): str,
            vol.Optional("reason", default="panel"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_shield_release(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        reenabled = await coords[0][1].async_shield_release(
            reason=str(msg.get("reason") or "panel")
        )
        connection.send_result(msg["id"], {"ok": True, "reenabled_rule_ids": reenabled})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_NAT_RULE_ENABLED,
            vol.Optional("entry_id"): str,
            vol.Required("rule_id"): str,
            vol.Required("enabled"): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_nat_rule_enabled(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        await coords[0][1].async_set_nat_rule_enabled(
            str(msg["rule_id"]), bool(msg["enabled"])
        )
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_PAUSE_FAMILY_PROFILE,
            vol.Optional("entry_id"): str,
            vol.Required("profile_id"): str,
            vol.Required("minutes"): vol.Coerce(int),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_pause_family_profile(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            prof = await coords[0][1].async_pause_family_profile(
                str(msg["profile_id"]), int(msg["minutes"])
            )
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True, "profile": prof})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SCAN_HOST_PORTS,
            vol.Optional("entry_id"): str,
            vol.Required("ip"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_scan_host_ports(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        from .network_tools import async_scan_lan_ports

        try:
            ports = await async_scan_lan_ports(str(msg["ip"]))
        except ValueError as err:
            connection.send_error(msg["id"], "invalid_ip", str(err))
            return
        connection.send_result(msg["id"], {"ok": True, "ip": str(msg["ip"]), "open_ports": ports})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_EXPORT_NETWORK_CONFIG,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_export_network_config(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        connection.send_result(msg["id"], {"ok": True, "export": coords[0][1].build_network_export()})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_POE_CYCLE,
            vol.Optional("entry_id"): str,
            vol.Optional("device_mac", default=""): str,
            vol.Required("port_idx"): vol.Coerce(int),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_poe_cycle(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].driver.async_power_cycle_poe(
                str(msg.get("device_mac") or ""), int(msg["port_idx"])
            )
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_LOCATE_DEVICE,
            vol.Optional("entry_id"): str,
            vol.Optional("device_mac", default=""): str,
            vol.Optional("enabled", default=True): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_locate_device(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].driver.async_locate_device(
                str(msg.get("device_mac") or ""), bool(msg.get("enabled", True))
            )
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_GUEST_WIFI_PASSWORD,
            vol.Optional("entry_id"): str,
            vol.Required("password"): str,
            vol.Optional("duration_hours", default=0): vol.Coerce(int),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_guest_wifi_password(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].driver.async_set_guest_wifi_password(
                str(msg["password"]), int(msg.get("duration_hours") or 0)
            )
            await coords[0][1].async_request_refresh()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SAVE_ALERT_SETTINGS,
            vol.Optional("entry_id"): str,
            vol.Required("settings"): dict,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_save_alert_settings(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        saved = await coords[0][1].async_save_alert_settings(dict(msg["settings"]))
        connection.send_result(msg["id"], {"ok": True, "alert_settings": saved})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_RESET_OUTAGES,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_reset_outages(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        await coords[0][1].async_reset_outages()
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_FORGET_KNOWN_HOSTS,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_forget_known_hosts(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        await coords[0][1].async_forget_known_hosts()
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_PORT_ENABLED,
            vol.Optional("entry_id"): str,
            vol.Required("port_id"): str,
            vol.Required("enabled"): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_port_enabled(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].async_set_port_enabled(str(msg["port_id"]), bool(msg["enabled"]))
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SAVE_HW_SCHEDULE,
            vol.Optional("entry_id"): str,
            vol.Optional("id"): str,
            vol.Required("name"): str,
            vol.Optional("schedule_mode", default="single_weekly"): str,
            vol.Optional("targets", default=[]): list,
            vol.Optional("target_labels", default=[]): list,
            vol.Optional("target_type", default="wifi_primary"): str,
            vol.Optional("port_id", default=""): str,
            vol.Optional("port_label", default=""): str,
            vol.Optional("day_slots", default={}): dict,
            vol.Optional("days", default=[]): list,
            vol.Optional("off_time", default="23:00"): str,
            vol.Optional("on_time", default="07:00"): str,
            vol.Optional("enabled", default=True): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_save_hw_schedule(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        saved = await coords[0][1].async_save_hw_schedule(
            {
                "id": msg.get("id") or "",
                "name": msg["name"],
                "schedule_mode": msg.get("schedule_mode") or "single_weekly",
                "targets": msg.get("targets") or [],
                "target_labels": msg.get("target_labels") or [],
                "target_type": msg.get("target_type") or "wifi_primary",
                "port_id": msg.get("port_id") or "",
                "port_label": msg.get("port_label") or "",
                "day_slots": msg.get("day_slots") or {},
                "days": msg.get("days") or [],
                "off_time": msg.get("off_time") or "23:00",
                "on_time": msg.get("on_time") or "07:00",
                "enabled": bool(msg.get("enabled", True)),
            }
        )
        connection.send_result(msg["id"], {"ok": True, "schedule": saved})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_DELETE_HW_SCHEDULE,
            vol.Optional("entry_id"): str,
            vol.Required("schedule_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_delete_hw_schedule(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        deleted = await coords[0][1].async_delete_hw_schedule(str(msg["schedule_id"]))
        connection.send_result(msg["id"], {"ok": True, "deleted": deleted})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_DELETE_FAMILY_PROFILE,
            vol.Optional("entry_id"): str,
            vol.Required("profile_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_delete_family_profile(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        deleted = await coords[0][1].async_delete_family_profile(str(msg["profile_id"]))
        connection.send_result(msg["id"], {"ok": True, "deleted": deleted})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_FAMILY_PROFILE_BLOCK,
            vol.Optional("entry_id"): str,
            vol.Required("profile_id"): str,
            vol.Required("blocked"): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_family_profile_block(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        saved = await coords[0][1].async_set_family_profile_block(
            str(msg["profile_id"]), bool(msg["blocked"])
        )
        if saved is None:
            connection.send_error(msg["id"], "not_found", "Family profile not found")
            return
        connection.send_result(msg["id"], {"ok": True, "profile": saved})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SAVE_SCHEDULES,
            vol.Optional("entry_id"): str,
            vol.Optional("speedtest_enabled"): bool,
            vol.Optional("speedtest_time"): str,
            vol.Optional("wifi_enabled"): bool,
            vol.Optional("wifi_target"): vol.In(["guest", "primary"]),
            vol.Optional("wifi_off_time"): str,
            vol.Optional("wifi_on_time"): str,
            vol.Optional("reboot_enabled"): bool,
            vol.Optional("reboot_day"): vol.In(
                ["daily", "mon", "tue", "wed", "thu", "fri", "sat", "sun"]
            ),
            vol.Optional("reboot_time"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_save_schedules(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        coord = coords[0][1]
        new_opts = dict(coord.entry.options or {})
        key_map = {
            "speedtest_enabled": CONF_SPEEDTEST_SCHEDULE_ENABLED,
            "speedtest_time": CONF_SPEEDTEST_SCHEDULE_TIME,
            "wifi_enabled": CONF_WIFI_SCHEDULE_ENABLED,
            "wifi_target": CONF_WIFI_SCHEDULE_TARGET,
            "wifi_off_time": CONF_WIFI_SCHEDULE_OFF_TIME,
            "wifi_on_time": CONF_WIFI_SCHEDULE_ON_TIME,
            "reboot_enabled": CONF_REBOOT_SCHEDULE_ENABLED,
            "reboot_day": CONF_REBOOT_SCHEDULE_DAY,
            "reboot_time": CONF_REBOOT_SCHEDULE_TIME,
        }
        for msg_key, opt_key in key_map.items():
            if msg_key in msg:
                new_opts[opt_key] = msg[msg_key]
        hass.config_entries.async_update_entry(coord.entry, options=new_opts)
        if coord.data is not None:
            coord.async_set_updated_data(coord.data)
        connection.send_result(msg["id"], {"ok": True, "schedules": coord.get_schedules_config()})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SHIELD_LOCKDOWN,
            vol.Optional("entry_id"): str,
            vol.Optional("reason", default="panel"): str,
            vol.Optional("rule_filter", default="tagged"): vol.In(["all", "tagged"]),
            vol.Optional("duration_minutes"): vol.Coerce(int),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_shield_lockdown(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        disabled = await coords[0][1].async_shield_lockdown(
            reason=str(msg.get("reason") or "panel"),
            rule_filter=str(msg.get("rule_filter") or "tagged"),
            duration_minutes=msg.get("duration_minutes"),
        )
        connection.send_result(msg["id"], {"ok": True, "disabled_rule_ids": disabled})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SHIELD_RELEASE,
            vol.Optional("entry_id"): str,
            vol.Optional("reason", default="panel"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_shield_release(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        reenabled = await coords[0][1].async_shield_release(
            reason=str(msg.get("reason") or "panel")
        )
        connection.send_result(msg["id"], {"ok": True, "reenabled_rule_ids": reenabled})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_NAT_RULE_ENABLED,
            vol.Optional("entry_id"): str,
            vol.Required("rule_id"): str,
            vol.Required("enabled"): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_nat_rule_enabled(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        await coords[0][1].async_set_nat_rule_enabled(
            str(msg["rule_id"]), bool(msg["enabled"])
        )
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_PAUSE_FAMILY_PROFILE,
            vol.Optional("entry_id"): str,
            vol.Required("profile_id"): str,
            vol.Required("minutes"): vol.Coerce(int),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_pause_family_profile(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            prof = await coords[0][1].async_pause_family_profile(
                str(msg["profile_id"]), int(msg["minutes"])
            )
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True, "profile": prof})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SCAN_HOST_PORTS,
            vol.Optional("entry_id"): str,
            vol.Required("ip"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_scan_host_ports(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        from .network_tools import async_scan_lan_ports

        try:
            ports = await async_scan_lan_ports(str(msg["ip"]))
        except ValueError as err:
            connection.send_error(msg["id"], "invalid_ip", str(err))
            return
        connection.send_result(msg["id"], {"ok": True, "ip": str(msg["ip"]), "open_ports": ports})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_EXPORT_NETWORK_CONFIG,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_export_network_config(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        connection.send_result(msg["id"], {"ok": True, "export": coords[0][1].build_network_export()})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_POE_CYCLE,
            vol.Optional("entry_id"): str,
            vol.Optional("device_mac", default=""): str,
            vol.Required("port_idx"): vol.Coerce(int),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_poe_cycle(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].driver.async_power_cycle_poe(
                str(msg.get("device_mac") or ""), int(msg["port_idx"])
            )
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_LOCATE_DEVICE,
            vol.Optional("entry_id"): str,
            vol.Optional("device_mac", default=""): str,
            vol.Optional("enabled", default=True): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_locate_device(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].driver.async_locate_device(
                str(msg.get("device_mac") or ""), bool(msg.get("enabled", True))
            )
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_GUEST_WIFI_PASSWORD,
            vol.Optional("entry_id"): str,
            vol.Required("password"): str,
            vol.Optional("duration_hours", default=0): vol.Coerce(int),
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_guest_wifi_password(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].driver.async_set_guest_wifi_password(
                str(msg["password"]), int(msg.get("duration_hours") or 0)
            )
            await coords[0][1].async_request_refresh()
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SAVE_ALERT_SETTINGS,
            vol.Optional("entry_id"): str,
            vol.Required("settings"): dict,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_save_alert_settings(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        saved = await coords[0][1].async_save_alert_settings(dict(msg["settings"]))
        connection.send_result(msg["id"], {"ok": True, "alert_settings": saved})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_RESET_OUTAGES,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_reset_outages(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        await coords[0][1].async_reset_outages()
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_FORGET_KNOWN_HOSTS,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_forget_known_hosts(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        await coords[0][1].async_forget_known_hosts()
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SET_PORT_ENABLED,
            vol.Optional("entry_id"): str,
            vol.Required("port_id"): str,
            vol.Required("enabled"): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_set_port_enabled(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        try:
            await coords[0][1].async_set_port_enabled(str(msg["port_id"]), bool(msg["enabled"]))
        except BoxDriverError as err:
            connection.send_error(msg["id"], "driver_error", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_SAVE_HW_SCHEDULE,
            vol.Optional("entry_id"): str,
            vol.Optional("id"): str,
            vol.Required("name"): str,
            vol.Optional("schedule_mode", default="single_weekly"): str,
            vol.Optional("targets", default=[]): list,
            vol.Optional("target_labels", default=[]): list,
            vol.Optional("target_type", default="wifi_primary"): str,
            vol.Optional("port_id", default=""): str,
            vol.Optional("port_label", default=""): str,
            vol.Optional("day_slots", default={}): dict,
            vol.Optional("days", default=[]): list,
            vol.Optional("off_time", default="23:00"): str,
            vol.Optional("on_time", default="07:00"): str,
            vol.Optional("enabled", default=True): bool,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_save_hw_schedule(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        saved = await coords[0][1].async_save_hw_schedule(
            {
                "id": msg.get("id") or "",
                "name": msg["name"],
                "schedule_mode": msg.get("schedule_mode") or "single_weekly",
                "targets": msg.get("targets") or [],
                "target_labels": msg.get("target_labels") or [],
                "target_type": msg.get("target_type") or "wifi_primary",
                "port_id": msg.get("port_id") or "",
                "port_label": msg.get("port_label") or "",
                "day_slots": msg.get("day_slots") or {},
                "days": msg.get("days") or [],
                "off_time": msg.get("off_time") or "23:00",
                "on_time": msg.get("on_time") or "07:00",
                "enabled": bool(msg.get("enabled", True)),
            }
        )
        connection.send_result(msg["id"], {"ok": True, "schedule": saved})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_DELETE_HW_SCHEDULE,
            vol.Optional("entry_id"): str,
            vol.Required("schedule_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_delete_hw_schedule(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        coords = _iter_coordinators(hass, msg.get("entry_id"))
        if not coords:
            connection.send_error(msg["id"], "not_found", "No configured ISP router found")
            return
        deleted = await coords[0][1].async_delete_hw_schedule(str(msg["schedule_id"]))
        connection.send_result(msg["id"], {"ok": True, "deleted": deleted})

    websocket_api.async_register_command(hass, ws_get_snapshot)
    websocket_api.async_register_command(hass, ws_get_card_data)
    websocket_api.async_register_command(hass, ws_set_wifi)
    websocket_api.async_register_command(hass, ws_set_led)
    websocket_api.async_register_command(hass, ws_reboot)
    websocket_api.async_register_command(hass, ws_refresh_now)
    websocket_api.async_register_command(hass, ws_player_command)
    websocket_api.async_register_command(hass, ws_reboot_repeater)
    websocket_api.async_register_command(hass, ws_wol)
    websocket_api.async_register_command(hass, ws_set_host_block)
    websocket_api.async_register_command(hass, ws_add_static_lease)
    websocket_api.async_register_command(hass, ws_run_speedtest)
    websocket_api.async_register_command(hass, ws_get_speedtest_servers)
    websocket_api.async_register_command(hass, ws_get_speedtest_status)
    websocket_api.async_register_command(hass, ws_ack_device)
    websocket_api.async_register_command(hass, ws_set_host_alias)
    websocket_api.async_register_command(hass, ws_add_nat_rule)
    websocket_api.async_register_command(hass, ws_delete_nat_rule)
    websocket_api.async_register_command(hass, ws_delete_static_lease)
    websocket_api.async_register_command(hass, ws_ring_phone)
    websocket_api.async_register_command(hass, ws_start_wps)
    websocket_api.async_register_command(hass, ws_clear_calls)
    websocket_api.async_register_command(hass, ws_set_mobile_data)
    websocket_api.async_register_command(hass, ws_send_sms)
    websocket_api.async_register_command(hass, ws_delete_sms)
    websocket_api.async_register_command(hass, ws_run_network_diag)
    websocket_api.async_register_command(hass, ws_save_family_profile)
    websocket_api.async_register_command(hass, ws_delete_family_profile)
    websocket_api.async_register_command(hass, ws_set_family_profile_block)
    websocket_api.async_register_command(hass, ws_save_schedules)
    websocket_api.async_register_command(hass, ws_shield_lockdown)
    websocket_api.async_register_command(hass, ws_shield_release)
    websocket_api.async_register_command(hass, ws_set_nat_rule_enabled)
    websocket_api.async_register_command(hass, ws_pause_family_profile)
    websocket_api.async_register_command(hass, ws_scan_host_ports)
    websocket_api.async_register_command(hass, ws_export_network_config)
    websocket_api.async_register_command(hass, ws_poe_cycle)
    websocket_api.async_register_command(hass, ws_locate_device)
    websocket_api.async_register_command(hass, ws_set_guest_wifi_password)
    websocket_api.async_register_command(hass, ws_save_alert_settings)
    websocket_api.async_register_command(hass, ws_reset_outages)
    websocket_api.async_register_command(hass, ws_forget_known_hosts)
    websocket_api.async_register_command(hass, ws_set_port_enabled)
    websocket_api.async_register_command(hass, ws_save_hw_schedule)
    websocket_api.async_register_command(hass, ws_delete_hw_schedule)
    domain_data["ws_registered"] = True


def _register_services(hass: HomeAssistant) -> None:
    """Register domain services once."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get("services_registered"):
        return

    async def handle_reboot(call: ServiceCall) -> None:
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.driver.async_reboot()

    async def handle_refresh(call: ServiceCall) -> None:
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_request_refresh()

    async def handle_guest_wifi(call: ServiceCall) -> None:
        enabled = bool(call.data.get("enabled", True))
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.driver.async_set_wifi(enabled=enabled, guest=True)
            await coord.async_request_refresh()

    async def handle_send_player_command(call: ServiceCall) -> None:
        player_id = str(call.data.get("player_id") or "")
        command: Any = str(call.data.get("command") or "")
        if not player_id or not command:
            return
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            snap = coord.data
            if snap is None:
                continue
            player = next((p for p in snap.players if p.id == player_id), None)
            if player is not None:
                await coord.driver.async_send_player_command(player, command)
                await coord.async_request_refresh()
                return

    async def handle_wake_on_lan(call: ServiceCall) -> None:
        mac = str(call.data.get("mac") or "")
        if not mac:
            return
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.driver.async_wake_on_lan(mac)
            return

    async def handle_set_host_block(call: ServiceCall) -> None:
        mac = str(call.data.get("mac") or "")
        blocked = bool(call.data.get("blocked", True))
        if not mac:
            return
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.driver.async_set_host_blocked(mac, blocked)
            await coord.async_request_refresh()
            return

    async def handle_run_speedtest(call: ServiceCall) -> None:
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_run_speedtest()

    async def handle_send_sms(call: ServiceCall) -> None:
        phone = str(call.data.get("phone_number") or call.data.get("phone") or "").strip()
        message = str(call.data.get("message") or "")
        if not phone or not message:
            return
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_send_sms(phone, message)
            return

    async def handle_ack_device(call: ServiceCall) -> None:
        mac = str(call.data.get("mac") or "ALL").strip()
        if not mac:
            return
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_ack_device(mac)

    async def handle_set_family_profile_block(call: ServiceCall) -> None:
        profile_id = str(call.data.get("profile_id") or "").strip()
        blocked = bool(call.data.get("blocked", True))
        if not profile_id:
            return
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_set_family_profile_block(profile_id, blocked)

    hass.services.async_register(DOMAIN, SERVICE_REBOOT, handle_reboot)
    hass.services.async_register(DOMAIN, SERVICE_REFRESH, handle_refresh)
    hass.services.async_register(DOMAIN, SERVICE_SET_GUEST_WIFI, handle_guest_wifi)
    hass.services.async_register(DOMAIN, SERVICE_SEND_PLAYER_COMMAND, handle_send_player_command)
    hass.services.async_register(DOMAIN, SERVICE_WAKE_ON_LAN, handle_wake_on_lan)
    hass.services.async_register(DOMAIN, SERVICE_SET_HOST_BLOCK, handle_set_host_block)
    hass.services.async_register(DOMAIN, SERVICE_RUN_SPEEDTEST, handle_run_speedtest)
    hass.services.async_register(DOMAIN, SERVICE_SEND_SMS, handle_send_sms)
    hass.services.async_register(DOMAIN, SERVICE_ACK_DEVICE, handle_ack_device)
    hass.services.async_register(
        DOMAIN, SERVICE_SET_FAMILY_PROFILE_BLOCK, handle_set_family_profile_block
    )

    async def handle_shield_lockdown(call: ServiceCall) -> None:
        reason = str(call.data.get("reason") or "service")
        rule_filter = str(call.data.get("rule_filter") or "tagged")
        duration = call.data.get("duration_minutes")
        dur_int = int(duration) if duration is not None else None
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_shield_lockdown(
                reason=reason, rule_filter=rule_filter, duration_minutes=dur_int
            )

    async def handle_shield_release(call: ServiceCall) -> None:
        reason = str(call.data.get("reason") or "service")
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_shield_release(reason=reason)

    async def handle_set_nat_rule_enabled(call: ServiceCall) -> None:
        rule_id = str(call.data.get("rule_id") or "")
        enabled = bool(call.data.get("enabled", True))
        if not rule_id:
            return
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_set_nat_rule_enabled(rule_id, enabled)

    async def handle_reset_outages(call: ServiceCall) -> None:
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_reset_outages()

    async def handle_forget_known_hosts(call: ServiceCall) -> None:
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_forget_known_hosts()

    hass.services.async_register(DOMAIN, SERVICE_SHIELD_LOCKDOWN, handle_shield_lockdown)
    hass.services.async_register(DOMAIN, SERVICE_SHIELD_RELEASE, handle_shield_release)
    hass.services.async_register(
        DOMAIN, SERVICE_SET_NAT_RULE_ENABLED, handle_set_nat_rule_enabled
    )
    hass.services.async_register(DOMAIN, "reset_outages", handle_reset_outages)
    hass.services.async_register(DOMAIN, "forget_known_hosts", handle_forget_known_hosts)
    domain_data["services_registered"] = True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload ConfigEntry when options (polling interval / tracked MACs) change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up DomoLink Box from a ConfigEntry."""
    hass.data.setdefault(DOMAIN, {})
    session = async_get_clientsession(hass, verify_ssl=False)
    merged_config = {**(entry.data or {}), **(entry.options or {})}
    driver = create_box_driver(session, merged_config)

    coordinator = DomoLinkBoxCoordinator(hass, entry, driver)
    await coordinator.async_config_entry_first_refresh()

    hass.data[DOMAIN][entry.entry_id] = coordinator
    await _async_register_frontend(hass, show_panel=coordinator.show_sidebar_panel)
    _register_websocket_commands(hass)
    _register_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a DomoLink Box ConfigEntry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coord = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if isinstance(coord, DomoLinkBoxCoordinator):
            await coord.driver.async_close()
    return unload_ok
