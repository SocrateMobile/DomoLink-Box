"""Bouygues Telecom Bbox (Must / Ultym / Wi-Fi 6 / 6E / 7) local /api/v1 driver."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import aiohttp

from ..const import OP_BBOX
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
    BoxDnsError,
    BoxDriverError,
    classify_network_error,
    is_dns_error,
    safe_float,
    safe_int,
)


def _unwrap_bbox(payload: Any) -> dict[str, Any]:
    """Unwrap Bbox API array envelope `[{...}]` into a dict."""
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        return payload[0]
    if isinstance(payload, dict):
        return payload
    return {}


class BboxDriver(BaseBoxDriver):
    """Async driver for Bouygues Bbox local REST API (/api/v1)."""

    operator = OP_BBOX

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = "mabbox.bytel.fr",
        port: int = 443,
        use_https: bool = True,
        password: str = "",
    ) -> None:
        super().__init__(session, host=host, port=port, use_https=use_https)
        self.password = password
        self._cookies: dict[str, str] = {}
        self._authenticated = False
        self._auth_lock = asyncio.Lock()

    async def async_authenticate(self) -> None:
        """Authenticate against POST /api/v1/login and capture BBOX_ID cookie."""
        if not self.password:
            raise BoxAuthError("Bbox admin password is required")

        async with self._auth_lock:
            url = f"{self.base_url}/api/v1/login"
            redirect_location: str = ""
            try:
                async with self._session.post(
                    url,
                    data={"password": self.password, "remember": "1"},
                    ssl=False,
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    status = resp.status
                    headers = getattr(resp, "headers", None) or {}
                    if status in (301, 302, 307, 308):
                        redirect_location = str(
                            headers.get("Location") or headers.get("location") or ""
                        )
                    else:
                        for k, morsel in resp.cookies.items():
                            self._cookies[k] = morsel.value
            except Exception as err:
                raise classify_network_error(err, "Bbox login failed") from err

            if redirect_location:
                parsed = urlparse(redirect_location)
                target_host = parsed.hostname or redirect_location
                try:
                    async with self._session.post(
                        redirect_location,
                        data={"password": self.password, "remember": "1"},
                        ssl=False,
                        timeout=aiohttp.ClientTimeout(total=15),
                    ) as resp:
                        status = resp.status
                        for k, morsel in resp.cookies.items():
                            self._cookies[k] = morsel.value
                except Exception as err:
                    if is_dns_error(err):
                        raise BoxDnsError(
                            f"Bbox redirected to {target_host} ({redirect_location}), "
                            f"but DNS resolution of {target_host} failed: {err}"
                        ) from err
                    raise classify_network_error(
                        err, f"Bbox redirected login ({redirect_location}) failed"
                    ) from err

                if parsed.hostname:
                    self.host = parsed.hostname
                if parsed.scheme in ("http", "https"):
                    self.use_https = parsed.scheme == "https"
                    self.port = parsed.port or (443 if self.use_https else 80)

            if status not in (200, 204):
                raise BoxAuthError(f"Bbox rejected admin password (HTTP {status})")
            self._authenticated = True

    async def _api_request(
        self,
        method: str,
        path: str,
        *,
        data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        require_auth: bool = True,
        retry_auth: bool = True,
    ) -> Any:
        if require_auth and not self._authenticated:
            await self.async_authenticate()

        url = f"{self.base_url}/api/v1/{path.lstrip('/')}"
        try:
            async with self._session.request(
                method,
                url,
                data=data,
                params=params,
                cookies=self._cookies or None,
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                status = resp.status
                if status == 401 and require_auth:
                    if retry_auth:
                        self._authenticated = False
                        await self.async_authenticate()
                        return await self._api_request(
                            method,
                            path,
                            data=data,
                            params=params,
                            require_auth=True,
                            retry_auth=False,
                        )
                    raise BoxAuthError(f"Bbox unauthorized on {path}")

                if status >= 400:
                    raise BoxDriverError(f"Bbox HTTP {status} on {method} {path}")

                if status == 204:
                    return {}
                return await resp.json(content_type=None)
        except (BoxAuthError, BoxDriverError):
            raise
        except Exception as err:
            raise classify_network_error(err, f"Bbox [{method} {path}] error") from err

    async def _optional_get(self, path: str) -> dict[str, Any]:
        try:
            return _unwrap_bbox(await self._api_request("GET", path))
        except BoxAuthError:
            raise
        except BoxDriverError:
            return {}

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch Bbox state across /api/v1 endpoints and build BoxSnapshot."""
        dev_raw, wan_ip_raw, wan_stats_raw, wifi_raw, hosts_raw, disp_raw, calls_raw = (
            await asyncio.gather(
                self._api_request("GET", "device"),
                self._optional_get("wan/ip"),
                self._optional_get("wan/ip/stats"),
                self._optional_get("wireless"),
                self._optional_get("hosts"),
                self._optional_get("device/display"),
                self._optional_get("voip/fullcalllog"),
            )
        )

        dev = (_unwrap_bbox(dev_raw).get("device") or {})
        disp = (disp_raw.get("display") or {})
        temp_val = dev.get("temperature", {}).get("current") if isinstance(dev.get("temperature"), dict) else dev.get("temperature")
        cpu_temp = safe_float(temp_val, -999.0)
        led_lum = safe_int(disp.get("luminosity"), -1) if disp else -1

        device = BoxDeviceInfo(
            operator=OP_BBOX,
            model_name=str(dev.get("modelname") or "Bouygues Bbox"),
            firmware_version=str(dev.get("mainfirmwareversion") or dev.get("runningfirmwareversion") or ""),
            serial_or_uid=str(dev.get("serialnumber") or "bbox"),
            uptime_seconds=safe_int(dev.get("uptime")),
            cpu_temp_c=round(cpu_temp, 1) if cpu_temp > -100 else None,
            led_enabled=(led_lum > 0) if led_lum >= 0 else None,
        )

        wan_ip = ((wan_ip_raw.get("wan") or {}).get("ip") or {})
        wan_st = (((wan_stats_raw.get("wan") or {}).get("ip") or {}).get("stats") or {})
        rx = wan_st.get("rx") if isinstance(wan_st.get("rx"), dict) else {}
        tx = wan_st.get("tx") if isinstance(wan_st.get("tx"), dict) else {}

        # Bbox bandwidth is reported in kbps (or occupation / bandwidth)
        down_kbps = safe_float(rx.get("bandwidth") or rx.get("bps", 0))
        up_kbps = safe_float(tx.get("bandwidth") or tx.get("bps", 0))
        max_down = safe_float(rx.get("maxBandwidth")) or None
        max_up = safe_float(tx.get("maxBandwidth")) or None

        ip6_list = wan_ip.get("ip6address")
        ipv6: str | None = None
        if isinstance(ip6_list, list) and ip6_list and isinstance(ip6_list[0], dict):
            ipv6 = str(ip6_list[0].get("ipaddress") or "") or None
        elif isinstance(ip6_list, str) and ip6_list:
            ipv6 = ip6_list

        link_state = str(wan_ip.get("stats") or wan_ip.get("state") or "").lower()
        connected = link_state in ("up", "connected", "1") or bool(wan_ip.get("address"))

        wan = WanStatus(
            connected=connected,
            link_type=str(wan_ip.get("linktype") or "ftth").lower(),
            ipv4_address=str(wan_ip.get("address") or "") or None,
            ipv6_address=ipv6,
            rate_down_kbps=round(down_kbps, 1),
            rate_up_kbps=round(up_kbps, 1),
            max_down_kbps=max_down,
            max_up_kbps=max_up,
            bytes_down_total=safe_int(rx.get("bytes")) if rx.get("bytes") is not None else None,
            bytes_up_total=safe_int(tx.get("bytes")) if tx.get("bytes") is not None else None,
        )

        w_root = wifi_raw.get("wireless") if isinstance(wifi_raw.get("wireless"), dict) else {}
        ssid_block = w_root.get("ssid") if isinstance(w_root.get("ssid"), dict) else {}
        radio = w_root.get("radio") if isinstance(w_root.get("radio"), dict) else {}

        bands: list[str] = []
        for b_key, b_label in (("24", "2.4GHz"), ("5", "5GHz"), ("6", "6GHz")):
            if isinstance(radio.get(b_key), dict) and safe_int(radio[b_key].get("enable")) == 1:
                bands.append(b_label)

        ssid_24 = (ssid_block.get("24") or {}).get("id") if isinstance(ssid_block.get("24"), dict) else None
        primary_ssid: str | None = None
        if isinstance(ssid_24, dict):
            primary_ssid = str(ssid_24.get("ssid") or "") or None
        elif isinstance((ssid_block.get("24") or {}), dict):
            primary_ssid = str((ssid_block.get("24") or {}).get("ssid") or "") or None

        guest_blk = ssid_block.get("guest") if isinstance(ssid_block.get("guest"), dict) else {}
        guest_on = safe_int(guest_blk.get("enable")) == 1
        wifi_on = bool(bands) or safe_int(w_root.get("enable"), 1 if w_root else 0) == 1

        wifi = WifiStatus(
            enabled=wifi_on,
            bands_active=bands,
            ssid_primary=primary_ssid,
            guest_enabled=guest_on,
            guest_ssid=str(guest_blk.get("ssid") or "") or None,
            guest_key=str((guest_blk.get("security") or {}).get("passphrase") or "") or None
            if isinstance(guest_blk.get("security"), dict)
            else None,
        )

        hosts: list[LanHost] = []
        host_list = ((hosts_raw.get("hosts") or {}).get("list") or [])
        if isinstance(host_list, list):
            for h in host_list:
                if not isinstance(h, dict):
                    continue
                mac = str(h.get("macaddress") or "").upper()
                if not mac:
                    continue
                link = str(h.get("link") or "").lower()
                conn_type = "wifi" if "wifi" in link or "wireless" in link else (
                    "ethernet" if "eth" in link else "unknown"
                )
                rssi = safe_int((h.get("wireless") or {}).get("rssi"), 0) or None if isinstance(h.get("wireless"), dict) else None
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(h.get("hostname") or mac),
                        ipv4=str(h.get("ipaddress") or "") or None,
                        active=(safe_int(h.get("active")) == 1),
                        connection_type=conn_type,
                        rssi_dbm=rssi,
                    )
                )

        calls: list[CallEntry] = []
        call_list = calls_raw.get("calllog") if isinstance(calls_raw.get("calllog"), list) else []
        for c in call_list[:30]:
            if not isinstance(c, dict):
                continue
            answered = safe_int(c.get("answered"), 1)
            dir_raw = str(c.get("type") or c.get("direction") or "in").lower()
            direction: CallDirection = (
                "missed"
                if answered == 0 or "miss" in dir_raw
                else ("outgoing" if "out" in dir_raw else "incoming")
            )
            ts = safe_int(c.get("date"), 0)
            ts_iso = (
                datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
                if ts > 0
                else str(c.get("date") or "")
            )
            calls.append(
                CallEntry(
                    timestamp_iso=ts_iso,
                    direction=direction,
                    number=str(c.get("number") or "Inconnu"),
                    contact_name=None,
                    duration_seconds=safe_int(c.get("duration") or c.get("duree")),
                )
            )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=bool(guest_blk),
            supports_guest_wifi_qr=bool(wifi.guest_ssid and wifi.guest_key),
            supports_led_toggle=bool(disp),
            supports_wps=False,
            supports_call_log=bool(call_list),
            supports_temperature=(device.cpu_temp_c is not None),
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
        """Enable or disable Bbox primary or guest Wi-Fi."""
        val = "1" if enabled else "0"
        if guest:
            await self._api_request("PUT", "wireless", data={"guest.enable": val})
        else:
            await self._api_request("PUT", "wireless", data={"radio.enable": val})

    async def async_set_led(self, enabled: bool) -> None:
        """Toggle Bbox front-panel LED luminosity."""
        await self._api_request(
            "PUT",
            "device/display",
            data={"luminosity": "100" if enabled else "0"},
        )

    async def async_reboot(self) -> None:
        """Fetch Bbox device action token (btoken) and reboot."""
        tok_raw = _unwrap_bbox(await self._api_request("GET", "device/token"))
        btoken = str(((tok_raw.get("device") or {}).get("token")) or "")
        params = {"btoken": btoken} if btoken else None
        await self._api_request("POST", "device/reboot", params=params)
