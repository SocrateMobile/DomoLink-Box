"""DataUpdateCoordinator for DomoLink Box."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, fields
from datetime import datetime, timedelta, timezone
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ENABLE_FIRMWARE_UPDATE_CHECK,
    CONF_ENABLE_SUBDEVICES,
    CONF_ENABLE_TRACKERS,
    CONF_HOST,
    CONF_MODEL_NAME,
    CONF_OPERATOR,
    CONF_REBOOT_SCHEDULE_DAY,
    CONF_REBOOT_SCHEDULE_ENABLED,
    CONF_REBOOT_SCHEDULE_TIME,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL,
    CONF_SHOW_SIDEBAR_PANEL,
    CONF_SPEEDTEST_ALERT_MIN_DL_MBPS,
    CONF_SPEEDTEST_SCHEDULE_ENABLED,
    CONF_SPEEDTEST_SCHEDULE_TIME,
    CONF_TRACKED_MACS,
    CONF_WIFI_SCHEDULE_ENABLED,
    CONF_WIFI_SCHEDULE_OFF_TIME,
    CONF_WIFI_SCHEDULE_ON_TIME,
    CONF_WIFI_SCHEDULE_TARGET,
    DEFAULT_ENABLE_FIRMWARE_UPDATE_CHECK,
    DEFAULT_ENABLE_SUBDEVICES,
    DEFAULT_ENABLE_TRACKERS,
    DEFAULT_REBOOT_SCHEDULE_DAY,
    DEFAULT_REBOOT_SCHEDULE_ENABLED,
    DEFAULT_REBOOT_SCHEDULE_TIME,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SHOW_SIDEBAR_PANEL,
    DEFAULT_SPEEDTEST_ALERT_MIN_DL_MBPS,
    DEFAULT_SPEEDTEST_SCHEDULE_ENABLED,
    DEFAULT_SPEEDTEST_SCHEDULE_TIME,
    DEFAULT_WIFI_SCHEDULE_ENABLED,
    DEFAULT_WIFI_SCHEDULE_OFF_TIME,
    DEFAULT_WIFI_SCHEDULE_ON_TIME,
    DEFAULT_WIFI_SCHEDULE_TARGET,
    DOMAIN,
    EVENT_IP_CHANGED,
    EVENT_MISSED_CALL,
    EVENT_NEW_DEVICE,
    EVENT_OVERHEAT,
    EVENT_SHIELD_STATE,
    EVENT_SIM_QUOTA_WARNING,
    EVENT_SPEEDTEST_DEGRADED,
    EVENT_WAN_FAILOVER,
    EVENT_WAN_OUTAGE,
    EVENT_WAN_RESTORED,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    SUPPORTED_OPERATORS,
)
from .drivers import BaseBoxDriver, BoxAuthError, BoxDriverError
from .local_store import DomoLinkBoxLocalStore
from .models import (
    BandwidthSample,
    BoxSnapshot,
    SpeedTestResult,
    SpeedTestServer,
    TvPlayer,
    WanEvent,
    WanUptimeSummary,
    WifiRepeater,
)
from .network_audit import compute_network_audit
from .firmware_checker import (
    apply_local_peer_firmware_checks,
    async_check_optional_operator_firmware,
)
from .network_tools import (
    async_fetch_ookla_servers,
    async_probe_ping_and_dns,
    async_run_ookla_speedtest,
    classify_wan_ipv4,
    compute_wifi_channel_advice,
    extract_ipv6_prefix,
    is_arcep_spam_number,
    is_ipv4_address,
)
from .wifi_scheduler import is_in_quiet_window, is_rule_in_quiet_window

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
        self._last_profile_quiet: dict[str, bool] = {}
        self._last_hw_target_quiet: dict[str, bool] = {}
        self._store_hydrated: bool = False
        self._last_scheduled_speedtest_date: str | None = None
        self._last_scheduled_reboot_date: str | None = None
        self._shield_release_unsub: Any = None
        self._prev_wan_connected: bool | None = None
        self._outage_started_at: float | None = None
        self._prev_wan_ipv4: str | None = None
        self._prev_uptime_seconds: int | None = None
        self._sim_quota_warned: bool = False
        self._overheat_alerted: bool = False
        self._last_watchdog_reboot_ts: float = 0.0
        self._prev_missed_calls: int | None = None
        self._consecutive_errors: int = 0
        self._fw_check_cache: dict[str, Any] = {}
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

    @property
    def firmware_update_check_enabled(self) -> bool:
        """Return True if optional online ISP firmware update check is enabled."""
        return bool(
            (self.entry.options or {}).get(
                CONF_ENABLE_FIRMWARE_UPDATE_CHECK,
                DEFAULT_ENABLE_FIRMWARE_UPDATE_CHECK,
            )
        )

    async def async_set_sidebar_panel(self, enabled: bool) -> None:
        """Toggle sidebar panel visibility and persist it in ConfigEntry options."""
        from . import async_sync_sidebar_panel

        new_opts = {**(self.entry.options or {}), CONF_SHOW_SIDEBAR_PANEL: bool(enabled)}
        self.hass.config_entries.async_update_entry(self.entry, options=new_opts)
        await async_sync_sidebar_panel(self.hass, bool(enabled))
        self.async_set_updated_data(self.data)

    def _resolve_parent_device_id(self) -> str | None:
        """Resolve Home Assistant device registry ID for the parent box (HA 2026.8+ via_device_id)."""
        try:
            if hasattr(dr, "async_get_device_id_by_identifier"):
                return dr.async_get_device_id_by_identifier(
                    self.hass,
                    identifier=(DOMAIN, self.unique_box_id),
                    config_entry_id=self.entry.entry_id,
                )
            dev_reg = dr.async_get(self.hass)
            parent = dev_reg.async_get_device(identifiers={(DOMAIN, self.unique_box_id)})
            return parent.id if parent is not None else None
        except Exception:
            return None

    def _via_parent_kwargs(self) -> dict[str, Any]:
        """Return via_device_id when supported by HA Core, falling back to via_device on older HA."""
        annotations = getattr(DeviceInfo, "__annotations__", {})
        if "via_device_id" in annotations:
            parent_id = self._resolve_parent_device_id()
            if parent_id:
                return {"via_device_id": parent_id}
            return {}
        return {"via_device": (DOMAIN, self.unique_box_id)}

    def repeater_device_info(self, repeater: WifiRepeater) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for a discovered Wi-Fi repeater."""
        op_label = SUPPORTED_OPERATORS.get(self.operator, "ISP Router")
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.unique_box_id}_rep_{repeater.id}")},
            name=repeater.name,
            manufacturer=op_label,
            model=repeater.model,
            sw_version=repeater.firmware_version or None,
            **self._via_parent_kwargs(),
        )

    def player_device_info(self, player: TvPlayer) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for a discovered TV player/decoder."""
        op_label = SUPPORTED_OPERATORS.get(self.operator, "ISP Router")
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.unique_box_id}_stb_{player.id}")},
            name=player.name,
            manufacturer=op_label,
            model=player.model,
            **self._via_parent_kwargs(),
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
        public_session = async_get_clientsession(self.hass)
        servers = await async_fetch_ookla_servers(
            public_session, operator=speedtest_operator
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
                public_session = async_get_clientsession(self.hass)
                res = await async_run_ookla_speedtest(
                    public_session,
                    server=selected,
                    operator=speedtest_operator,
                    progress_cb=_on_progress,
                )
                self._last_speedtest = res
                self.speedtest_history.append(res)
                if len(self.speedtest_history) > 120:
                    self.speedtest_history = self.speedtest_history[-120:]
                await self.store.async_append_speedtest(asdict(res))
                min_dl = float(
                    (self.entry.options or {}).get(
                        CONF_SPEEDTEST_ALERT_MIN_DL_MBPS,
                        DEFAULT_SPEEDTEST_ALERT_MIN_DL_MBPS,
                    )
                    or 0.0
                )
                if (
                    min_dl > 0.0
                    and res.download_mbps is not None
                    and res.download_mbps < min_dl
                ):
                    bus = getattr(self.hass, "bus", None)
                    if bus is not None:
                        bus.async_fire(
                            EVENT_SPEEDTEST_DEGRADED,
                            {
                                "entry_id": self.entry.entry_id,
                                "operator": self.operator,
                                "download_mbps": res.download_mbps,
                                "min_dl_mbps": min_dl,
                                "upload_mbps": res.upload_mbps,
                                "latency_ms": res.latency_ms,
                                "server_name": res.server_name,
                                "ts_iso": res.ts_iso,
                            },
                        )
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

    def get_schedules_config(self) -> dict[str, Any]:
        """Return current Speedtest, Wi-Fi, and Reboot schedule settings."""
        opts = self.entry.options or {}
        return {
            "speedtest_enabled": bool(
                opts.get(CONF_SPEEDTEST_SCHEDULE_ENABLED, DEFAULT_SPEEDTEST_SCHEDULE_ENABLED)
            ),
            "speedtest_time": str(
                opts.get(CONF_SPEEDTEST_SCHEDULE_TIME, DEFAULT_SPEEDTEST_SCHEDULE_TIME)
            ),
            "wifi_enabled": bool(
                opts.get(CONF_WIFI_SCHEDULE_ENABLED, DEFAULT_WIFI_SCHEDULE_ENABLED)
            ),
            "wifi_target": str(
                opts.get(CONF_WIFI_SCHEDULE_TARGET, DEFAULT_WIFI_SCHEDULE_TARGET)
            ),
            "wifi_off_time": str(
                opts.get(CONF_WIFI_SCHEDULE_OFF_TIME, DEFAULT_WIFI_SCHEDULE_OFF_TIME)
            ),
            "wifi_on_time": str(
                opts.get(CONF_WIFI_SCHEDULE_ON_TIME, DEFAULT_WIFI_SCHEDULE_ON_TIME)
            ),
            "reboot_enabled": bool(
                opts.get(CONF_REBOOT_SCHEDULE_ENABLED, DEFAULT_REBOOT_SCHEDULE_ENABLED)
            ),
            "reboot_day": str(
                opts.get(CONF_REBOOT_SCHEDULE_DAY, DEFAULT_REBOOT_SCHEDULE_DAY)
            ),
            "reboot_time": str(
                opts.get(CONF_REBOOT_SCHEDULE_TIME, DEFAULT_REBOOT_SCHEDULE_TIME)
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
            "family_profiles": self.store.get_family_profiles(),
            "schedules": self.get_schedules_config(),
            "shield": self.store.get_shield_snapshot(),
            "firmware_update_check_enabled": self.firmware_update_check_enabled,
        }

    async def _hydrate_from_store(self) -> None:
        """Load persisted speedtest history and driver state from local store once."""
        await self.store.async_load()
        if self._store_hydrated:
            return
        self._store_hydrated = True
        if hasattr(self.driver, "attach_guest_key_store"):
            self.driver.attach_guest_key_store(
                self.store.get_freebox_guest_key_ids(),
                self.store.async_set_freebox_guest_key_ids,
            )
        valid_fields = {f.name for f in fields(SpeedTestResult)}
        loaded_history: list[SpeedTestResult] = []
        for item in self.store.get_speedtest_history():
            filtered = {k: v for k, v in item.items() if k in valid_fields}
            if "ts_iso" in filtered:
                try:
                    loaded_history.append(SpeedTestResult(**filtered))
                except TypeError:
                    continue
        if loaded_history:
            self.speedtest_history = loaded_history[-120:]
            if self._last_speedtest is None:
                self._last_speedtest = self.speedtest_history[-1]
        shield_snap = self.store.get_shield_snapshot()
        if shield_snap.get("locked") and shield_snap.get("until") and self._shield_release_unsub is None:
            try:
                until_dt = datetime.fromisoformat(str(shield_snap["until"]))
                if until_dt.tzinfo is None:
                    until_dt = until_dt.replace(tzinfo=timezone.utc)
                rem_s = (until_dt - datetime.now(timezone.utc)).total_seconds()
                if rem_s <= 0:
                    if hasattr(self.hass, "async_create_task"):
                        self.hass.async_create_task(self.async_shield_release(reason="timer_expired"))
                else:
                    self._schedule_shield_release(rem_s)
            except ValueError:
                pass

    async def _async_run_scheduled_reboot(self) -> None:
        """Execute scheduled router reboot safely."""
        try:
            await self.driver.async_reboot()
        except Exception as err:
            _LOGGER.warning("Scheduled reboot failed on %s: %s", self.operator, err)

    async def _evaluate_reboot_schedule(self, snap: BoxSnapshot) -> None:
        """Trigger scheduled router reboot if configured and due."""
        opts = self.entry.options or {}
        if not bool(
            opts.get(CONF_REBOOT_SCHEDULE_ENABLED, DEFAULT_REBOOT_SCHEDULE_ENABLED)
        ):
            return
        day_pref = str(
            opts.get(CONF_REBOOT_SCHEDULE_DAY, DEFAULT_REBOOT_SCHEDULE_DAY)
        ).strip().lower()
        sched_time = str(
            opts.get(CONF_REBOOT_SCHEDULE_TIME, DEFAULT_REBOOT_SCHEDULE_TIME)
        ).strip()
        try:
            hh_s, mm_s = sched_time.split(":", 1)
            sched_min = int(hh_s) * 60 + int(mm_s)
        except (ValueError, AttributeError):
            return
        now = datetime.now()
        day_map = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
        if day_pref != "daily" and day_map.get(day_pref) != now.weekday():
            return
        today_str = now.strftime("%Y-%m-%d")
        now_min = now.hour * 60 + now.minute
        if self._last_scheduled_reboot_date != today_str and 0 <= (now_min - sched_min) < 10:
            self._last_scheduled_reboot_date = today_str
            if hasattr(self.hass, "async_create_task"):
                self.hass.async_create_task(self._async_run_scheduled_reboot())

    async def _evaluate_speedtest_schedule(self) -> None:
        """Trigger daily scheduled speedtest if configured and due."""
        opts = self.entry.options or {}
        if not bool(
            opts.get(CONF_SPEEDTEST_SCHEDULE_ENABLED, DEFAULT_SPEEDTEST_SCHEDULE_ENABLED)
        ):
            return
        sched_time = str(
            opts.get(CONF_SPEEDTEST_SCHEDULE_TIME, DEFAULT_SPEEDTEST_SCHEDULE_TIME)
        ).strip()
        try:
            hh_s, mm_s = sched_time.split(":", 1)
            sched_min = int(hh_s) * 60 + int(mm_s)
        except (ValueError, AttributeError):
            return
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        now_min = now.hour * 60 + now.minute
        if (
            self._last_scheduled_speedtest_date != today_str
            and 0 <= (now_min - sched_min) < 10
            and not self._speedtest_lock.locked()
        ):
            self._last_scheduled_speedtest_date = today_str
            if hasattr(self.hass, "async_create_task"):
                self.hass.async_create_task(self.async_run_speedtest())

    async def _evaluate_wifi_schedule(self, snap: BoxSnapshot) -> None:
        """Apply Wi-Fi Night/Eco and family profile schedule transitions."""
        opts = self.entry.options or {}
        now_hhmm = datetime.now().strftime("%H:%M")

        if not bool(opts.get(CONF_WIFI_SCHEDULE_ENABLED, DEFAULT_WIFI_SCHEDULE_ENABLED)):
            self._last_schedule_quiet = None
        else:
            target = str(opts.get(CONF_WIFI_SCHEDULE_TARGET, DEFAULT_WIFI_SCHEDULE_TARGET))
            off_t = str(opts.get(CONF_WIFI_SCHEDULE_OFF_TIME, DEFAULT_WIFI_SCHEDULE_OFF_TIME))
            on_t = str(opts.get(CONF_WIFI_SCHEDULE_ON_TIME, DEFAULT_WIFI_SCHEDULE_ON_TIME))
            in_quiet = is_in_quiet_window(now_hhmm, off_t, on_t)
            if self._last_schedule_quiet is None:
                self._last_schedule_quiet = in_quiet
            elif in_quiet != self._last_schedule_quiet:
                self._last_schedule_quiet = in_quiet
                guest = target != "primary"
                try:
                    await self.driver.async_set_wifi(enabled=not in_quiet, guest=guest)
                except Exception as err:
                    _LOGGER.debug("Wi-Fi scheduler transition failed: %s", err)

        # Evaluate rich multi-target, multi-slot weekday Wi-Fi & RJ45/SFP+ schedule rules
        now_dt = datetime.now()
        target_states: dict[str, bool] = {}
        toggleable_rj45 = [
            p.id for p in snap.physical_ports if p.can_toggle and p.port_type == "rj45"
        ]
        toggleable_sfp = [
            p.id for p in snap.physical_ports if p.can_toggle and "sfp" in (p.port_type or "").lower()
        ]
        toggleable_all_ports = [p.id for p in snap.physical_ports if p.can_toggle]

        def _expand_targets(rule_obj: dict[str, Any]) -> list[str]:
            raw_t = rule_obj.get("targets")
            if not isinstance(raw_t, list) or not raw_t:
                tt = str(rule_obj.get("target_type") or "")
                raw_t = [f"port:{rule_obj['port_id']}"] if (tt == "port" and rule_obj.get("port_id")) else [tt]
            expanded: list[str] = []
            for t in raw_t:
                ts = str(t or "").strip()
                if ts == "all":
                    expanded.append("wifi_primary")
                    if snap.capabilities.supports_guest_wifi:
                        expanded.append("wifi_guest")
                    expanded.extend(f"port:{pid}" for pid in toggleable_all_ports)
                elif ts == "wifi_all":
                    expanded.append("wifi_primary")
                    if snap.capabilities.supports_guest_wifi:
                        expanded.append("wifi_guest")
                elif ts in ("wifi_primary", "wifi_guest"):
                    expanded.append(ts)
                elif ts == "rj_all":
                    expanded.extend(f"port:{pid}" for pid in toggleable_rj45)
                elif ts == "sfp_all":
                    expanded.extend(f"port:{pid}" for pid in toggleable_sfp)
                elif ts.startswith("port:") and len(ts) > 5:
                    expanded.append(ts)
            return list(dict.fromkeys(expanded))

        for rule in self.store.get_hw_schedules():
            if not rule.get("enabled", True):
                continue
            in_q = is_rule_in_quiet_window(rule, now_dt)
            for tkey in _expand_targets(rule):
                target_states[tkey] = target_states.get(tkey, False) or in_q

        for tkey, in_quiet in target_states.items():
            if tkey not in self._last_hw_target_quiet:
                self._last_hw_target_quiet[tkey] = in_quiet
                continue
            if in_quiet != self._last_hw_target_quiet[tkey]:
                self._last_hw_target_quiet[tkey] = in_quiet
                try:
                    if tkey == "wifi_primary":
                        await self.driver.async_set_wifi(enabled=not in_quiet, guest=False)
                    elif tkey == "wifi_guest":
                        await self.driver.async_set_wifi(enabled=not in_quiet, guest=True)
                    elif tkey.startswith("port:"):
                        await self.driver.async_set_port_enabled(tkey[5:], enabled=not in_quiet)
                except Exception as err:
                    _LOGGER.debug("Hardware schedule transition failed for %s: %s", tkey, err)

        for prof in self.store.get_family_profiles():
            pid = str(prof.get("id") or "")
            if not pid:
                continue
            # Auto-release expired temporary pause
            pause_iso = prof.get("pause_until_iso")
            if pause_iso:
                try:
                    p_dt = datetime.fromisoformat(str(pause_iso))
                    if p_dt.tzinfo is None:
                        p_dt = p_dt.replace(tzinfo=timezone.utc)
                    if datetime.now(timezone.utc) >= p_dt:
                        await self.store.async_set_family_profile_pause(pid, None, False)
                        try:
                            await self.async_set_family_profile_block(pid, False)
                        except Exception as err:
                            _LOGGER.debug("Family profile pause release failed: %s", err)
                        continue
                except ValueError:
                    pass
            if not prof.get("schedule_enabled"):
                self._last_profile_quiet.pop(pid, None)
                continue
            is_weekend = datetime.now().weekday() >= 5
            off_t = str(
                (prof.get("weekend_off_time") if is_weekend and prof.get("weekend_off_time") else None)
                or prof.get("off_time")
                or "22:00"
            )
            on_t = str(
                (prof.get("weekend_on_time") if is_weekend and prof.get("weekend_on_time") else None)
                or prof.get("on_time")
                or "07:00"
            )
            in_quiet = is_in_quiet_window(now_hhmm, off_t, on_t)
            if pid not in self._last_profile_quiet:
                self._last_profile_quiet[pid] = in_quiet
            elif in_quiet != self._last_profile_quiet[pid]:
                self._last_profile_quiet[pid] = in_quiet
                try:
                    await self.async_set_family_profile_block(pid, in_quiet)
                except Exception as err:
                    _LOGGER.debug("Family profile schedule transition failed: %s", err)

    async def _async_send_notification(self, title: str, message: str) -> None:
        """Send an optional Home Assistant notification when configured in alert_settings."""
        svc = str(self.store.get_alert_settings().get("notify_service") or "").strip()
        if not svc:
            return
        services = getattr(self.hass, "services", None)
        if services is None or not hasattr(services, "async_call"):
            return
        domain, _, service_name = svc.partition(".")
        if not service_name:
            domain, service_name = "notify", svc
        try:
            await services.async_call(
                domain,
                service_name,
                {"title": title, "message": message},
                blocking=False,
            )
        except Exception as err:
            _LOGGER.debug("Notification %s.%s failed: %s", domain, service_name, err)

    async def _evaluate_alerts_and_watchdog(self, snap: BoxSnapshot, newly_detected: list[str]) -> None:
        """Emit configurable notifications, overheat alerts, missed call events, and WAN watchdog."""
        cfg = self.store.get_alert_settings()
        bus = getattr(self.hass, "bus", None)
        box_name = snap.device.model_name or self.operator

        # 1. New unknown devices notification
        if newly_detected and cfg.get("alert_new_device"):
            host_by_mac = {h.mac: h for h in snap.hosts if h.mac}
            for mac in newly_detected:
                h = host_by_mac.get(mac)
                label = f"{h.hostname} ({h.ipv4 or mac})" if h else mac
                await self._async_send_notification(
                    f"DomoLink Box — Nouvel appareil ({box_name})",
                    f"Appareil inconnu détecté sur le réseau : {label}.",
                )

        # 2. Router overheat alert
        temp_c = snap.device.cpu_temp_c
        thresh = float(cfg.get("overheat_temp_c") or 75.0)
        if temp_c is not None:
            if temp_c >= thresh and not self._overheat_alerted:
                self._overheat_alerted = True
                if bus is not None:
                    bus.async_fire(
                        EVENT_OVERHEAT,
                        {
                            "entry_id": self.entry.entry_id,
                            "operator": self.operator,
                            "temperature_c": temp_c,
                            "threshold_c": thresh,
                        },
                    )
                if cfg.get("alert_overheat"):
                    await self._async_send_notification(
                        f"DomoLink Box — Surchauffe ({box_name})",
                        f"Température critique détectée : {temp_c:.1f} °C (seuil {thresh:.0f} °C).",
                    )
            elif temp_c < thresh - 4.0:
                self._overheat_alerted = False

        # 3. Missed call event & notification
        cur_missed = snap.missed_calls_count
        if self._prev_missed_calls is not None and cur_missed > self._prev_missed_calls:
            latest = next((c for c in snap.calls if c.direction == "missed"), None)
            if bus is not None:
                bus.async_fire(
                    EVENT_MISSED_CALL,
                    {
                        "entry_id": self.entry.entry_id,
                        "operator": self.operator,
                        "missed_count": cur_missed,
                        "number": latest.number if latest else None,
                        "is_spam": latest.is_spam if latest else False,
                    },
                )
            if cfg.get("alert_missed_call"):
                caller = (
                    f"{latest.contact_name or latest.number}"
                    + (" (Démarchage probable)" if latest.is_spam else "")
                    if latest
                    else f"{cur_missed} appel(s)"
                )
                await self._async_send_notification(
                    f"DomoLink Box — Appel manqué ({box_name})",
                    f"Nouvel appel manqué : {caller}.",
                )
        self._prev_missed_calls = cur_missed

        # 4. Opt-in WAN auto-healing watchdog (max 1 reboot per 6 hours)
        if (
            cfg.get("wan_watchdog_enabled")
            and not snap.wan.connected
            and self._outage_started_at is not None
        ):
            outage_min = (time.monotonic() - self._outage_started_at) / 60.0
            min_required = int(cfg.get("wan_watchdog_minutes") or 5)
            cooldown_ok = (time.monotonic() - self._last_watchdog_reboot_ts) >= 21600.0
            if outage_min >= min_required and cooldown_ok:
                _, dns_ok = await async_probe_ping_and_dns(timeout=2.0)
                if not dns_ok:
                    self._last_watchdog_reboot_ts = time.monotonic()
                    _LOGGER.warning(
                        "WAN Watchdog: %s offline for %.1f min (DNS down), triggering auto-reboot",
                        box_name,
                        outage_min,
                    )
                    try:
                        await self.driver.async_reboot()
                        await self._async_send_notification(
                            f"DomoLink Box — Watchdog WAN ({box_name})",
                            f"Connexion coupée depuis {int(outage_min)} min : redémarrage automatique lancé.",
                        )
                    except Exception as err:
                        _LOGGER.warning("WAN Watchdog reboot failed: %s", err)

    async def _async_update_data(self) -> BoxSnapshot:
        """Fetch latest router state from local driver."""
        await self._hydrate_from_store()
        try:
            snap = await self.driver.async_fetch_snapshot()
        except BoxAuthError as err:
            raise ConfigEntryAuthFailed(f"Authentication failed on {self.operator}: {err}") from err
        except BoxDriverError as err:
            self._consecutive_errors += 1
            if self.data is not None and self._consecutive_errors <= 2:
                _LOGGER.warning(
                    "Transient communication error with %s (%d/3), keeping last valid snapshot: %s",
                    self.operator,
                    self._consecutive_errors,
                    err,
                )
                return self.data
            raise UpdateFailed(f"Communication error with {self.operator}: {err}") from err
        except Exception as err:
            self._consecutive_errors += 1
            if self.data is not None and self._consecutive_errors <= 2:
                _LOGGER.warning(
                    "Transient error polling %s (%d/3), keeping last valid snapshot: %s",
                    self.operator,
                    self._consecutive_errors,
                    err,
                )
                return self.data
            raise UpdateFailed(f"Unexpected error polling {self.operator}: {err}") from err

        self._consecutive_errors = 0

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

        bus = getattr(self.hass, "bus", None)

        # Record WAN uptime sample and detect transitions
        await self.store.async_record_wan_sample(bool(snap.wan.connected))
        if self._prev_wan_connected is not None:
            if self._prev_wan_connected and not snap.wan.connected:
                self._outage_started_at = time.monotonic()
                await self.store.async_append_wan_event(
                    {
                        "ts_iso": snap.last_update_utc,
                        "event_type": "outage_start",
                        "detail": f"WAN disconnected ({snap.wan.link_type})",
                        "duration_s": None,
                    }
                )
                if bus is not None:
                    bus.async_fire(
                        EVENT_WAN_FAILOVER,
                        {
                            "entry_id": self.entry.entry_id,
                            "operator": self.operator,
                            "event_type": "outage_start",
                            "connected": False,
                        },
                    )
                    bus.async_fire(
                        EVENT_WAN_OUTAGE,
                        {
                            "entry_id": self.entry.entry_id,
                            "operator": self.operator,
                            "link_type": snap.wan.link_type,
                        },
                    )
                if self.store.get_alert_settings().get("alert_wan_outage"):
                    await self._async_send_notification(
                        f"DomoLink Box — Coupure Internet ({snap.device.model_name})",
                        f"Lien WAN ({snap.wan.link_type}) déconnecté.",
                    )
            elif not self._prev_wan_connected and snap.wan.connected:
                dur = (
                    int(time.monotonic() - self._outage_started_at)
                    if self._outage_started_at is not None
                    else None
                )
                self._outage_started_at = None
                await self.store.async_append_wan_event(
                    {
                        "ts_iso": snap.last_update_utc,
                        "event_type": "outage_end",
                        "detail": f"WAN restored ({snap.wan.link_type})",
                        "duration_s": dur,
                    }
                )
                if bus is not None:
                    bus.async_fire(
                        EVENT_WAN_FAILOVER,
                        {
                            "entry_id": self.entry.entry_id,
                            "operator": self.operator,
                            "event_type": "outage_end",
                            "connected": True,
                            "duration_s": dur,
                        },
                    )
                    bus.async_fire(
                        EVENT_WAN_RESTORED,
                        {
                            "entry_id": self.entry.entry_id,
                            "operator": self.operator,
                            "duration_s": dur,
                        },
                    )
                if self.store.get_alert_settings().get("alert_wan_outage"):
                    dur_txt = f" (durée : {dur} s)" if dur is not None else ""
                    await self._async_send_notification(
                        f"DomoLink Box — Internet rétabli ({snap.device.model_name})",
                        f"Connexion WAN rétablie{dur_txt}.",
                    )

        if (
            self._prev_wan_ipv4
            and snap.wan.ipv4_address
            and snap.wan.ipv4_address != self._prev_wan_ipv4
        ):
            await self.store.async_append_wan_event(
                {
                    "ts_iso": snap.last_update_utc,
                    "event_type": "ip_change",
                    "detail": "WAN IPv4 address changed",
                    "duration_s": None,
                }
            )

        if (
            self._prev_uptime_seconds is not None
            and snap.device.uptime_seconds > 0
            and snap.device.uptime_seconds < self._prev_uptime_seconds
        ):
            await self.store.async_append_wan_event(
                {
                    "ts_iso": snap.last_update_utc,
                    "event_type": "reboot",
                    "detail": snap.device.last_reboot_reason or "Router reboot detected",
                    "duration_s": None,
                }
            )

        self._prev_wan_connected = bool(snap.wan.connected)
        if snap.wan.ipv4_address:
            self._prev_wan_ipv4 = snap.wan.ipv4_address
        if snap.device.uptime_seconds > 0:
            self._prev_uptime_seconds = snap.device.uptime_seconds

        uptime_summary = self.store.get_wan_uptime_summary()
        snap.wan_uptime = WanUptimeSummary(
            pct_24h=uptime_summary["pct_24h"],
            pct_7d=uptime_summary["pct_7d"],
            pct_30d=uptime_summary["pct_30d"],
            buckets_48h=uptime_summary["buckets_48h"],
            recent_events=[WanEvent(**e) for e in uptime_summary["recent_events"]],
        )

        # Emit SIM quota warning if >= 90% of monthly limit
        if (
            snap.cellular is not None
            and snap.cellular.data_limit_month_bytes
            and snap.cellular.data_used_month_bytes is not None
            and snap.cellular.data_limit_month_bytes > 0
        ):
            pct_used = (
                snap.cellular.data_used_month_bytes
                / snap.cellular.data_limit_month_bytes
            ) * 100.0
            if pct_used >= 90.0 and not self._sim_quota_warned:
                self._sim_quota_warned = True
                if bus is not None:
                    bus.async_fire(
                        EVENT_SIM_QUOTA_WARNING,
                        {
                            "entry_id": self.entry.entry_id,
                            "operator": self.operator,
                            "pct_used": round(pct_used, 1),
                            "data_used_bytes": snap.cellular.data_used_month_bytes,
                            "data_limit_bytes": snap.cellular.data_limit_month_bytes,
                        },
                    )
            elif pct_used < 85.0:
                self._sim_quota_warned = False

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
        active_macs = [h.mac for h in snap.hosts if h.active and h.mac]
        await self.store.async_update_presence(active_macs)
        host_by_mac = {h.mac: h for h in snap.hosts if h.mac}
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
            pres = self.store.get_host_presence(h.mac)
            if pres is not None:
                h.last_seen_iso = pres.get("last_seen_iso")
                h.presence_24h = list(pres.get("presence_24h") or [])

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

        # 100% local peer firmware comparison (repeaters & TV players of identical model)
        apply_local_peer_firmware_checks(snap)

        # Optional (opt-in, disabled by default) ISP firmware feed check
        if self.firmware_update_check_enabled and snap.wan.connected:
            try:
                tls_session = async_get_clientsession(self.hass)
                await async_check_optional_operator_firmware(
                    tls_session, snap, self._fw_check_cache
                )
            except Exception as err:
                _LOGGER.debug("Optional firmware update check error: %s", err)

        rep_name_by_id = {r.id: r.name for r in snap.repeaters if r.id and r.name}
        for h in snap.hosts:
            if h.parent_node_id and h.parent_node_id in rep_name_by_id:
                h.parent_node_name = rep_name_by_id[h.parent_node_id]

        # Classify WAN IPv4 (Full-Stack vs CGNAT vs Private) & derive IPv6 /64 prefix
        if snap.wan.ipv4_address:
            is_cg, ip_type = classify_wan_ipv4(snap.wan.ipv4_address)
            snap.wan.is_cgnat = is_cg
            snap.wan.ipv4_type = ip_type
        if snap.wan.ipv6_address and not snap.wan.ipv6_prefix:
            snap.wan.ipv6_prefix = extract_ipv6_prefix(snap.wan.ipv6_address)

        # Tag ARCEP telemarketing spam prefixes 100% locally on telephony call log
        for call_entry in snap.calls:
            is_spam, spam_reason = is_arcep_spam_number(call_entry.number)
            call_entry.is_spam = is_spam
            call_entry.spam_reason = spam_reason

        # Compute Wi-Fi channel optimization advice if radios are reported
        if snap.wifi.radios and not snap.wifi.channel_advice:
            snap.wifi.channel_advice = compute_wifi_channel_advice(snap.wifi.radios)
            if snap.wifi.channel_advice:
                snap.capabilities.supports_wifi_channel_advice = True

        # Track LAN host IP changes
        changed_ips = await self.store.async_track_host_ips(
            {h.mac: h.ipv4 for h in snap.hosts if h.mac and h.ipv4}
        )
        for h in snap.hosts:
            if h.mac in changed_ips:
                h.ip_changed = True
                h.previous_ipv4 = changed_ips[h.mac]
                if bus is not None:
                    bus.async_fire(
                        EVENT_IP_CHANGED,
                        {
                            "entry_id": self.entry.entry_id,
                            "operator": self.operator,
                            "mac": h.mac,
                            "hostname": h.hostname,
                            "previous_ipv4": h.previous_ipv4,
                            "ipv4": h.ipv4,
                        },
                    )

        snap.outage_stats = self.store.get_outage_stats()
        snap.alert_settings = self.store.get_alert_settings()
        snap.hw_schedules = self.store.get_hw_schedules()

        snap.audit_score, snap.audit_issues = compute_network_audit(snap)
        await self._evaluate_wifi_schedule(snap)
        await self._evaluate_alerts_and_watchdog(snap, newly_detected)
        await self._evaluate_speedtest_schedule()
        await self._evaluate_reboot_schedule(snap)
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

    async def async_save_family_profile(self, profile: dict[str, Any]) -> dict[str, Any]:
        """Save or update a family/parental control profile."""
        saved = await self.store.async_save_family_profile(profile)
        if self.data is not None:
            self.async_set_updated_data(self.data)
        return saved

    async def async_delete_family_profile(self, profile_id: str) -> bool:
        """Delete a family/parental control profile."""
        deleted = await self.store.async_delete_family_profile(profile_id)
        if deleted and self.data is not None:
            self.async_set_updated_data(self.data)
        return deleted

    async def async_set_family_profile_block(
        self, profile_id: str, blocked: bool
    ) -> dict[str, Any] | None:
        """Apply WAN block/unblock across all MACs in a family profile."""
        profiles = self.store.get_family_profiles()
        target = next((p for p in profiles if p.get("id") == profile_id), None)
        if target is None:
            return None
        for mac in target.get("macs") or []:
            try:
                await self.driver.async_set_host_blocked(str(mac), bool(blocked))
            except BoxDriverError as err:
                _LOGGER.debug("Failed to set block=%s for %s in profile %s: %s", blocked, mac, profile_id, err)
        target["blocked"] = bool(blocked)
        saved = await self.store.async_save_family_profile(target)
        await self.async_request_refresh()
        return saved

    def _schedule_shield_release(self, delay_seconds: float) -> None:
        """Schedule automatic shield release after delay_seconds."""
        if self._shield_release_unsub is not None:
            self._shield_release_unsub()
            self._shield_release_unsub = None
        try:
            from homeassistant.helpers.event import async_call_later

            async def _auto_release(_now: Any) -> None:
                self._shield_release_unsub = None
                await self.async_shield_release(reason="timer_expired")

            self._shield_release_unsub = async_call_later(
                self.hass, max(1.0, delay_seconds), _auto_release
            )
        except Exception:
            self._shield_release_unsub = None

    def _fire_shield_event(
        self,
        *,
        locked: bool,
        reason: str,
        rule_ids: list[str],
        until: str | None = None,
        error: str | None = None,
    ) -> None:
        bus = getattr(self.hass, "bus", None)
        if bus is None:
            return
        payload: dict[str, Any] = {
            "entry_id": self.entry.entry_id,
            "operator": self.operator,
            "locked": locked,
            "reason": reason,
            "rule_ids": list(rule_ids),
            "until": until,
        }
        if error:
            payload["error"] = error
        bus.async_fire(EVENT_SHIELD_STATE, payload)

    async def async_set_nat_rule_enabled(self, rule_id: str, enabled: bool) -> None:
        """Enable or disable a single NAT rule on the router."""
        await self.driver.async_set_nat_rule_enabled(rule_id, enabled)
        await self.async_request_refresh()

    async def async_shield_lockdown(
        self,
        *,
        reason: str = "manual",
        rule_filter: str = "tagged",
        duration_minutes: int | None = None,
    ) -> list[str]:
        """Disable matching active NAT rules without deleting them and persist state."""
        await self.store.async_load()
        cur_snap = self.store.get_shield_snapshot()
        if cur_snap.get("locked"):
            return list(cur_snap.get("rule_ids") or [])

        snap = self.data
        if snap is None:
            self._fire_shield_event(
                locked=False, reason=reason, rule_ids=[], error="no_snapshot"
            )
            return []

        target_rules = [
            rule
            for rule in snap.nat_rules
            if rule.enabled
            and (rule_filter != "tagged" or "[shield]" in rule.comment.lower())
        ]
        if not target_rules:
            _LOGGER.warning(
                "Shield lockdown skipped on %s: no active NAT rules match filter '%s'",
                self.operator,
                rule_filter,
            )
            self._fire_shield_event(
                locked=False, reason=reason, rule_ids=[], error="no_matching_rules"
            )
            return []

        until_iso: str | None = None
        if duration_minutes and duration_minutes > 0:
            until_iso = (
                datetime.now(timezone.utc) + timedelta(minutes=int(duration_minutes))
            ).isoformat()

        # Persist target rule IDs BEFORE disabling them so release always knows what to restore
        target_ids = [rule.id for rule in target_rules]
        await self.store.async_set_shield_snapshot(
            {
                "locked": True,
                "rule_ids": target_ids,
                "reason": reason,
                "until": until_iso,
            }
        )

        disabled_ids: list[str] = []
        for rule in target_rules:
            try:
                await self.driver.async_set_nat_rule_enabled(rule.id, False)
                disabled_ids.append(rule.id)
            except Exception as err:
                _LOGGER.warning("Shield failed to disable NAT rule %s: %s", rule.id, err)
                await self.store.async_set_shield_snapshot(
                    {
                        "locked": bool(disabled_ids),
                        "rule_ids": disabled_ids,
                        "reason": reason,
                        "until": until_iso if disabled_ids else None,
                    }
                )
                self._fire_shield_event(
                    locked=bool(disabled_ids), reason=reason, rule_ids=disabled_ids, error=str(err)
                )
                return disabled_ids

        if duration_minutes and duration_minutes > 0:
            self._schedule_shield_release(float(duration_minutes) * 60.0)

        self._fire_shield_event(
            locked=True, reason=reason, rule_ids=disabled_ids, until=until_iso
        )
        await self.async_request_refresh()
        return disabled_ids

    async def async_shield_release(self, *, reason: str = "manual") -> list[str]:
        """Re-enable only the NAT rules previously disabled by Shield."""
        await self.store.async_load()
        if self._shield_release_unsub is not None:
            self._shield_release_unsub()
            self._shield_release_unsub = None

        cur_snap = self.store.get_shield_snapshot()
        rule_ids = [str(rid) for rid in (cur_snap.get("rule_ids") or [])]
        reenabled_ids: list[str] = []
        failed_ids: list[str] = []
        for rid in rule_ids:
            try:
                await self.driver.async_set_nat_rule_enabled(rid, True)
                reenabled_ids.append(rid)
            except Exception as err:
                _LOGGER.warning("Shield failed to re-enable NAT rule %s: %s", rid, err)
                failed_ids.append(rid)

        still_locked = bool(failed_ids)
        await self.store.async_set_shield_snapshot(
            {
                "locked": still_locked,
                "rule_ids": failed_ids,
                "reason": cur_snap.get("reason") if still_locked else reason,
                "until": cur_snap.get("until") if still_locked else None,
            }
        )
        self._fire_shield_event(
            locked=still_locked,
            reason=reason,
            rule_ids=failed_ids if still_locked else reenabled_ids,
        )
        await self.async_request_refresh()
        return reenabled_ids

    async def async_pause_family_profile(self, profile_id: str, minutes: int) -> dict[str, Any]:
        """Temporarily pause (minutes > 0) or immediately resume (minutes <= 0) a family profile."""
        if minutes > 0:
            until_iso = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()
            prof = await self.store.async_set_family_profile_pause(profile_id, until_iso, True)
            if prof is None:
                raise BoxDriverError(f"Family profile not found: {profile_id}")
            await self.async_set_family_profile_block(profile_id, True)
            return prof
        prof = await self.store.async_set_family_profile_pause(profile_id, None, False)
        if prof is None:
            raise BoxDriverError(f"Family profile not found: {profile_id}")
        await self.async_set_family_profile_block(profile_id, False)
        return prof

    async def async_save_alert_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Save alert notifications & WAN watchdog settings and update live snapshot."""
        saved = await self.store.async_save_alert_settings(settings)
        if self.data is not None:
            self.data.alert_settings = dict(saved)
            self.async_set_updated_data(self.data)
        return saved

    async def async_reset_outages(self) -> None:
        """Reset recorded WAN outage history and uptime buckets."""
        await self.store.async_reset_outages()
        if self.data is not None:
            self.data.outage_stats = self.store.get_outage_stats()
            self.async_set_updated_data(self.data)

    async def async_forget_known_hosts(self) -> None:
        """Clear known/unacknowledged hosts list and re-seed on next refresh."""
        await self.store.async_forget_known_hosts()
        await self.async_request_refresh()

    async def async_set_port_enabled(self, port_id: str, enabled: bool) -> None:
        """Enable or disable a physical RJ45/SFP+ port on the router."""
        await self.driver.async_set_port_enabled(port_id, enabled)
        await self.async_request_refresh()

    async def async_save_hw_schedule(self, rule: dict[str, Any]) -> dict[str, Any]:
        """Save or update a Wi-Fi or physical port schedule rule."""
        saved = await self.store.async_save_hw_schedule(rule)
        if self.data is not None:
            self.data.hw_schedules = self.store.get_hw_schedules()
            self.async_set_updated_data(self.data)
        return saved

    async def async_delete_hw_schedule(self, schedule_id: str) -> bool:
        """Delete a Wi-Fi or physical port schedule rule."""
        deleted = await self.store.async_delete_hw_schedule(schedule_id)
        if self.data is not None:
            self.data.hw_schedules = self.store.get_hw_schedules()
            self.async_set_updated_data(self.data)
        return deleted

    def build_network_export(self) -> dict[str, Any]:
        """Build a clean, secret-free JSON snapshot of the LAN configuration for backup."""
        snap = self.data
        return {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "operator": self.operator,
            "model": snap.device.model_name if snap else "",
            "firmware": snap.device.firmware_version if snap else "",
            "wan": {
                "link_type": snap.wan.link_type if snap else "unknown",
                "ipv4_type": snap.wan.ipv4_type if snap else None,
                "is_cgnat": snap.wan.is_cgnat if snap else None,
                "ipv6_prefix": snap.wan.ipv6_prefix if snap else None,
            },
            "static_dhcp_leases": [
                asdict(lease) for lease in (snap.dhcp_leases if snap else [])
            ],
            "nat_rules": [asdict(rule) for rule in (snap.nat_rules if snap else [])],
            "aliases": dict(self.store.data.get("aliases") or {}),
            "family_profiles": self.store.get_family_profiles(),
            "alert_settings": self.store.get_alert_settings(),
            "hosts_summary": [
                {
                    "mac": h.mac,
                    "hostname": h.hostname,
                    "ipv4": h.ipv4,
                    "connection_type": h.connection_type,
                    "vlan": h.vlan,
                    "custom_tag": h.custom_tag,
                }
                for h in (snap.hosts if snap else [])
            ],
        }
