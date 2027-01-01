"""Freebox OS local REST driver (Freebox Pop, Delta, Ultra, Revolution, Mini 4K)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from datetime import datetime, timezone
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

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
    BoxExposure,
    BoxSnapshot,
    CallDirection,
    CallEntry,
    LanHost,
    LineDiagnostics,
    PhysicalPort,
    PlayerPowerState,
    PortForwardRule,
    RemoteCommand,
    RepeaterLinkType,
    StaticDhcpLease,
    StorageDisk,
    TvPlayer,
    WanStatus,
    WifiRadioInfo,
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
from ..network_tools import async_send_wol

_FREEBOX_REMOTE_KEYS: dict[RemoteCommand, str] = {
    "power": "power",
    "ok": "ok",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "back": "red",
    "home": "home",
    "vol_up": "vol_inc",
    "vol_down": "vol_dec",
    "mute": "mute",
    "ch_up": "prgm_inc",
    "ch_down": "prgm_dec",
    "play_pause": "play",
    "0": "0",
    "1": "1",
    "2": "2",
    "3": "3",
    "4": "4",
    "5": "5",
    "6": "6",
    "7": "7",
    "8": "8",
    "9": "9",
}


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
        remote_code: str = "",
    ) -> None:
        super().__init__(session, host=host, port=port, use_https=use_https)
        self.app_id = app_id or FREEBOX_APP_ID
        self.app_token = app_token
        self.remote_code = remote_code.strip()
        ver = str(api_version or "v11").split(".")[0]
        self.api_version = ver if ver.startswith("v") else f"v{ver}"
        self.session_token: str | None = None
        self._auth_lock = asyncio.Lock()
        # Limit concurrent requests so Freebox Pop/Mini embedded HTTP server never drops sockets
        self._req_sem = asyncio.Semaphore(4)
        self._last_wifi_enabled: bool | None = None
        self._last_led_enabled: bool | None = None
        self._primary_bssid: str | None = None
        self._domolink_guest_key_ids: set[int] = set()
        self._persist_guest_key_ids_cb: Any = None

    def attach_guest_key_store(
        self,
        initial_ids: list[int] | set[int],
        persist_cb: Any = None,
    ) -> None:
        """Hydrate persisted DomoLink guest Wi-Fi key IDs and register persistence callback."""
        for raw_id in initial_ids or ():
            try:
                self._domolink_guest_key_ids.add(int(raw_id))
            except (TypeError, ValueError):
                continue
        self._persist_guest_key_ids_cb = persist_cb

    @staticmethod
    def _extract_custom_key_id(res: Any) -> int | None:
        """Extract custom key ID from Freebox _raw_request envelope or direct result dict."""
        if not isinstance(res, dict):
            return None
        inner = res.get("result") if isinstance(res.get("result"), dict) else res
        raw_id = inner.get("id")
        if raw_id is None:
            return None
        try:
            return int(raw_id)
        except (TypeError, ValueError):
            return None

    async def _persist_guest_key_ids(self) -> None:
        """Persist tracked DomoLink guest key IDs if a store callback is attached."""
        if self._persist_guest_key_ids_cb is not None:
            try:
                await self._persist_guest_key_ids_cb(sorted(self._domolink_guest_key_ids))
            except Exception as err:
                _LOGGER.debug("Failed to persist Freebox guest key IDs: %s", err)

    def _api_url(self, path: str) -> str:
        clean = path.lstrip("/")
        return f"{self.base_url}/api/{self.api_version}/{clean}"

    @staticmethod
    def _static_alternate_endpoints(use_https: bool, port: int) -> list[tuple[bool, int]]:
        if not use_https and port == 80:
            return [(True, 443)]
        if use_https and port == 443:
            return [(False, 80)]
        return [(not use_https, 443 if not use_https else 80)]

    @staticmethod
    async def _request_authorization_once(
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        use_https: bool,
        api_version: str,
    ) -> tuple[str, int]:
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
                data = await resp.json(content_type=None)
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
    async def async_request_authorization(
        session: aiohttp.ClientSession,
        host: str,
        port: int = 80,
        use_https: bool = False,
        api_version: str = "v11",
    ) -> tuple[str, int]:
        """Start physical pairing on the Freebox LCD display; returns (app_token, track_id)."""
        try:
            return await FreeboxDriver._request_authorization_once(
                session, host, port, use_https, api_version
            )
        except (BoxAuthError, BoxDnsError):
            raise
        except BoxDriverError as primary_err:
            last_err: BoxDriverError = primary_err
            for alt_https, alt_port in FreeboxDriver._static_alternate_endpoints(use_https, port):
                try:
                    return await FreeboxDriver._request_authorization_once(
                        session, host, alt_port, alt_https, api_version
                    )
                except (BoxAuthError, BoxDnsError):
                    raise
                except BoxDriverError as err:
                    last_err = err
            raise last_err

    @staticmethod
    async def _check_authorization_once(
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        use_https: bool,
        api_version: str,
        track_id: int,
    ) -> str:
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
                data = await resp.json(content_type=None)
        except Exception as err:
            raise classify_network_error(err, "Freebox track check failed") from err

        if not isinstance(data, dict) or not data.get("success"):
            return "unknown"
        return str((data.get("result") or {}).get("status") or "unknown")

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
        try:
            return await FreeboxDriver._check_authorization_once(
                session, host, port, use_https, api_version, track_id
            )
        except (BoxAuthError, BoxDnsError):
            raise
        except BoxDriverError as primary_err:
            last_err: BoxDriverError = primary_err
            for alt_https, alt_port in FreeboxDriver._static_alternate_endpoints(use_https, port):
                try:
                    return await FreeboxDriver._check_authorization_once(
                        session, host, alt_port, alt_https, api_version, track_id
                    )
                except (BoxAuthError, BoxDnsError):
                    raise
                except BoxDriverError as err:
                    last_err = err
            raise last_err

    async def _authenticate_once(self) -> None:
        """Attempt a single Freebox OS HMAC-SHA1 login against current (use_https, port)."""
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

    async def async_authenticate(self) -> None:
        """Open an authenticated Freebox OS session via HMAC-SHA1 challenge with HTTP/HTTPS fallback."""
        if not self.app_token:
            raise BoxAuthError("Missing Freebox app_token")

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

        max_attempts = 3 if method.upper() == "GET" else 2
        last_err: Exception | None = None
        status = 0
        data: Any = None

        for attempt in range(max_attempts):
            if require_auth and not self.session_token:
                await self.async_authenticate()

            headers: dict[str, str] = {"Accept": "application/json"}
            if require_auth and self.session_token:
                headers["X-Fbx-App-Auth"] = self.session_token

            raw_snippet = ""
            try:
                async with self._req_sem:
                    async with self._session.request(
                        method,
                        self._api_url(path),
                        json=json_body,
                        headers=headers,
                        ssl=False,
                        timeout=aiohttp.ClientTimeout(total=15),
                    ) as resp:
                        status = resp.status
                        text_fn = getattr(resp, "text", None)
                        raw_text: Any = await text_fn() if callable(text_fn) else None
                        if isinstance(raw_text, str):
                            raw_snippet = raw_text[:120].replace("\n", " ").strip()
                            if not raw_text.strip():
                                raise ValueError(f"empty body (HTTP {status})")
                            data = json.loads(raw_text)
                        else:
                            data = await resp.json(content_type=None)
                if status >= 500 and attempt < max_attempts - 1:
                    _LOGGER.debug(
                        "Freebox [%s %s] returned HTTP %s (attempt %d/%d), retrying: %s",
                        method,
                        path,
                        status,
                        attempt + 1,
                        max_attempts,
                        raw_snippet,
                    )
                    await asyncio.sleep(0.4 * (attempt + 1))
                    continue
                last_err = None
                break
            except (json.JSONDecodeError, ValueError, aiohttp.ClientError, TimeoutError) as err:
                last_err = err
                _LOGGER.debug(
                    "Freebox [%s %s] transient failure (attempt %d/%d, HTTP %s, body=%r): %s",
                    method,
                    path,
                    attempt + 1,
                    max_attempts,
                    status,
                    raw_snippet,
                    err,
                )
                if attempt < max_attempts - 1:
                    # On second retry for empty/non-JSON body, refresh session once in case Freebox dropped it
                    if require_auth and retry_auth and attempt == 1:
                        self.session_token = None
                    await asyncio.sleep(0.4 * (attempt + 1))
                    continue
                detail = f"Freebox request [{method} {path}] failed (HTTP {status or 'n/a'})"
                if raw_snippet:
                    detail += f" [body={raw_snippet!r}]"
                raise classify_network_error(err, detail) from err
            except Exception as err:
                raise classify_network_error(
                    err, f"Freebox request [{method} {path}] failed"
                ) from err

        if last_err is not None:
            raise classify_network_error(
                last_err, f"Freebox request [{method} {path}] failed (HTTP {status or 'n/a'})"
            ) from last_err

        if not isinstance(data, dict):
            raise BoxDriverError(f"Freebox invalid JSON on {path} (HTTP {status})")

        if not data.get("success", False):
            code = str(data.get("error_code") or "")
            if code in ("auth_required", "invalid_token"):
                if code == "auth_required" and require_auth and retry_auth:
                    used_tok = headers.get("X-Fbx-App-Auth")
                    if self.session_token == used_tok:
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
            if code == "insufficient_rights":
                raise BoxDriverError(
                    "Permissions Freebox OS insuffisantes : ouvrez http://mafreebox.freebox.fr "
                    "→ Paramètres de la Freebox → Gestion des accès → Applications → DomoLink Box, "
                    "puis cochez « Modification des réglages de la Freebox » et « Accès au journal d'appels » "
                    f"({path})."
                )
            raise BoxDriverError(f"Freebox API error on {path} ({code}): {data.get('msg')}")

        return data

    async def _optional_get(self, path: str) -> Any:
        try:
            resp = await self._raw_request("GET", path)
            return resp.get("result")
        except (BoxAuthError, BoxDriverError):
            return None

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch Freebox status and normalize into BoxSnapshot."""
        (
            conn_resp,
            sys_resp,
            wifi_cfg,
            wifi_bss,
            wifi_aps,
            custom_keys,
            lan_hosts,
            call_logs,
            players_raw,
            ftth_raw,
            xdsl_raw,
            nat_raw,
            dhcp_raw,
            parental_raw,
            disks_raw,
            parts_raw,
            conn_cfg,
            lan_cfg,
            ddns_ovh,
            ddns_noip,
            ddns_dyndns,
            switch_raw,
            phone_raw,
            vpn_wg_raw,
            upnp_raw,
            dl_stats_raw,
            vms_raw,
            raid_raw,
            wifi_neighbors_raw,
            lcd_cfg,
        ) = await asyncio.gather(
            self._raw_request("GET", "connection/"),
            self._raw_request("GET", "system/"),
            self._optional_get("wifi/config/"),
            self._optional_get("wifi/bss/"),
            self._optional_get("wifi/ap/"),
            self._optional_get("wifi/custom_key/"),
            self._optional_get("lan/browser/pub/"),
            self._optional_get("call/log/"),
            self._optional_get("player/"),
            self._optional_get("connection/ftth/"),
            self._optional_get("connection/xdsl/"),
            self._optional_get("fw/redir/"),
            self._optional_get("dhcp/static_lease/"),
            self._optional_get("parental/filter/"),
            self._optional_get("storage/disk/"),
            self._optional_get("storage/partition/"),
            self._optional_get("connection/config/"),
            self._optional_get("lan/config/"),
            self._optional_get("ddns/ovh/"),
            self._optional_get("ddns/noip/"),
            self._optional_get("ddns/dyndns/"),
            self._optional_get("switch/status/"),
            self._optional_get("phone/"),
            self._optional_get("vpn/wireguard/"),
            self._optional_get("upnp/igd/config/"),
            self._optional_get("downloads/stats/"),
            self._optional_get("vm/"),
            self._optional_get("storage/raid/"),
            self._optional_get("wifi/ap/0/neighbors/"),
            self._optional_get("lcd/config/"),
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

        remote_access_enabled: bool | None = (
            bool(conn_cfg.get("remote_access"))
            if isinstance(conn_cfg, dict) and "remote_access" in conn_cfg
            else None
        )
        reboot_reason = str(sys_info.get("boot_reason") or sys_info.get("reboot_reason") or "").strip() or None
        lan_ip = (
            str(lan_cfg.get("ip") or "").strip() or None
            if isinstance(lan_cfg, dict)
            else None
        )
        dyndns_status: dict[str, bool] = {}
        for prov_name, ddns_obj in (("OVH", ddns_ovh), ("No-IP", ddns_noip), ("DynDNS", ddns_dyndns)):
            if isinstance(ddns_obj, dict) and ddns_obj.get("enabled"):
                st = str(ddns_obj.get("status") or "").strip().lower()
                label = str(ddns_obj.get("hostname") or prov_name).strip() or prov_name
                dyndns_status[label] = st in ("ok", "updated", "connected", "up", "active", "good")

        led_enabled: bool | None = None
        led_assumed = False
        if isinstance(lcd_cfg, dict) and lcd_cfg.get("brightness") is not None:
            led_enabled = safe_int(lcd_cfg.get("brightness"), 0) > 0
            self._last_led_enabled = led_enabled
        elif getattr(self, "_last_led_enabled", None) is not None:
            led_enabled = self._last_led_enabled
            led_assumed = True
        else:
            led_assumed = True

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
            led_enabled=led_enabled,
            led_assumed=led_assumed,
            last_reboot_reason=reboot_reason,
            remote_access_enabled=remote_access_enabled,
            dyndns_status=dyndns_status,
            lan_ip=lan_ip,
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

        # Wi-Fi parsing (preserve last known state if optional wifi/config/ temporarily fails)
        if isinstance(wifi_cfg, dict) and "enabled" in wifi_cfg:
            wifi_enabled = bool(wifi_cfg.get("enabled", False))
            self._last_wifi_enabled = wifi_enabled
        elif self._last_wifi_enabled is not None:
            wifi_enabled = self._last_wifi_enabled
        else:
            wifi_enabled = False
        ssid_primary: str | None = None
        primary_key: str | None = None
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
                    if not primary_key and cfg.get("key"):
                        primary_key = str(cfg["key"])
                    if not self._primary_bssid:
                        cand_bssid = str(bss.get("id") or bss.get("bssid") or "").strip()
                        if cand_bssid:
                            self._primary_bssid = cand_bssid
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

        wifi_radios: list[WifiRadioInfo] = []
        if isinstance(wifi_aps, list):
            for ap_item in wifi_aps:
                if not isinstance(ap_item, dict):
                    continue
                cfg = ap_item.get("config") if isinstance(ap_item.get("config"), dict) else {}
                st = ap_item.get("status") if isinstance(ap_item.get("status"), dict) else {}
                raw_b = str(cfg.get("band") or "").lower()
                b_lbl = "2.4 GHz" if "2d4" in raw_b or "2.4" in raw_b else ("6 GHz" if "6" in raw_b else ("5 GHz" if "5" in raw_b else (raw_b or "Wi-Fi")))
                ch = safe_int(st.get("primary_channel") or cfg.get("primary_channel") or cfg.get("channel"), 0) or None
                w_mhz = safe_int(cfg.get("channel_width"), 0) or None
                if ch is not None or w_mhz is not None:
                    wifi_radios.append(WifiRadioInfo(band=b_lbl, channel=ch, width_mhz=w_mhz))

        wifi = WifiStatus(
            enabled=wifi_enabled,
            bands_active=bands,
            ssid_primary=ssid_primary,
            guest_enabled=guest_enabled,
            guest_ssid=guest_ssid,
            guest_key=guest_key,
            radios=wifi_radios,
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
                wifi_info = ap.get("wifi_information") if isinstance(ap.get("wifi_information"), dict) else {}
                eth_info = ap.get("ethernet_information") if isinstance(ap.get("ethernet_information"), dict) else {}
                rssi = safe_int(wifi_info.get("signal"), 0) or None

                raw_band = str(wifi_info.get("band") or "").lower()
                wifi_band: str | None = (
                    "2.4 GHz" if raw_band == "2d4g" else ("5 GHz" if raw_band == "5g" else ("6 GHz" if raw_band == "6g" else None))
                )
                raw_std = str(wifi_info.get("standard") or "").lower()
                wifi_std: str | None = None
                if raw_std == "be":
                    wifi_std = "Wi-Fi 7"
                elif raw_std == "ax":
                    wifi_std = "Wi-Fi 6E" if raw_band == "6g" else "Wi-Fi 6"
                elif raw_std == "ac":
                    wifi_std = "Wi-Fi 5"
                elif raw_std == "n":
                    wifi_std = "Wi-Fi 4"
                elif raw_std in ("a", "b", "g"):
                    wifi_std = "Wi-Fi 3"

                link_speed: int | None = None
                port_type: str | None = "wifi" if c_norm == "wifi" else None
                if c_norm == "ethernet":
                    sp = safe_int(eth_info.get("speed"), 0)
                    max_sp = safe_int(eth_info.get("max_port_speed"), 0)
                    link_speed = sp if sp > 0 else (max_sp if max_sp > 0 else None)
                    if max_sp >= 10000 or sp >= 10000:
                        port_type = "sfp+"
                    else:
                        port_type = "rj45"

                ap_type = str(ap.get("type") or "").lower()
                ap_mac = str(ap.get("mac") or "").upper()
                if ap_type == "repeater" and ap_mac:
                    parent_id = ap_mac.replace(":", "").lower()
                    parent_name: str | None = None
                else:
                    parent_id = "gateway"
                    parent_name = device.model_name

                rx_bps = safe_float(ap.get("rx_rate") or wifi_info.get("rx_rate") or eth_info.get("rx_rate"), 0.0)
                tx_bps = safe_float(ap.get("tx_rate") or wifi_info.get("tx_rate") or eth_info.get("tx_rate"), 0.0)
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(h.get("primary_name") or mac),
                        ipv4=ipv4,
                        active=bool(h.get("active", False)),
                        connection_type=c_norm,
                        rssi_dbm=rssi,
                        vendor=str(h.get("vendor_name") or "") or None,
                        wifi_standard=wifi_std,
                        wifi_band=wifi_band,
                        link_speed_mbps=link_speed,
                        port_type=port_type,
                        parent_node_id=parent_id,
                        parent_node_name=parent_name,
                        rx_rate_kbps=round((rx_bps * 8.0) / 1000.0, 1) if rx_bps > 0 else None,
                        tx_rate_kbps=round((tx_bps * 8.0) / 1000.0, 1) if tx_bps > 0 else None,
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
                        is_new=bool(c.get("new", True)),
                    )
                )

        # Repeaters & TV Players discovery
        api_player_macs: set[str] = set()
        if isinstance(players_raw, list):
            for p in players_raw:
                if isinstance(p, dict) and p.get("mac"):
                    api_player_macs.add(str(p["mac"]).upper())

        def _is_tv_player_host(h: dict[str, Any], mac_upper: str) -> bool:
            if mac_upper and mac_upper in api_player_macs:
                return True
            ht = str(h.get("host_type") or "").lower()
            pn = str(h.get("primary_name") or "").lower()
            if ht in ("freebox_player", "set_top_box", "tv_decoder", "freebox_pop_player"):
                return True
            is_rep_word = any(k in pn for k in ("repeater", "répéteur", "repeteur", "repeter"))
            if is_rep_word:
                return False
            if any(k in pn for k in ("player", "freebox tv", "decodeur", "décodeur", "devialet")):
                return True
            if "freebox" in pn and "pop" in pn and "server" not in pn:
                return True
            return False

        repeaters: list[WifiRepeater] = []
        seen_rep_ids: set[str] = set()
        ap_client_counts: dict[str, int] = {}
        host_by_mac: dict[str, dict[str, Any]] = {}
        if isinstance(lan_hosts, list):
            for h in lan_hosts:
                if not isinstance(h, dict):
                    continue
                l2 = h.get("l2ident") or {}
                mac = str(l2.get("id") or h.get("id") or "").upper()
                if mac:
                    host_by_mac[mac] = h
                ap_info = h.get("access_point") or {}
                ap_uid = str(ap_info.get("mac") or ap_info.get("uid") or "").upper()
                if ap_uid and h.get("active"):
                    ap_client_counts[ap_uid] = ap_client_counts.get(ap_uid, 0) + 1

                if _is_tv_player_host(h, mac):
                    continue

                htype = str(h.get("host_type") or "").lower()
                pname = str(h.get("primary_name") or "").lower()
                vname = str(h.get("vendor_name") or "").lower()
                if (
                    htype == "freebox_wifi"
                    or "repeater" in htype
                    or "repeater" in pname
                    or "répéteur" in pname
                    or "repeteur" in pname
                    or "repeter" in pname
                    or "freebox repeater" in vname
                ):
                    rep_id = mac.replace(":", "").lower() or str(h.get("id") or "")
                    if rep_id and rep_id not in seen_rep_ids:
                        seen_rep_ids.add(rep_id)
                        ipv4 = next(
                            (
                                str(l3.get("addr"))
                                for l3 in (h.get("l3connectivities") or [])
                                if isinstance(l3, dict) and l3.get("af") == "ipv4" and l3.get("addr")
                            ),
                            None,
                        )
                        conn_t = str((h.get("access_point") or {}).get("connectivity_type") or "").lower()
                        link_t: RepeaterLinkType = (
                            "ethernet" if "ethernet" in conn_t else ("wifi" if "wifi" in conn_t else ("freeplug" if "plc" in conn_t or "freeplug" in conn_t else "unknown"))
                        )
                        rssi_val = safe_int(((h.get("access_point") or {}).get("wifi_information") or {}).get("signal"), 0) or None
                        raw_vendor = str(h.get("vendor_name") or "").strip()
                        rep_model = (
                            "Répéteur Wi-Fi Freebox"
                            if not raw_vendor or raw_vendor.lower() == "freebox sas"
                            else raw_vendor
                        )
                        repeaters.append(
                            WifiRepeater(
                                id=rep_id,
                                name=str(h.get("primary_name") or "Répéteur Wi-Fi Freebox"),
                                model=rep_model,
                                mac=mac or None,
                                ipv4=ipv4,
                                online=bool(h.get("active", False)),
                                link_type=link_t,
                                signal_dbm=rssi_val,
                                connected_clients=None,
                            )
                        )

        rep_name_by_id = {r.id: r.name for r in repeaters}
        for host_obj in hosts:
            if host_obj.parent_node_id and host_obj.parent_node_id in rep_name_by_id:
                host_obj.parent_node_name = rep_name_by_id[host_obj.parent_node_id]

        for rep in repeaters:
            if rep.mac:
                rep.connected_clients = ap_client_counts.get(rep.mac, 0)

        if isinstance(wifi_aps, list):
            for ap in wifi_aps:
                if not isinstance(ap, dict):
                    continue
                ap_name = str(ap.get("name") or "")
                ap_id = str(ap.get("id") or ap.get("uid") or "")
                if "repeater" in ap_name.lower() or "répéteur" in ap_name.lower():
                    norm_id = ap_id.replace(":", "").lower()
                    if norm_id and norm_id not in seen_rep_ids:
                        seen_rep_ids.add(norm_id)
                        st = ap.get("status") or {}
                        repeaters.append(
                            WifiRepeater(
                                id=norm_id,
                                name=ap_name or "Répéteur Wi-Fi Freebox",
                                model="Répéteur Wi-Fi Freebox",
                                online=(str(st.get("state") or "").lower() in ("active", "up", "connected")),
                                link_type="wifi",
                            )
                        )

        players: list[TvPlayer] = []
        seen_player_ids: set[str] = set()
        if isinstance(players_raw, list) and players_raw:
            status_results = await asyncio.gather(
                *[
                    self._optional_get(f"player/{p.get('id')}/api/v6/status/")
                    for p in players_raw
                    if isinstance(p, dict) and p.get("id") is not None
                ],
                return_exceptions=True,
            )
            status_idx = 0
            for p in players_raw:
                if not isinstance(p, dict) or p.get("id") is None:
                    continue
                pid = str(p["id"])
                st_res = status_results[status_idx] if status_idx < len(status_results) else None
                status_idx += 1
                st_dict = st_res if isinstance(st_res, dict) else {}
                raw_power = str(st_dict.get("power_state") or "").lower()
                power_state: PlayerPowerState = (
                    "on"
                    if raw_power == "running"
                    else ("standby" if raw_power == "standby" else ("off" if not p.get("reachable", True) else "unknown"))
                )
                fg = st_dict.get("foreground_app") if isinstance(st_dict.get("foreground_app"), dict) else {}
                pl_st = st_dict.get("player") if isinstance(st_dict.get("player"), dict) else {}
                current_app = str(fg.get("package") or pl_st.get("name") or "") or None
                mac = str(p.get("mac") or "").upper() or None
                host_match = host_by_mac.get(mac) if mac else None
                ipv4 = None
                if host_match:
                    ipv4 = next(
                        (
                            str(l3.get("addr"))
                            for l3 in (host_match.get("l3connectivities") or [])
                            if isinstance(l3, dict) and l3.get("af") == "ipv4" and l3.get("addr")
                        ),
                        None,
                    )
                norm_pid = f"player_{pid}"
                seen_player_ids.add(mac or norm_pid)
                players.append(
                    TvPlayer(
                        id=norm_pid,
                        name=str(p.get("device_name") or p.get("device_model") or f"Freebox Player {pid}"),
                        model=str(p.get("device_model") or "Freebox Player"),
                        mac=mac,
                        ipv4=ipv4,
                        online=bool(p.get("reachable", False)),
                        power_state=power_state,
                        current_app=current_app,
                        supports_remote=bool(self.remote_code and ipv4) or True,
                        supports_power_toggle=bool(self.remote_code and ipv4),
                        supports_volume=bool(self.remote_code and ipv4) or True,
                        api_id=pid,
                        firmware_version=str(p.get("firmware_version") or p.get("api_version") or "") or None,
                    )
                )

        if isinstance(lan_hosts, list):
            for h in lan_hosts:
                if not isinstance(h, dict):
                    continue
                mac = str((h.get("l2ident") or {}).get("id") or h.get("id") or "").upper()
                if not _is_tv_player_host(h, mac):
                    continue
                if not mac or mac in seen_player_ids:
                    continue
                seen_player_ids.add(mac)
                ipv4 = next(
                    (
                        str(l3.get("addr"))
                        for l3 in (h.get("l3connectivities") or [])
                        if isinstance(l3, dict) and l3.get("af") == "ipv4" and l3.get("addr")
                    ),
                    None,
                )
                pname_disp = str(h.get("primary_name") or "Freebox Player").strip()
                pmodel = "Freebox Player Pop" if "pop" in pname_disp.lower() else str(h.get("vendor_name") or "Freebox Player")
                players.append(
                    TvPlayer(
                        id=mac.replace(":", "").lower(),
                        name=pname_disp,
                        model=pmodel,
                        mac=mac,
                        ipv4=ipv4,
                        online=bool(h.get("active", False)),
                        power_state="on" if h.get("active") else "off",
                        supports_remote=bool(self.remote_code and ipv4),
                        supports_power_toggle=bool(self.remote_code and ipv4),
                        supports_volume=bool(self.remote_code and ipv4),
                    )
                )

        # Line diagnostics (FTTH SFP & xDSL)
        line_diag = LineDiagnostics()
        if isinstance(ftth_raw, dict):
            rx_raw = ftth_raw.get("sfp_pwr_rx")
            tx_raw = ftth_raw.get("sfp_pwr_tx")
            rx_dbm = safe_float(rx_raw, -99999.0)
            tx_dbm = safe_float(tx_raw, -99999.0)
            if rx_dbm > -90000 and abs(rx_dbm) > 100:
                rx_dbm = round(rx_dbm / 100.0, 2)
            if tx_dbm > -90000 and abs(tx_dbm) > 100:
                tx_dbm = round(tx_dbm / 100.0, 2)
            line_diag.sfp_present = ftth_raw.get("sfp_present")
            line_diag.sfp_model = str(ftth_raw.get("sfp_model") or "") or None
            line_diag.sfp_vendor = str(ftth_raw.get("sfp_vendor") or "") or None
            line_diag.sfp_rx_power_dbm = round(rx_dbm, 2) if rx_dbm > -90000 else None
            line_diag.sfp_tx_power_dbm = round(tx_dbm, 2) if tx_dbm > -90000 else None

        if isinstance(xdsl_raw, dict) and link_type != "ftth":
            down_b = xdsl_raw.get("down") if isinstance(xdsl_raw.get("down"), dict) else {}
            up_b = xdsl_raw.get("up") if isinstance(xdsl_raw.get("up"), dict) else {}
            if down_b.get("snr") is not None:
                line_diag.dsl_noise_down_db = round(safe_float(down_b.get("snr")) / 10.0, 1)
            if up_b.get("snr") is not None:
                line_diag.dsl_noise_up_db = round(safe_float(up_b.get("snr")) / 10.0, 1)
            if down_b.get("attn") is not None:
                line_diag.dsl_attn_down_db = round(safe_float(down_b.get("attn")) / 10.0, 1)
            if up_b.get("attn") is not None:
                line_diag.dsl_attn_up_db = round(safe_float(up_b.get("attn")) / 10.0, 1)

        # NAT Port Forwarding & Static DHCP leases
        nat_rules: list[PortForwardRule] = []
        if isinstance(nat_raw, list):
            for nr in nat_raw:
                if not isinstance(nr, dict):
                    continue
                nat_rules.append(
                    PortForwardRule(
                        id=str(nr.get("id") or ""),
                        comment=str(nr.get("comment") or ""),
                        protocol=str(nr.get("ip_proto") or nr.get("proto") or "tcp").lower(),
                        wan_port_start=safe_int(nr.get("wan_port_start")),
                        wan_port_end=safe_int(nr.get("wan_port_end") or nr.get("wan_port_start")),
                        lan_ip=str(nr.get("lan_ip") or ""),
                        lan_port=safe_int(nr.get("lan_port")),
                        enabled=bool(nr.get("enabled", True)),
                    )
                )

        dhcp_leases: list[StaticDhcpLease] = []
        if isinstance(dhcp_raw, list):
            for dl in dhcp_raw:
                if not isinstance(dl, dict):
                    continue
                dhcp_leases.append(
                    StaticDhcpLease(
                        mac=str(dl.get("mac") or "").upper(),
                        ip=str(dl.get("ip") or ""),
                        hostname=str(dl.get("hostname") or ""),
                        comment=str(dl.get("comment") or ""),
                    )
                )

        blocked_macs: set[str] = set()
        if isinstance(parental_raw, list):
            for pf in parental_raw:
                if not isinstance(pf, dict):
                    continue
                is_denied = (
                    str(pf.get("filter_state") or "").lower() == "denied"
                    or (bool(pf.get("forced")) and str(pf.get("forced_mode") or "").lower() == "denied")
                )
                if is_denied and pf.get("macs"):
                    for m in pf.get("macs") or []:
                        blocked_macs.add(str(m).upper())
        for host_obj in hosts:
            if host_obj.mac in blocked_macs:
                host_obj.blocked = True

        # Storage disks & partitions (support embedded partitions inside storage/disk/)
        used_by_disk: dict[str, int] = {}
        if isinstance(parts_raw, list):
            for pt in parts_raw:
                if isinstance(pt, dict):
                    did = str(pt.get("disk_id") or "")
                    used_by_disk[did] = used_by_disk.get(did, 0) + safe_int(pt.get("used_bytes"))

        disks: list[StorageDisk] = []
        if isinstance(disks_raw, list):
            for dk in disks_raw:
                if not isinstance(dk, dict):
                    continue
                did = str(dk.get("id") or "")
                dtype_raw = str(dk.get("type") or "internal").lower()
                dtype = "nvme" if "nvme" in dtype_raw else ("usb" if "usb" in dtype_raw else "internal")
                temp_v = safe_float(dk.get("temp"), -999.0)
                emb_parts = dk.get("partitions") if isinstance(dk.get("partitions"), list) else []
                emb_used = sum(safe_int(p.get("used_bytes")) for p in emb_parts if isinstance(p, dict))
                used_b = emb_used if emb_used > 0 else used_by_disk.get(did, 0)
                disks.append(
                    StorageDisk(
                        id=did or str(dk.get("model") or "disk"),
                        name=str(dk.get("model") or dk.get("type") or "Disque Freebox"),
                        model=str(dk.get("model") or "Disque Freebox"),
                        disk_type=dtype,
                        total_bytes=safe_int(dk.get("total_bytes")),
                        used_bytes=used_b,
                        temp_c=round(temp_v, 1) if temp_v > 0 else None,
                        state=str(dk.get("state") or "active"),
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=isinstance(custom_keys, list),
            supports_guest_wifi_qr=bool(guest_ssid and guest_key),
            supports_guest_password_write=isinstance(custom_keys, list),
            supports_led_toggle=True,
            supports_wps=True,
            supports_call_log=isinstance(call_logs, list),
            supports_temperature=(cpu_temp is not None),
            supports_host_block=isinstance(parental_raw, list),
            supports_repeaters=bool(repeaters) or isinstance(wifi_aps, list),
            supports_tv_players=bool(players) or isinstance(players_raw, list),
            supports_player_remote=any(p.supports_remote for p in players),
            supports_repeater_reboot=False,
            supports_wol=True,
            supports_line_diagnostics=(
                line_diag.sfp_rx_power_dbm is not None
                or line_diag.dsl_noise_down_db is not None
            ),
            supports_nat_rules=isinstance(nat_raw, list),
            supports_dhcp_static=isinstance(dhcp_raw, list),
            supports_wifi_schedule=True,
            supports_nat_write=isinstance(nat_raw, list),
            supports_dhcp_write=isinstance(dhcp_raw, list),
            supports_storage=bool(disks),
            supports_host_rename_native=True,
            supports_clear_calls=isinstance(call_logs, list),
            supports_nat_toggle=isinstance(nat_raw, list),
            supports_exposure_audit=True,
        )

        physical_ports: list[PhysicalPort] = []
        if isinstance(switch_raw, list):
            for sp in switch_raw:
                if not isinstance(sp, dict):
                    continue
                sp_id = str(sp.get("id") or "")
                sp_name = str(sp.get("name") or f"Port {sp_id}").strip()
                sp_speed = safe_int(sp.get("speed"), 0) or None
                sp_up = str(sp.get("link") or "").lower() == "up"
                p_type = "sfp+" if (sp_speed and sp_speed >= 10000) or "sfp" in sp_name.lower() else "rj45"
                physical_ports.append(
                    PhysicalPort(
                        id=sp_id or sp_name,
                        name=sp_name,
                        port_type=p_type,
                        link_up=sp_up,
                        speed_mbps=sp_speed,
                        duplex=str(sp.get("duplex") or "") or None,
                    )
                )
        if line_diag.sfp_present:
            physical_ports.insert(
                0,
                PhysicalPort(
                    id="ftth_sfp",
                    name=line_diag.sfp_model or "SFP+ Fibre",
                    port_type="sfp+",
                    link_up=wan.connected,
                    speed_mbps=safe_int(bw_down / 1_000_000, 0) or None,
                ),
            )

        # Phone ports (FXS / DECT)
        if isinstance(phone_raw, list) and phone_raw:
            for ph in phone_raw:
                if not isinstance(ph, dict):
                    continue
                ph_id = str(ph.get("id") or "phone")
                ph_name = str(ph.get("name") or ph.get("type") or "Téléphone").strip()
                ph_up = bool(ph.get("on_hook", True)) or str(ph.get("type") or "").lower() in ("fxs", "dect")
                physical_ports.append(
                    PhysicalPort(
                        id=f"phone_{ph_id}",
                        name=ph_name,
                        port_type="phone",
                        link_up=ph_up,
                    )
                )
        elif capabilities.supports_call_log:
            physical_ports.append(
                PhysicalPort(
                    id="phone_fxs",
                    name="Téléphone FXS",
                    port_type="phone",
                    link_up=True,
                )
            )

        # USB ports (USB-A / USB-B / USB-C)
        usb_disks = [d for d in disks if d.disk_type == "usb"]
        board_l = str(sys_info.get("board_name") or "").lower()
        model_l = device.model_name.lower()
        if "fbxgw9" in board_l or "ultra" in model_l:
            usb_specs = [("usb_c", "USB-C", "usb-c")]
        elif "fbxgw8" in board_l or "pop" in model_l:
            usb_specs = [("usb_c", "USB-C (Alim)", "usb-c"), ("usb_a", "USB-A", "usb-a")]
        elif "fbxgw7" in board_l or "delta" in model_l:
            usb_specs = [("usb_c_1", "USB-C 1", "usb-c"), ("usb_c_2", "USB-C 2", "usb-c"), ("usb_a", "USB-A", "usb-a")]
        else:
            usb_specs = [("usb_a", "USB-A", "usb-a"), ("usb_b", "USB-B", "usb-b"), ("usb_c", "USB-C", "usb-c")]
        for idx, (u_id, u_name, u_type) in enumerate(usb_specs):
            attached = usb_disks[idx] if idx < len(usb_disks) else None
            physical_ports.append(
                PhysicalPort(
                    id=u_id,
                    name=attached.name if attached else u_name,
                    port_type=u_type,
                    link_up=attached is not None,
                    speed_mbps=5000 if attached else None,
                )
            )

        exposure = self._build_exposure(conn_cfg, vpn_wg_raw, upnp_raw, nat_rules)

        # Freebox OS Extended telemetry (downloads, VMs, RAID, WireGuard)
        freebox_extras: dict[str, Any] = {}
        if isinstance(dl_stats_raw, dict):
            freebox_extras["downloads"] = {
                "nb_tasks_active": safe_int(dl_stats_raw.get("nb_tasks_active")),
                "nb_tasks_downloading": safe_int(dl_stats_raw.get("nb_tasks_downloading")),
                "nb_tasks_seeding": safe_int(dl_stats_raw.get("nb_tasks_seeding")),
                "rx_rate_kbps": round(safe_float(dl_stats_raw.get("rx_rate")) * 8.0 / 1000.0, 1),
                "tx_rate_kbps": round(safe_float(dl_stats_raw.get("tx_rate")) * 8.0 / 1000.0, 1),
            }
        if isinstance(vms_raw, list):
            freebox_extras["vms"] = [
                {
                    "id": vm.get("id"),
                    "name": str(vm.get("name") or f"VM {vm.get('id')}"),
                    "status": str(vm.get("status") or "unknown"),
                    "vcpus": safe_int(vm.get("vcpus")),
                    "memory_mb": safe_int(vm.get("memory")),
                }
                for vm in vms_raw
                if isinstance(vm, dict)
            ]
        if isinstance(raid_raw, list) and raid_raw:
            freebox_extras["raid"] = [
                {
                    "id": r.get("id"),
                    "name": str(r.get("name") or "RAID"),
                    "level": safe_int(r.get("level")),
                    "state": str(r.get("state") or "unknown"),
                    "degraded": bool(r.get("degraded", False)),
                }
                for r in raid_raw
                if isinstance(r, dict)
            ]
        if isinstance(vpn_wg_raw, dict):
            freebox_extras["wireguard_enabled"] = bool(vpn_wg_raw.get("enabled", False))

        if primary_key:
            wifi.primary_key = primary_key
        if isinstance(wifi_neighbors_raw, list) and wifi.radios:
            from ..network_tools import compute_wifi_channel_advice

            wifi.channel_advice = compute_wifi_channel_advice(wifi.radios, wifi_neighbors_raw)
            if wifi.channel_advice:
                capabilities.supports_wifi_channel_advice = True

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
            physical_ports=physical_ports,
            exposure=exposure,
            freebox_extras=freebox_extras,
        )

    @staticmethod
    def _build_exposure(
        conn_cfg: Any,
        vpn_wg_raw: Any,
        upnp_raw: Any,
        nat_rules: list[PortForwardRule],
    ) -> BoxExposure:
        """Build WAN exposure posture from Freebox configuration endpoints."""
        cfg = conn_cfg if isinstance(conn_cfg, dict) else {}
        wg = vpn_wg_raw if isinstance(vpn_wg_raw, dict) else {}
        upnp = upnp_raw if isinstance(upnp_raw, dict) else {}
        remote_port = safe_int(cfg.get("remote_access_port"), 0) or None
        exposed_ports = sorted(
            {r.wan_port_start for r in nat_rules if r.enabled and r.wan_port_start > 0}
        )
        return BoxExposure(
            remote_access_enabled=(
                bool(cfg.get("remote_access"))
                if "remote_access" in cfg
                else None
            ),
            remote_access_port=remote_port,
            vpn_server_wireguard_enabled=(
                bool(wg.get("enabled"))
                if "enabled" in wg
                else None
            ),
            vpn_server_openvpn_enabled=None,
            ping_wan_enabled=(
                bool(cfg.get("ping"))
                if "ping" in cfg
                else None
            ),
            upnp_enabled=(
                bool(upnp.get("enabled"))
                if "enabled" in upnp
                else None
            ),
            exposed_ports=exposed_ports,
        )

    async def async_set_led(self, enabled: bool) -> None:
        """Adjust Freebox LCD display brightness (100% on / 0% off)."""
        await self._raw_request(
            "PUT",
            "lcd/config/",
            json_body={"brightness": 100 if enabled else 0},
        )
        self._last_led_enabled = bool(enabled)

    async def async_set_guest_wifi_password(
        self, password: str, duration_hours: int = 0
    ) -> None:
        """Create/rotate a Freebox guest Wi-Fi custom key with optional expiration."""
        clean_pw = password.strip()
        if len(clean_pw) < 8:
            raise BoxDriverError("La clé Wi-Fi invité doit contenir au moins 8 caractères")
        params: dict[str, Any] = {
            "key": clean_pw,
            "access_type": "net_only",
            "max_use_count": 0,
            "duration": max(0, int(duration_hours)) * 3600,
        }
        res = await self._raw_request(
            "POST",
            "wifi/custom_key/",
            json_body={"description": "DomoLink Invité", "params": params},
        )
        kid = self._extract_custom_key_id(res)
        if kid is not None:
            self._domolink_guest_key_ids.add(kid)
            await self._persist_guest_key_ids()

    async def async_start_wps(self) -> None:
        """Start a 120s WPS Push-Button pairing window on the Freebox primary BSS."""
        bssid = self._primary_bssid
        if not bssid:
            wifi_bss_resp = await self._raw_request("GET", "wifi/bss/")
            wifi_bss = (
                wifi_bss_resp.get("result")
                if isinstance(wifi_bss_resp, dict)
                else wifi_bss_resp
            )
            if isinstance(wifi_bss, list):
                for bss in wifi_bss:
                    if not isinstance(bss, dict):
                        continue
                    cfg = bss.get("config") or {}
                    st = bss.get("status") or {}
                    cand = str(bss.get("id") or bss.get("bssid") or "").strip()
                    if cand and (cfg.get("enabled") or st.get("state") == "active"):
                        bssid = cand
                        break
                if not bssid:
                    for bss in wifi_bss:
                        if isinstance(bss, dict):
                            cand = str(bss.get("id") or bss.get("bssid") or "").strip()
                            if cand:
                                bssid = cand
                                break
            if bssid:
                self._primary_bssid = bssid
        payload: dict[str, Any] = {"bssid": bssid} if bssid else {}
        await self._raw_request("POST", "wifi/wps/start/", json_body=payload)

    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Toggle Freebox Wi-Fi (or create/clear temporary guest custom key)."""
        if not guest:
            await self._raw_request("PUT", "wifi/config/", json_body={"enabled": bool(enabled)})
            return

        if enabled:
            res = await self._raw_request(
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
            kid = self._extract_custom_key_id(res)
            if kid is not None:
                self._domolink_guest_key_ids.add(kid)
                await self._persist_guest_key_ids()
        else:
            existing = await self._optional_get("wifi/custom_key/")
            if isinstance(existing, list):
                changed = False
                for ck in existing:
                    if not isinstance(ck, dict) or ck.get("id") is None:
                        continue
                    try:
                        kid = int(ck["id"])
                    except (TypeError, ValueError):
                        continue
                    params_obj = ck.get("params") if isinstance(ck.get("params"), dict) else {}
                    desc = str(
                        ck.get("description") or params_obj.get("description") or ""
                    ).strip()
                    if kid in self._domolink_guest_key_ids or desc.startswith("DomoLink"):
                        await self._raw_request("DELETE", f"wifi/custom_key/{kid}")
                        if kid in self._domolink_guest_key_ids:
                            self._domolink_guest_key_ids.discard(kid)
                            changed = True
                if changed:
                    await self._persist_guest_key_ids()

    async def async_reboot(self) -> None:
        """Reboot the Freebox Server."""
        await self._raw_request("POST", "system/reboot/")

    async def async_send_player_command(
        self, player: TvPlayer, command: RemoteCommand
    ) -> None:
        """Send remote key to a Freebox Player (via HTTP remote_control or mediactrl)."""
        fbx_key = _FREEBOX_REMOTE_KEYS.get(command)
        if not fbx_key:
            raise BoxUnsupportedActionError(f"Unsupported Freebox player command: {command}")

        if self.remote_code and player.ipv4:
            url = f"http://{player.ipv4}/pub/remote_control"
            try:
                async with self._session.get(
                    url,
                    params={"code": self.remote_code, "key": fbx_key},
                    timeout=aiohttp.ClientTimeout(total=3),
                ) as resp:
                    if resp.status >= 400:
                        raise BoxDriverError(f"Freebox Player HTTP {resp.status}")
                return
            except BoxDriverError:
                raise
            except Exception as err:
                raise classify_network_error(err, "Freebox Player remote failed") from err

        if player.api_id and command in ("play_pause", "vol_up", "vol_down", "mute"):
            action_map = {
                "play_pause": "play_pause",
                "vol_up": "volume_up",
                "vol_down": "volume_down",
                "mute": "mute",
            }
            await self._raw_request(
                "POST",
                f"player/{player.api_id}/api/v6/control/mediactrl/",
                json_body={"cmd": action_map[command]},
            )
            return

        raise BoxUnsupportedActionError(
            "Configurez le code télécommande Freebox dans les options pour piloter cette touche."
        )

    async def async_wake_on_lan(self, mac: str) -> None:
        """Trigger Freebox LAN WoL API and local UDP magic packet."""
        try:
            await self._raw_request("POST", "lan/wol/pub/", json_body={"mac": mac, "password": ""})
        except BoxDriverError:
            pass
        await async_send_wol(mac)

    async def async_set_host_blocked(self, mac: str, blocked: bool) -> None:
        """Create/update a DomoLink-owned single-MAC Freebox parental filter rule."""
        mac_up = mac.strip().upper()
        existing = await self._optional_get("parental/filter/")
        if isinstance(existing, list):
            for pf in existing:
                if not isinstance(pf, dict) or pf.get("id") is None:
                    continue
                macs = [str(m).upper() for m in (pf.get("macs") or [])]
                desc = str(pf.get("desc") or "").strip()
                # Only touch a single-MAC filter created by DomoLink so user multi-device filters are never altered
                if len(macs) == 1 and macs[0] == mac_up and desc.startswith("DomoLink"):
                    mode = "denied" if blocked else "allowed"
                    await self._raw_request(
                        "PUT",
                        f"parental/filter/{pf['id']}",
                        json_body={
                            "filter_state": mode,
                            "forced": True,
                            "forced_mode": mode,
                        },
                    )
                    return
        if blocked:
            await self._raw_request(
                "POST",
                "parental/filter/",
                json_body={
                    "macs": [mac_up],
                    "filter_state": "denied",
                    "forced": True,
                    "forced_mode": "denied",
                    "desc": f"DomoLink Block {mac_up}",
                },
            )

    async def async_add_static_lease(
        self, mac: str, ip: str, comment: str = ""
    ) -> None:
        """Create a static DHCP reservation on Freebox OS."""
        await self._raw_request(
            "POST",
            "dhcp/static_lease/",
            json_body={"mac": mac.strip().upper(), "ip": ip.strip(), "comment": comment},
        )

    async def async_delete_static_lease(self, mac: str) -> None:
        """Delete a static DHCP reservation on Freebox OS."""
        await self._raw_request("DELETE", f"dhcp/static_lease/{mac.strip().upper()}")

    async def async_rename_host(self, mac: str, new_name: str) -> None:
        """Rename a LAN host on Freebox OS."""
        host_id = f"ether-{mac.strip().lower()}"
        await self._raw_request(
            "PUT",
            f"lan/browser/pub/{host_id}",
            json_body={"primary_name": new_name.strip()},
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
        """Create a NAT port forwarding rule on Freebox OS."""
        await self._raw_request(
            "POST",
            "fw/redir/",
            json_body={
                "enabled": True,
                "comment": comment,
                "ip_proto": protocol.lower(),
                "wan_port_start": int(wan_port_start),
                "wan_port_end": int(wan_port_end or wan_port_start),
                "lan_ip": lan_ip.strip(),
                "lan_port": int(lan_port),
                "src_ip": "0.0.0.0",
            },
        )

    async def async_delete_nat_rule(self, rule_id: str) -> None:
        """Delete a NAT port forwarding rule on Freebox OS."""
        await self._raw_request("DELETE", f"fw/redir/{rule_id}")

    async def async_set_nat_rule_enabled(self, rule_id: str, enabled: bool) -> None:
        """Enable or disable a NAT port forwarding rule on Freebox OS."""
        await self._raw_request(
            "PUT",
            f"fw/redir/{rule_id}",
            json_body={"enabled": bool(enabled)},
        )

    async def async_fetch_exposure(self) -> BoxExposure | None:
        """Fetch WAN exposure posture on demand."""
        conn_cfg, vpn_wg_raw, upnp_raw, nat_raw = await asyncio.gather(
            self._optional_get("connection/config/"),
            self._optional_get("vpn/wireguard/"),
            self._optional_get("upnp/igd/config/"),
            self._optional_get("fw/redir/"),
        )
        rules: list[PortForwardRule] = []
        if isinstance(nat_raw, list):
            for nr in nat_raw:
                if isinstance(nr, dict) and nr.get("id") is not None:
                    rules.append(
                        PortForwardRule(
                            id=str(nr["id"]),
                            comment=str(nr.get("comment") or ""),
                            protocol=str(nr.get("ip_proto") or "tcp").upper(),
                            wan_port_start=safe_int(nr.get("wan_port_start"), 0),
                            wan_port_end=safe_int(nr.get("wan_port_end"), 0),
                            lan_ip=str(nr.get("lan_ip") or ""),
                            lan_port=safe_int(nr.get("lan_port"), 0),
                            enabled=bool(nr.get("enabled", True)),
                        )
                    )
        return self._build_exposure(conn_cfg, vpn_wg_raw, upnp_raw, rules)

    async def async_clear_calls(self) -> None:
        """Clear the Freebox call log."""
        await self._raw_request("POST", "call/log/delete_all/")
