"""SFR Box (NB6 / NB6VAC / Box 7 / Box 8 Fibre & DSL) local XML /api/1.0 driver."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import aiohttp

from ..const import OP_SFR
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
        auth_token: str = "",
    ) -> None:
        super().__init__(session, host=host, port=port, use_https=use_https)
        self.username = username or "admin"
        self.password = password
        self.token: str | None = auth_token.strip() or None
        self._gwapi_token: str | None = None
        self._use_gwapi_only: bool = False
        self._cookies: dict[str, str] = {}
        self._auth_lock = asyncio.Lock()
        self._gwapi_auth_lock = asyncio.Lock()
        self._req_sem = asyncio.Semaphore(4)
        self._prev_bytes_down: int | None = None
        self._prev_bytes_up: int | None = None
        self._prev_rate_ts: float | None = None
        self._upnp_probed: bool = False
        self._upnp_control_url: str | None = None
        self._upnp_service_type: str = "urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1"

    def _capture_cookies(self, resp: Any) -> None:
        """Capture Set-Cookie session tokens returned by SFR HTTPD for /gwapi/ reuse."""
        cookies = getattr(resp, "cookies", None)
        if cookies:
            for k, morsel in cookies.items():
                val = str(getattr(morsel, "value", morsel))
                if val:
                    self._cookies[str(k)] = val
        headers = getattr(resp, "headers", None)
        if headers and hasattr(headers, "getall"):
            for raw_cookie in headers.getall("Set-Cookie", []):
                first_part = str(raw_cookie).split(";", 1)[0].strip()
                if "=" in first_part:
                    k, v = first_part.split("=", 1)
                    if v.strip():
                        self._cookies[k.strip()] = v.strip()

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
            async with self._req_sem:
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
                        self._capture_cookies(resp)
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
                    self._capture_cookies(resp)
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
            # Codes 115 / 201-206 or any auth.checkToken rejection indicate auth failure (112 = method not found)
            if code in ("115", "201", "202", "203", "204", "205", "206") or api_method == "auth.checkToken":
                if code in ("115", "201", "202", "204") and require_auth and retry_auth and self.password:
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
        try:
            chk_root = await self._xml_call(
                "auth.checkToken",
                params={"token": raw_token, "hash": digest},
                require_auth=False,
            )
        except BoxAuthError as first_auth_err:
            # Some SFR Box 8 firmwares report method="passwd" while accepting "all" (or vice versa)
            alt_method = "all" if auth_method == "passwd" else "passwd"
            alt_digest = compute_sfr_auth_hash(raw_token, self.username, self.password, alt_method)
            try:
                chk_root = await self._xml_call(
                    "auth.checkToken",
                    params={"token": raw_token, "hash": alt_digest},
                    require_auth=False,
                )
            except BoxAuthError:
                # SFR Box 10+ (BOX10H-SER-r0) rejects legacy XML auth.checkToken (error 116)
                # and authenticates via POST /gwapi/auth/login instead.
                if await self._authenticate_gwapi():
                    self._use_gwapi_only = True
                    self.token = None
                    return
                raise first_auth_err
        chk_el = chk_root.find("auth")
        self.token = (chk_el.attrib.get("token") if chk_el is not None else None) or raw_token

    @staticmethod
    async def async_request_button_token(
        session: aiohttp.ClientSession,
        host: str,
        port: int = 80,
        use_https: bool = False,
    ) -> tuple[str, str]:
        """Request a temporary SFR Box token for physical WPS/service button pairing."""
        tmp = SfrBoxDriver(session, host=host, port=port, use_https=use_https)
        orig_https, orig_port = tmp.use_https, tmp.port
        try:
            tok_root = await tmp._xml_call("auth.getToken", require_auth=False)
        except (BoxAuthError, BoxDnsError):
            raise
        except BoxDriverError as primary_err:
            tok_root = None
            last_err: BoxDriverError = primary_err
            for alt_https, alt_port in tmp._alternate_endpoints():
                tmp.use_https = alt_https
                tmp.port = alt_port
                try:
                    tok_root = await tmp._xml_call("auth.getToken", require_auth=False)
                    break
                except (BoxAuthError, BoxDnsError):
                    tmp.use_https = orig_https
                    tmp.port = orig_port
                    raise
                except BoxDriverError as err:
                    last_err = err
            if tok_root is None:
                raise last_err
        auth_el = tok_root.find("auth")
        if auth_el is None or not auth_el.attrib.get("token"):
            raise BoxAuthError("SFR Box auth.getToken returned no token")
        return str(auth_el.attrib["token"]), str(auth_el.attrib.get("method", "all"))

    @staticmethod
    async def async_check_button_token(
        session: aiohttp.ClientSession,
        host: str,
        port: int = 80,
        use_https: bool = False,
        token: str = "",
    ) -> tuple[str, str | None]:
        """Check whether the user has pressed the physical WPS/service button on the SFR Box."""
        tmp = SfrBoxDriver(session, host=host, port=port, use_https=use_https)
        try:
            chk_root = await tmp._xml_call(
                "auth.checkToken",
                params={"token": token},
                require_auth=False,
            )
        except BoxAuthError as err:
            msg = str(err)
            if any(f"({c})" in msg for c in ("115", "201", "202", "204")):
                return "pending", None
            return "denied", None
        chk_el = chk_root.find("auth")
        validated = (chk_el.attrib.get("token") if chk_el is not None else None) or token
        return "granted", str(validated)

    async def async_authenticate(self) -> None:
        """Obtain and validate an SFR Box session token via HMAC-SHA256, WPS button, or public read-only."""
        if not self.password:
            if self.username == "__readonly__":
                # Public read-only mode (system.getInfo / wan.getInfo / ftth.getInfo) without credentials
                await self._xml_call("system.getInfo", require_auth=False)
                return
            if not self.token:
                raise BoxAuthError("SFR Box admin password or WPS button token is required")
            # Validate stored button-paired token without regenerating a password hash
            async with self._auth_lock:
                chk_root = await self._xml_call(
                    "auth.checkToken",
                    params={"token": self.token},
                    require_auth=False,
                )
                chk_el = chk_root.find("auth")
                self.token = (
                    (chk_el.attrib.get("token") if chk_el is not None else None)
                    or self.token
                )
                return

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
        except (BoxAuthError, BoxDriverError):
            return None

    async def _authenticate_gwapi(self) -> bool:
        """Authenticate against SFR Box 10+ POST /gwapi/auth/login and store Bearer token + cookies."""
        if not self.password:
            return False
        async with self._gwapi_auth_lock:
            if self._gwapi_token:
                return True
            payloads = [
                {"username": self.username, "password": self.password},
                {"password": self.password},
                {"login": self.username, "password": self.password},
            ]
            for body in payloads:
                try:
                    async with self._session.post(
                        f"{self.base_url}/gwapi/auth/login",
                        json=body,
                        headers={"Accept": "application/json, */*", "Content-Type": "application/json"},
                        ssl=False,
                        timeout=aiohttp.ClientTimeout(total=8),
                    ) as resp:
                        self._capture_cookies(resp)
                        if resp.status != 200:
                            continue
                        data = await resp.json(content_type=None)
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                res = data.get("result")
                if isinstance(res, dict) and str(res.get("status") or "").upper() != "SUCCESS":
                    continue
                tok = str((data.get("data") or {}).get("token") or "").strip()
                if tok:
                    self._gwapi_token = tok
                    return True
                if self._cookies:
                    return True
            return False

    async def _optional_gwapi(self, path: str, *, retry_auth: bool = True) -> Any:
        """Query SFR Box 10+ JSON /gwapi/ endpoint (returns dict or list; never raises on older boxes)."""
        if not self._gwapi_token and self.password:
            await self._authenticate_gwapi()

        clean = path.lstrip("/")
        headers: dict[str, str] = {"Accept": "application/json, */*"}
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        auth_tok = self._gwapi_token or self.token
        used_gw_tok = self._gwapi_token
        if auth_tok:
            headers["Authorization"] = f"Bearer {auth_tok}"
            headers["X-Auth-Token"] = auth_tok
        try:
            async with self._req_sem:
                async with self._session.get(
                    f"{self.base_url}/gwapi/{clean}",
                    headers=headers,
                    ssl=False,
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    status = resp.status
                    if status in (401, 403) and retry_auth and self.password:
                        # Avoid thundering-herd re-login when parallel /gwapi/ calls expire together
                        if self._gwapi_token == used_gw_tok:
                            self._gwapi_token = None
                            if not await self._authenticate_gwapi():
                                return None
                        return await self._optional_gwapi(path, retry_auth=False)
                    if status != 200:
                        return None
                    payload = await resp.json(content_type=None)
        except Exception:
            return None

        if not isinstance(payload, dict):
            return None
        res = payload.get("result")
        if isinstance(res, dict) and str(res.get("status") or "").upper() != "SUCCESS":
            return None
        data = payload.get("data")
        return data if isinstance(data, (dict, list)) else None

    async def _discover_upnp_wan_control(self) -> str | None:
        """Discover local UPnP/IGD WANCommonInterfaceConfig controlURL on SFR NB6VAC/Box (LAN only)."""
        if self._upnp_probed:
            return self._upnp_control_url
        self._upnp_probed = True

        # Probe common SFR NB6VAC/NB6V/Box8 UPnP root description endpoints on self.host
        candidates = (
            f"http://{self.host}:49152/rootDesc.xml",
            f"http://{self.host}:49152/gatedesc.xml",
            f"http://{self.host}:5000/rootDesc.xml",
            f"http://{self.host}:49000/igddesc.xml",
            f"http://{self.host}:1900/igd.xml",
            f"http://{self.host}:49153/rootDesc.xml",
        )
        for desc_url in candidates:
            try:
                async with self._session.get(
                    desc_url,
                    timeout=aiohttp.ClientTimeout(total=1.5),
                ) as resp:
                    if resp.status != 200:
                        continue
                    xml_txt = await resp.text()
            except Exception:
                continue
            if "WANCommonInterfaceConfig" not in xml_txt:
                continue
            try:
                root = ET.fromstring(xml_txt)
                for svc in root.iter():
                    if not svc.tag.endswith("service"):
                        continue
                    st = ""
                    ctrl = ""
                    for child in svc:
                        if child.tag.endswith("serviceType") and child.text:
                            st = child.text.strip()
                        elif child.tag.endswith("controlURL") and child.text:
                            ctrl = child.text.strip()
                    if "WANCommonInterfaceConfig" in st and ctrl:
                        from urllib.parse import urljoin

                        self._upnp_service_type = st
                        self._upnp_control_url = urljoin(desc_url, ctrl)
                        return self._upnp_control_url
            except ET.ParseError:
                continue
        return None

    async def _fetch_upnp_bytes(self) -> tuple[int | None, int | None]:
        """Fetch cumulative WAN RX/TX bytes via local UPnP/IGD SOAP (for SFR NB6VAC FTTH)."""
        ctrl_url = await self._discover_upnp_wan_control()
        if not ctrl_url:
            return None, None

        async def _soap_counter(action: str, tag_name: str) -> int | None:
            body = (
                '<?xml version="1.0"?>'
                '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
                f'<s:Body><u:{action} xmlns:u="{self._upnp_service_type}"/></s:Body>'
                "</s:Envelope>"
            )
            headers = {
                "Content-Type": 'text/xml; charset="utf-8"',
                "SOAPAction": f'"{self._upnp_service_type}#{action}"',
            }
            try:
                async with self._session.post(
                    ctrl_url,
                    data=body,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=2.0),
                ) as resp:
                    if resp.status != 200:
                        return None
                    txt = await resp.text()
                root = ET.fromstring(txt)
                for el in root.iter():
                    if el.tag.endswith(tag_name) and el.text:
                        return safe_int(el.text.strip(), -1)
            except Exception:
                return None
            return None

        rx, tx = await asyncio.gather(
            _soap_counter("GetTotalBytesReceived", "NewTotalBytesReceived"),
            _soap_counter("GetTotalBytesSent", "NewTotalBytesSent"),
        )
        return (rx if rx is not None and rx >= 0 else None), (tx if tx is not None and tx >= 0 else None)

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
        need_auth = bool(self.password or self.token) and not self._use_gwapi_only
        xml_tasks = [
            self._xml_call("system.getInfo", require_auth=False),
            self._xml_call("wan.getInfo", require_auth=False),
            self._optional_xml("ftth.getInfo", require_auth=False),
            self._optional_xml("dsl.getInfo", require_auth=False),
            self._optional_xml("lan.getInfo", require_auth=False),
        ]
        if self._use_gwapi_only:
            sys_root, wan_root, ftth_root, dsl_root, lan_info_root = await asyncio.gather(*xml_tasks)
            wlan_root = wlan5_root = wlan_guest_root = lan_root = voip_root = nat_root = ddns_root = None
        else:
            (
                sys_root,
                wan_root,
                ftth_root,
                dsl_root,
                lan_info_root,
                wlan_root,
                wlan5_root,
                wlan_guest_root,
                lan_root,
                voip_root,
                nat_root,
                ddns_root,
            ) = await asyncio.gather(
                *xml_tasks,
                self._optional_xml("wlan.getInfo", require_auth=need_auth),
                self._optional_xml("wlan.getWl5Info", require_auth=need_auth),
                self._optional_xml("wlan.getGuestInfo", require_auth=need_auth),
                self._optional_xml("lan.getHostsList", require_auth=need_auth),
                self._optional_xml("voip.getCallhistoryList", require_auth=need_auth),
                self._optional_xml("nat.getRules", require_auth=need_auth),
                self._optional_xml("ddns.getInfo", require_auth=need_auth),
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
        # Fallback for SFR NB6VAC Fibre (FXC): XML api/1.0 has no FTTH rate counters -> query local UPnP/IGD
        if down_kbps <= 0.0 and up_kbps <= 0.0 and bytes_down_total is None and bytes_up_total is None:
            upnp_rx, upnp_tx = await self._fetch_upnp_bytes()
            if upnp_rx is not None and upnp_tx is not None:
                bytes_down_total = upnp_rx
                bytes_up_total = upnp_tx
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
        wifi_radios_xml: list[WifiRadioInfo] = []
        guest_enabled = False
        guest_ssid: str | None = None
        guest_password: str | None = None
        if wlan_root is not None:
            w_el = wlan_root.find("wlan")
            if w_el is None:
                w_el = wlan_root.find("wifi")
            if w_el is not None:
                active_val = str(w_el.attrib.get("active") or w_el.attrib.get("enable") or "").lower()
                wifi_on = active_val in ("on", "1", "true", "up")
                primary_ssid = str(w_el.attrib.get("ssid") or "") or None
                ch_24 = safe_int(w_el.attrib.get("channel"), 0) or None
                for tag, band_lbl in (
                    ("wl0", "2.4GHz"),
                    ("wl24", "2.4GHz"),
                    ("wl1", "5GHz"),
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
                        sub_ch = safe_int(sub.attrib.get("channel"), 0) or (ch_24 if band_lbl == "2.4GHz" else None)
                        if not any(r.band == band_lbl for r in wifi_radios_xml) and (sub_en in ("on", "1", "true", "up")):
                            wifi_radios_xml.append(
                                WifiRadioInfo(
                                    band=band_lbl,
                                    channel=sub_ch,
                                )
                            )
                if wifi_on and not bands_active:
                    bands_active = ["2.4GHz", "5GHz"]

        # NB6VAC 5 GHz radio (wlan.getWl5Info)
        if wlan5_root is not None:
            w5_el = wlan5_root.find("wlan")
            if w5_el is None:
                w5_el = wlan5_root.find("wl5")
            if w5_el is None:
                w5_el = wlan5_root.find("wl1")
            if w5_el is not None:
                w5_en = str(w5_el.attrib.get("active") or w5_el.attrib.get("enable") or "").lower() in ("on", "1", "true", "up")
                w5_ch = safe_int(w5_el.attrib.get("channel"), 0) or None
                if w5_en:
                    wifi_on = True
                    if "5GHz" not in bands_active:
                        bands_active.append("5GHz")
                if w5_en and not any(r.band == "5GHz" for r in wifi_radios_xml):
                    wifi_radios_xml.append(WifiRadioInfo(band="5GHz", channel=w5_ch))

        # NB6VAC Guest Wi-Fi (wlan.getGuestInfo)
        if wlan_guest_root is not None:
            g_el = wlan_guest_root.find("wlan")
            if g_el is None:
                g_el = wlan_guest_root.find("guest")
            if g_el is None:
                g_el = wlan_guest_root.find("wl_guest")
            if g_el is not None:
                guest_enabled = str(g_el.attrib.get("active") or g_el.attrib.get("enable") or "").lower() in ("on", "1", "true", "up")
                guest_ssid = str(g_el.attrib.get("ssid") or "").strip() or None
                guest_password = str(g_el.attrib.get("wpakey") or g_el.attrib.get("key") or "").strip() or None

        wifi = WifiStatus(
            enabled=wifi_on,
            bands_active=bands_active if wifi_on else [],
            ssid_primary=primary_ssid,
            guest_enabled=guest_enabled,
            guest_ssid=guest_ssid,
            guest_key=guest_password,
            radios=wifi_radios_xml,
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
        if link_type != "ftth" and dsl_root is not None and dsl_root.find("dsl") is not None:
            dsl_a = dsl_root.find("dsl").attrib  # type: ignore[union-attr]
            if dsl_a.get("noise_down") is not None and safe_float(dsl_a.get("noise_down")) > 0:
                line_diag.dsl_noise_down_db = round(safe_float(dsl_a.get("noise_down")), 1)
            if dsl_a.get("noise_up") is not None and safe_float(dsl_a.get("noise_up")) > 0:
                line_diag.dsl_noise_up_db = round(safe_float(dsl_a.get("noise_up")), 1)
            if dsl_a.get("attenuation_down") is not None and safe_float(dsl_a.get("attenuation_down")) > 0:
                line_diag.dsl_attn_down_db = round(safe_float(dsl_a.get("attenuation_down")), 1)
            if dsl_a.get("attenuation_up") is not None and safe_float(dsl_a.get("attenuation_up")) > 0:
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

        static_leases: list[StaticDhcpLease] = []
        physical_ports: list[PhysicalPort] = []
        exposure: BoxExposure | None = None

        # SFR Box 10+ (BOX10H-SER-r0, Wi-Fi 7) exposes modern JSON REST endpoints under /gwapi/
        is_box10_candidate = "box10" in prod.lower() or (
            wlan_root is None and lan_root is None and "ftth" in infra
        )
        if is_box10_candidate:
            if not self._gwapi_token and self.password:
                await self._authenticate_gwapi()
            (
                gw_dev,
                gw_wan,
                gw_opt,
                gw_ont_st,
                gw_wifi_std,
                gw_wifi_pwr,
                gw_wifi_priv,
                gw_wifi_guest,
                gw_r24,
                gw_r5,
                gw_r6,
                gw_dhcp,
                gw_phone,
                gw_eth_ports,
                gw_devices,
                gw_lan_mgmt,
            ) = await asyncio.gather(
                self._optional_gwapi("device/info"),
                self._optional_gwapi("wan/info"),
                self._optional_gwapi("ont/optical/info"),
                self._optional_gwapi("ont/status"),
                self._optional_gwapi("lan/wifi/standard"),
                self._optional_gwapi("lan/wifi/power"),
                self._optional_gwapi("lan/wifi/unified/configuration?network_type=PRIVATE"),
                self._optional_gwapi("lan/wifi/unified/configuration?network_type=GUEST"),
                self._optional_gwapi("lan/wifi/radio/configuration?frequency=2.4GHz"),
                self._optional_gwapi("lan/wifi/radio/configuration?frequency=5GHz"),
                self._optional_gwapi("lan/wifi/radio/configuration?frequency=6GHz"),
                self._optional_gwapi("lan/dhcp/v4/server/configuration?pool_type=PRIVATE"),
                self._optional_gwapi("phone/info"),
                self._optional_gwapi("lan/ethernet/port"),
                self._optional_gwapi("lan/connected_device"),
                self._optional_gwapi("lan/management/configuration?lan_type=PRIVATE"),
            )

            if isinstance(gw_dev, dict):
                gw_model = str(gw_dev.get("model_name") or "").strip()
                if gw_model:
                    device.model_name = gw_model if gw_model.lower().startswith("sfr") else f"SFR {gw_model}"
                sw_info = gw_dev.get("software_info") if isinstance(gw_dev.get("software_info"), dict) else {}
                gw_fw = str(sw_info.get("firmware_version") or "").strip()
                if gw_fw:
                    device.firmware_version = gw_fw
                gw_sn = str(gw_dev.get("serial_number") or gw_dev.get("mac_address") or "").strip()
                if gw_sn and device.serial_or_uid == "sfr":
                    device.serial_or_uid = gw_sn

            if isinstance(gw_wan, dict):
                iac = gw_wan.get("internet_access") if isinstance(gw_wan.get("internet_access"), dict) else {}
                if "status" in iac:
                    wan.connected = bool(iac.get("status"))
                gw_infra = str(gw_wan.get("infra") or "").lower()
                if "ftth" in gw_infra or "pon" in gw_infra:
                    wan.link_type = "ftth"
                ip_obj = gw_wan.get("ip_address") if isinstance(gw_wan.get("ip_address"), dict) else {}
                v4_list = ip_obj.get("v4") if isinstance(ip_obj.get("v4"), list) else []
                v6_list = ip_obj.get("v6") if isinstance(ip_obj.get("v6"), list) else []
                if not wan.ipv4_address and v4_list and str(v4_list[0]).strip():
                    wan.ipv4_address = str(v4_list[0]).strip()
                if not wan.ipv6_address and v6_list and str(v6_list[0]).strip():
                    wan.ipv6_address = str(v6_list[0]).strip()

            if isinstance(gw_opt, dict):
                rx_val = gw_opt.get("rx")
                tx_val = gw_opt.get("tx")
                if rx_val is not None and safe_float(rx_val, 0.0) != 0.0:
                    line_diag.sfp_rx_power_dbm = round(safe_float(rx_val), 2)
                    line_diag.sfp_present = True
                if tx_val is not None and safe_float(tx_val, 0.0) != 0.0:
                    line_diag.sfp_tx_power_dbm = round(safe_float(tx_val), 2)
                    line_diag.sfp_present = True
            if isinstance(gw_ont_st, dict) and line_diag.sfp_present is None:
                ont_st_s = str(gw_ont_st.get("status") or "").lower()
                if ont_st_s in ("up", "online", "connected", "operational", "ok"):
                    line_diag.sfp_present = True

            wifi_std_label: str | None = None
            if isinstance(gw_wifi_std, dict) and str(gw_wifi_std.get("standard") or "").strip():
                wifi_std_label = f"Wi-Fi {str(gw_wifi_std['standard']).strip()}"

            gw_radios: list[WifiRadioInfo] = []
            gw_bands: list[str] = []
            for band_lbl, r_cfg in (("2.4GHz", gw_r24), ("5GHz", gw_r5), ("6GHz", gw_r6)):
                if not isinstance(r_cfg, dict):
                    continue
                is_en = bool(r_cfg.get("enable")) and not bool(r_cfg.get("disabled_by_user"))
                if is_en:
                    gw_bands.append(band_lbl)
                ch = safe_int(r_cfg.get("channel"), 0) or None
                bw_raw = str(r_cfg.get("channel_bandwidth") or "")
                bw_match = re.search(r"(\d+)", bw_raw)
                width_mhz = int(bw_match.group(1)) if bw_match else None
                ops = r_cfg.get("operating_standards") if isinstance(r_cfg.get("operating_standards"), list) else []
                std_str = wifi_std_label or (", ".join(str(x) for x in ops if x) or None)
                if is_en or ch is not None:
                    gw_radios.append(
                        WifiRadioInfo(
                            band=band_lbl,
                            channel=ch,
                            width_mhz=width_mhz,
                            standard=std_str,
                        )
                    )
            if gw_radios or gw_bands:
                wifi.enabled = bool(gw_bands)
                wifi.bands_active = gw_bands
                wifi.radios = gw_radios
            if isinstance(gw_wifi_pwr, dict) and "enabled" in gw_wifi_pwr:
                wifi.enabled = bool(gw_wifi_pwr.get("enabled"))
            if isinstance(gw_wifi_priv, dict):
                priv_ssid = str(gw_wifi_priv.get("ssid") or "").strip()
                if priv_ssid:
                    wifi.ssid_primary = priv_ssid
                if "enable" in gw_wifi_priv and not gw_bands and not isinstance(gw_wifi_pwr, dict):
                    wifi.enabled = bool(gw_wifi_priv.get("enable"))
            if isinstance(gw_wifi_guest, dict):
                wifi.guest_enabled = bool(gw_wifi_guest.get("enable"))
                g_ssid = str(gw_wifi_guest.get("ssid") or "").strip()
                g_key = str(gw_wifi_guest.get("password") or "").strip()
                if g_ssid:
                    wifi.guest_ssid = g_ssid
                if g_key:
                    wifi.guest_key = g_key

            if isinstance(gw_lan_mgmt, dict):
                mgmt_ip = str(gw_lan_mgmt.get("ip_address") or "").strip()
                if mgmt_ip and not device.lan_ip:
                    device.lan_ip = mgmt_ip
                if "upnp" in gw_lan_mgmt:
                    exposure = BoxExposure(upnp_enabled=bool(gw_lan_mgmt.get("upnp")))

            if isinstance(gw_dhcp, dict):
                gw_lan_ip = str(gw_dhcp.get("gateway") or "").strip()
                if gw_lan_ip and not device.lan_ip:
                    device.lan_ip = gw_lan_ip
                raw_statics = gw_dhcp.get("static_address") if isinstance(gw_dhcp.get("static_address"), list) else []
                for st_item in raw_statics:
                    if not isinstance(st_item, dict):
                        continue
                    smac = str(st_item.get("mac_address") or "").strip().upper()
                    sip = str(st_item.get("ip_address") or "").strip()
                    if smac and sip:
                        static_leases.append(
                            StaticDhcpLease(
                                mac=smac,
                                ip=sip,
                                hostname=str(st_item.get("device_name") or "").strip(),
                                comment=str(st_item.get("comment") or "").strip(),
                            )
                        )

            if isinstance(gw_eth_ports, list):
                for idx, ep in enumerate(gw_eth_ports):
                    if not isinstance(ep, dict):
                        continue
                    pid = str(ep.get("id") or f"eth{idx + 1}").strip()
                    p_st = str(ep.get("status") or "").strip().lower()
                    cur_br = safe_int(ep.get("current_bitrate"), 0)
                    max_br = safe_int(ep.get("max_bitrate"), 0)
                    # Bitrate may be in Mbps (e.g. 1000 / 2500 / 10000) or bps
                    speed_mbps = (cur_br // 1_000_000) if cur_br > 100_000 else (cur_br or None)
                    max_mbps = (max_br // 1_000_000) if max_br > 100_000 else max_br
                    link_up = p_st in ("up", "connected", "active", "1", "true") or (speed_mbps is not None and speed_mbps > 0)
                    ptype = "sfp+" if max_mbps >= 10000 else "rj45"
                    label = f"Port {pid.upper()}" + (f" ({max_mbps / 1000:g}G)" if max_mbps >= 2500 else "")
                    physical_ports.append(
                        PhysicalPort(
                            id=pid,
                            name=label,
                            port_type=ptype,
                            link_up=link_up,
                            speed_mbps=speed_mbps if link_up else None,
                        )
                    )

            if isinstance(gw_phone, dict):
                ph_st = str(gw_phone.get("status") or "").strip().lower()
                ph_num = str(gw_phone.get("number") or "").strip()
                ph_up = ph_st in ("up", "ok", "registered", "active", "on", "ready", "connected") or bool(ph_num)
                physical_ports.append(
                    PhysicalPort(
                        id="phone",
                        name="Téléphone",
                        port_type="phone",
                        link_up=ph_up,
                    )
                )

            if isinstance(gw_devices, list) and not hosts:
                for dev_item in gw_devices:
                    if not isinstance(dev_item, dict):
                        continue
                    mac = str(dev_item.get("mac_address") or "").strip().upper()
                    if not mac:
                        continue
                    ip_obj = dev_item.get("ip_address") if isinstance(dev_item.get("ip_address"), dict) else {}
                    v4_list = ip_obj.get("v4") if isinstance(ip_obj.get("v4"), list) else []
                    ipv4 = str(v4_list[0]).strip() if v4_list and str(v4_list[0]).strip() else None
                    lan_conn = dev_item.get("lan_connection") if isinstance(dev_item.get("lan_connection"), dict) else {}
                    wifi_conn = lan_conn.get("wifi") if isinstance(lan_conn.get("wifi"), dict) else None
                    if wifi_conn is not None:
                        conn_type = "wifi"
                        port_type = "wifi"
                        raw_freq = str(wifi_conn.get("frequency") or "").strip()
                        band_val = (
                            "6GHz" if "6" in raw_freq
                            else ("5GHz" if "5" in raw_freq else ("2.4GHz" if "2" in raw_freq else (raw_freq or None)))
                        )
                        sig_raw = wifi_conn.get("signal_strength")
                        rssi = safe_int(sig_raw, 0) if sig_raw not in (None, "") else None
                        if rssi == 0:
                            rssi = None
                    else:
                        conn_type = "ethernet"
                        port_type = "rj45"
                        band_val = None
                        rssi = None
                    hosts.append(
                        LanHost(
                            mac=mac,
                            hostname=str(dev_item.get("name") or mac).strip() or mac,
                            ipv4=ipv4,
                            active=bool(dev_item.get("active", False)),
                            connection_type=conn_type,
                            rssi_dbm=rssi,
                            wifi_band=band_val,
                            wifi_standard=wifi_std_label if conn_type == "wifi" else None,
                            port_type=port_type,
                            parent_node_id="gateway",
                            parent_node_name=device.model_name,
                        )
                    )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=need_auth,
            supports_guest_wifi=False,
            supports_guest_wifi_qr=bool(wifi.guest_ssid),
            supports_led_toggle=False,
            supports_wps=False,
            supports_call_log=(voip_root is not None),
            supports_temperature=(cpu_temp is not None),
            supports_repeaters=bool(repeaters),
            supports_tv_players=bool(players),
            supports_player_remote=any(p.supports_remote for p in players),
            supports_repeater_reboot=False,
            supports_wol=True,
            supports_line_diagnostics=(
                line_diag.dsl_noise_down_db is not None
                or line_diag.sfp_rx_power_dbm is not None
                or line_diag.sfp_tx_power_dbm is not None
            ),
            supports_nat_rules=bool(nat_rules),
            supports_dhcp_static=bool(static_leases),
            supports_wifi_schedule=True,
            supports_exposure_audit=(exposure is not None),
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
            dhcp_leases=static_leases,
            physical_ports=physical_ports,
            exposure=exposure,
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
        """Trigger SFR Box reboot (XML /api/1.0/ on NB6-Box8, or /gwapi/device/reboot on Box 10+)."""
        if self._use_gwapi_only:
            if not self._gwapi_token and self.password:
                await self._authenticate_gwapi()
            headers: dict[str, str] = {"Accept": "application/json, */*"}
            if self._cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
            if self._gwapi_token:
                headers["Authorization"] = f"Bearer {self._gwapi_token}"
                headers["X-Auth-Token"] = self._gwapi_token
            try:
                async with self._session.post(
                    f"{self.base_url}/gwapi/device/reboot",
                    headers=headers,
                    ssl=False,
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status < 400:
                        return
            except Exception as err:
                raise classify_network_error(err, "SFR Box 10+ /gwapi/device/reboot failed") from err
            raise BoxUnsupportedActionError("SFR Box 10+ reboot endpoint not available")
        await self._xml_call("system.reboot", http_method="POST", require_auth=True)
