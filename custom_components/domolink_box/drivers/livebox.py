"""Orange Livebox 4 / 5 / 6 / 7 local JSON-RPC SoftAtHome (/ws) driver."""
from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlparse

import aiohttp

from ..const import OP_LIVEBOX
from ..models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    CallDirection,
    CallEntry,
    LanHost,
    WanStatus,
    WifiStatus,
)
from .base import (
    BaseBoxDriver,
    BoxAuthError,
    BoxDriverError,
    classify_network_error,
    safe_float,
    safe_int,
)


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

    async def async_authenticate(self) -> None:
        """Create a SoftAtHome session context on /ws."""
        if not self.password:
            raise BoxAuthError("Livebox admin password is required")

        async with self._auth_lock:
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
                        for k, morsel in resp.cookies.items():
                            self._cookies[k] = morsel.value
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
                        for k, morsel in resp.cookies.items():
                            self._cookies[k] = morsel.value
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

        headers = {
            "Content-Type": "application/x-sah-ws-4-call+json",
            "X-Context": self.context_id or "",
            "Authorization": f"X-Sah {self.context_id}",
            "Accept": "application/json",
        }
        payload = {
            "service": service,
            "method": method,
            "parameters": parameters or {},
        }
        try:
            async with self._session.post(
                f"{self.base_url}/ws",
                json=payload,
                headers=headers,
                cookies=self._cookies or None,
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                status_code = resp.status
                data = await resp.json(content_type=None)
        except Exception as err:
            raise classify_network_error(
                err, f"Livebox /ws [{service}:{method}] failed"
            ) from err

        if status_code in (401, 403):
            if retry_auth:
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
                self.context_id = None
                await self.async_authenticate()
                return await self._ws_call(service, method, parameters, retry_auth=False)

        return data

    async def _optional_ws(
        self, service: str, method: str, parameters: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            return await self._ws_call(service, method, parameters)
        except BoxAuthError:
            raise
        except BoxDriverError:
            return {}

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch Livebox state across sysbus services and build BoxSnapshot."""
        dev_res, wan_res, wifi_res, guest_res, hosts_res, calls_res, stats_res = (
            await asyncio.gather(
                self._ws_call("DeviceInfo", "get"),
                self._optional_ws("NMC", "getWANStatus"),
                self._optional_ws("NMC.Wifi", "get"),
                self._optional_ws("NMC.Guest", "get"),
                self._optional_ws("Hosts", "getDevices"),
                self._optional_ws("VoiceService.VoiceApplication", "getCallList"),
                self._optional_ws("HomeLan", "getWANCounters"),
            )
        )

        dev_st = dev_res.get("status") if isinstance(dev_res.get("status"), dict) else {}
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
        )

        wan_data = wan_res.get("data") if isinstance(wan_res.get("data"), dict) else {}
        if not wan_data and isinstance(wan_res.get("status"), dict):
            wan_data = wan_res["status"]

        link_raw = str(wan_data.get("LinkType") or wan_data.get("WanState") or "ftth").lower()
        link_type = "ftth" if ("gpon" in link_raw or "ftth" in link_raw or "pon" in link_raw or "eth" in link_raw) else (
            "xdsl" if "dsl" in link_raw else link_raw
        )

        stats_st = stats_res.get("status") if isinstance(stats_res.get("status"), dict) else {}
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

        wan = WanStatus(
            connected=(str(wan_data.get("WanState") or "").lower() == "up" or bool(wan_res.get("status") is True)),
            link_type=link_type,
            ipv4_address=str(wan_data.get("IPAddress") or "") or None,
            ipv6_address=str(wan_data.get("IPv6Address") or "") or None,
            rate_down_kbps=round(down_kbps, 1),
            rate_up_kbps=round(up_kbps, 1),
            max_down_kbps=safe_float(wan_data.get("DownstreamMaxRate")) or None,
            max_up_kbps=safe_float(wan_data.get("UpstreamMaxRate")) or None,
            bytes_down_total=safe_int(stats_st.get("BytesReceived")) if stats_st.get("BytesReceived") is not None else None,
            bytes_up_total=safe_int(stats_st.get("BytesSent")) if stats_st.get("BytesSent") is not None else None,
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

        for h in host_items:
            mac = str(h.get("PhysAddress") or h.get("Key") or "").upper()
            if not mac:
                continue
            itype = str(h.get("InterfaceType") or h.get("Layer2Interface") or "").lower()
            conn_type = "wifi" if ("802.11" in itype or "wifi" in itype or "wlan" in itype) else (
                "ethernet" if "eth" in itype else "unknown"
            )
            hosts.append(
                LanHost(
                    mac=mac,
                    hostname=str(h.get("HostName") or h.get("Name") or mac),
                    ipv4=str(h.get("IPAddress") or "") or None,
                    active=bool(h.get("Active", False)),
                    connection_type=conn_type,
                    rssi_dbm=safe_int(h.get("SignalStrength"), 0) or None,
                    vendor=str(h.get("VendorClassID") or "") or None,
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

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=bool(guest_st),
            supports_guest_wifi_qr=bool(wifi.guest_ssid and wifi.guest_key),
            supports_led_toggle=False,
            supports_wps=False,
            supports_call_log=isinstance(raw_calls, list),
            supports_temperature=False,
        )

        return BoxSnapshot(
            device=device,
            capabilities=capabilities,
            wan=wan,
            wifi=wifi,
            hosts=hosts,
            calls=calls,
        )

    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Enable or disable primary or guest Wi-Fi on Livebox."""
        flag = bool(enabled)
        if guest:
            await self._ws_call("NMC.Guest", "set", {"Enable": flag})
        else:
            await self._ws_call("NMC.Wifi", "set", {"Enable": flag, "Status": flag})

    async def async_reboot(self) -> None:
        """Trigger Livebox reboot."""
        await self._ws_call("NMC", "reboot", {"reason": "GUI_Reboot"})
