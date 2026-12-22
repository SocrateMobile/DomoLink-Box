"""TP-Link Archer MR/NX & Deco 5G LuCI Web API (/cgi-bin/luci/;stok=...) driver."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
from typing import Any
from urllib.parse import urlencode

import aiohttp

try:
    from cryptography.hazmat.primitives import padding as _sym_padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    _HAS_CRYPTOGRAPHY = True
except ImportError:  # pragma: no cover - optional dependency
    _HAS_CRYPTOGRAPHY = False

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


def _rsa_pkcs1_v15_encrypt(plaintext: bytes, modulus_hex: str, exponent_hex: str) -> str:
    """Pure-Python RSA PKCS#1 v1.5 encryption returning hex string."""
    n = int(modulus_hex, 16)
    e = int(exponent_hex, 16)
    k = (n.bit_length() + 7) // 8
    if len(plaintext) > k - 11:
        raise BoxDriverError("TP-Link RSA payload too large for key modulus")
    ps_len = k - len(plaintext) - 3
    ps = bytearray()
    while len(ps) < ps_len:
        b = os.urandom(1)
        if b != b"\x00":
            ps.extend(b)
    em = b"\x00\x02" + bytes(ps) + b"\x00" + plaintext
    m_int = int.from_bytes(em, "big")
    c_int = pow(m_int, e, n)
    return format(c_int, f"0{k * 2}x")


def _aes_cbc_encrypt_b64(plaintext: bytes, key: bytes, iv: bytes) -> str:
    """Encrypt plaintext with AES-128-CBC + PKCS7 padding and return base64."""
    if not _HAS_CRYPTOGRAPHY:
        raise BoxDriverError(
            "The 'cryptography' package is required for TP-Link LuCI AES-128-CBC login"
        )
    padder = _sym_padding.PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    encryptor = cipher.encryptor()
    ct = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(ct).decode("ascii")


def _aes_cbc_decrypt_b64(ciphertext_b64: str, key: bytes, iv: bytes) -> bytes:
    """Decrypt base64 AES-128-CBC + PKCS7 payload."""
    if not _HAS_CRYPTOGRAPHY:
        raise BoxDriverError(
            "The 'cryptography' package is required for TP-Link LuCI AES-128-CBC payload"
        )
    raw = base64.b64decode(ciphertext_b64)
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    padded = decryptor.update(raw) + decryptor.finalize()
    unpadder = _sym_padding.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


