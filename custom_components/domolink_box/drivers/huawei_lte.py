"""Huawei / Brovi HiLink 4G/5G router driver for DomoLink Box."""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import hashlib
import hmac
import secrets
from typing import Any
import xml.etree.ElementTree as ET

import aiohttp

from ..models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    CellularDiagnostics,
    LanHost,
    SmsMessage,
    WanStatus,
    WifiStatus,
)
from .base import (
    BaseBoxDriver,
    BoxAuthError,
    BoxDriverError,
    BoxUnsupportedActionError,
    classify_network_error,
    safe_float,
    safe_int,
)

_HUAWEI_NET_TYPE_MAP: dict[str, str] = {
    "0": "unknown",
    "1": "2G",
    "2": "2G",
    "3": "2G",
    "4": "3G",
    "5": "3G",
    "6": "3G",
    "7": "3G",
    "8": "3G",
    "9": "3G",
    "10": "3G",
    "11": "3G",
    "12": "3G",
    "13": "3G",
    "14": "3G",
    "15": "3G",
    "16": "3G",
    "17": "3G",
    "18": "3G",
    "19": "4G",
    "21": "3G",
    "22": "3G",
    "23": "3G",
    "24": "3G",
    "25": "3G",
    "26": "3G",
    "27": "3G",
    "28": "3G",
    "29": "3G",
    "30": "3G",
    "31": "3G",
    "41": "4G",
    "42": "4G",
    "43": "4G",
    "44": "4G",
    "45": "4G",
    "46": "4G+",
    "101": "4G",
    "1011": "4G+",
    "111": "5G NSA",
    "112": "5G SA",
}

_HUAWEI_AUTH_ERROR_CODES = {"108003", "108006", "108007", "108010"}
_HUAWEI_SESSION_ERROR_CODES = {"125002", "125003", "100003"}


def _xml_text(root: ET.Element | None, tag: str, default: str = "") -> str:
    """Safely extract stripped text from an XML child tag."""
    if root is None:
        return default
    el = root.find(tag)
    if el is None or el.text is None:
        return default
    return el.text.strip()


def _parse_db_value(raw: str) -> float | None:
    """Parse Huawei signal strings like '-85dBm', '12dB', '>=30dB'."""
    if not raw:
        return None
    cleaned = (
        raw.replace("dBm", "")
        .replace("dB", "")
        .replace("MHz", "")
        .replace(">=", "")
        .replace("<=", "")
        .replace(">", "")
        .replace("<", "")
        .strip()
    )
    if not cleaned:
        return None
    val = safe_float(cleaned, default=float("nan"))
    if val != val:  # NaN check
        return None
    return val


