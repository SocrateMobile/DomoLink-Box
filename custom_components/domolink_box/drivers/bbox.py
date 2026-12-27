"""Bouygues Telecom Bbox (Must / Ultym / Wi-Fi 6 / 6E / 7) local /api/v1 driver."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import Any
from urllib.parse import urlparse

import aiohttp

_LOGGER = logging.getLogger(__name__)

from ..const import OP_BBOX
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
    is_dns_error,
    safe_float,
    safe_int,
)

_BBOX_REMOTE_KEYS: dict[RemoteCommand, str] = {
    "power": "POWER",
    "ok": "OK",
    "up": "UP",
    "down": "DOWN",
    "left": "LEFT",
    "right": "RIGHT",
    "back": "BACK",
    "home": "HOME",
    "vol_up": "VOLUME_UP",
    "vol_down": "VOLUME_DOWN",
    "mute": "MUTE",
    "ch_up": "CHANNEL_UP",
    "ch_down": "CHANNEL_DOWN",
    "play_pause": "PLAY_PAUSE",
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
        self._auth_generation: int = 0
        self._auth_lock = asyncio.Lock()
        self._req_sem = asyncio.Semaphore(4)

    async def _authenticate_once(self) -> None:
        """Attempt a single Bbox login against current (use_https, port)."""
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
        self._auth_generation += 1

    async def async_authenticate(self) -> None:
        """Authenticate against POST /api/v1/login with HTTP/HTTPS fallback."""
        if not self.password:
            raise BoxAuthError("Bbox admin password is required")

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
        max_attempts = 2 if method.upper() == "GET" else 1
        status = 0

        for attempt in range(max_attempts):
            used_gen = self._auth_generation
            try:
                async with self._req_sem:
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
                                # Prevent thundering-herd re-login when parallel calls hit 401 together
                                if self._auth_generation == used_gen:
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

                        if status >= 500 and attempt < max_attempts - 1:
                            _LOGGER.debug("Bbox [%s %s] HTTP %s, retrying once", method, path, status)
                            await asyncio.sleep(0.35)
                            continue

                        if status >= 400:
                            raise BoxDriverError(f"Bbox HTTP {status} on {method} {path}")

                        if status == 204:
                            return {}
                        text_fn = getattr(resp, "text", None)
                        raw_text: Any = await text_fn() if callable(text_fn) else None
                        if isinstance(raw_text, str):
                            if not raw_text.strip():
                                raise ValueError(f"empty body (HTTP {status})")
                            return json.loads(raw_text)
                        return await resp.json(content_type=None)
            except (BoxAuthError, BoxDriverError):
                raise
            except (json.JSONDecodeError, ValueError, aiohttp.ClientError, TimeoutError) as err:
                if attempt < max_attempts - 1:
                    _LOGGER.debug("Bbox [%s %s] transient failure (HTTP %s), retrying: %s", method, path, status, err)
                    await asyncio.sleep(0.35)
                    continue
                raise classify_network_error(err, f"Bbox [{method} {path}] error (HTTP {status or 'n/a'})") from err
            except Exception as err:
                raise classify_network_error(err, f"Bbox [{method} {path}] error") from err

        return {}

    async def _optional_get(self, path: str) -> dict[str, Any]:
        try:
            return _unwrap_bbox(await self._api_request("GET", path))
        except (BoxAuthError, BoxDriverError):
            return {}

    async def _fetch_btoken_params(self) -> dict[str, str] | None:
        """Fetch Bbox CSRF/action token (btoken) when exposed by the firmware."""
        try:
            tok_raw = _unwrap_bbox(await self._api_request("GET", "device/token"))
        except BoxDriverError:
            return None
        btoken = str(((tok_raw.get("device") or {}).get("token")) or "")
        return {"btoken": btoken} if btoken else None

    async def _probe_bbox_tv(self, ip: str) -> dict[str, Any]:
        """Probe Bbox TV local API on port 8080 (2s timeout)."""
        try:
            async with self._session.get(
                f"http://{ip}:8080/api.bbox.lan/v0/media",
                timeout=aiohttp.ClientTimeout(total=2),
            ) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    if isinstance(data, dict):
                        return data
        except Exception:
            pass
        return {}

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch Bbox state across /api/v1 endpoints and build BoxSnapshot."""
        dev_raw, wan_ip_raw, wan_stats_raw, wifi_raw, hosts_raw, disp_raw, calls_raw, nat_raw, dhcp_raw, lan_ip_raw, ddns_raw = (
            await asyncio.gather(
                self._api_request("GET", "device"),
                self._optional_get("wan/ip"),
                self._optional_get("wan/ip/stats"),
                self._optional_get("wireless"),
                self._optional_get("hosts"),
                self._optional_get("device/display"),
                self._optional_get("voip/fullcalllog"),
                self._optional_get("nat/rules"),
                self._optional_get("dhcp/clients"),
                self._optional_get("lan/ip"),
                self._optional_get("services/dyndns"),
            )
        )

        dev = (_unwrap_bbox(dev_raw).get("device") or {})
        disp = (disp_raw.get("display") or {})
        temp_val = dev.get("temperature", {}).get("current") if isinstance(dev.get("temperature"), dict) else dev.get("temperature")
        cpu_temp = safe_float(temp_val, -999.0)
        led_lum = safe_int(disp.get("luminosity"), -1) if disp else -1

        reboot_reason = str(dev.get("rebootreason") or dev.get("lastrebootreason") or "").strip() or None
        ra_raw = dev.get("remoteaccess")
        remote_access_enabled: bool | None = None
        if isinstance(ra_raw, dict) and "enable" in ra_raw:
            remote_access_enabled = safe_int(ra_raw.get("enable")) == 1
        elif isinstance(ra_raw, (bool, int)):
            remote_access_enabled = bool(ra_raw)

        lan_ip_node = ((lan_ip_raw.get("lan") or {}).get("ip") or {}) if isinstance(lan_ip_raw, dict) else {}
        lan_ip = str(lan_ip_node.get("address") or lan_ip_node.get("ipaddress") or "").strip() or None
        dyndns_status: dict[str, bool] = {}
        ddns_items = ddns_raw.get("dyndns") if isinstance(ddns_raw, dict) else None
        if isinstance(ddns_items, list):
            for item in ddns_items:
                if not isinstance(item, dict):
                    continue
                if item.get("enable") in (0, False, "0"):
                    continue
                host_k = str(item.get("service") or item.get("provider") or item.get("hostname") or "").strip()
                if host_k:
                    st_v = str(item.get("status") or item.get("state") or "").strip().lower()
                    dyndns_status[host_k] = st_v in ("ok", "up", "updated", "connected", "1", "true", "good")

        device = BoxDeviceInfo(
            operator=OP_BBOX,
            model_name=str(dev.get("modelname") or "Bouygues Bbox"),
            firmware_version=str(dev.get("mainfirmwareversion") or dev.get("runningfirmwareversion") or ""),
            serial_or_uid=str(dev.get("serialnumber") or "bbox"),
            uptime_seconds=safe_int(dev.get("uptime")),
            cpu_temp_c=round(cpu_temp, 1) if cpu_temp > -100 else None,
            led_enabled=(led_lum > 0) if led_lum >= 0 else None,
            last_reboot_reason=reboot_reason,
            remote_access_enabled=remote_access_enabled,
            dyndns_status=dyndns_status,
            lan_ip=lan_ip,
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

        radio_enable = radio.get("enable")
        root_enable = w_root.get("enable")
        primary_ssid_flags: list[int] = []
        for b_key in ("24", "5", "6"):
            blk = ssid_block.get(b_key)
            if isinstance(blk, dict):
                if blk.get("enable") is not None:
                    primary_ssid_flags.append(safe_int(blk.get("enable")))
                elif isinstance(blk.get("id"), dict) and blk["id"].get("enable") is not None:
                    primary_ssid_flags.append(safe_int(blk["id"].get("enable")))

        if root_enable is not None:
            wifi_on = safe_int(root_enable) == 1
        elif radio_enable is not None:
            wifi_on = safe_int(radio_enable) == 1
        elif bands or any(isinstance(radio.get(k), dict) for k in ("24", "5", "6")):
            wifi_on = bool(bands)
        elif primary_ssid_flags:
            wifi_on = any(flag == 1 for flag in primary_ssid_flags)
        else:
            wifi_on = False

        if wifi_on and primary_ssid_flags and not any(flag == 1 for flag in primary_ssid_flags):
            wifi_on = False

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
                w_obj = h.get("wireless") if isinstance(h.get("wireless"), dict) else {}
                e_obj = h.get("ethernet") if isinstance(h.get("ethernet"), dict) else {}
                rssi = safe_int(w_obj.get("rssi"), 0) or None
                raw_band = str(w_obj.get("band") or "").lower()
                wifi_band = (
                    "2.4 GHz" if "2" in raw_band else ("5 GHz" if "5" in raw_band else ("6 GHz" if "6" in raw_band else None))
                )
                eth_speed = safe_int(e_obj.get("speed") or h.get("speed"), 0) or None
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(h.get("hostname") or mac),
                        ipv4=str(h.get("ipaddress") or "") or None,
                        active=(safe_int(h.get("active")) == 1),
                        connection_type=conn_type,
                        rssi_dbm=rssi,
                        wifi_band=wifi_band,
                        link_speed_mbps=eth_speed,
                        port_type="wifi" if conn_type == "wifi" else ("rj45" if conn_type == "ethernet" else None),
                        parent_node_id="gateway",
                        parent_node_name=device.model_name,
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

        # Repeaters & Bbox TV discovery
        repeaters: list[WifiRepeater] = []
        stb_candidates: list[dict[str, Any]] = []
        if isinstance(host_list, list):
            for h in host_list:
                if not isinstance(h, dict):
                    continue
                mac = str(h.get("macaddress") or "").upper()
                if not mac:
                    continue
                hname = str(h.get("hostname") or "").lower()
                dtype = str(h.get("devicetype") or "").lower()
                link = str(h.get("link") or "").lower()
                ip = str(h.get("ipaddress") or "") or None
                active = safe_int(h.get("active")) == 1
                rssi = safe_int((h.get("wireless") or {}).get("rssi"), 0) or None if isinstance(h.get("wireless"), dict) else None

                if any(k in hname or k in dtype for k in ("repeater", "repeteur", "répéteur", "extender", "bbox-rep")):
                    link_t: RepeaterLinkType = (
                        "wifi" if ("wifi" in link or "wireless" in link) else ("ethernet" if "eth" in link else "unknown")
                    )
                    repeaters.append(
                        WifiRepeater(
                            id=mac.replace(":", "").lower(),
                            name=str(h.get("hostname") or "Répéteur Wi-Fi Bbox"),
                            model="Répéteur Wi-Fi Bouygues",
                            mac=mac,
                            ipv4=ip,
                            online=active,
                            link_type=link_t,
                            signal_dbm=rssi,
                        )
                    )
                elif dtype == "stb" or any(k in hname or k in dtype for k in ("bbox-tv", "bboxtv", "miami", "brooklyn", "bbox4k", "mstb")):
                    stb_candidates.append(h)

        tv_probes = await asyncio.gather(
            *[
                self._probe_bbox_tv(str(c.get("ipaddress")))
                if safe_int(c.get("active")) == 1 and c.get("ipaddress")
                else asyncio.sleep(0, result={})
                for c in stb_candidates
            ],
            return_exceptions=True,
        )
        players: list[TvPlayer] = []
        for c, probe in zip(stb_candidates, tv_probes):
            mac = str(c.get("macaddress") or "").upper()
            ip = str(c.get("ipaddress") or "") or None
            active = safe_int(c.get("active")) == 1
            probe_dict = probe if isinstance(probe, dict) else {}
            pstate: PlayerPowerState = (
                "on" if (active and probe_dict) else ("off" if not active else "unknown")
            )
            players.append(
                TvPlayer(
                    id=mac.replace(":", "").lower(),
                    name=str(c.get("hostname") or "Décodeur Bbox TV"),
                    model="Décodeur Bbox TV",
                    mac=mac,
                    ipv4=ip,
                    online=active,
                    power_state=pstate,
                    current_app=str(probe_dict.get("mediaService") or "") or None,
                    current_channel=str(probe_dict.get("mediaTitle") or "") or None,
                    supports_remote=bool(ip and probe_dict),
                    supports_power_toggle=bool(ip and probe_dict),
                    supports_volume=bool(ip and probe_dict),
                )
            )

        nat_rules: list[PortForwardRule] = []
        nat_root = nat_raw.get("nat") if isinstance(nat_raw.get("nat"), dict) else nat_raw
        raw_nat = nat_root.get("rules") if isinstance(nat_root.get("rules"), list) else []
        for nr in raw_nat:
            if isinstance(nr, dict):
                w_port = safe_int(nr.get("external_port") or nr.get("extport"))
                nat_rules.append(
                    PortForwardRule(
                        id=str(nr.get("id") or ""),
                        comment=str(nr.get("description") or nr.get("name") or ""),
                        protocol=str(nr.get("ipprotocol") or nr.get("protocol") or "tcp").lower(),
                        wan_port_start=w_port,
                        wan_port_end=w_port,
                        lan_ip=str(nr.get("ipaddress") or nr.get("dstip") or ""),
                        lan_port=safe_int(nr.get("internal_port") or nr.get("dstport")),
                        enabled=(safe_int(nr.get("enable"), 1) == 1),
                    )
                )

        dhcp_leases: list[StaticDhcpLease] = []
        dhcp_root = dhcp_raw.get("dhcp") if isinstance(dhcp_raw.get("dhcp"), dict) else dhcp_raw
        raw_dhcp = (
            dhcp_root.get("clients")
            if isinstance(dhcp_root.get("clients"), list)
            else (dhcp_root.get("leases") if isinstance(dhcp_root.get("leases"), list) else [])
        )
        for dl in raw_dhcp:
            if isinstance(dl, dict) and (dl.get("static") or "static" in str(dl.get("leasetype") or "").lower()):
                dhcp_leases.append(
                    StaticDhcpLease(
                        mac=str(dl.get("macaddress") or "").upper(),
                        ip=str(dl.get("ipaddress") or ""),
                        hostname=str(dl.get("hostname") or ""),
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=bool(guest_blk),
            supports_guest_wifi_qr=bool(wifi.guest_ssid and wifi.guest_key),
            supports_led_toggle=bool(disp),
            supports_wps=True,
            supports_call_log=bool(call_list),
            supports_temperature=(device.cpu_temp_c is not None),
            supports_repeaters=bool(repeaters),
            supports_tv_players=bool(players),
            supports_player_remote=any(p.supports_remote for p in players),
            supports_repeater_reboot=False,
            supports_wol=True,
            supports_nat_rules=bool(nat_rules),
            supports_dhcp_static=bool(dhcp_leases),
            supports_wifi_schedule=True,
            supports_nat_write=True,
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
            nat_rules=nat_rules,
            dhcp_leases=dhcp_leases,
        )

    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Enable or disable Bbox primary or guest Wi-Fi."""
        val = "1" if enabled else "0"
        params = await self._fetch_btoken_params()
        if guest:
            await self._api_request("PUT", "wireless", data={"guest.enable": val}, params=params)
        else:
            await self._api_request("PUT", "wireless", data={"radio.enable": val}, params=params)

    async def async_start_wps(self) -> None:
        """Trigger a 120s WPS Push-Button pairing window on Bbox."""
        params = await self._fetch_btoken_params()
        try:
            await self._api_request("POST", "wireless/wps", params=params)
        except BoxDriverError:
            await self._api_request("PUT", "wireless/wps", data={"state": "1"}, params=params)

    async def async_set_led(self, enabled: bool) -> None:
        """Toggle Bbox front-panel LED luminosity."""
        params = await self._fetch_btoken_params()
        await self._api_request(
            "PUT",
            "device/display",
            data={"luminosity": "100" if enabled else "0"},
            params=params,
        )

    async def async_reboot(self) -> None:
        """Fetch Bbox device action token (btoken) and reboot."""
        params = await self._fetch_btoken_params()
        await self._api_request("POST", "device/reboot", params=params)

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
        """Create a NAT port forwarding rule on Bbox."""
        params = await self._fetch_btoken_params()
        await self._api_request(
            "POST",
            "nat/rules",
            data={
                "description": comment,
                "enable": "1",
                "ipprotocol": protocol.lower(),
                "protocol": protocol.lower(),
                "ipaddress": lan_ip.strip(),
                "external_port": str(wan_port_start),
                "internal_port": str(lan_port),
            },
            params=params,
        )

    async def async_delete_nat_rule(self, rule_id: str) -> None:
        """Delete a NAT port forwarding rule on Bbox."""
        params = await self._fetch_btoken_params()
        await self._api_request("DELETE", f"nat/rules/{rule_id}", params=params)

    async def async_send_player_command(
        self, player: TvPlayer, command: RemoteCommand
    ) -> None:
        """Send remote key to Bbox TV local API on port 8080."""
        if not player.ipv4:
            raise BoxUnsupportedActionError("IP address missing for Bbox TV")
        key_name = _BBOX_REMOTE_KEYS.get(command)
        if not key_name:
            raise BoxUnsupportedActionError(f"Unsupported Bbox TV command: {command}")
        try:
            async with self._session.post(
                f"http://{player.ipv4}:8080/api.bbox.lan/v0/userinterface/remotecontroller",
                json={"key": {"keyName": key_name, "keyType": "short"}},
                timeout=aiohttp.ClientTimeout(total=3),
            ) as resp:
                if resp.status >= 400:
                    raise BoxDriverError(f"Bbox TV HTTP {resp.status}")
        except BoxDriverError:
            raise
        except Exception as err:
            raise classify_network_error(err, "Bbox TV remote control failed") from err
