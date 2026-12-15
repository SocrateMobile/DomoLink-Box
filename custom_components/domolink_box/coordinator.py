"""DataUpdateCoordinator for DomoLink Box."""
from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ENABLE_SUBDEVICES,
    CONF_ENABLE_TRACKERS,
    CONF_HOST,
    CONF_MODEL_NAME,
    CONF_OPERATOR,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL,
    CONF_SHOW_SIDEBAR_PANEL,
    CONF_TRACKED_MACS,
    CONF_WIFI_SCHEDULE_ENABLED,
    CONF_WIFI_SCHEDULE_OFF_TIME,
    CONF_WIFI_SCHEDULE_ON_TIME,
    CONF_WIFI_SCHEDULE_TARGET,
    DEFAULT_ENABLE_SUBDEVICES,
    DEFAULT_ENABLE_TRACKERS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SHOW_SIDEBAR_PANEL,
    DEFAULT_WIFI_SCHEDULE_ENABLED,
    DEFAULT_WIFI_SCHEDULE_OFF_TIME,
    DEFAULT_WIFI_SCHEDULE_ON_TIME,
    DEFAULT_WIFI_SCHEDULE_TARGET,
    DOMAIN,
    EVENT_NEW_DEVICE,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    SUPPORTED_OPERATORS,
)
from .drivers import BaseBoxDriver, BoxAuthError, BoxDriverError
from .local_store import DomoLinkBoxLocalStore
from .models import BandwidthSample, BoxSnapshot, SpeedTestResult, SpeedTestServer, TvPlayer, WifiRepeater
from .network_audit import compute_network_audit
from .network_tools import (
    async_fetch_ookla_servers,
    async_probe_ping_and_dns,
    async_run_ookla_speedtest,
    is_ipv4_address,
)
from .wifi_scheduler import is_in_quiet_window

_LOGGER = logging.getLogger(__name__)


