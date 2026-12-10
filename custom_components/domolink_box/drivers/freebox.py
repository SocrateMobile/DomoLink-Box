"""Freebox OS local REST driver (Freebox Pop, Delta, Ultra, Revolution, Mini 4K)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
from datetime import datetime, timezone
from typing import Any

import aiohttp

from ..const import (
    FREEBOX_APP_ID,
    FREEBOX_APP_NAME,
    FREEBOX_APP_VERSION,
    FREEBOX_DEVICE_NAME,
    OP_FREEBOX,
)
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


def compute_freebox_hmac(app_token: str, challenge: str) -> str:
    """Compute HMAC-SHA1(app_token, challenge) for Freebox OS session login."""
    return hmac.new(
        app_token.encode("utf-8"),
        challenge.encode("utf-8"),
        hashlib.sha1,
    ).hexdigest()


class FreeboxDriver(BaseBoxDriver):
    """Async driver for Freebox OS local API."""

    operator = OP_FREEBOX

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = "mafreebox.freebox.fr",
        port: int = 80,
        use_https: bool = False,
        app_id: str = FREEBOX_APP_ID,
        app_token: str = "",
        api_version: str = "v11",
    ) -> None:
        super().__init__(session, host=host, port=port, use_https=use_https)
        self.app_id = app_id or FREEBOX_APP_ID
        self.app_token = app_token
        ver = str(api_version or "v11").split(".")[0]
        self.api_version = ver if ver.startswith("v") else f"v{ver}"
        self.session_token: str | None = None
        self._auth_lock = asyncio.Lock()

    def _api_url(self, path: str) -> str:
        clean = path.lstrip("/")
        return f"{self.base_url}/api/{self.api_version}/{clean}"

    @staticmethod
    async def async_request_authorization(
        session: aiohttp.ClientSession,
        host: str,
        port: int = 80,
        use_https: bool = False,
        api_version: str = "v11",
    ) -> tuple[str, int]:
        """Start physical pairing on the Freebox LCD display; returns (app_token, track_id)."""
        scheme = "https" if use_https else "http"
        default_port = 443 if use_https else 80
        host_part = f"{host}:{port}" if port and port != default_port else host
        ver = api_version if api_version.startswith("v") else f"v{api_version}"
        url = f"{scheme}://{host_part}/api/{ver}/login/authorize/"
        payload = {
            "app_id": FREEBOX_APP_ID,
            "app_name": FREEBOX_APP_NAME,
            "app_version": FREEBOX_APP_VERSION,
            "device_name": FREEBOX_DEVICE_NAME,
        }
        try:
            async with session.post(
                url,
                json=payload,
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                data = await resp.json()
        except Exception as err:
            raise classify_network_error(err, "Freebox authorize request failed") from err

        if not isinstance(data, dict) or not data.get("success"):
            raise BoxDriverError(f"Freebox authorize rejected: {data}")
        res = data.get("result") or {}
        app_token = str(res.get("app_token") or "")
        track_id = safe_int(res.get("track_id"), -1)
        if not app_token or track_id < 0:
            raise BoxDriverError("Freebox returned incomplete pairing token")
        return app_token, track_id

    @staticmethod
    async def async_check_authorization(
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        use_https: bool,
        api_version: str,
        track_id: int,
    ) -> str:
        """Check Freebox LCD authorization status: pending, granted, denied, timeout, unknown."""
        scheme = "https" if use_https else "http"
        default_port = 443 if use_https else 80
        host_part = f"{host}:{port}" if port and port != default_port else host
        ver = api_version if api_version.startswith("v") else f"v{api_version}"
        url = f"{scheme}://{host_part}/api/{ver}/login/authorize/{track_id}"
        try:
            async with session.get(
                url,
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                data = await resp.json()
        except Exception as err:
            raise classify_network_error(err, "Freebox track check failed") from err

        if not isinstance(data, dict) or not data.get("success"):
            return "unknown"
        return str((data.get("result") or {}).get("status") or "unknown")

    async def async_authenticate(self) -> None:
        """Open an authenticated Freebox OS session via HMAC-SHA1 challenge."""
        if not self.app_token:
            raise BoxAuthError("Missing Freebox app_token")

        async with self._auth_lock:
            login_data = await self._raw_request("GET", "login/", require_auth=False)
            challenge = str((login_data.get("result") or {}).get("challenge") or "")
            if not challenge:
                raise BoxAuthError("Freebox login did not provide a challenge")

            password = compute_freebox_hmac(self.app_token, challenge)
            sess_data = await self._raw_request(
                "POST",
                "login/session/",
                json_body={"app_id": self.app_id, "password": password},
                require_auth=False,
            )
            res = sess_data.get("result") or {}
            token = str(res.get("session_token") or "")
            if not token:
                raise BoxAuthError("Freebox session_token missing in login response")
            self.session_token = token

    async def _raw_request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        require_auth: bool = True,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        if require_auth and not self.session_token:
            await self.async_authenticate()

        headers: dict[str, str] = {"Accept": "application/json"}
        if require_auth and self.session_token:
            headers["X-Fbx-App-Auth"] = self.session_token

        try:
            async with self._session.request(
                method,
                self._api_url(path),
                json=json_body,
                headers=headers,
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                status = resp.status
                data = await resp.json(content_type=None)
        except Exception as err:
            raise classify_network_error(
                err, f"Freebox request [{method} {path}] failed"
            ) from err

        if not isinstance(data, dict):
            raise BoxDriverError(f"Freebox invalid JSON on {path} (HTTP {status})")

        if not data.get("success", False):
            code = str(data.get("error_code") or "")
            if code in ("auth_required", "invalid_token", "insufficient_rights"):
                if code == "auth_required" and require_auth and retry_auth:
                    self.session_token = None
                    await self.async_authenticate()
                    return await self._raw_request(
                        method,
                        path,
                        json_body=json_body,
                        require_auth=True,
                        retry_auth=False,
                    )
                raise BoxAuthError(f"Freebox auth error ({code}): {data.get('msg')}")
            raise BoxDriverError(f"Freebox API error on {path} ({code}): {data.get('msg')}")

        return data

    async def _optional_get(self, path: str) -> Any:
        try:
            resp = await self._raw_request("GET", path)
            return resp.get("result")
        except BoxAuthError:
            raise
        except BoxDriverError:
            return None

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch Freebox status and normalize into BoxSnapshot."""
        conn_resp, sys_resp, wifi_cfg, wifi_bss, custom_keys, lan_hosts, call_logs = (
            await asyncio.gather(
                self._raw_request("GET", "connection/"),
                self._raw_request("GET", "system/"),
                self._optional_get("wifi/config/"),
                self._optional_get("wifi/bss/"),
                self._optional_get("wifi/custom_key/"),
                self._optional_get("lan/browser/pub/"),
                self._optional_get("call/log/"),
            )
        )

        conn = conn_resp.get("result") or {}
        sys_info = sys_resp.get("result") or {}

        # Temperature extraction across older & newer Freebox models
        cpu_temp: float | None = None
        if isinstance(sys_info.get("sensors"), list):
            temps = [
                safe_float(s.get("value"), -999.0)
                for s in sys_info["sensors"]
                if isinstance(s, dict) and s.get("value") is not None
            ]
            valid_temps = [t for t in temps if t > -100]
            if valid_temps:
                cpu_temp = round(max(valid_temps), 1)
        elif sys_info.get("temp_cpub") is not None or sys_info.get("temp_cpum") is not None:
            cpu_temp = safe_float(sys_info.get("temp_cpub") or sys_info.get("temp_cpum"))

        fan_rpm: int | None = None
        if isinstance(sys_info.get("fans"), list) and sys_info["fans"]:
            first_fan = sys_info["fans"][0]
            if isinstance(first_fan, dict) and first_fan.get("value") is not None:
                fan_rpm = safe_int(first_fan.get("value"))
        elif sys_info.get("fan_rpm") is not None:
            fan_rpm = safe_int(sys_info.get("fan_rpm"))

        device = BoxDeviceInfo(
            operator=OP_FREEBOX,
            model_name=str(
                (sys_info.get("model_info") or {}).get("pretty_name")
                or sys_info.get("board_name")
                or "Freebox"
            ),
            firmware_version=str(sys_info.get("firmware_version") or ""),
            serial_or_uid=str(sys_info.get("serial") or "freebox"),
            uptime_seconds=safe_int(sys_info.get("uptime_val")),
            cpu_temp_c=cpu_temp,
            fan_rpm=fan_rpm,
        )

        # Freebox connection rate_down/rate_up are in bytes/sec -> convert to kbit/sec (* 8 / 1000)
        rate_down_kbps = round(safe_float(conn.get("rate_down")) * 8.0 / 1000.0, 1)
        rate_up_kbps = round(safe_float(conn.get("rate_up")) * 8.0 / 1000.0, 1)
        bw_down = safe_float(conn.get("bandwidth_down"))
        bw_up = safe_float(conn.get("bandwidth_up"))

        media_raw = str(conn.get("media") or conn.get("type") or "unknown").lower()
        link_type = "ftth" if "ftth" in media_raw else ("xdsl" if "xdsl" in media_raw else media_raw)

        wan = WanStatus(
            connected=(str(conn.get("state") or "") == "up"),
            link_type=link_type,
            ipv4_address=conn.get("ipv4") or None,
            ipv6_address=conn.get("ipv6") or None,
            rate_down_kbps=rate_down_kbps,
            rate_up_kbps=rate_up_kbps,
            max_down_kbps=round(bw_down / 1000.0, 1) if bw_down > 0 else None,
            max_up_kbps=round(bw_up / 1000.0, 1) if bw_up > 0 else None,
            bytes_down_total=safe_int(conn.get("bytes_down")) if conn.get("bytes_down") is not None else None,
            bytes_up_total=safe_int(conn.get("bytes_up")) if conn.get("bytes_up") is not None else None,
        )

        # Wi-Fi parsing
        wifi_enabled = bool((wifi_cfg or {}).get("enabled", False)) if isinstance(wifi_cfg, dict) else False
        ssid_primary: str | None = None
        bands: list[str] = []
        if isinstance(wifi_bss, list):
            for idx, bss in enumerate(wifi_bss):
                if not isinstance(bss, dict):
                    continue
                cfg = bss.get("config") or {}
                st = bss.get("status") or {}
                if cfg.get("enabled") or st.get("state") == "active":
                    if not ssid_primary and cfg.get("ssid"):
                        ssid_primary = str(cfg["ssid"])
                    band_label = ["2.4GHz", "5GHz", "6GHz"][min(idx, 2)]
                    if band_label not in bands:
                        bands.append(band_label)

        guest_enabled = False
        guest_ssid: str | None = None
        guest_key: str | None = None
        if isinstance(custom_keys, list) and custom_keys:
            for ck in custom_keys:
                if isinstance(ck, dict) and (ck.get("params") or {}).get("key"):
                    guest_enabled = True
                    guest_ssid = ssid_primary
                    guest_key = str(ck["params"]["key"])
                    break

        wifi = WifiStatus(
            enabled=wifi_enabled,
            bands_active=bands,
            ssid_primary=ssid_primary,
            guest_enabled=guest_enabled,
            guest_ssid=guest_ssid,
            guest_key=guest_key,
        )

        # LAN Hosts
        hosts: list[LanHost] = []
        if isinstance(lan_hosts, list):
            for h in lan_hosts:
                if not isinstance(h, dict):
                    continue
                l2 = h.get("l2ident") or {}
                mac = str(l2.get("id") or h.get("id") or "").upper()
                if not mac:
                    continue
                ipv4: str | None = None
                for l3 in h.get("l3connectivities") or []:
                    if isinstance(l3, dict) and l3.get("af") == "ipv4" and l3.get("reachable"):
                        ipv4 = str(l3.get("addr"))
                        break
                    if isinstance(l3, dict) and l3.get("af") == "ipv4" and not ipv4:
                        ipv4 = str(l3.get("addr"))

                ap = h.get("access_point") or {}
                conn_type = str(ap.get("connectivity_type") or ap.get("type") or "").lower()
                c_norm = "wifi" if "wifi" in conn_type else ("ethernet" if "ethernet" in conn_type else "unknown")
                rssi = safe_int((ap.get("wifi_information") or {}).get("signal"), 0) or None

                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(h.get("primary_name") or mac),
                        ipv4=ipv4,
                        active=bool(h.get("active", False)),
                        connection_type=c_norm,
                        rssi_dbm=rssi,
                        vendor=str(h.get("vendor_name") or "") or None,
                    )
                )

        # Telephony call log
        calls: list[CallEntry] = []
        if isinstance(call_logs, list):
            for c in call_logs[:30]:
                if not isinstance(c, dict):
                    continue
                raw_type = str(c.get("type") or "accepted").lower()
                direction: CallDirection = (
                    "missed"
                    if raw_type == "missed"
                    else ("outgoing" if raw_type == "outgoing" else "incoming")
                )
                ts = safe_int(c.get("datetime"), 0)
                ts_iso = (
                    datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
                    if ts > 0
                    else datetime.now(timezone.utc).isoformat()
                )
                calls.append(
                    CallEntry(
                        timestamp_iso=ts_iso,
                        direction=direction,
                        number=str(c.get("number") or "Inconnu"),
                        contact_name=str(c.get("name") or "") or None,
                        duration_seconds=safe_int(c.get("duration")),
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=isinstance(custom_keys, list),
            supports_guest_wifi_qr=bool(guest_ssid and guest_key),
            supports_led_toggle=False,
            supports_wps=False,
            supports_call_log=isinstance(call_logs, list),
            supports_temperature=(cpu_temp is not None),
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
        """Toggle Freebox Wi-Fi (or create/clear temporary guest custom key)."""
        if not guest:
            await self._raw_request("PUT", "wifi/config/", json_body={"enabled": bool(enabled)})
            return

        if enabled:
            await self._raw_request(
                "POST",
                "wifi/custom_key/",
                json_body={
                    "description": "DomoLink Invité",
                    "params": {
                        "max_use_count": 0,
                        "duration": 86400,
                        "access_type": "net_only",
                    },
                },
            )
        else:
            existing = await self._optional_get("wifi/custom_key/")
            if isinstance(existing, list):
                for ck in existing:
                    if isinstance(ck, dict) and ck.get("id") is not None:
                        await self._raw_request("DELETE", f"wifi/custom_key/{ck['id']}")

    async def async_reboot(self) -> None:
        """Reboot the Freebox Server."""
        await self._raw_request("POST", "system/reboot/")
