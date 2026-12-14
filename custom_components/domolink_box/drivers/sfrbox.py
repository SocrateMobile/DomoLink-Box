"""SFR Box (NB6 / NB6VAC / Box 7 / Box 8 Fibre & DSL) local XML /api/1.0 driver."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urlparse

import aiohttp

from ..const import OP_SFR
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

_SFR_KEY_MAP: dict[RemoteCommand, str] = {
    "power": "POWER",
    "ok": "OK",
    "up": "UP",
    "down": "DOWN",
    "left": "LEFT",
    "right": "RIGHT",
    "back": "RETURN",
    "home": "HOME",
    "vol_up": "VUP",
    "vol_down": "VDOWN",
    "mute": "MUTE",
    "ch_up": "PUP",
    "ch_down": "PDOWN",
    "play_pause": "PLAYPAUSE",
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


def compute_sfr_auth_hash(
    token: str, username: str, password: str, method: str = "all"
) -> str:
    """Compute SFR Box HMAC-SHA256 authentication hash."""
    tok_bytes = token.encode("utf-8")
    pwd_sha = hashlib.sha256(password.encode("utf-8")).hexdigest().encode("utf-8")
    pwd_hmac = hmac.new(tok_bytes, pwd_sha, hashlib.sha256).hexdigest()

    if method == "passwd":
        return pwd_hmac

    usr_sha = hashlib.sha256(username.encode("utf-8")).hexdigest().encode("utf-8")
    usr_hmac = hmac.new(tok_bytes, usr_sha, hashlib.sha256).hexdigest()
    return usr_hmac + pwd_hmac


class SfrBoxDriver(BaseBoxDriver):
    """Async driver for SFR Box XML API (/api/1.0/)."""

    operator = OP_SFR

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
        self.token: str | None = None
        self._auth_lock = asyncio.Lock()
        self._prev_bytes_down: int | None = None
        self._prev_bytes_up: int | None = None
        self._prev_rate_ts: float | None = None

    async def _xml_call(
        self,
        api_method: str,
        *,
        http_method: str = "GET",
        params: dict[str, str] | None = None,
        require_auth: bool = False,
        retry_auth: bool = True,
    ) -> ET.Element:
        if require_auth and not self.token:
            await self.async_authenticate()

        query: dict[str, str] = {"method": api_method}
        if require_auth and self.token:
            query["token"] = self.token
        if params:
            query.update(params)

        redirect_location = ""
        raw = ""
        try:
            async with self._session.request(
                http_method,
                f"{self.base_url}/api/1.0/",
                params=query,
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
                    raw = await resp.text()
        except Exception as err:
            raise classify_network_error(
                err, f"SFR Box [{api_method}] connection error"
            ) from err

        if redirect_location:
            parsed = urlparse(redirect_location)
            try:
                async with self._session.request(
                    http_method,
                    redirect_location,
                    params=query if not parsed.query else None,
                    ssl=False,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    raw = await resp.text()
            except Exception as err:
                raise classify_network_error(
                    err, f"SFR Box [{api_method}] redirected connection error"
                ) from err

            if parsed.hostname:
                self.host = parsed.hostname
            if parsed.scheme in ("http", "https"):
                self.use_https = parsed.scheme == "https"
                self.port = parsed.port or (443 if self.use_https else 80)

        if len(raw) > 262144 or "<rsp" not in raw:
            raise BoxDriverError(f"SFR Box [{api_method}] returned invalid XML")

        try:
            root = ET.fromstring(raw)
        except ET.ParseError as err:
            raise BoxDriverError(f"SFR Box [{api_method}] XML parse error: {err}") from err

        if root.attrib.get("stat") != "ok":
            err_el = root.find("err")
            code = err_el.attrib.get("code", "") if err_el is not None else ""
            msg = err_el.attrib.get("msg", "API error") if err_el is not None else "API error"
            # Codes 115 / 201 / 204 indicate invalid/expired/required auth token
            if code in ("115", "201", "202", "204"):
                if require_auth and retry_auth and self.password:
                    self.token = None
                    await self.async_authenticate()
                    return await self._xml_call(
                        api_method,
                        http_method=http_method,
                        params=params,
                        require_auth=True,
                        retry_auth=False,
                    )
                raise BoxAuthError(f"SFR Box auth error ({code}): {msg}")
            raise BoxDriverError(f"SFR Box [{api_method}] error ({code}): {msg}")

        return root

    async def _authenticate_once(self) -> None:
        """Attempt a single SFR Box HMAC-SHA256 login against current (use_https, port)."""
        tok_root = await self._xml_call("auth.getToken", require_auth=False)
        auth_el = tok_root.find("auth")
        if auth_el is None or not auth_el.attrib.get("token"):
            raise BoxAuthError("SFR Box auth.getToken returned no token")

        raw_token = auth_el.attrib["token"]
        auth_method = auth_el.attrib.get("method", "all")
        if auth_method == "button":
            raise BoxAuthError(
                "SFR Box is set to physical button-only auth; enable password authentication in router settings"
            )

        digest = compute_sfr_auth_hash(raw_token, self.username, self.password, auth_method)
        chk_root = await self._xml_call(
            "auth.checkToken",
            params={"token": raw_token, "hash": digest},
            require_auth=False,
        )
        chk_el = chk_root.find("auth")
        self.token = (chk_el.attrib.get("token") if chk_el is not None else None) or raw_token

    async def async_authenticate(self) -> None:
        """Obtain and validate an SFR Box session token via HMAC-SHA256 with HTTP/HTTPS fallback."""
        if not self.password:
            raise BoxAuthError("SFR Box admin password is required")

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

    async def _optional_xml(self, api_method: str, *, require_auth: bool = False) -> ET.Element | None:
        try:
            return await self._xml_call(api_method, require_auth=require_auth)
        except BoxAuthError:
            raise
        except BoxDriverError:
            return None

    async def _probe_sfr_stb(self, ip: str) -> bool:
        """Probe SFR STB7/STB8 WebSocket on port 7682 (2s timeout)."""
        try:
            async with self._session.ws_connect(
                f"ws://{ip}:7682",
                timeout=aiohttp.ClientTimeout(total=2),
            ) as ws:
                await ws.send_str(
                    json.dumps({"Params": {"Token": "LAN", "Action": "GetStatus"}})
                )
                return True
        except Exception:
            return False

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch SFR Box state across XML methods and normalize into BoxSnapshot."""
        need_auth = bool(self.password)
        sys_root, wan_root, ftth_root, dsl_root, wlan_root, lan_root, voip_root, nat_root, lan_info_root, ddns_root = (
            await asyncio.gather(
                self._xml_call("system.getInfo", require_auth=False),
                self._xml_call("wan.getInfo", require_auth=False),
                self._optional_xml("ftth.getInfo", require_auth=False),
                self._optional_xml("dsl.getInfo", require_auth=False),
                self._optional_xml("wlan.getInfo", require_auth=need_auth),
                self._optional_xml("lan.getHostsList", require_auth=need_auth),
                self._optional_xml("voip.getCallhistoryList", require_auth=need_auth),
                self._optional_xml("nat.getRules", require_auth=need_auth),
                self._optional_xml("lan.getInfo", require_auth=False),
                self._optional_xml("ddns.getInfo", require_auth=need_auth),
            )
        )

        sys_el = sys_root.find("system")
        sys_attr = sys_el.attrib if sys_el is not None else {}
        temp_mv = safe_float(sys_attr.get("temperature"), -999.0)
        # SFR NB6 often reports temperature in millidegrees Celsius (e.g. 48500 -> 48.5°C)
        if temp_mv > 200:
            cpu_temp: float | None = round(temp_mv / 1000.0, 1)
        elif temp_mv > -50:
            cpu_temp = round(temp_mv, 1)
        else:
            cpu_temp = None

        prod = str(sys_attr.get("product_id") or "SFR Box")
        reboot_reason = str(sys_attr.get("reboot_reason") or "").strip() or None
        lan_ip: str | None = None
        if lan_info_root is not None and lan_info_root.find("lan") is not None:
            lan_ip = str(lan_info_root.find("lan").attrib.get("ip_addr") or "").strip() or None  # type: ignore[union-attr]
        dyndns_status: dict[str, bool] = {}
        if ddns_root is not None:
            for dd_el in ddns_root.findall(".//ddns"):
                da = dd_el.attrib
                if str(da.get("active") or "on").lower() in ("off", "0", "false"):
                    continue
                host_k = str(da.get("provider") or da.get("hostname") or "").strip()
                if host_k:
                    st_v = str(da.get("status") or "").strip().lower()
                    dyndns_status[host_k] = st_v in ("up", "ok", "updated", "connected", "good")

        device = BoxDeviceInfo(
            operator=OP_SFR,
            model_name=prod if prod.lower().startswith("sfr") else f"SFR Box ({prod})",
            firmware_version=str(sys_attr.get("version_mainfirmware") or ""),
            serial_or_uid=str(sys_attr.get("mac_addr") or "sfr"),
            uptime_seconds=safe_int(sys_attr.get("uptime")),
            cpu_temp_c=cpu_temp,
            last_reboot_reason=reboot_reason,
            dyndns_status=dyndns_status,
            lan_ip=lan_ip,
        )

        wan_el = wan_root.find("wan")
        wan_attr = wan_el.attrib if wan_el is not None else {}
        infra = str(wan_attr.get("infra") or sys_attr.get("net_infra") or "").lower()

        ftth_el = ftth_root.find("ftth") if ftth_root is not None else None
        ftth_attr = ftth_el.attrib if ftth_el is not None else {}
        ftth_up = str(ftth_attr.get("status") or "").lower() in ("up", "1", "true", "connected")

        down_kbps = 0.0
        up_kbps = 0.0
        if dsl_root is not None and dsl_root.find("dsl") is not None:
            dsl_attr = dsl_root.find("dsl").attrib  # type: ignore[union-attr]
            down_kbps = safe_float(dsl_attr.get("rate_down"))
            up_kbps = safe_float(dsl_attr.get("rate_up"))

        # SFR Fibre / Box 8 / Box 10+ (BOX10H-SER-r0) expose rates or cumulative bytes on wan/ftth/system
        if down_kbps <= 0.0:
            down_kbps = safe_float(
                wan_attr.get("rate_down")
                or wan_attr.get("rx_rate")
                or ftth_attr.get("rate_down")
                or ftth_attr.get("rx_rate")
                or sys_attr.get("rate_down")
            )
        if up_kbps <= 0.0:
            up_kbps = safe_float(
                wan_attr.get("rate_up")
                or wan_attr.get("tx_rate")
                or ftth_attr.get("rate_up")
                or ftth_attr.get("tx_rate")
                or sys_attr.get("rate_up")
            )

        raw_rx_bytes = (
            wan_attr.get("rx_bytes")
            or wan_attr.get("bytes_down")
            or ftth_attr.get("rx_bytes")
            or sys_attr.get("rx_bytes")
        )
        raw_tx_bytes = (
            wan_attr.get("tx_bytes")
            or wan_attr.get("bytes_up")
            or ftth_attr.get("tx_bytes")
            or sys_attr.get("tx_bytes")
        )
        bytes_down_total = safe_int(raw_rx_bytes) if raw_rx_bytes is not None else None
        bytes_up_total = safe_int(raw_tx_bytes) if raw_tx_bytes is not None else None
        now_ts = time.monotonic()
        if (
            (down_kbps <= 0.0 or up_kbps <= 0.0)
            and bytes_down_total is not None
            and bytes_up_total is not None
        ):
            if (
                self._prev_bytes_down is not None
                and self._prev_bytes_up is not None
                and self._prev_rate_ts is not None
            ):
                dt = max(0.5, now_ts - self._prev_rate_ts)
                if down_kbps <= 0.0 and bytes_down_total >= self._prev_bytes_down:
                    down_kbps = ((bytes_down_total - self._prev_bytes_down) * 8.0) / (dt * 1000.0)
                if up_kbps <= 0.0 and bytes_up_total >= self._prev_bytes_up:
                    up_kbps = ((bytes_up_total - self._prev_bytes_up) * 8.0) / (dt * 1000.0)
            self._prev_bytes_down = bytes_down_total
            self._prev_bytes_up = bytes_up_total
            self._prev_rate_ts = now_ts

        max_down_kbps = safe_float(
            wan_attr.get("max_down") or ftth_attr.get("max_down") or wan_attr.get("speed_down"),
            0.0,
        ) or None
        max_up_kbps = safe_float(
            wan_attr.get("max_up") or ftth_attr.get("max_up") or wan_attr.get("speed_up"),
            0.0,
        ) or None

        link_type = "ftth" if ("ftth" in infra or ftth_up) else ("xdsl" if "adsl" in infra or "vdsl" in infra or down_kbps > 0 else (infra or "unknown"))

        wan = WanStatus(
            connected=(str(wan_attr.get("status") or "").lower() == "up"),
            link_type=link_type,
            ipv4_address=str(wan_attr.get("ip_addr") or "") or None,
            ipv6_address=str(wan_attr.get("ipv6_addr") or "") or None,
            rate_down_kbps=round(down_kbps, 1),
            rate_up_kbps=round(up_kbps, 1),
            max_down_kbps=max_down_kbps,
            max_up_kbps=max_up_kbps,
            bytes_down_total=bytes_down_total,
            bytes_up_total=bytes_up_total,
        )

        wifi_on = False
        primary_ssid: str | None = None
        bands_active: list[str] = []
        if wlan_root is not None:
            w_el = wlan_root.find("wlan")
            if w_el is None:
                w_el = wlan_root.find("wifi")
            if w_el is not None:
                active_val = str(w_el.attrib.get("active") or w_el.attrib.get("enable") or "").lower()
                wifi_on = active_val in ("on", "1", "true", "up")
                primary_ssid = str(w_el.attrib.get("ssid") or "") or None
                for tag, band_lbl in (
                    ("wl0", "2.4GHz"),
                    ("wl24", "2.4GHz"),
                    ("wl5", "5GHz"),
                    ("wl6", "6GHz"),
                    ("ssid", "2.4GHz"),
                ):
                    sub = w_el.find(tag)
                    if sub is not None:
                        if not primary_ssid:
                            primary_ssid = str(sub.attrib.get("ssid") or sub.attrib.get("name") or "") or None
                        sub_en = str(sub.attrib.get("active") or sub.attrib.get("enable") or "on").lower()
                        if sub_en in ("on", "1", "true", "up") and band_lbl not in bands_active:
                            bands_active.append(band_lbl)
                if wifi_on and not bands_active:
                    bands_active = ["2.4GHz", "5GHz"]

        wifi = WifiStatus(
            enabled=wifi_on,
            bands_active=bands_active if wifi_on else [],
            ssid_primary=primary_ssid,
            guest_enabled=False,
        )

        hosts: list[LanHost] = []
        if lan_root is not None:
            host_nodes = list(lan_root.findall(".//host")) + list(lan_root.findall(".//client"))
            for h_el in host_nodes:
                ha = h_el.attrib
                mac = str(ha.get("mac") or ha.get("mac_addr") or "").upper()
                if not mac:
                    continue
                iface = str(ha.get("iface") or ha.get("type") or ha.get("link") or "").lower()
                conn_type = "wifi" if ("wl" in iface or "wifi" in iface) else (
                    "ethernet" if ("lan" in iface or "eth" in iface) else "unknown"
                )
                is_online = (
                    str(ha.get("status") or "").lower() in ("online", "up", "active", "1")
                    or str(ha.get("alive") or "").lower() in ("on", "1", "true")
                    or (ha.get("status") is None and ha.get("alive") is None)
                )
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(ha.get("name") or ha.get("hostname") or mac),
                        ipv4=str(ha.get("ip") or ha.get("ip_addr") or "") or None,
                        active=is_online,
                        connection_type=conn_type,
                        port_type="wifi" if conn_type == "wifi" else ("rj45" if conn_type == "ethernet" else None),
                        parent_node_id="gateway",
                        parent_node_name=device.model_name,
                    )
                )

        calls: list[CallEntry] = []
        if voip_root is not None:
            for c_el in voip_root.findall(".//call")[:30]:
                ca = c_el.attrib
                dir_raw = str(ca.get("direction") or "incoming").lower()
                dur = safe_int(ca.get("length") or ca.get("duration"))
                direction: CallDirection = (
                    "missed"
                    if ("in" in dir_raw and dur == 0 and ca.get("missed") in ("1", "true", None))
                    else ("outgoing" if "out" in dir_raw else "incoming")
                )
                ts = safe_int(ca.get("date"), 0)
                ts_iso = (
                    datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
                    if ts > 0
                    else str(ca.get("date") or "")
                )
                calls.append(
                    CallEntry(
                        timestamp_iso=ts_iso,
                        direction=direction,
                        number=str(ca.get("number") or "Inconnu"),
                        contact_name=None,
                        duration_seconds=dur,
                    )
                )

        # Repeaters & SFR TV Decoders discovery
        repeaters: list[WifiRepeater] = []
        stb_candidates: list[dict[str, str]] = []
        for h in hosts:
            hname = h.hostname.lower()
            if any(k in hname for k in ("repeater", "repeteur", "répéteur", "smart-wifi", "sfr-rep")):
                link_t: RepeaterLinkType = (
                    "wifi" if h.connection_type == "wifi" else ("ethernet" if h.connection_type == "ethernet" else "unknown")
                )
                repeaters.append(
                    WifiRepeater(
                        id=h.mac.replace(":", "").lower(),
                        name=h.hostname,
                        model="Répéteur Smart Wi-Fi SFR",
                        mac=h.mac,
                        ipv4=h.ipv4,
                        online=h.active,
                        link_type=link_t,
                    )
                )
            elif any(k in hname for k in ("stb", "decodeur", "décodeur", "box8-tv", "connect-tv", "sfr-tv")):
                stb_candidates.append(
                    {
                        "mac": h.mac,
                        "name": h.hostname,
                        "ip": h.ipv4 or "",
                        "active": "1" if h.active else "0",
                    }
                )

        stb_probes = await asyncio.gather(
            *[
                self._probe_sfr_stb(c["ip"])
                if c["active"] == "1" and c["ip"]
                else asyncio.sleep(0, result=False)
                for c in stb_candidates
            ],
            return_exceptions=True,
        )
        players: list[TvPlayer] = []
        for c, probe in zip(stb_candidates, stb_probes):
            active = c["active"] == "1"
            ws_ok = probe is True
            ip = c["ip"] or None
            pstate: PlayerPowerState = "on" if (active and ws_ok) else ("off" if not active else "unknown")
            players.append(
                TvPlayer(
                    id=c["mac"].replace(":", "").lower(),
                    name=c["name"],
                    model="Décodeur TV SFR",
                    mac=c["mac"],
                    ipv4=ip,
                    online=active,
                    power_state=pstate,
                    supports_remote=bool(ip and ws_ok),
                    supports_power_toggle=bool(ip and ws_ok),
                    supports_volume=bool(ip and ws_ok),
                )
            )

        line_diag = LineDiagnostics()
        if dsl_root is not None and dsl_root.find("dsl") is not None:
            dsl_a = dsl_root.find("dsl").attrib  # type: ignore[union-attr]
            if dsl_a.get("noise_down") is not None:
                line_diag.dsl_noise_down_db = round(safe_float(dsl_a.get("noise_down")), 1)
            if dsl_a.get("noise_up") is not None:
                line_diag.dsl_noise_up_db = round(safe_float(dsl_a.get("noise_up")), 1)
            if dsl_a.get("attenuation_down") is not None:
                line_diag.dsl_attn_down_db = round(safe_float(dsl_a.get("attenuation_down")), 1)
            if dsl_a.get("attenuation_up") is not None:
                line_diag.dsl_attn_up_db = round(safe_float(dsl_a.get("attenuation_up")), 1)

        nat_rules: list[PortForwardRule] = []
        if nat_root is not None:
            for r_el in nat_root.findall(".//rule"):
                ra = r_el.attrib
                nat_rules.append(
                    PortForwardRule(
                        id=str(ra.get("id") or ra.get("name") or ""),
                        comment=str(ra.get("name") or ""),
                        protocol=str(ra.get("proto") or "tcp").lower(),
                        wan_port_start=safe_int(ra.get("ext_port") or ra.get("dstport")),
                        wan_port_end=safe_int(ra.get("ext_port_end") or ra.get("ext_port") or ra.get("dstport")),
                        lan_ip=str(ra.get("dst_ip") or ""),
                        lan_port=safe_int(ra.get("dst_port") or ra.get("dstport")),
                        enabled=(str(ra.get("activated") or "on").lower() in ("on", "1", "true")),
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=need_auth,
            supports_guest_wifi=False,
            supports_guest_wifi_qr=False,
            supports_led_toggle=False,
            supports_wps=False,
            supports_call_log=(voip_root is not None),
            supports_temperature=(cpu_temp is not None),
            supports_repeaters=bool(repeaters),
            supports_tv_players=bool(players),
            supports_player_remote=any(p.supports_remote for p in players),
            supports_repeater_reboot=False,
            supports_wol=True,
            supports_line_diagnostics=(line_diag.dsl_noise_down_db is not None),
            supports_nat_rules=bool(nat_rules),
            supports_wifi_schedule=True,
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
        )

    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Enable or disable Wi-Fi on SFR Box."""
        if guest:
            raise BoxDriverError("Guest Wi-Fi toggle is not exposed by SFR XML API v1.0")
        method = "wlan.enable" if enabled else "wlan.disable"
        await self._xml_call(method, http_method="POST", require_auth=True)

    async def async_send_player_command(
        self, player: TvPlayer, command: RemoteCommand
    ) -> None:
        """Send ButtonEvent JSON over WebSocket port 7682 to SFR STB7/STB8."""
        if not player.ipv4:
            raise BoxUnsupportedActionError("IP address missing for SFR TV decoder")
        key_name = _SFR_KEY_MAP.get(command)
        if not key_name:
            raise BoxUnsupportedActionError(f"Unsupported SFR TV command: {command}")
        payload = {
            "Params": {
                "Token": "LAN",
                "DeviceSoftVersion": "11.2.2",
                "Action": "ButtonEvent",
                "Press": [key_name],
                "DeviceModel": "HomeAssistant",
            }
        }
        try:
            async with self._session.ws_connect(
                f"ws://{player.ipv4}:7682",
                timeout=aiohttp.ClientTimeout(total=3),
            ) as ws:
                await ws.send_str(json.dumps(payload))
        except Exception as err:
            raise classify_network_error(err, "SFR TV remote control failed") from err

    async def async_reboot(self) -> None:
        """Trigger SFR Box reboot."""
        await self._xml_call("system.reboot", http_method="POST", require_auth=True)