class TplinkLteDriver(BaseBoxDriver):
    """Async driver for TP-Link Archer MR/NX (LuCI ;stok=) & Deco 5G routers."""

    operator = "tplink_lte"

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = "192.168.0.1",
        port: int = 80,
        use_https: bool = False,
        username: str = "admin",
        password: str = "",
    ) -> None:
        super().__init__(session, host=host, port=port, use_https=use_https)
        self.username = username or "admin"
        self.password = password
        self._stok: str | None = None
        self._aes_key: bytes | None = None
        self._aes_iv: bytes | None = None
        self._sysauth: str | None = None
        self._auth_lock = asyncio.Lock()
        self._req_sem = asyncio.Semaphore(4)

    def _origin(self, use_https: bool, port: int) -> str:
        scheme = "https" if use_https else "http"
        default_port = 443 if use_https else 80
        if port and port != default_port:
            return f"{scheme}://{self.host}:{port}"
        return f"{scheme}://{self.host}"

    async def _raw_post(
        self,
        path: str,
        form_data: dict[str, Any] | None = None,
        *,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        endpoints = [(self.use_https, self.port), *self._alternate_endpoints()]
        last_err: BaseException | None = None
        headers = {
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
        }
        if self._sysauth:
            headers["Cookie"] = f"sysauth={self._sysauth}"

        for idx, (use_https, port) in enumerate(endpoints):
            url = f"{self._origin(use_https, port)}{path}"
            try:
                async with self._req_sem, self._session.post(
                    url,
                    params=params,
                    data=form_data or {},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=10),
                    ssl=False,
                ) as resp:
                    if resp.status == 404:
                        raise BoxDriverError(
                            "TP-Link LuCI endpoint not found (device may use Deco TMP-only protocol)"
                        )
                    if resp.status in (401, 403):
                        raise BoxAuthError(f"TP-Link LuCI HTTP {resp.status} on {path}")
                    if resp.status >= 400:
                        raise BoxDriverError(f"TP-Link LuCI HTTP {resp.status} on {path}")

                    if use_https != self.use_https or port != self.port:
                        self.use_https = use_https
                        self.port = port

                    if "sysauth" in resp.cookies:
                        self._sysauth = resp.cookies["sysauth"].value

                    parsed = await resp.json(content_type=None)
                    return parsed if isinstance(parsed, dict) else {}
            except (BoxAuthError, BoxDriverError):
                raise
            except (aiohttp.ClientConnectorError, asyncio.TimeoutError) as err:
                last_err = err
                if idx < len(endpoints) - 1:
                    continue
                raise classify_network_error(err, f"TP-Link LuCI {path}") from err
            except Exception as err:
                raise classify_network_error(err, f"TP-Link LuCI {path}") from err

        raise classify_network_error(
            last_err or BoxDriverError("Connection failed"), f"TP-Link LuCI {path}"
        )

    async def _luci_call(
        self,
        module_path: str,
        form: str,
        operation: str = "read",
        extra: dict[str, Any] | None = None,
        *,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        if not self._stok:
            await self.async_authenticate()

        path = f"/cgi-bin/luci/;stok={self._stok}/{module_path.lstrip('/')}"
        payload: dict[str, Any] = {"operation": operation}
        if extra:
            payload.update(extra)

        try:
            res = await self._raw_post(path, payload, params={"form": form})
        except BoxAuthError:
            if retry_auth:
                self._stok = None
                await self.async_authenticate()
                return await self._luci_call(
                    module_path, form, operation, extra, retry_auth=False
                )
            raise

        if not res.get("success", True):
            err_code = str(res.get("errorcode") or "")
            if err_code in ("timeout", "permission", "auth", "1", "-1") and retry_auth:
                self._stok = None
                await self.async_authenticate()
                return await self._luci_call(
                    module_path, form, operation, extra, retry_auth=False
                )
            if err_code in ("timeout", "permission", "auth"):
                raise BoxAuthError(f"TP-Link LuCI auth error ({err_code}) on {module_path}")
            raise BoxDriverError(
                f"TP-Link LuCI error ({err_code or 'unknown'}) on {module_path}?form={form}"
            )

        data = res.get("data")
        if isinstance(data, str) and self._aes_key and self._aes_iv and _HAS_CRYPTOGRAPHY:
            try:
                import json

                decrypted = _aes_cbc_decrypt_b64(data, self._aes_key, self._aes_iv)
                decoded = json.loads(decrypted.decode("utf-8"))
                if isinstance(decoded, dict):
                    return decoded
            except Exception:
                pass
        return data if isinstance(data, dict) else {}

    async def _safe_luci(
        self, module_path: str, form: str, extra: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            return await self._luci_call(module_path, form, "read", extra)
        except BoxAuthError:
            raise
        except BoxDriverError:
            return {}

    async def async_authenticate(self) -> None:
        """Authenticate against TP-Link LuCI (/cgi-bin/luci/;stok=/login) with RSA+AES."""
        async with self._auth_lock:
            self._stok = None
            self._sysauth = None

            # Step 1: Fetch RSA key & sequence
            keys_res = await self._raw_post(
                "/cgi-bin/luci/;stok=/login",
                {"operation": "read"},
                params={"form": "keys"},
            )
            keys_data = keys_res.get("data") if isinstance(keys_res.get("data"), dict) else {}
            rsa_pair = keys_data.get("password")
            seq = safe_int(keys_data.get("seq"), 0)

            if isinstance(rsa_pair, list) and len(rsa_pair) >= 2:
                # Encrypted RSA + AES-128-CBC login (modern Archer MR/NX & Deco WebUI)
                modulus_hex, exponent_hex = str(rsa_pair[0]), str(rsa_pair[1])
                aes_key = os.urandom(16)
                aes_iv = os.urandom(16)
                self._aes_key = aes_key
                self._aes_iv = aes_iv

                pwd_payload = urlencode({"password": self.password}).encode("utf-8")
                enc_data = _aes_cbc_encrypt_b64(pwd_payload, aes_key, aes_iv)

                pwd_hash = hashlib.md5(
                    f"{self.username}{self.password}".encode("utf-8")
                ).hexdigest()
                sign_plain = (
                    f"k={aes_key.hex()}&i={aes_iv.hex()}&h={pwd_hash}&s={seq + len(enc_data)}"
                ).encode("utf-8")
                sign_hex = _rsa_pkcs1_v15_encrypt(sign_plain, modulus_hex, exponent_hex)

                login_res = await self._raw_post(
                    "/cgi-bin/luci/;stok=/login",
                    {"operation": "login", "data": enc_data, "sign": sign_hex},
                    params={"form": "login"},
                )
            else:
                # Fallback plaintext / unencrypted LuCI login on older Archer MR firmwares
                login_res = await self._raw_post(
                    "/cgi-bin/luci/;stok=/login",
                    {"operation": "login", "password": self.password},
                    params={"form": "login"},
                )

            if not login_res.get("success", False):
                err_code = str(login_res.get("errorcode") or "login_failed")
                raise BoxAuthError(f"TP-Link LuCI login failed ({err_code})")

            login_data = login_res.get("data")
            stok = (
                login_data.get("stok")
                if isinstance(login_data, dict)
                else login_res.get("stok")
            )
            if not stok:
                raise BoxAuthError("TP-Link LuCI login succeeded but returned no stok token")
            self._stok = str(stok)

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch cellular, WAN, Wi-Fi, LAN hosts, and SMS from TP-Link LuCI."""
        if not self._stok:
            await self.async_authenticate()

        lte_net, lte_stat, status_all, wifi_2g, wifi_5g, guest_cfg, sms_res = (
            await asyncio.gather(
                self._safe_luci("admin/lte", "net_info"),
                self._safe_luci("admin/lte", "status"),
                self._safe_luci("admin/status", "all"),
                self._safe_luci("admin/wireless", "wireless_2g"),
                self._safe_luci("admin/wireless", "wireless_5g"),
                self._safe_luci("admin/wireless", "guest"),
                self._safe_luci("admin/lte", "sms", {"pageNumber": 1, "amountPerPage": 20}),
            )
        )

        # Device info
        dev_info = status_all if isinstance(status_all, dict) else {}
        model_name = str(
            dev_info.get("printer_name")
            or dev_info.get("model")
            or dev_info.get("device_model")
            or "TP-Link 4G/5G Router"
        )
        firmware = str(dev_info.get("firmware_version") or "unknown")
        serial = str(dev_info.get("mac") or lte_stat.get("imei") or self.host)
        uptime = safe_int(dev_info.get("uptime"), 0)
        lan_ip = str(dev_info.get("lan_ipv4_ipaddr") or self.host)

        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=model_name,
            firmware_version=firmware,
            serial_or_uid=serial,
            uptime_seconds=uptime,
            lan_ip=lan_ip,
        )

        # Cellular diagnostics
        merged_lte = {**lte_stat, **lte_net}
        net_type_raw = str(
            merged_lte.get("network_type") or merged_lte.get("net_type") or "unknown"
        )
        sim_raw = str(merged_lte.get("sim_status") or "unknown").lower()
        if sim_raw in ("ready", "1", "connected", "inserted"):
            sim_status = "ready"
        elif "pin" in sim_raw:
            sim_status = "pin_required"
        elif "puk" in sim_raw:
            sim_status = "puk_required"
        elif "absent" in sim_raw or "none" in sim_raw or "unplug" in sim_raw:
            sim_status = "absent"
        else:
            sim_status = sim_raw or "unknown"

        band_raw = merged_lte.get("band")
        band = str(band_raw) if band_raw not in (None, "", "N/A") else None
        mobile_data_raw = merged_lte.get("mobile_data") or merged_lte.get("enable")
        mobile_data_enabled = (
            str(mobile_data_raw).lower() in ("on", "1", "true", "connected")
            if mobile_data_raw is not None
            else None
        )

        # SMS parsing
        sms_messages: list[SmsMessage] = []
        raw_sms = sms_res.get("sms_list") or sms_res.get("messages")
        sms_supported = isinstance(raw_sms, list)
        if isinstance(raw_sms, list):
            for item in raw_sms:
                if not isinstance(item, dict):
                    continue
                unread = str(item.get("unread") or item.get("status") or "").lower() in (
                    "1",
                    "true",
                    "unread",
                )
                sms_messages.append(
                    SmsMessage(
                        id=str(item.get("index") or item.get("id") or ""),
                        direction="sent"
                        if str(item.get("box") or "").lower() == "outbox"
                        else "inbox",
                        phone_number=str(item.get("from") or item.get("phone") or ""),
                        content=str(item.get("content") or ""),
                        timestamp_iso=str(item.get("receivedTime") or item.get("time") or ""),
                        unread=unread,
                    )
                )

        cellular = CellularDiagnostics(
            network_type=net_type_raw,
            operator_name=str(merged_lte.get("isp") or merged_lte.get("operator") or "") or None,
            plmn=str(merged_lte.get("plmn") or "") or None,
            sim_status=sim_status,
            mobile_data_enabled=mobile_data_enabled,
            signal_bars=safe_int(merged_lte.get("signal_strength"), None),  # type: ignore[arg-type]
            rsrp_dbm=safe_float(merged_lte.get("rsrp"), None),  # type: ignore[arg-type]
            rsrq_db=safe_float(merged_lte.get("rsrq"), None),  # type: ignore[arg-type]
            sinr_db=safe_float(merged_lte.get("snr") or merged_lte.get("sinr"), None),  # type: ignore[arg-type]
            rssi_dbm=safe_float(merged_lte.get("rssi"), None),  # type: ignore[arg-type]
            nr_rsrp_dbm=safe_float(merged_lte.get("nr_rsrp"), None),  # type: ignore[arg-type]
            nr_rsrq_db=safe_float(merged_lte.get("nr_rsrq"), None),  # type: ignore[arg-type]
            nr_sinr_db=safe_float(merged_lte.get("nr_snr") or merged_lte.get("nr_sinr"), None),  # type: ignore[arg-type]
            band=band,
            cell_id=str(merged_lte.get("cell_id") or "") or None,
            pci=safe_int(merged_lte.get("pci"), None),  # type: ignore[arg-type]
            earfcn=safe_int(merged_lte.get("earfcn"), None),  # type: ignore[arg-type]
            data_used_month_bytes=safe_int(merged_lte.get("total_statistics"), None),  # type: ignore[arg-type]
            data_limit_month_bytes=safe_int(merged_lte.get("data_limit"), None),  # type: ignore[arg-type]
            unread_sms_count=sum(1 for m in sms_messages if m.unread),
            imei=str(merged_lte.get("imei") or "") or None,
        )

        # WAN status
        wan_ip = str(dev_info.get("wan_ipv4_ipaddr") or merged_lte.get("ip") or "") or None
        wan_connected = bool(wan_ip and wan_ip != "0.0.0.0") or (
            str(merged_lte.get("conn_status") or "").lower() in ("connected", "1")
        )
        wan = WanStatus(
            connected=wan_connected,
            link_type=net_type_raw if net_type_raw != "unknown" else "cellular",
            ipv4_address=wan_ip,
            ipv6_address=str(dev_info.get("wan_ipv6_ipaddr") or "") or None,
            rate_down_kbps=safe_float(merged_lte.get("rx_speed"), 0.0),
            rate_up_kbps=safe_float(merged_lte.get("tx_speed"), 0.0),
        )

        # Wi-Fi status
        en_2g = str(wifi_2g.get("enable", "on")).lower() in ("on", "1", "true")
        en_5g = str(wifi_5g.get("enable", "off")).lower() in ("on", "1", "true")
        bands_active: list[str] = []
        if en_2g:
            bands_active.append("2.4GHz")
        if en_5g:
            bands_active.append("5GHz")
        wifi = WifiStatus(
            enabled=en_2g or en_5g,
            bands_active=bands_active,
            ssid_primary=str(wifi_2g.get("ssid") or wifi_5g.get("ssid") or "") or None,
            guest_enabled=str(guest_cfg.get("enable", "off")).lower() in ("on", "1", "true"),
            guest_ssid=str(guest_cfg.get("ssid") or "") or None,
        )

        # LAN hosts
        hosts: list[LanHost] = []
        seen_macs: set[str] = set()
        for key, conn_type in (
            ("access_devices_wireless_host", "wifi"),
            ("access_devices_wired", "ethernet"),
            ("client_list", "unknown"),
        ):
            raw_list = dev_info.get(key) or merged_lte.get(key) or []
            if not isinstance(raw_list, list):
                continue
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                mac = str(item.get("macaddr") or item.get("mac") or "").lower()
                if not mac or mac in seen_macs:
                    continue
                seen_macs.add(mac)
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(item.get("hostname") or item.get("name") or mac),
                        ipv4=str(item.get("ipaddr") or item.get("ip") or "") or None,
                        active=True,
                        connection_type=conn_type,
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=bool(wifi_2g or wifi_5g),
            supports_guest_wifi=bool(guest_cfg),
            supports_cellular=True,
            supports_sms=sms_supported,
            supports_sms_send=sms_supported,
            supports_mobile_data_toggle=True,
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
        """Enable or disable primary or guest Wi-Fi via TP-Link LuCI."""
        val = "on" if enabled else "off"
        if guest:
            await self._luci_call("admin/wireless", "guest", "write", {"enable": val})
            return
        await self._luci_call("admin/wireless", "wireless_2g", "write", {"enable": val})
        try:
            await self._luci_call("admin/wireless", "wireless_5g", "write", {"enable": val})
        except BoxDriverError:
            pass

    async def async_set_mobile_data(self, enabled: bool) -> None:
        """Enable or disable cellular mobile data on TP-Link Archer MR/NX."""
        await self._luci_call(
            "admin/lte",
            "mobile_data",
            "write",
            {"enable": "on" if enabled else "off"},
        )

    async def async_send_sms(self, phone: str, message: str) -> None:
        """Send an SMS via TP-Link LuCI admin/lte?form=sms."""
        if not phone or not message:
            raise BoxDriverError("Phone number and message are required to send SMS")
        await self._luci_call(
            "admin/lte",
            "sms",
            "send",
            {"to": phone, "textContent": message},
        )

    async def async_delete_sms(self, sms_id: str) -> None:
        """Delete an SMS via TP-Link LuCI admin/lte?form=sms."""
        await self._luci_call(
            "admin/lte",
            "sms",
            "delete",
            {"index": sms_id},
        )

    async def async_reboot(self) -> None:
        """Trigger TP-Link router reboot via admin/system?form=reboot."""
        await self._luci_call("admin/system", "reboot", "write")