def _scram_client_proof(
    password: str,
    salt_hex: str,
    iterations: int,
    first_nonce: str,
    server_nonce: str,
) -> str:
    """Compute Huawei HiLink SCRAM-SHA256 client proof hex string."""
    salt_bytes = bytes.fromhex(salt_hex)
    salted_password = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_bytes,
        max(1, iterations),
    )
    client_key = hmac.new(b"Client Key", salted_password, hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    auth_msg = f"{first_nonce},{server_nonce},{server_nonce}".encode("utf-8")
    client_sig = hmac.new(auth_msg, stored_key, hashlib.sha256).digest()
    proof = bytes(a ^ b for a, b in zip(client_key, client_sig))
    return proof.hex()


class HuaweiLteDriver(BaseBoxDriver):
    """Async driver for Huawei / Brovi HiLink 4G/5G routers."""

    operator = "huawei_lte"

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = "192.168.8.1",
        port: int = 80,
        use_https: bool = False,
        username: str = "admin",
        password: str = "",
    ) -> None:
        super().__init__(session, host=host, port=port, use_https=use_https)
        self.username = username or "admin"
        self.password = password
        self._session_cookie: str | None = None
        self._request_token: str | None = None
        self._auth_lock = asyncio.Lock()

    def _update_tokens_from_headers(self, headers: Any) -> None:
        """Capture updated verification tokens and cookies from Huawei responses."""
        if not headers:
            return
        for key in (
            "__RequestVerificationTokenOne",
            "__RequestVerificationTokenTwo",
            "__RequestVerificationToken",
        ):
            val = headers.get(key)
            if val:
                self._request_token = str(val).strip()
                break
        set_cookie = headers.get("Set-Cookie") or headers.get("set-cookie")
        if set_cookie and "SessionID=" in set_cookie:
            for part in str(set_cookie).split(";"):
                part = part.strip()
                if part.startswith("SessionID="):
                    self._session_cookie = part
                    break

    async def _fetch_ses_tok_info(self) -> tuple[str, str]:
        """Fetch session cookie and CSRF verification token from /api/webserver/SesTokInfo."""
        try:
            async with self._session.get(
                f"{self.base_url}/api/webserver/SesTokInfo",
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                self._update_tokens_from_headers(resp.headers)
                raw = await resp.text()
        except Exception as err:
            raise classify_network_error(
                err, "Huawei LTE SesTokInfo connection error"
            ) from err

        try:
            root = ET.fromstring(raw)
        except ET.ParseError as err:
            raise BoxDriverError(f"Huawei LTE invalid SesTokInfo XML: {err}") from err

        ses_info = _xml_text(root, "SesInfo")
        tok_info = _xml_text(root, "TokInfo")
        if ses_info:
            self._session_cookie = (
                ses_info if ses_info.startswith("SessionID=") else f"SessionID={ses_info}"
            )
        if tok_info:
            self._request_token = tok_info
        return self._session_cookie or "", self._request_token or ""

    async def _raw_xml_request(
        self,
        method: str,
        path: str,
        xml_body: str | None = None,
    ) -> ET.Element:
        """Perform an HTTP XML request to the Huawei HiLink API."""
        headers: dict[str, str] = {"Content-Type": "application/xml"}
        if self._session_cookie:
            headers["Cookie"] = self._session_cookie
        if self._request_token:
            headers["__RequestVerificationToken"] = self._request_token

        try:
            async with self._session.request(
                method,
                f"{self.base_url}{path}",
                data=xml_body.encode("utf-8") if xml_body is not None else None,
                headers=headers,
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                self._update_tokens_from_headers(resp.headers)
                raw = await resp.text()
        except Exception as err:
            raise classify_network_error(
                err, f"Huawei LTE [{path}] connection error"
            ) from err

        try:
            root = ET.fromstring(raw)
        except ET.ParseError as err:
            raise BoxDriverError(f"Huawei LTE [{path}] invalid XML: {err}") from err

        if root.tag == "error":
            code = _xml_text(root, "code")
            msg = _xml_text(root, "message")
            if code in _HUAWEI_AUTH_ERROR_CODES:
                raise BoxAuthError(f"Huawei LTE authentication failed ({code}: {msg})")
            if code in _HUAWEI_SESSION_ERROR_CODES:
                raise _HuaweiSessionExpiredError(code, msg)
            raise BoxDriverError(f"Huawei LTE API error on {path} ({code}): {msg}")
        return root

    async def _request_with_reauth(
        self,
        method: str,
        path: str,
        xml_body: str | None = None,
        *,
        require_auth: bool = True,
    ) -> ET.Element:
        """Execute an API call and transparently re-authenticate once on session expiration."""
        if require_auth and (not self._session_cookie or not self._request_token):
            await self.async_authenticate()

        try:
            return await self._raw_xml_request(method, path, xml_body)
        except _HuaweiSessionExpiredError:
            await self.async_authenticate()
            return await self._raw_xml_request(method, path, xml_body)

    async def _optional_xml_get(self, path: str) -> ET.Element | None:
        """Fetch an optional GET endpoint, returning None if unsupported or failing."""
        try:
            return await self._request_with_reauth("GET", path)
        except (BoxAuthError, _HuaweiSessionExpiredError):
            raise
        except BoxDriverError:
            return None

    async def async_authenticate(self) -> None:
        """Authenticate using SCRAM-SHA256 with fallback to Base64-SHA256 login."""
        async with self._auth_lock:
            _, token = await self._fetch_ses_tok_info()
            if not self.password:
                return

            first_nonce = secrets.token_hex(32)
            challenge_xml = (
                "<request>"
                f"<username>{self.username}</username>"
                f"<firstnonce>{first_nonce}</firstnonce>"
                "<mode>1</mode>"
                "</request>"
            )
            try:
                chal_root = await self._raw_xml_request(
                    "POST", "/api/user/challenge_login", challenge_xml
                )
                salt = _xml_text(chal_root, "salt")
                iterations = safe_int(_xml_text(chal_root, "iterations"), 100)
                server_nonce = _xml_text(chal_root, "servernonce")
                if salt and server_nonce:
                    proof = _scram_client_proof(
                        self.password, salt, iterations, first_nonce, server_nonce
                    )
                    auth_xml = (
                        "<request>"
                        f"<clientproof>{proof}</clientproof>"
                        f"<finalnonce>{server_nonce}</finalnonce>"
                        "</request>"
                    )
                    await self._raw_xml_request(
                        "POST", "/api/user/authentication_login", auth_xml
                    )
                    return
            except BoxAuthError:
                raise
            except (BoxDriverError, _HuaweiSessionExpiredError):
                # Fallback to legacy Base64-SHA256 login
                pass

            await self._fetch_ses_tok_info()
            token = self._request_token or token
            pwd_sha = hashlib.sha256(self.password.encode("utf-8")).hexdigest()
            pwd_b64 = base64.b64encode(pwd_sha.encode("utf-8")).decode("utf-8")
            combined = hashlib.sha256(
                f"{self.username}{pwd_b64}{token}".encode("utf-8")
            ).hexdigest()
            final_b64 = base64.b64encode(combined.encode("utf-8")).decode("utf-8")
            login_xml = (
                "<request>"
                f"<Username>{self.username}</Username>"
                f"<Password>{final_b64}</Password>"
                "<password_type>4</password_type>"
                "</request>"
            )
            try:
                await self._raw_xml_request("POST", "/api/user/login", login_xml)
            except _HuaweiSessionExpiredError as err:
                raise BoxAuthError(f"Huawei LTE login failed: {err}") from err

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch device, WAN, cellular, Wi-Fi, LAN hosts, and SMS state."""
        dev_info = await self._optional_xml_get("/api/device/information")
        mon_status = await self._optional_xml_get("/api/monitoring/status")
        best_sig = await self._optional_xml_get("/api/monitoring/best-signal-position")
        dev_sig = (
            best_sig
            if best_sig is not None
            else await self._optional_xml_get("/api/device/signal")
        )
        traffic = await self._optional_xml_get("/api/monitoring/traffic-statistics")
        month_stats = await self._optional_xml_get("/api/monitoring/month_statistics")
        plmn_el = await self._optional_xml_get("/api/net/current-plmn")
        net_mode_el = await self._optional_xml_get("/api/net/net-mode")
        dataswitch_el = await self._optional_xml_get("/api/dialup/mobile-dataswitch")
        wlan_el = await self._optional_xml_get("/api/wlan/multi-basic-settings")
        stations_el = await self._optional_xml_get("/api/wlan/station-information")

        sms_messages: list[SmsMessage] = []
        supports_sms = False
        try:
            sms_root = await self._request_with_reauth(
                "POST",
                "/api/sms/sms-list",
                (
                    "<request>"
                    "<PageIndex>1</PageIndex>"
                    "<ReadCount>20</ReadCount>"
                    "<BoxType>1</BoxType>"
                    "<SortType>0</SortType>"
                    "<Ascending>0</Ascending>"
                    "<UnreadPreferred>1</UnreadPreferred>"
                    "</request>"
                ),
            )
            supports_sms = True
            for msg_el in sms_root.findall(".//Message"):
                sms_messages.append(
                    SmsMessage(
                        id=_xml_text(msg_el, "Index"),
                        direction="inbox",
                        phone_number=_xml_text(msg_el, "Phone"),
                        content=_xml_text(msg_el, "Content"),
                        timestamp_iso=_xml_text(msg_el, "Date"),
                        unread=_xml_text(msg_el, "Smstat") == "0",
                    )
                )
        except (BoxDriverError, _HuaweiSessionExpiredError):
            supports_sms = False

        # Device info
        model_name = _xml_text(dev_info, "DeviceName", "Huawei LTE/5G")
        fw_ver = _xml_text(dev_info, "SoftwareVersion") or _xml_text(
            dev_info, "WebUIVersion", "unknown"
        )
        serial = _xml_text(dev_info, "SerialNumber") or _xml_text(
            dev_info, "MacAddress1", self.host
        )
        imei = _xml_text(dev_info, "Imei") or None
        uptime = safe_int(_xml_text(traffic, "CurrentConnectTime"), 0)

        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=model_name,
            firmware_version=fw_ver,
            serial_or_uid=serial,
            uptime_seconds=uptime,
            lan_ip=self.host,
        )

        # WAN & Cellular
        conn_status = _xml_text(mon_status, "ConnectionStatus")
        connected = conn_status == "901"
        net_type_code = _xml_text(mon_status, "CurrentNetworkTypeEx") or _xml_text(
            mon_status, "CurrentNetworkType"
        )
        network_type = _HUAWEI_NET_TYPE_MAP.get(net_type_code, "unknown")
        if not connected and network_type == "unknown":
            network_type = "offline"

        rate_down_kbps = round(
            safe_float(_xml_text(traffic, "CurrentDownloadRate")) * 8.0 / 1000.0, 1
        )
        rate_up_kbps = round(
            safe_float(_xml_text(traffic, "CurrentUploadRate")) * 8.0 / 1000.0, 1
        )
        bytes_down = safe_int(_xml_text(traffic, "TotalDownload"), 0) or None
        bytes_up = safe_int(_xml_text(traffic, "TotalUpload"), 0) or None

        wan = WanStatus(
            connected=connected,
            link_type=network_type if network_type != "unknown" else "4G/5G",
            ipv4_address=_xml_text(mon_status, "WanIPAddress") or None,
            ipv6_address=_xml_text(mon_status, "WanIPv6Address") or None,
            rate_down_kbps=rate_down_kbps,
            rate_up_kbps=rate_up_kbps,
            bytes_down_total=bytes_down,
            bytes_up_total=bytes_up,
            dns_ok=bool(_xml_text(mon_status, "PrimaryDns")),
        )

        # Cellular diagnostics
        sim_raw = _xml_text(mon_status, "SimStatus")
        sim_status = {
            "1": "ready",
            "2": "pin_required",
            "3": "puk_required",
            "0": "absent",
        }.get(sim_raw, "ready" if sim_raw else "unknown")

        month_down = safe_int(_xml_text(month_stats, "CurrentMonthDownload"), 0)
        month_up = safe_int(_xml_text(month_stats, "CurrentMonthUpload"), 0)
        month_total = (month_down + month_up) if (month_down or month_up) else None

        band = _xml_text(dev_sig, "band") or _xml_text(net_mode_el, "LTEBand") or None
        bandwidth = _parse_db_value(_xml_text(dev_sig, "dlbandwidth"))
        ds_val = _xml_text(dataswitch_el, "dataswitch")
        mobile_data_enabled = ds_val == "1" if ds_val in ("0", "1") else None

        cellular = CellularDiagnostics(
            network_type=network_type,
            operator_name=_xml_text(plmn_el, "FullName")
            or _xml_text(plmn_el, "ShortName")
            or None,
            plmn=_xml_text(plmn_el, "Numeric") or None,
            sim_status=sim_status,
            mobile_data_enabled=mobile_data_enabled,
            signal_bars=safe_int(_xml_text(mon_status, "SignalIcon"), 0)
            if _xml_text(mon_status, "SignalIcon")
            else None,
            rsrp_dbm=_parse_db_value(_xml_text(dev_sig, "rsrp") or _xml_text(dev_sig, "lteRsrp")),
            rsrq_db=_parse_db_value(_xml_text(dev_sig, "rsrq") or _xml_text(dev_sig, "lteRsrq")),
            sinr_db=_parse_db_value(_xml_text(dev_sig, "sinr")),
            rssi_dbm=_parse_db_value(_xml_text(dev_sig, "rssi")),
            nr_rsrp_dbm=_parse_db_value(_xml_text(dev_sig, "nrrsrp") or _xml_text(dev_sig, "nrRsrp") or _xml_text(dev_sig, "NR_SSRSRP")),
            nr_rsrq_db=_parse_db_value(_xml_text(dev_sig, "nrrsrq") or _xml_text(dev_sig, "nrRsrq") or _xml_text(dev_sig, "NR_SSRSRQ")),
            nr_sinr_db=_parse_db_value(_xml_text(dev_sig, "nrsinr") or _xml_text(dev_sig, "nrSinr") or _xml_text(dev_sig, "NR_SSSINR")),
            band=band,
            bandwidth_mhz=bandwidth,
            cell_id=_xml_text(dev_sig, "cell_id") or None,
            pci=safe_int(_xml_text(dev_sig, "pci"))
            if _xml_text(dev_sig, "pci")
            else None,
            earfcn=safe_int(_xml_text(dev_sig, "earfcn"))
            if _xml_text(dev_sig, "earfcn")
            else None,
            data_used_month_bytes=month_total,
            unread_sms_count=sum(1 for m in sms_messages if m.unread),
            imei=imei,
        )

        # Wi-Fi
        wifi_enabled = False
        ssid_primary: str | None = None
        guest_enabled = False
        guest_ssid: str | None = None
        bands_active: list[str] = []
        if wlan_el is not None:
            for idx, ssid_el in enumerate(wlan_el.findall(".//Ssid")):
                enabled = _xml_text(ssid_el, "WifiEnable") == "1"
                ssid_name = _xml_text(ssid_el, "WifiSsid") or None
                is_guest = _xml_text(ssid_el, "WifiGuest") == "1"
                if is_guest:
                    guest_enabled = enabled
                    guest_ssid = ssid_name
                elif idx == 0 or not ssid_primary:
                    wifi_enabled = wifi_enabled or enabled
                    ssid_primary = ssid_name
                if enabled:
                    band_label = "5GHz" if "5G" in (ssid_name or "") or idx > 0 else "2.4GHz"
                    if band_label not in bands_active:
                        bands_active.append(band_label)

        wifi = WifiStatus(
            enabled=wifi_enabled,
            bands_active=bands_active,
            ssid_primary=ssid_primary,
            guest_enabled=guest_enabled,
            guest_ssid=guest_ssid,
        )

        # Hosts
        hosts: list[LanHost] = []
        if stations_el is not None:
            for host_el in stations_el.findall(".//Host"):
                mac = _xml_text(host_el, "MacAddress").upper()
                if not mac:
                    continue
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=_xml_text(host_el, "HostName") or mac,
                        ipv4=_xml_text(host_el, "IpAddress") or None,
                        active=True,
                        connection_type="wifi",
                        rssi_dbm=safe_int(_xml_text(host_el, "Rssi"))
                        if _xml_text(host_el, "Rssi")
                        else None,
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=guest_ssid is not None,
            supports_cellular=True,
            supports_sms=supports_sms,
            supports_sms_send=supports_sms,
            supports_mobile_data_toggle=dataswitch_el is not None,
            supports_band_info=band is not None,
        )

        return BoxSnapshot(
            device=device,
            capabilities=capabilities,
            wan=wan,
            wifi=wifi,
            hosts=hosts,
            cellular=cellular,
            sms_messages=sms_messages,
        )

    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Enable or disable primary or guest Wi-Fi via multi-basic-settings."""
        wlan_el = await self._request_with_reauth("GET", "/api/wlan/multi-basic-settings")
        ssids = wlan_el.findall(".//Ssid")
        if not ssids:
            raise BoxUnsupportedActionError(
                "Wi-Fi settings structure not available on this Huawei router"
            )
        target_val = "1" if enabled else "0"
        changed = False
        for idx, ssid_el in enumerate(ssids):
            is_guest = _xml_text(ssid_el, "WifiGuest") == "1"
            if (guest and is_guest) or (not guest and not is_guest and idx == 0):
                en_node = ssid_el.find("WifiEnable")
                if en_node is not None:
                    en_node.text = target_val
                    changed = True
        if not changed:
            raise BoxUnsupportedActionError(
                "Target Wi-Fi interface not found on Huawei router"
            )
        ssids_container = wlan_el.find("Ssids")
        payload_xml = (
            f"<request>{ET.tostring(ssids_container, encoding='unicode')}</request>"
            if ssids_container is not None
            else f"<request>{ET.tostring(wlan_el, encoding='unicode')}</request>"
        )
        await self._request_with_reauth("POST", "/api/wlan/multi-basic-settings", payload_xml)

    async def async_reboot(self) -> None:
        """Trigger router reboot."""
        await self._request_with_reauth(
            "POST", "/api/device/control", "<request><Control>1</Control></request>"
        )

    async def async_set_mobile_data(self, enabled: bool) -> None:
        """Enable or disable cellular mobile data."""
        val = "1" if enabled else "0"
        await self._request_with_reauth(
            "POST",
            "/api/dialup/mobile-dataswitch",
            f"<request><dataswitch>{val}</dataswitch></request>",
        )

    async def async_send_sms(self, phone: str, message: str) -> None:
        """Send an SMS via the Huawei router SIM."""
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        xml_body = (
            "<request>"
            "<Index>-1</Index>"
            f"<Phones><Phone>{phone}</Phone></Phones>"
            "<Sca></Sca>"
            f"<Content>{message}</Content>"
            f"<Length>{len(message)}</Length>"
            "<Reserved>1</Reserved>"
            f"<Date>{now_str}</Date>"
            "</request>"
        )
        await self._request_with_reauth("POST", "/api/sms/send-sms", xml_body)

    async def async_delete_sms(self, sms_id: str) -> None:
        """Delete an SMS by Index."""
        await self._request_with_reauth(
            "POST",
            "/api/sms/delete-sms",
            f"<request><Index>{sms_id}</Index></request>",
        )


class _HuaweiSessionExpiredError(Exception):
    """Internal sentinel for Huawei HiLink session/token expiration."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
