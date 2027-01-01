"""Orange Livebox 4 / 5 / 6 / 7 local JSON-RPC SoftAtHome (/ws) driver."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import time
from typing import Any
from urllib.parse import urlparse

import aiohttp

_LOGGER = logging.getLogger(__name__)

from ..const import OP_LIVEBOX
from ..models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    CallDirection,
    CallEntry,
    LanHost,
    LineDiagnostics,
    PlayerPowerState,
    PortForwardRule,
    RemoteCommand,
    RepeaterLinkType,
    StaticDhcpLease,
    StorageDisk,
    TvPlayer,
    WanStatus,
    WifiRepeater,
    WifiStatus,
)
from .base import (
    BaseBoxDriver,
    BoxAuthError,
    BoxDnsError,
    BoxDriverError,
    BoxUnsupportedActionError,
    classify_network_error,
    safe_float,
    safe_int,
)

_ORANGE_KEY_MAP: dict[RemoteCommand, int] = {
    "power": 116,
    "vol_up": 115,
    "vol_down": 114,
    "mute": 113,
    "ch_up": 402,
    "ch_down": 403,
    "ok": 352,
    "up": 103,
    "down": 108,
    "left": 105,
    "right": 106,
    "back": 158,
    "home": 139,
    "play_pause": 164,
    "0": 512,
    "1": 513,
    "2": 514,
    "3": 515,
    "4": 516,
    "5": 517,
    "6": 518,
    "7": 519,
    "8": 520,
    "9": 521,
}


class LiveboxDriver(BaseBoxDriver):
    """Async driver for Orange Livebox SoftAtHome sysbus (/ws)."""

    operator = OP_LIVEBOX

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = "192.168.1.1",
        port: int = 80,
        use_https: bool = False,
        username: str = "admin",
        password: str = "",
    ) -> None:
        super().__init__(session, host=host, port=port, use_https=use_https)
        self.username = username or "admin"
        self.password = password
        self.context_id: str | None = None
        self._cookies: dict[str, str] = {}
        self._auth_lock = asyncio.Lock()
        self._req_sem = asyncio.Semaphore(4)
        self._last_topology_ts: float | None = None
        self._cached_topology: dict[str, Any] = {}
        self._prev_rx_bytes: int | None = None
        self._prev_tx_bytes: int | None = None
        self._prev_stats_ts: float | None = None
        self._last_rate_down_kbps: float = 0.0
        self._last_rate_up_kbps: float = 0.0

    def _store_response_cookies(self, resp: Any) -> None:
        """Extract session cookies safely, including Livebox keys with '/' (e.g. '<ctx>/sessid')."""
        cookies = getattr(resp, "cookies", None)
        if cookies:
            for k, morsel in cookies.items():
                self._cookies[str(k)] = str(getattr(morsel, "value", morsel))
        headers = getattr(resp, "headers", None)
        if headers and hasattr(headers, "getall"):
            for raw_cookie in headers.getall("Set-Cookie", []):
                first_part = str(raw_cookie).split(";", 1)[0].strip()
                if "=" in first_part:
                    k, v = first_part.split("=", 1)
                    self._cookies[k.strip()] = v.strip()

    async def _authenticate_once(self) -> None:
        """Attempt a single SoftAtHome createContext call against current (use_https, port)."""
        self._cookies.clear()
        payload = {
            "service": "sah.Device.Information",
            "method": "createContext",
            "parameters": {
                "applicationName": "so_sdkut",
                "username": self.username,
                "password": self.password,
            },
        }
        headers = {
            "Content-Type": "application/x-sah-ws-4-call+json",
            "Authorization": "X-Sah-Login",
            "Accept": "application/json",
        }
        redirect_location = ""
        data: Any = None
        try:
            async with self._session.post(
                f"{self.base_url}/ws",
                json=payload,
                headers=headers,
                ssl=False,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status in (301, 302, 307, 308):
                    resp_headers = getattr(resp, "headers", None) or {}
                    redirect_location = str(
                        resp_headers.get("Location")
                        or resp_headers.get("location")
                        or ""
                    )
                else:
                    self._store_response_cookies(resp)
                    data = await resp.json(content_type=None)
        except Exception as err:
            raise classify_network_error(err, "Livebox connection failed") from err

        if redirect_location:
            parsed = urlparse(redirect_location)
            try:
                async with self._session.post(
                    redirect_location,
                    json=payload,
                    headers=headers,
                    ssl=False,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    self._store_response_cookies(resp)
                    data = await resp.json(content_type=None)
            except Exception as err:
                raise classify_network_error(
                    err, f"Livebox redirected connection ({redirect_location}) failed"
                ) from err

            if parsed.hostname:
                self.host = parsed.hostname
            if parsed.scheme in ("http", "https"):
                self.use_https = parsed.scheme == "https"
                self.port = parsed.port or (443 if self.use_https else 80)

        if not isinstance(data, dict):
            raise BoxDriverError("Invalid JSON from Livebox createContext")

        ctx = str((data.get("data") or {}).get("contextID") or "")
        if not ctx:
            raise BoxAuthError("Livebox authentication rejected (invalid admin password)")
        self.context_id = ctx

    async def async_authenticate(self) -> None:
        """Create a SoftAtHome session context on /ws with HTTP/HTTPS fallback."""
        if not self.password:
            raise BoxAuthError("Livebox admin password is required")

        async with self._auth_lock:
            orig_https, orig_port = self.use_https, self.port
            try:
                await self._authenticate_once()
                return
            except (BoxAuthError, BoxDnsError):
                raise
            except BoxDriverError as primary_err:
                last_err: BoxDriverError = primary_err
                for alt_https, alt_port in self._alternate_endpoints():
                    self.use_https = alt_https
                    self.port = alt_port
                    try:
                        await self._authenticate_once()
                        return
                    except BoxAuthError:
                        raise
                    except BoxDnsError:
                        self.use_https = orig_https
                        self.port = orig_port
                        raise
                    except BoxDriverError as err:
                        last_err = err
                self.use_https = orig_https
                self.port = orig_port
                raise last_err

    async def _ws_call(
        self,
        service: str,
        method: str,
        parameters: dict[str, Any] | None = None,
        *,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        if not self.context_id:
            await self.async_authenticate()

        used_ctx = self.context_id
        payload = {
            "service": service,
            "method": method,
            "parameters": parameters or {},
        }
        status_code = 0
        data: Any = None
        last_err: Exception | None = None

        for attempt in range(2):
            headers = {
                "Content-Type": "application/x-sah-ws-4-call+json",
                "X-Context": self.context_id or "",
                "Authorization": f"X-Sah {self.context_id}",
                "Accept": "application/json",
            }
            if self._cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
            used_ctx = self.context_id
            try:
                req_timeout = 25 if service == "TopologyDiagnostics" else 15
                async with self._req_sem:
                    async with self._session.post(
                        f"{self.base_url}/ws",
                        json=payload,
                        headers=headers,
                        ssl=False,
                        timeout=aiohttp.ClientTimeout(total=req_timeout),
                    ) as resp:
                        status_code = resp.status
                        text_fn = getattr(resp, "text", None)
                        raw_text: Any = await text_fn() if callable(text_fn) else None
                        if isinstance(raw_text, str):
                            if not raw_text.strip():
                                raise ValueError(f"empty body (HTTP {status_code})")
                            data = json.loads(raw_text)
                        else:
                            data = await resp.json(content_type=None)
                if status_code >= 500 and attempt == 0:
                    _LOGGER.debug(
                        "Livebox /ws [%s:%s] returned HTTP %s, retrying once",
                        service,
                        method,
                        status_code,
                    )
                    await asyncio.sleep(0.35)
                    continue
                last_err = None
                break
            except (json.JSONDecodeError, ValueError, aiohttp.ClientError, TimeoutError) as err:
                last_err = err
                if attempt == 0:
                    _LOGGER.debug(
                        "Livebox /ws [%s:%s] transient failure (HTTP %s), retrying: %s",
                        service,
                        method,
                        status_code,
                        err,
                    )
                    await asyncio.sleep(0.35)
                    continue
                raise classify_network_error(
                    err, f"Livebox /ws [{service}:{method}] failed (HTTP {status_code or 'n/a'})"
                ) from err
            except Exception as err:
                raise classify_network_error(
                    err, f"Livebox /ws [{service}:{method}] failed"
                ) from err

        if last_err is not None:
            raise classify_network_error(
                last_err, f"Livebox /ws [{service}:{method}] failed"
            ) from last_err

        if status_code in (401, 403):
            if retry_auth:
                # Prevent thundering-herd re-login when parallel calls expire simultaneously
                if self.context_id == used_ctx:
                    self.context_id = None
                    await self.async_authenticate()
                return await self._ws_call(service, method, parameters, retry_auth=False)
            raise BoxAuthError(f"Livebox unauthorized on {service}:{method}")

        if not isinstance(data, dict):
            raise BoxDriverError(f"Livebox non-dict response on {service}:{method}")

        errors = (data.get("result") or {}).get("errors") if isinstance(data.get("result"), dict) else None
        if errors and retry_auth:
            blob = str(errors).lower()
            if "permission" in blob or "context" in blob or "unauthorized" in blob:
                if self.context_id == used_ctx:
                    self.context_id = None
                    await self.async_authenticate()
                return await self._ws_call(service, method, parameters, retry_auth=False)

        return data

    async def _optional_ws(
        self, service: str, method: str, parameters: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            return await self._ws_call(service, method, parameters)
        except (BoxAuthError, BoxDriverError):
            return {}

    async def _probe_stb_status(self, ip: str) -> dict[str, Any]:
        """Probe Orange TV decoder on port 8080 with short 2s timeout."""
        try:
            async with self._session.get(
                f"http://{ip}:8080/remoteControl/cmd",
                params={"operation": "10"},
                timeout=aiohttp.ClientTimeout(total=2),
            ) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    if isinstance(data, dict):
                        return (data.get("result") or {}).get("data") or {}
        except Exception:
            pass
        return {}

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch Livebox state across sysbus services and build BoxSnapshot."""
        now = time.monotonic()
        need_topology = self._last_topology_ts is None or (now - self._last_topology_ts) >= 300.0
        coros = [
            self._ws_call("DeviceInfo", "get"),
            self._optional_ws("NMC", "getWANStatus"),
            self._optional_ws("NMC.Wifi", "get"),
            self._optional_ws("NMC.Guest", "get"),
            self._optional_ws("Hosts", "getDevices"),
            self._optional_ws("VoiceService.VoiceApplication", "getCallList"),
            self._optional_ws("HomeLan", "getWANCounters"),
            self._optional_ws("Devices", "get", {"expression": "physical and !self and !voice"}),
            self._optional_ws("NeMo.Intf.veip0", "getMIBs", {"mibs": "gpon"}),
            self._optional_ws("Firewall", "getPortForwarding"),
            self._optional_ws("DHCPv4.Server.Pool.default", "getStaticLeases"),
            self._optional_ws("StorageService", "getPhysicalMediums"),
            self._optional_ws("NMC.Optical", "get"),
            self._optional_ws("NMC", "getRebootReason"),
            self._optional_ws("RemoteAccess", "get"),
            self._optional_ws("DynDNS", "getHosts"),
            self._optional_ws("NeMo.Intf.data", "getMIBs", {"mibs": "base"}),
            self._optional_ws("NMC.LED", "get"),
        ]
        if need_topology:
            coros.append(
                self._optional_ws("TopologyDiagnostics", "buildTopology", {"SendXmlFile": "false"})
            )

        results = await asyncio.gather(*coros)
        (
            dev_res,
            wan_res,
            wifi_res,
            guest_res,
            hosts_res,
            calls_res,
            stats_res,
            devices_res,
            gpon_res,
            nat_res,
            dhcp_res,
            storage_res,
            optical_res,
            reboot_res,
            remote_res,
            dyndns_res,
            data_mibs_res,
            led_res,
        ) = results[:18]
        if need_topology and len(results) > 18 and results[18]:
            self._cached_topology = results[18]
            self._last_topology_ts = now

        dev_st = dev_res.get("status") if isinstance(dev_res.get("status"), dict) else {}

        raw_rb = reboot_res.get("status") if isinstance(reboot_res, dict) else None
        if raw_rb is None and isinstance(reboot_res, dict):
            raw_rb = reboot_res.get("data")
        if isinstance(raw_rb, dict):
            rb_val = raw_rb.get("reason") or raw_rb.get("RebootReason") or raw_rb.get("Reason")
        elif isinstance(raw_rb, str):
            rb_val = raw_rb
        else:
            rb_val = dev_st.get("RebootReason") or dev_st.get("LastRebootReason")
        last_reboot_reason = str(rb_val).strip() if rb_val else None

        ra_st = (
            remote_res.get("status")
            if isinstance(remote_res, dict) and isinstance(remote_res.get("status"), dict)
            else (
                remote_res.get("data")
                if isinstance(remote_res, dict) and isinstance(remote_res.get("data"), dict)
                else {}
            )
        )
        remote_access_enabled: bool | None = None
        if "Enable" in ra_st or "enable" in ra_st:
            remote_access_enabled = bool(ra_st["Enable"] if "Enable" in ra_st else ra_st["enable"])

        dyndns_status: dict[str, bool] = {}
        raw_ddns = dyndns_res.get("status") if isinstance(dyndns_res, dict) else None
        if isinstance(raw_ddns, list):
            for idx, item in enumerate(raw_ddns):
                if not isinstance(item, dict):
                    continue
                host_k = str(
                    item.get("hostname")
                    or item.get("Hostname")
                    or item.get("name")
                    or item.get("Name")
                    or item.get("id")
                    or f"host_{idx}"
                )
                st_val = item.get("status") if "status" in item else item.get("Status")
                if isinstance(st_val, str):
                    dyndns_status[host_k] = st_val.strip().lower() in (
                        "updated",
                        "ok",
                        "up",
                        "active",
                        "success",
                        "noerror",
                        "good",
                    )
                elif st_val is not None:
                    dyndns_status[host_k] = bool(st_val)
                else:
                    dyndns_status[host_k] = bool(
                        item.get("enable") if "enable" in item else item.get("Enable", False)
                    )
        elif isinstance(raw_ddns, dict):
            for k, item in raw_ddns.items():
                if isinstance(item, dict):
                    host_k = str(
                        item.get("hostname")
                        or item.get("Hostname")
                        or item.get("name")
                        or item.get("Name")
                        or k
                    )
                    st_val = item.get("status") if "status" in item else item.get("Status")
                    if isinstance(st_val, str):
                        dyndns_status[host_k] = st_val.strip().lower() in (
                            "updated",
                            "ok",
                            "up",
                            "active",
                            "success",
                            "noerror",
                            "good",
                        )
                    elif st_val is not None:
                        dyndns_status[host_k] = bool(st_val)
                    else:
                        dyndns_status[host_k] = bool(
                            item.get("enable") if "enable" in item else item.get("Enable", False)
                        )
                elif isinstance(item, bool):
                    dyndns_status[str(k)] = item

        led_enabled: bool | None = None
        led_assumed = False
        led_obj = (
            led_res.get("status")
            if isinstance(led_res, dict) and isinstance(led_res.get("status"), dict)
            else (
                led_res.get("data")
                if isinstance(led_res, dict) and isinstance(led_res.get("data"), dict)
                else (led_res if isinstance(led_res, dict) else {})
            )
        )
        if "State" in led_obj and led_obj.get("State") is not None:
            led_enabled = str(led_obj["State"]).strip().lower() not in ("off", "0", "false", "disabled")
            self._last_led_enabled = led_enabled
        elif "Enable" in led_obj and led_obj.get("Enable") is not None:
            led_enabled = bool(led_obj["Enable"])
            self._last_led_enabled = led_enabled
        elif "state" in led_obj and led_obj.get("state") is not None:
            led_enabled = str(led_obj["state"]).strip().lower() not in ("off", "0", "false", "disabled")
            self._last_led_enabled = led_enabled
        elif getattr(self, "_last_led_enabled", None) is not None:
            led_enabled = self._last_led_enabled
            led_assumed = True
        else:
            led_assumed = True

        device = BoxDeviceInfo(
            operator=OP_LIVEBOX,
            model_name=str(
                dev_st.get("ProductClass")
                or dev_st.get("ModelName")
                or "Orange Livebox"
            ),
            firmware_version=str(dev_st.get("SoftwareVersion") or ""),
            serial_or_uid=str(dev_st.get("SerialNumber") or "livebox"),
            uptime_seconds=safe_int(dev_st.get("UpTime")),
            led_enabled=led_enabled,
            led_assumed=led_assumed,
            last_reboot_reason=last_reboot_reason,
            remote_access_enabled=remote_access_enabled,
            dyndns_status=dyndns_status,
            lan_ip=self.host,
        )

        wan_data = wan_res.get("data") if isinstance(wan_res.get("data"), dict) else {}
        if not wan_data and isinstance(wan_res.get("status"), dict):
            wan_data = wan_res["status"]

        link_raw = str(wan_data.get("LinkType") or wan_data.get("WanState") or "ftth").lower()
        link_type = "ftth" if ("gpon" in link_raw or "ftth" in link_raw or "pon" in link_raw or "eth" in link_raw) else (
            "xdsl" if "dsl" in link_raw else link_raw
        )

        stats_st = (
            stats_res.get("status")
            if isinstance(stats_res.get("status"), dict)
            else (stats_res.get("data") if isinstance(stats_res.get("data"), dict) else {})
        )
        # Extract cumulative WAN byte counters across Livebox 4/5/6/7 FTTH & xDSL schemas
        bytes_rx: int | None = None
        bytes_tx: int | None = None
        counter_sources: list[dict[str, Any]] = [stats_st, wan_data]
        for mib_resp in (data_mibs_res, gpon_res):
            if not isinstance(mib_resp, dict):
                continue
            mib_st = mib_resp.get("status") if isinstance(mib_resp.get("status"), dict) else {}
            if not mib_st and isinstance(mib_resp.get("data"), dict):
                mib_st = mib_resp["data"]
            if isinstance(mib_st, dict):
                counter_sources.append(mib_st)
                for sub_val in mib_st.values():
                    if isinstance(sub_val, dict):
                        counter_sources.append(sub_val)
                        for leaf_val in sub_val.values():
                            if isinstance(leaf_val, dict):
                                counter_sources.append(leaf_val)

        for src in counter_sources:
            if bytes_rx is None:
                for rk in ("BytesReceived", "RxBytes", "bytesReceived", "rx_bytes"):
                    if src.get(rk) is not None:
                        val = safe_int(src.get(rk), -1)
                        if val >= 0:
                            bytes_rx = val
                            break
            if bytes_tx is None:
                for tk in ("BytesSent", "TxBytes", "bytesSent", "tx_bytes"):
                    if src.get(tk) is not None:
                        val = safe_int(src.get(tk), -1)
                        if val >= 0:
                            bytes_tx = val
                            break
            if bytes_rx is not None and bytes_tx is not None:
                break

        down_kbps = safe_float(
            stats_st.get("DownstreamCurrRate")
            or wan_data.get("DownstreamCurrRate")
            or 0.0
        )
        up_kbps = safe_float(
            stats_st.get("UpstreamCurrRate")
            or wan_data.get("UpstreamCurrRate")
            or 0.0
        )

        # On FTTH Livebox (4/5/6/7), DownstreamCurrRate/UpstreamCurrRate are 0 or absent:
        # compute real-time throughput (kbit/s) from byte counter deltas between polls.
        if (down_kbps <= 0.0 or up_kbps <= 0.0) and bytes_rx is not None and bytes_tx is not None:
            if (
                self._prev_stats_ts is not None
                and self._prev_rx_bytes is not None
                and self._prev_tx_bytes is not None
            ):
                dt = now - self._prev_stats_ts
                if dt >= 1.0:
                    d_rx = bytes_rx - self._prev_rx_bytes
                    d_tx = bytes_tx - self._prev_tx_bytes
                    # Handle 32-bit unsigned counter wrap-around gracefully
                    if d_rx < 0 and self._prev_rx_bytes < 2**32:
                        d_rx += 2**32
                    if d_tx < 0 and self._prev_tx_bytes < 2**32:
                        d_tx += 2**32
                    if d_rx >= 0 and down_kbps <= 0.0:
                        down_kbps = (d_rx * 8.0) / (dt * 1000.0)
                        self._last_rate_down_kbps = down_kbps
                    if d_tx >= 0 and up_kbps <= 0.0:
                        up_kbps = (d_tx * 8.0) / (dt * 1000.0)
                        self._last_rate_up_kbps = up_kbps
                else:
                    if down_kbps <= 0.0:
                        down_kbps = self._last_rate_down_kbps
                    if up_kbps <= 0.0:
                        up_kbps = self._last_rate_up_kbps
            self._prev_rx_bytes = bytes_rx
            self._prev_tx_bytes = bytes_tx
            self._prev_stats_ts = now

        wan = WanStatus(
            connected=(str(wan_data.get("WanState") or "").lower() == "up" or bool(wan_res.get("status") is True)),
            link_type=link_type,
            ipv4_address=str(wan_data.get("IPAddress") or "") or None,
            ipv6_address=str(wan_data.get("IPv6Address") or "") or None,
            rate_down_kbps=round(down_kbps, 1),
            rate_up_kbps=round(up_kbps, 1),
            max_down_kbps=safe_float(wan_data.get("DownstreamMaxRate")) or None,
            max_up_kbps=safe_float(wan_data.get("UpstreamMaxRate")) or None,
            bytes_down_total=bytes_rx,
            bytes_up_total=bytes_tx,
        )

        wifi_st = wifi_res.get("status") if isinstance(wifi_res.get("status"), dict) else (
            wifi_res.get("data") if isinstance(wifi_res.get("data"), dict) else {}
        )
        guest_st = guest_res.get("status") if isinstance(guest_res.get("status"), dict) else (
            guest_res.get("data") if isinstance(guest_res.get("data"), dict) else {}
        )
        wifi_on = bool(wifi_st.get("Enable", wifi_st.get("Status", True)))
        guest_on = bool(guest_st.get("Enable", guest_st.get("Status", False)))

        wifi = WifiStatus(
            enabled=wifi_on,
            bands_active=["2.4GHz", "5GHz"] if wifi_on else [],
            ssid_primary=str(wifi_st.get("SSID") or "") or None,
            guest_enabled=guest_on,
            guest_ssid=str(guest_st.get("SSID") or "") or None,
            guest_key=str(guest_st.get("KeyPassPhrase") or "") or None,
        )

        hosts: list[LanHost] = []
        raw_hosts = hosts_res.get("status")
        host_items: list[dict[str, Any]] = []
        if isinstance(raw_hosts, list):
            host_items = [x for x in raw_hosts if isinstance(x, dict)]
        elif isinstance(raw_hosts, dict):
            host_items = [x for x in raw_hosts.values() if isinstance(x, dict)]

        device_items: list[dict[str, Any]] = []
        raw_devs = devices_res.get("status") if isinstance(devices_res, dict) else None
        if isinstance(raw_devs, list):
            device_items = [x for x in raw_devs if isinstance(x, dict)]
        elif isinstance(raw_devs, dict):
            device_items = [x for x in raw_devs.values() if isinstance(x, dict)]

        merged_items = device_items if device_items else host_items

        for h in merged_items:
            mac = str(h.get("PhysAddress") or h.get("Key") or "").upper()
            if not mac:
                continue
            itype = str(h.get("InterfaceType") or h.get("Layer2Interface") or "").lower()
            tags_val = h.get("Tags") or ""
            tags_lower = " ".join(tags_val).lower() if isinstance(tags_val, list) else str(tags_val).lower()
            conn_type = (
                "wifi"
                if ("802.11" in itype or "wifi" in itype or "wlan" in itype or "wifi" in tags_lower)
                else ("ethernet" if ("eth" in itype or "eth" in tags_lower) else "unknown")
            )
            master = str(h.get("Master") or "").upper()
            parent_id = master.replace(":", "").lower() if master else "gateway"
            speed_val = safe_int(h.get("CurrentBitRate") or h.get("MaxBitRate"), 0) or None
            hosts.append(
                LanHost(
                    mac=mac,
                    hostname=str(h.get("HostName") or h.get("Name") or mac),
                    ipv4=str(h.get("IPAddress") or "") or None,
                    active=bool(h.get("Active", False)),
                    connection_type=conn_type,
                    rssi_dbm=safe_int(h.get("SignalStrength"), 0) or None,
                    vendor=str(h.get("VendorClassID") or "") or None,
                    link_speed_mbps=speed_val,
                    port_type="wifi" if conn_type == "wifi" else ("rj45" if conn_type == "ethernet" else None),
                    parent_node_id=parent_id,
                    parent_node_name=device.model_name if parent_id == "gateway" else None,
                )
            )

        calls: list[CallEntry] = []
        raw_calls = calls_res.get("status")
        if isinstance(raw_calls, list):
            for c in raw_calls[:30]:
                if not isinstance(c, dict):
                    continue
                ctype = str(c.get("callType") or "").lower()
                origin = str(c.get("callOrigin") or "").lower()
                direction: CallDirection = (
                    "missed"
                    if "missed" in ctype or "failed" in ctype
                    else ("outgoing" if ("local" in origin or "out" in ctype) else "incoming")
                )
                calls.append(
                    CallEntry(
                        timestamp_iso=str(c.get("startTime") or ""),
                        direction=direction,
                        number=str(c.get("remoteNumber") or "Inconnu"),
                        contact_name=str(c.get("remoteName") or "") or None,
                        duration_seconds=safe_int(c.get("duration")),
                    )
                )

        # Repeaters & TV Decoders discovery
        repeaters: list[WifiRepeater] = []
        stb_candidates: list[dict[str, Any]] = []
        seen_rep_macs: set[str] = set()
        seen_stb_macs: set[str] = set()
        rep_by_mac: dict[str, WifiRepeater] = {}
        rep_alias_to_rep: dict[str, WifiRepeater] = {}
        rep_by_eth_port: dict[str, list[WifiRepeater]] = {}

        for item in merged_items:
            mac = str(item.get("PhysAddress") or item.get("Key") or "").upper()
            if not mac:
                continue
            tags_raw = item.get("Tags") or ""
            tags_str = " ".join(tags_raw).lower() if isinstance(tags_raw, list) else str(tags_raw).lower()
            name_str = str(item.get("Name") or item.get("HostName") or "").lower()
            ptype = str(item.get("DeviceType") or item.get("ProductClass") or "").lower()
            vendor = str(item.get("VendorClassID") or "").lower()
            ip = str(item.get("IPAddress") or "") or None
            itype = str(item.get("InterfaceType") or item.get("Layer2Interface") or "").lower()
            active = bool(item.get("Active", False))

            if any(k in tags_str or k in name_str or k in ptype for k in ("repeater", "extender", "répéteur", "repeteur")):
                if mac not in seen_rep_macs:
                    seen_rep_macs.add(mac)
                    ssw_info = item.get("SSW") if isinstance(item.get("SSW"), dict) else {}
                    uplink_hint = str(ssw_info.get("UplinkType") or "").lower()
                    link_t: RepeaterLinkType = (
                        "ethernet"
                        if ("eth" in itype or "eth" in uplink_hint)
                        else (
                            "wifi"
                            if ("802.11" in itype or "wifi" in itype or "wlan" in itype or "wifi" in uplink_hint)
                            else "unknown"
                        )
                    )
                    fw_ver = str(item.get("SoftwareVersion") or ssw_info.get("SoftwareVersion") or "").strip() or None
                    rep_obj = WifiRepeater(
                        id=mac.replace(":", "").lower(),
                        name=str(item.get("Name") or item.get("HostName") or "Répéteur Wi-Fi Orange"),
                        model=str(item.get("ProductClass") or item.get("DeviceType") or "Répéteur Wi-Fi Orange"),
                        mac=mac,
                        ipv4=ip,
                        online=active,
                        link_type=link_t,
                        signal_dbm=safe_int(item.get("SignalStrength"), 0) or None,
                        connected_clients=0,
                        firmware_version=fw_ver,
                    )
                    repeaters.append(rep_obj)
                    rep_by_mac[mac] = rep_obj
                    rep_alias_to_rep[mac] = rep_obj
                    key_raw = str(item.get("Key") or "").upper()
                    if key_raw:
                        rep_alias_to_rep[key_raw] = rep_obj
                    # Index Ethernet uplink port (e.g. eth0 / eth2) for Orange SSW Wi-Fi 6 repeaters
                    rep_l2 = str(item.get("Layer2Interface") or item.get("InterfaceName") or "").strip().upper()
                    if rep_l2.startswith("ETH"):
                        rep_by_eth_port.setdefault(rep_l2, []).append(rep_obj)
                    # Also index any sub-interface / BSSID Children exposed under the repeater
                    for child in (item.get("Children") or []) if isinstance(item.get("Children"), list) else []:
                        if isinstance(child, dict):
                            for ck in (child.get("Key"), child.get("PhysAddress"), child.get("Name")):
                                if ck:
                                    rep_alias_to_rep[str(ck).upper()] = rep_obj
            elif any(k in tags_str or k in ptype or k in name_str or k in vendor for k in ("stb", "decodeur", "décodeur", "tvuhd", "whd", "iwm")):
                if mac not in seen_stb_macs:
                    seen_stb_macs.add(mac)
                    stb_candidates.append(item)

        # Map client MAC -> parent repeater (and Wi-Fi band) using TopologyDiagnostics tree + Devices:get
        client_to_rep: dict[str, WifiRepeater] = {}
        client_to_band: dict[str, str] = {}
        rep_by_name = {r.name.upper(): r for r in repeaters if r.name}

        def _walk_topology(node: Any, current_rep: WifiRepeater | None, current_band: str | None) -> None:
            if isinstance(node, list):
                for el in node:
                    _walk_topology(el, current_rep, current_band)
                return
            if not isinstance(node, dict):
                return
            n_mac = str(node.get("PhysAddress") or node.get("MACAddress") or node.get("Key") or "").upper()
            n_key = str(node.get("Key") or "").upper()
            n_name = str(node.get("Name") or "").upper()
            n_tags = str(node.get("Tags") or "").lower()
            next_band = current_band
            raw_band = str(node.get("OperatingFrequencyBand") or "").strip()
            if raw_band:
                next_band = (
                    "6GHz" if "6" in raw_band
                    else ("5GHz" if "5" in raw_band else ("2.4GHz" if "2" in raw_band else raw_band))
                )
            elif "interface" in n_tags and str(node.get("InterfaceType") or "").lower() == "ethernet":
                next_band = None

            n_rep = rep_alias_to_rep.get(n_mac) or rep_alias_to_rep.get(n_key) or rep_by_name.get(n_name)
            if n_rep is not None:
                next_rep = n_rep
                next_band = None
            else:
                next_rep = current_rep
                if n_mac and ":" in n_mac:
                    if current_rep is not None and n_mac != current_rep.mac:
                        client_to_rep[n_mac] = current_rep
                    if next_band:
                        client_to_band[n_mac] = next_band
            for child_key in ("Children", "children", "Devices", "devices", "Stations", "stations"):
                sub = node.get(child_key)
                if sub:
                    _walk_topology(sub, next_rep, next_band)

        if isinstance(self._cached_topology, dict) and self._cached_topology:
            topo_root = self._cached_topology.get("status")
            if not topo_root:
                topo_root = self._cached_topology.get("data") or self._cached_topology
            _walk_topology(topo_root, None, None)

        # Also map from Devices:get Master / Layer2Interface (including BSSID ±offset matching)
        for item in merged_items:
            c_mac = str(item.get("PhysAddress") or item.get("Key") or "").upper()
            if not c_mac or c_mac in rep_by_mac or c_mac in client_to_rep:
                continue
            master = str(item.get("Master") or "").upper()
            l2 = str(item.get("Layer2Interface") or "").upper()
            matched_rep = rep_alias_to_rep.get(master) or rep_alias_to_rep.get(l2)
            if matched_rep is None and master and ":" in master:
                # Orange Wi-Fi 6 repeaters often use a BSSID sharing the first 5 octets of the repeater MAC
                m_prefix = master.rsplit(":", 1)[0]
                for r_mac, r_obj in rep_by_mac.items():
                    if r_mac.rsplit(":", 1)[0] == m_prefix:
                        matched_rep = r_obj
                        break
            if matched_rep is None:
                # Orange Livebox 5 + SSW Wi-Fi 6 repeaters over Ethernet:
                # Clients carry tag "ssw_sta" (or "wifi") with Layer2Interface/InterfaceName matching
                # the repeater's Ethernet port (e.g. eth0 / eth2) while Master is absent.
                c_tags_raw = item.get("Tags") or ""
                c_tags = (
                    " ".join(c_tags_raw).lower()
                    if isinstance(c_tags_raw, list)
                    else str(c_tags_raw).lower()
                )
                c_itype = str(item.get("InterfaceType") or "").lower()
                c_iface = str(item.get("Layer2Interface") or item.get("InterfaceName") or "").strip().upper()
                is_ssw_or_wifi = (
                    "ssw_sta" in c_tags
                    or "wifi" in c_tags
                    or "802.11" in c_itype
                    or "wifi" in c_itype
                )
                if is_ssw_or_wifi and c_iface.startswith("ETH"):
                    port_reps = rep_by_eth_port.get(c_iface) or []
                    if len(port_reps) == 1:
                        matched_rep = port_reps[0]
                    elif len(port_reps) > 1:
                        online_port_reps = [r for r in port_reps if r.online]
                        if len(online_port_reps) == 1:
                            matched_rep = online_port_reps[0]
            if matched_rep is not None:
                client_to_rep[c_mac] = matched_rep

        # Apply resolved repeater parenthood onto LanHost items and compute active client counts
        active_per_rep: dict[str, int] = {r.id: 0 for r in repeaters}
        for host in hosts:
            if host.mac in rep_by_mac:
                host.parent_node_id = "gateway"
                host.parent_node_name = device.model_name
                continue
            if not host.wifi_band and host.mac in client_to_band:
                host.wifi_band = client_to_band[host.mac]
            parent_rep = client_to_rep.get(host.mac)
            if parent_rep is not None:
                host.parent_node_id = parent_rep.id
                host.parent_node_name = parent_rep.name
                if host.active:
                    active_per_rep[parent_rep.id] = active_per_rep.get(parent_rep.id, 0) + 1
            elif host.parent_node_id and host.parent_node_id != "gateway":
                # Resolve name if Master already matched a repeater ID directly
                rep_match = next((r for r in repeaters if r.id == host.parent_node_id), None)
                if rep_match is not None:
                    host.parent_node_name = rep_match.name
                    if host.active:
                        active_per_rep[rep_match.id] = active_per_rep.get(rep_match.id, 0) + 1
                else:
                    # Unknown non-repeater Master (e.g. gateway internal interface): attach to gateway
                    host.parent_node_id = "gateway"
                    host.parent_node_name = device.model_name

        for rep in repeaters:
            rep.connected_clients = active_per_rep.get(rep.id, 0)

        stb_probes = await asyncio.gather(
            *[
                self._probe_stb_status(str(c.get("IPAddress")))
                if c.get("Active") and c.get("IPAddress")
                else asyncio.sleep(0, result={})
                for c in stb_candidates
            ],
            return_exceptions=True,
        )
        players: list[TvPlayer] = []
        for c, probe in zip(stb_candidates, stb_probes):
            mac = str(c.get("PhysAddress") or c.get("Key") or "").upper()
            ip = str(c.get("IPAddress") or "") or None
            active = bool(c.get("Active", False))
            probe_dict = probe if isinstance(probe, dict) else {}
            standby_flag = probe_dict.get("activeStandbyState")
            if standby_flag == "0":
                pstate: PlayerPowerState = "on"
            elif standby_flag == "1":
                pstate = "standby"
            else:
                pstate = "on" if (active and probe_dict) else ("off" if not active else "unknown")
            osd = str(probe_dict.get("osdContext") or "") or None
            media_id = str(probe_dict.get("playedMediaId") or "") or None
            players.append(
                TvPlayer(
                    id=mac.replace(":", "").lower(),
                    name=str(c.get("Name") or c.get("HostName") or "Décodeur TV Orange"),
                    model=str(c.get("ProductClass") or c.get("DeviceType") or "Décodeur TV Orange"),
                    mac=mac,
                    ipv4=ip,
                    online=active,
                    power_state=pstate,
                    current_app=osd,
                    current_channel=media_id,
                    supports_remote=bool(ip),
                    supports_power_toggle=bool(ip),
                    supports_volume=bool(ip),
                )
            )

        rep_name_by_id = {r.id: r.name for r in repeaters}
        for host_obj in hosts:
            if host_obj.parent_node_id and host_obj.parent_node_id in rep_name_by_id:
                host_obj.parent_node_name = rep_name_by_id[host_obj.parent_node_id]

        line_diag = LineDiagnostics()
        gpon_st = (gpon_res.get("status") if isinstance(gpon_res, dict) else {}) or {}
        veip = (
            gpon_st.get("veip0")
            if isinstance(gpon_st, dict) and isinstance(gpon_st.get("veip0"), dict)
            else (gpon_st if isinstance(gpon_st, dict) else {})
        )
        optical_st = (
            optical_res.get("status")
            if isinstance(optical_res, dict) and isinstance(optical_res.get("status"), dict)
            else (
                optical_res.get("data")
                if isinstance(optical_res, dict) and isinstance(optical_res.get("data"), dict)
                else {}
            )
        )
        rx_raw = (
            veip.get("SignalRxPower")
            if veip.get("SignalRxPower") is not None
            else (
                optical_st.get("RxPower")
                if optical_st.get("RxPower") is not None
                else optical_st.get("SignalRxPower")
            )
        )
        if rx_raw is not None:
            rx_v = safe_float(rx_raw, -99999.0)
            if rx_v > -90000:
                line_diag.sfp_rx_power_dbm = round(rx_v / 1000.0 if abs(rx_v) > 100 else rx_v, 2)

        tx_raw = (
            veip.get("SignalTxPower")
            if veip.get("SignalTxPower") is not None
            else (
                optical_st.get("TxPower")
                if optical_st.get("TxPower") is not None
                else optical_st.get("SignalTxPower")
            )
        )
        if tx_raw is not None:
            tx_v = safe_float(tx_raw, -99999.0)
            if tx_v > -90000:
                line_diag.sfp_tx_power_dbm = round(tx_v / 1000.0 if abs(tx_v) > 100 else tx_v, 2)

        temp_raw = (
            optical_st.get("Temperature")
            if optical_st.get("Temperature") is not None
            else veip.get("Temperature")
        )
        if temp_raw is not None:
            t_v = safe_float(temp_raw, -999.0)
            if t_v > 1500:
                t_v = t_v / 1000.0
            elif t_v > 200:
                t_v = t_v / 10.0
            if -50 < t_v <= 200:
                line_diag.sfp_temp_c = round(t_v, 1)

        if optical_st.get("VendorName"):
            line_diag.sfp_vendor = str(optical_st["VendorName"])
        if optical_st.get("ModelName"):
            line_diag.sfp_model = str(optical_st["ModelName"])
        if optical_st.get("Presence") is not None or optical_st.get("SfpPresent") is not None:
            line_diag.sfp_present = bool(
                optical_st["Presence"] if "Presence" in optical_st else optical_st["SfpPresent"]
            )
        elif line_diag.sfp_rx_power_dbm is not None or line_diag.sfp_tx_power_dbm is not None:
            line_diag.sfp_present = True

        nat_rules: list[PortForwardRule] = []
        raw_nat = nat_res.get("status") if isinstance(nat_res, dict) else None
        if isinstance(raw_nat, dict):
            for rid, nr in raw_nat.items():
                if isinstance(nr, dict):
                    nat_rules.append(
                        PortForwardRule(
                            id=str(rid),
                            comment=str(nr.get("Description") or rid),
                            protocol=str(nr.get("Protocol") or "tcp").lower(),
                            wan_port_start=safe_int(nr.get("ExternalPort")),
                            wan_port_end=safe_int(nr.get("ExternalPortEndRange") or nr.get("ExternalPort")),
                            lan_ip=str(nr.get("DestinationIPAddress") or ""),
                            lan_port=safe_int(nr.get("InternalPort")),
                            enabled=bool(nr.get("Enable", True)),
                        )
                    )

        dhcp_leases: list[StaticDhcpLease] = []
        raw_dhcp = dhcp_res.get("status") if isinstance(dhcp_res, dict) else None
        if isinstance(raw_dhcp, dict):
            for mac_k, dl in raw_dhcp.items():
                if isinstance(dl, dict):
                    dhcp_leases.append(
                        StaticDhcpLease(
                            mac=str(dl.get("MACAddress") or mac_k).upper(),
                            ip=str(dl.get("IPAddress") or ""),
                            hostname=str(dl.get("FriendlyName") or ""),
                        )
                    )

        disks: list[StorageDisk] = []
        raw_stor = storage_res.get("status") if isinstance(storage_res, dict) else None
        if isinstance(raw_stor, list):
            for dk in raw_stor:
                if isinstance(dk, dict):
                    disks.append(
                        StorageDisk(
                            id=str(dk.get("Id") or dk.get("Name") or "usb"),
                            name=str(dk.get("Name") or "Disque Livebox"),
                            model=str(dk.get("Model") or "USB"),
                            disk_type="usb",
                            total_bytes=safe_int(dk.get("Capacity")) * 1024 * 1024,
                            used_bytes=safe_int(dk.get("UsedSpace")) * 1024 * 1024,
                            state=str(dk.get("Status") or "active").lower(),
                        )
                    )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=bool(guest_st),
            supports_guest_wifi_qr=bool(wifi.guest_ssid and wifi.guest_key),
            supports_guest_password_write=bool(guest_st),
            supports_led_toggle=True,
            supports_wps=True,
            supports_call_log=isinstance(raw_calls, list),
            supports_temperature=False,
            supports_host_block=True,
            supports_repeaters=bool(repeaters),
            supports_tv_players=bool(players),
            supports_player_remote=any(p.supports_remote for p in players),
            supports_repeater_reboot=False,
            supports_wol=True,
            supports_line_diagnostics=(line_diag.sfp_rx_power_dbm is not None),
            supports_nat_rules=bool(nat_rules),
            supports_dhcp_static=bool(dhcp_leases),
            supports_wifi_schedule=True,
            supports_nat_write=True,
            supports_storage=bool(disks),
            supports_host_rename_native=True,
            supports_ring_phone=True,
            supports_clear_calls=True,
        )

        return BoxSnapshot(
            device=device,
            capabilities=capabilities,
            wan=wan,
            wifi=wifi,
            hosts=hosts,
            calls=calls,
            repeaters=repeaters,
            players=players,
            line_diag=line_diag,
            nat_rules=nat_rules,
            dhcp_leases=dhcp_leases,
            disks=disks,
        )

    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Enable or disable primary or guest Wi-Fi on Livebox."""
        flag = bool(enabled)
        if guest:
            await self._ws_call("NMC.Guest", "set", {"Enable": flag})
        else:
            await self._ws_call("NMC.Wifi", "set", {"Enable": flag, "Status": flag})

    async def async_start_wps(self) -> None:
        """Trigger a 120s WPS Push-Button pairing window on Livebox."""
        await self._ws_call("NMC.Wifi", "startPairing", {})

    async def async_set_led(self, enabled: bool) -> None:
        """Toggle Livebox 6/7/S front screen / LEDs."""
        try:
            await self._ws_call(
                "NMC.LED",
                "set",
                {"State": "On" if enabled else "Off"},
            )
        except BoxDriverError:
            await self._ws_call(
                "NMC.LED",
                "set",
                {"Enable": bool(enabled)},
            )
        self._last_led_enabled = bool(enabled)

    async def async_set_guest_wifi_password(
        self, password: str, duration_hours: int = 0
    ) -> None:
        """Rotate or customize the Livebox Guest Wi-Fi passphrase."""
        clean_pw = password.strip()
        if len(clean_pw) < 8:
            raise BoxDriverError("La clé Wi-Fi invité doit contenir au moins 8 caractères")
        payload: dict[str, Any] = {"Enable": True, "KeyPassPhrase": clean_pw}
        if duration_hours > 0:
            payload["ActivationTimer"] = int(duration_hours) * 3600
        await self._ws_call("NMC.Guest", "set", payload)

    async def async_reboot(self) -> None:
        """Trigger Livebox reboot."""
        await self._ws_call("NMC", "reboot", {"reason": "GUI_Reboot"})

    async def async_send_player_command(
        self, player: TvPlayer, command: RemoteCommand
    ) -> None:
        """Send HTTP remoteControl command on port 8080 to an Orange TV decoder."""
        if not player.ipv4:
            raise BoxUnsupportedActionError("IP address missing for Orange TV decoder")
        key_code = _ORANGE_KEY_MAP.get(command)
        if key_code is None:
            raise BoxUnsupportedActionError(f"Unsupported Orange TV command: {command}")
        try:
            async with self._session.get(
                f"http://{player.ipv4}:8080/remoteControl/cmd",
                params={"operation": "01", "key": str(key_code), "mode": "0"},
                timeout=aiohttp.ClientTimeout(total=3),
            ) as resp:
                if resp.status >= 400:
                    raise BoxDriverError(f"Orange TV HTTP {resp.status}")
        except BoxDriverError:
            raise
        except Exception as err:
            raise classify_network_error(err, "Orange TV remote control failed") from err

    async def async_set_host_blocked(self, mac: str, blocked: bool) -> None:
        """Block or unblock internet access for a LAN host via Livebox Scheduler."""
        mac_up = mac.strip().upper()
        try:
            await self._ws_call(
                "Scheduler",
                "overrideSchedule",
                {"type": "ToD", "ID": mac_up, "override": "Disable" if blocked else "Enable"},
            )
        except BoxDriverError:
            if not blocked:
                raise
            await self._ws_call(
                "Scheduler",
                "addSchedule",
                {
                    "type": "ToD",
                    "info": {
                        "ID": mac_up,
                        "enable": True,
                        "base": "Weekly",
                        "def": "Enable",
                        "override": "Disable",
                    },
                },
            )

    async def async_rename_host(self, mac: str, new_name: str) -> None:
        """Rename a LAN device on Livebox."""
        await self._ws_call(
            f"Devices.Device.{mac.strip().upper()}",
            "setName",
            {"name": new_name.strip(), "source": "webui"},
        )

    async def async_add_nat_rule(
        self,
        *,
        comment: str,
        protocol: str,
        wan_port_start: int,
        wan_port_end: int,
        lan_ip: str,
        lan_port: int,
    ) -> None:
        """Create a NAT port forwarding rule on Livebox."""
        proto_l = protocol.lower()
        sah_proto = "6" if proto_l == "tcp" else ("17" if proto_l == "udp" else "6,17")
        await self._ws_call(
            "Firewall",
            "setPortForwarding",
            {
                "id": comment,
                "origin": "webui",
                "sourceInterface": "data",
                "description": comment,
                "protocol": sah_proto,
                "externalPort": str(wan_port_start),
                "internalPort": str(lan_port),
                "destinationIPAddress": lan_ip.strip(),
                "enable": True,
                "persistent": True,
            },
        )

    async def async_delete_nat_rule(self, rule_id: str) -> None:
        """Delete a NAT port forwarding rule on Livebox."""
        await self._ws_call(
            "Firewall",
            "deletePortForwarding",
            {"id": rule_id, "origin": "webui"},
        )

    async def async_ring_phone(self) -> None:
        """Ring the DECT / landline phone via Livebox VoiceService."""
        await self._ws_call("VoiceService.VoiceApplication", "ring")

    async def async_clear_calls(self) -> None:
        """Clear the Livebox telephony call log."""
        await self._ws_call("VoiceService.VoiceApplication", "clearCallList")
