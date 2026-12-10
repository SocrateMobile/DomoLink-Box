"""SFR Box (NB6 / NB6VAC / Box 7 / Box 8 Fibre & DSL) local XML /api/1.0 driver."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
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

    async def async_authenticate(self) -> None:
        """Obtain and validate an SFR Box session token via HMAC-SHA256."""
        if not self.password:
            raise BoxAuthError("SFR Box admin password is required")

        async with self._auth_lock:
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

    async def _optional_xml(self, api_method: str, *, require_auth: bool = False) -> ET.Element | None:
        try:
            return await self._xml_call(api_method, require_auth=require_auth)
        except BoxAuthError:
            raise
        except BoxDriverError:
            return None

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch SFR Box state across XML methods and normalize into BoxSnapshot."""
        need_auth = bool(self.password)
        sys_root, wan_root, ftth_root, dsl_root, wlan_root, lan_root, voip_root = (
            await asyncio.gather(
                self._xml_call("system.getInfo", require_auth=False),
                self._xml_call("wan.getInfo", require_auth=False),
                self._optional_xml("ftth.getInfo", require_auth=False),
                self._optional_xml("dsl.getInfo", require_auth=False),
                self._optional_xml("wlan.getInfo", require_auth=need_auth),
                self._optional_xml("lan.getHostsList", require_auth=need_auth),
                self._optional_xml("voip.getCallhistoryList", require_auth=need_auth),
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
        device = BoxDeviceInfo(
            operator=OP_SFR,
            model_name=prod if prod.lower().startswith("sfr") else f"SFR Box ({prod})",
            firmware_version=str(sys_attr.get("version_mainfirmware") or ""),
            serial_or_uid=str(sys_attr.get("mac_addr") or "sfr"),
            uptime_seconds=safe_int(sys_attr.get("uptime")),
            cpu_temp_c=cpu_temp,
        )

        wan_el = wan_root.find("wan")
        wan_attr = wan_el.attrib if wan_el is not None else {}
        infra = str(wan_attr.get("infra") or "").lower()

        down_kbps = 0.0
        up_kbps = 0.0
        if dsl_root is not None and dsl_root.find("dsl") is not None:
            dsl_attr = dsl_root.find("dsl").attrib  # type: ignore[union-attr]
            down_kbps = safe_float(dsl_attr.get("rate_down"))
            up_kbps = safe_float(dsl_attr.get("rate_up"))

        ftth_up = False
        if ftth_root is not None and ftth_root.find("ftth") is not None:
            ftth_up = ftth_root.find("ftth").attrib.get("status") == "up"  # type: ignore[union-attr]

        link_type = "ftth" if ("ftth" in infra or ftth_up) else ("xdsl" if "adsl" in infra or "vdsl" in infra or down_kbps > 0 else (infra or "unknown"))

        wan = WanStatus(
            connected=(str(wan_attr.get("status") or "").lower() == "up"),
            link_type=link_type,
            ipv4_address=str(wan_attr.get("ip_addr") or "") or None,
            ipv6_address=str(wan_attr.get("ipv6_addr") or "") or None,
            rate_down_kbps=round(down_kbps, 1),
            rate_up_kbps=round(up_kbps, 1),
        )

        wifi_on = False
        primary_ssid: str | None = None
        if wlan_root is not None and wlan_root.find("wlan") is not None:
            w_el = wlan_root.find("wlan")
            wifi_on = (w_el.attrib.get("active") == "on")  # type: ignore[union-attr]
            wl0 = w_el.find("wl0")  # type: ignore[union-attr]
            if wl0 is not None:
                primary_ssid = str(wl0.attrib.get("ssid") or "") or None

        wifi = WifiStatus(
            enabled=wifi_on,
            bands_active=["2.4GHz", "5GHz"] if wifi_on else [],
            ssid_primary=primary_ssid,
            guest_enabled=False,
        )

        hosts: list[LanHost] = []
        if lan_root is not None:
            for h_el in lan_root.findall(".//host"):
                ha = h_el.attrib
                mac = str(ha.get("mac") or "").upper()
                if not mac:
                    continue
                iface = str(ha.get("iface") or ha.get("type") or "").lower()
                conn_type = "wifi" if ("wl" in iface or "wifi" in iface) else (
                    "ethernet" if ("lan" in iface or "eth" in iface) else "unknown"
                )
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(ha.get("name") or mac),
                        ipv4=str(ha.get("ip") or "") or None,
                        active=(str(ha.get("status") or "online").lower() in ("online", "up", "1")),
                        connection_type=conn_type,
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

        capabilities = BoxCapabilities(
            supports_wifi_toggle=need_auth,
            supports_guest_wifi=False,
            supports_guest_wifi_qr=False,
            supports_led_toggle=False,
            supports_wps=False,
            supports_call_log=(voip_root is not None),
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
        """Enable or disable Wi-Fi on SFR Box."""
        if guest:
            raise BoxDriverError("Guest Wi-Fi toggle is not exposed by SFR XML API v1.0")
        method = "wlan.enable" if enabled else "wlan.disable"
        await self._xml_call(method, http_method="POST", require_auth=True)

    async def async_reboot(self) -> None:
        """Trigger SFR Box reboot."""
        await self._xml_call("system.reboot", http_method="POST", require_auth=True)