class DomoLinkBoxCoordinator(DataUpdateCoordinator[BoxSnapshot]):
    """Coordinator managing periodic local polling of an ISP router."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        driver: BaseBoxDriver,
    ) -> None:
        self.entry = entry
        self.driver = driver
        self.store = DomoLinkBoxLocalStore(hass, entry.entry_id)
        self._history: list[BandwidthSample] = []
        self._last_speedtest: SpeedTestResult | None = None
        self._speedtest_lock = asyncio.Lock()
        self.speedtest_progress: dict[str, Any] = {
            "running": False,
            "phase": "idle",
            "progress_pct": 0,
            "live_mbps": None,
            "live_latency_ms": None,
            "server": None,
        }
        self.speedtest_history: list[SpeedTestResult] = []
        self.speedtest_servers: list[SpeedTestServer] = []
        self._speedtest_servers_fetched_at: float = 0.0
        self._last_schedule_quiet: bool | None = None
        interval = self._compute_interval(entry)
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(seconds=interval),
        )

    @staticmethod
    def _compute_interval(entry: ConfigEntry) -> int:
        raw = (entry.options or {}).get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        try:
            val = int(raw)
        except (TypeError, ValueError):
            val = DEFAULT_SCAN_INTERVAL
        return max(MIN_SCAN_INTERVAL, min(MAX_SCAN_INTERVAL, val))

    def apply_options(self) -> None:
        """Apply updated scan_interval from ConfigEntry options."""
        self.update_interval = timedelta(seconds=self._compute_interval(self.entry))

    @property
    def operator(self) -> str:
        """Return configured ISP operator slug."""
        return str(self.entry.data.get(CONF_OPERATOR) or self.driver.operator)

    @property
    def unique_box_id(self) -> str:
        """Stable unique prefix for entities of this router."""
        serial = str(self.entry.data.get(CONF_SERIAL) or "")
        if not serial and self.data:
            serial = self.data.device.serial_or_uid
        return serial or self.entry.entry_id

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for this ISP box."""
        snap = self.data
        op_label = SUPPORTED_OPERATORS.get(self.operator, "ISP Router")
        model = (
            snap.device.model_name
            if snap
            else str(self.entry.data.get(CONF_MODEL_NAME) or op_label)
        )
        sw_version = snap.device.firmware_version if snap else None
        host = str(self.entry.data.get(CONF_HOST) or "")
        scheme = "https" if self.driver.use_https else "http"
        cfg_url = f"{scheme}://{host}" if host else None

        return DeviceInfo(
            identifiers={(DOMAIN, self.unique_box_id)},
            name=model,
            manufacturer=op_label,
            model=model,
            sw_version=sw_version or None,
            configuration_url=cfg_url,
        )

    @property
    def trackers_enabled(self) -> bool:
        """Return True if LAN device_tracker creation is enabled in options."""
        return bool((self.entry.options or {}).get(CONF_ENABLE_TRACKERS, DEFAULT_ENABLE_TRACKERS))

    @property
    def subdevices_enabled(self) -> bool:
        """Return True if Wi-Fi repeater & TV player sub-devices are enabled."""
        return bool((self.entry.options or {}).get(CONF_ENABLE_SUBDEVICES, DEFAULT_ENABLE_SUBDEVICES))

    @property
    def show_sidebar_panel(self) -> bool:
        """Return True if the sidebar panel should be displayed."""
        return bool((self.entry.options or {}).get(CONF_SHOW_SIDEBAR_PANEL, DEFAULT_SHOW_SIDEBAR_PANEL))

    async def async_set_sidebar_panel(self, enabled: bool) -> None:
        """Toggle sidebar panel visibility and persist it in ConfigEntry options."""
        from . import async_sync_sidebar_panel

        new_opts = {**(self.entry.options or {}), CONF_SHOW_SIDEBAR_PANEL: bool(enabled)}
        self.hass.config_entries.async_update_entry(self.entry, options=new_opts)
        await async_sync_sidebar_panel(self.hass, bool(enabled))
        self.async_set_updated_data(self.data)

    def repeater_device_info(self, repeater: WifiRepeater) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for a discovered Wi-Fi repeater."""
        op_label = SUPPORTED_OPERATORS.get(self.operator, "ISP Router")
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.unique_box_id}_rep_{repeater.id}")},
            via_device=(DOMAIN, self.unique_box_id),
            name=repeater.name,
            manufacturer=op_label,
            model=repeater.model,
            sw_version=repeater.firmware_version or None,
        )

    def player_device_info(self, player: TvPlayer) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for a discovered TV player/decoder."""
        op_label = SUPPORTED_OPERATORS.get(self.operator, "ISP Router")
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.unique_box_id}_stb_{player.id}")},
            via_device=(DOMAIN, self.unique_box_id),
            name=player.name,
            manufacturer=op_label,
            model=player.model,
        )

    @property
    def tracked_macs(self) -> set[str]:
        """Return upper-case MAC addresses explicitly selected for tracking."""
        raw: Any = (self.entry.options or {}).get(CONF_TRACKED_MACS) or []
        if isinstance(raw, list):
            return {str(m).strip().upper() for m in raw if str(m).strip()}
        return set()

    async def async_get_speedtest_servers(self, refresh: bool = False) -> list[SpeedTestServer]:
        """Return cached or freshly fetched ISP-aware Ookla speedtest servers."""
        if (
            not refresh
            and self.speedtest_servers
            and (time.monotonic() - self._speedtest_servers_fetched_at) < 600.0
        ):
            return list(self.speedtest_servers)
        speedtest_operator = (
            self.data.cellular.operator_name
            if self.data and self.data.cellular and self.data.cellular.operator_name
            else self.operator
        )
        servers = await async_fetch_ookla_servers(
            self.driver._session, operator=speedtest_operator
        )
        self.speedtest_servers = servers
        self._speedtest_servers_fetched_at = time.monotonic()
        return list(self.speedtest_servers)

    async def async_run_speedtest(self, server_id: str | None = None) -> SpeedTestResult:
        """Run on-demand Ookla-style multi-stream speedtest, guarded against concurrency."""
        async with self._speedtest_lock:
            selected: SpeedTestServer | None = None
            if server_id:
                sid = str(server_id).strip()
                selected = next((s for s in self.speedtest_servers if s.id == sid), None)
                if selected is None:
                    servers = await self.async_get_speedtest_servers(refresh=False)
                    selected = next((s for s in servers if s.id == sid), None)

            server_dict = asdict(selected) if selected is not None else None
            live_dl: float | None = None
            live_ul: float | None = None
            live_ping: float | None = None
            self.speedtest_progress = {
                "running": True,
                "phase": "server_select",
                "progress_pct": 0,
                "live_mbps": None,
                "live_latency_ms": None,
                "download_mbps": None,
                "upload_mbps": None,
                "ping_ms": None,
                "server": server_dict,
            }

            def _on_progress(
                phase: str,
                progress_pct: int,
                live_mbps: float | None,
                live_latency_ms: float | None,
            ) -> None:
                nonlocal live_dl, live_ul, live_ping
                if phase == "ping" and live_latency_ms is not None:
                    live_ping = live_latency_ms
                elif phase == "download" and live_mbps is not None:
                    live_dl = live_mbps
                elif phase == "upload" and live_mbps is not None:
                    live_ul = live_mbps
                self.speedtest_progress = {
                    "running": True,
                    "phase": phase,
                    "progress_pct": progress_pct,
                    "live_mbps": live_mbps,
                    "live_latency_ms": live_latency_ms,
                    "download_mbps": live_dl,
                    "upload_mbps": live_ul,
                    "ping_ms": live_ping,
                    "server": self.speedtest_progress.get("server"),
                }

            res: SpeedTestResult | None = None
            try:
                speedtest_operator = (
                    self.data.cellular.operator_name
                    if self.data and self.data.cellular and self.data.cellular.operator_name
                    else self.operator
                )
                res = await async_run_ookla_speedtest(
                    self.driver._session,
                    server=selected,
                    operator=speedtest_operator,
                    progress_cb=_on_progress,
                )
                self._last_speedtest = res
                self.speedtest_history.append(res)
                if len(self.speedtest_history) > 15:
                    self.speedtest_history = self.speedtest_history[-15:]
                if self.data is not None:
                    self.data.last_speedtest = res
                    self.async_set_updated_data(self.data)
                return res
            finally:
                self.speedtest_progress = {
                    "running": False,
                    "phase": "done" if res is not None else "error",
                    "progress_pct": 100 if res is not None else self.speedtest_progress.get("progress_pct", 0),
                    "live_mbps": res.download_mbps if res is not None else None,
                    "live_latency_ms": res.latency_ms if res is not None else None,
                    "download_mbps": res.download_mbps if res is not None else live_dl,
                    "upload_mbps": res.upload_mbps if res is not None else live_ul,
                    "ping_ms": res.latency_ms if res is not None else live_ping,
                    "server": (
                        {
                            "id": res.server_id,
                            "name": res.server_name,
                            "sponsor": res.server_sponsor,
                            "distance_km": res.server_distance_km,
                        }
                        if res is not None and res.server_id
                        else server_dict
                    ),
                }

    def get_admin_snapshot(self) -> dict[str, Any] | None:
        """Build full admin snapshot dict including speedtest state and history."""
        if self.data is None:
            return None
        return {
            "entry_id": self.entry.entry_id,
            **self.data.to_admin_dict(),
            "speedtest_progress": dict(self.speedtest_progress),
            "speedtest_history": [asdict(r) for r in self.speedtest_history],
            "speedtest_servers": [asdict(s) for s in self.speedtest_servers],
        }

    async def _evaluate_wifi_schedule(self, snap: BoxSnapshot) -> None:
        """Apply Wi-Fi Night/Eco schedule transitions without repeated API calls."""
        opts = self.entry.options or {}
        if not bool(opts.get(CONF_WIFI_SCHEDULE_ENABLED, DEFAULT_WIFI_SCHEDULE_ENABLED)):
            self._last_schedule_quiet = None
            return
        target = str(opts.get(CONF_WIFI_SCHEDULE_TARGET, DEFAULT_WIFI_SCHEDULE_TARGET))
        off_t = str(opts.get(CONF_WIFI_SCHEDULE_OFF_TIME, DEFAULT_WIFI_SCHEDULE_OFF_TIME))
        on_t = str(opts.get(CONF_WIFI_SCHEDULE_ON_TIME, DEFAULT_WIFI_SCHEDULE_ON_TIME))
        now_hhmm = datetime.now().strftime("%H:%M")
        in_quiet = is_in_quiet_window(now_hhmm, off_t, on_t)
        if self._last_schedule_quiet is None:
            self._last_schedule_quiet = in_quiet
            return
        if in_quiet != self._last_schedule_quiet:
            self._last_schedule_quiet = in_quiet
            guest = target != "primary"
            try:
                await self.driver.async_set_wifi(enabled=not in_quiet, guest=guest)
            except Exception as err:
                _LOGGER.debug("Wi-Fi scheduler transition failed: %s", err)

    async def _async_update_data(self) -> BoxSnapshot:
        """Fetch latest router state from local driver."""
        try:
            snap = await self.driver.async_fetch_snapshot()
        except BoxAuthError as err:
            raise ConfigEntryAuthFailed(f"Authentication failed on {self.operator}: {err}") from err
        except BoxDriverError as err:
            raise UpdateFailed(f"Communication error with {self.operator}: {err}") from err
        except Exception as err:
            raise UpdateFailed(f"Unexpected error polling {self.operator}: {err}") from err

        if not snap.device.lan_ip or not is_ipv4_address(snap.device.lan_ip):
            cfg_host = str(self.entry.data.get(CONF_HOST) or "").strip()
            if is_ipv4_address(cfg_host):
                snap.device.lan_ip = cfg_host

        if snap.wan.connected:
            if snap.wan.ping_ms is None or snap.wan.dns_ok is None:
                try:
                    probed_ping, probed_dns = await async_probe_ping_and_dns()
                    if snap.wan.ping_ms is None:
                        snap.wan.ping_ms = probed_ping
                    if snap.wan.dns_ok is None:
                        snap.wan.dns_ok = probed_dns
                except Exception:
                    pass
        else:
            snap.wan.ping_ms = None
            if snap.wan.dns_ok is None:
                snap.wan.dns_ok = False

        self._history.append(
            BandwidthSample(
                ts_iso=snap.last_update_utc,
                down_kbps=snap.wan.rate_down_kbps,
                up_kbps=snap.wan.rate_up_kbps,
                ping_ms=snap.wan.ping_ms,
            )
        )
        if len(self._history) > 240:
            self._history = self._history[-240:]
        snap.history = list(self._history)
        snap.last_speedtest = self._last_speedtest

        newly_detected = await self.store.async_process_hosts([h.mac for h in snap.hosts if h.mac])
        host_by_mac = {h.mac: h for h in snap.hosts if h.mac}
        bus = getattr(self.hass, "bus", None)
        for new_mac in newly_detected:
            h_obj = host_by_mac.get(new_mac)
            if bus is not None and h_obj is not None:
                bus.async_fire(
                    EVENT_NEW_DEVICE,
                    {
                        "entry_id": self.entry.entry_id,
                        "operator": self.operator,
                        "hostname": h_obj.hostname,
                        "mac": h_obj.mac,
                        "ipv4": h_obj.ipv4,
                        "connection_type": h_obj.connection_type,
                    },
                )

        for h in snap.hosts:
            h.is_new_unknown = self.store.is_unacknowledged(h.mac)
            alias = self.store.get_alias(h.mac)
            if alias:
                if alias.get("name"):
                    h.hostname = alias["name"]
                if alias.get("tag"):
                    h.custom_tag = alias["tag"]

        # Propagate host aliases to Wi-Fi repeaters, TV players, and parent_node_name
        host_by_norm_id = {
            h.mac.replace(":", "").lower(): h for h in snap.hosts if h.mac
        }
        host_by_ip = {h.ipv4: h for h in snap.hosts if h.ipv4}
        for r in snap.repeaters:
            rep_alias = self.store.get_alias(r.mac) if r.mac else None
            if not rep_alias and r.id:
                matched_h = host_by_norm_id.get(r.id.replace(":", "").lower())
                if matched_h is not None:
                    rep_alias = self.store.get_alias(matched_h.mac)
            if not rep_alias and r.ipv4:
                matched_h = host_by_ip.get(r.ipv4)
                if matched_h is not None:
                    rep_alias = self.store.get_alias(matched_h.mac)
            if rep_alias and rep_alias.get("name"):
                r.name = rep_alias["name"]

        for p in snap.players:
            pl_alias = self.store.get_alias(p.mac) if p.mac else None
            if not pl_alias and p.ipv4:
                matched_h = host_by_ip.get(p.ipv4)
                if matched_h is not None:
                    pl_alias = self.store.get_alias(matched_h.mac)
            if pl_alias and pl_alias.get("name"):
                p.name = pl_alias["name"]

        rep_name_by_id = {r.id: r.name for r in snap.repeaters if r.id and r.name}
        for h in snap.hosts:
            if h.parent_node_id and h.parent_node_id in rep_name_by_id:
                h.parent_node_name = rep_name_by_id[h.parent_node_id]

        snap.audit_score, snap.audit_issues = compute_network_audit(snap)
        await self._evaluate_wifi_schedule(snap)
        return snap

    async def async_ack_device(self, mac: str) -> None:
        """Mark one or all newly discovered MACs as known."""
        await self.store.async_acknowledge(mac)
        if self.data is not None:
            for h in self.data.hosts:
                h.is_new_unknown = self.store.is_unacknowledged(h.mac)
            self.data.audit_score, self.data.audit_issues = compute_network_audit(self.data)
            self.async_set_updated_data(self.data)

    async def async_set_host_alias(self, mac: str, name: str, tag: str) -> None:
        """Save local alias/tag and attempt native router rename if supported."""
        await self.store.async_set_alias(mac, name, tag)
        if name.strip() and self.data and self.data.capabilities.supports_host_rename_native:
            try:
                await self.driver.async_rename_host(mac, name.strip())
            except BoxDriverError as err:
                _LOGGER.debug("Native router rename fallback to local alias: %s", err)
        await self.async_request_refresh()

    async def async_set_mobile_data(self, enabled: bool) -> None:
        """Enable or disable cellular mobile data on the router."""
        await self.driver.async_set_mobile_data(enabled)
        await self.async_request_refresh()

    async def async_send_sms(self, phone: str, message: str) -> None:
        """Send an SMS via the router SIM card and refresh state."""
        await self.driver.async_send_sms(phone, message)
        await self.async_request_refresh()

    async def async_delete_sms(self, sms_id: str) -> None:
        """Delete an SMS from router memory and refresh state."""
        await self.driver.async_delete_sms(sms_id)
        await self.async_request_refresh()
