"""ZTE 4G/5G router driver (MC801A, MC888, MF286D, MU5001, Flybox 5G) for DomoLink Box."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from typing import Any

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
    classify_network_error,
    safe_float,
    safe_int,
)

_ZTE_GET_CMD_KEYS = ",".join(
    [
        "wa_inner_version",
        "model_name",
        "imei",
        "serial_number",
        "lan_ipaddr",
        "network_type",
        "rssi",
        "rscp",
        "lte_rsrp",
        "lte_rsrq",
        "lte_snr",
        "Z5g_rsrp",
        "Z5g_rsrq",
        "Z5g_snr",
        "network_provider",
        "wan_ipaddr",
        "ipv6_wan_ipaddr",
        "realtime_rx_thrpt",
        "realtime_tx_thrpt",
        "monthly_rx_bytes",
        "monthly_tx_bytes",
        "sim_pin_status",
        "modem_main_state",
        "lte_band",
        "nr5g_action_band",
        "lte_pci",
        "cell_id",
        "ppp_status",
        "wifi_enable",
        "SSID1",
        "guest_switch",
        "m_ssid_enable",
        "STATION_LIST",
        "sms_unread_num",
        "realtime_time",
    ]
)


def _decode_zte_sms_content(raw: str) -> str:
    """Decode ZTE hex-encoded UTF-16BE SMS content when applicable."""
    if not raw:
        return ""
    if len(raw) % 4 == 0 and all(c in "0123456789abcdefABCDEF" for c in raw):
        try:
            return bytes.fromhex(raw).decode("utf-16-be")
        except (ValueError, UnicodeDecodeError):
            pass
    return raw


def _encode_zte_sms_content(text: str) -> tuple[str, str]:
    """Encode SMS text into ZTE hex UTF-16BE and return (encoded, encode_type)."""
    try:
        text.encode("ascii")
        return text, "GSM7_default"
    except UnicodeEncodeError:
        return text.encode("utf-16-be").hex().upper(), "UNICODE"


def _normalize_zte_network_type(raw: str) -> str:
    """Map ZTE network_type string to normalized generation label."""
    val = (raw or "").strip().upper()
    if not val:
        return "unknown"
    if "5G" in val or "NR" in val:
        return "5G SA" if "SA" in val and "NSA" not in val else "5G NSA"
    if "LTE+" in val or "4G+" in val or "LTE-A" in val:
        return "4G+"
    if "LTE" in val or "4G" in val:
        return "4G"
    if "WCDMA" in val or "HSPA" in val or "UMTS" in val or "3G" in val:
        return "3G"
    if "GSM" in val or "EDGE" in val or "2G" in val:
        return "2G"
    if "NO" in val or "LIMITED" in val or "DISCONNECT" in val:
        return "offline"
    return raw


class ZteLteDriver(BaseBoxDriver):
    """Async driver for ZTE / Orange Flybox 5G / SFR Box 5G routers."""

    operator = "zte_lte"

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
        self._wa_inner_version = ""
        self._cr_version = ""
        self._auth_lock = asyncio.Lock()

    def _headers(self) -> dict[str, str]:
        return {
            "Referer": f"{self.base_url}/index.html",
            "X-Requested-With": "XMLHttpRequest",
        }

    async def _get_cmd(self, cmd: str, extra: dict[str, str] | None = None) -> dict[str, Any]:
        """Execute GET /goform/goform_get_cmd_process."""
        params: dict[str, str] = {
            "isTest": "false",
            "cmd": cmd,
            "multi_data": "1",
        }
        if extra:
            params.update(extra)

        try:
            async with self._session.get(
                f"{self.base_url}/goform/goform_get_cmd_process",
                params=params,
                headers=self._headers(),
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                raw = await resp.text()
        except Exception as err:
            raise classify_network_error(err, "ZTE LTE GET connection error") from err

        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError as err:
            raise BoxDriverError(f"ZTE LTE invalid JSON response: {err}") from err
        if not isinstance(data, dict):
            raise BoxDriverError("ZTE LTE unexpected non-object JSON response")
        return data

    async def _compute_ad(self) -> str | None:
        """Compute ZTE AD anti-CSRF token from RD if supported by firmware."""
        rd_data = await self._get_cmd("RD,cr_version,wa_inner_version")
        rd = str(rd_data.get("RD") or "")
        if not rd:
            return None
        wa_ver = str(rd_data.get("wa_inner_version") or self._wa_inner_version or "")
        cr_ver = str(rd_data.get("cr_version") or self._cr_version or "")
        base_str = wa_ver + cr_ver
        if "2" in cr_ver or len(rd) == 64:
            h1 = hashlib.sha256(base_str.encode("utf-8")).hexdigest().lower()
            return hashlib.sha256((h1 + rd).encode("utf-8")).hexdigest().lower()
        h1 = hashlib.md5(base_str.encode("utf-8")).hexdigest().lower()
        return hashlib.md5((h1 + rd).encode("utf-8")).hexdigest().lower()

    async def _set_cmd(
        self, goform_id: str, payload: dict[str, str] | None = None, *, retry_auth: bool = True
    ) -> dict[str, Any]:
        """Execute POST /goform/goform_set_cmd_process with optional AD token."""
        form: dict[str, str] = {"isTest": "false", "goformId": goform_id}
        if payload:
            form.update(payload)

        if goform_id != "LOGIN" and "AD" not in form:
            ad = await self._compute_ad()
            if ad:
                form["AD"] = ad

        try:
            async with self._session.post(
                f"{self.base_url}/goform/goform_set_cmd_process",
                data=form,
                headers=self._headers(),
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                raw = await resp.text()
        except Exception as err:
            raise classify_network_error(
                err, f"ZTE LTE POST [{goform_id}] connection error"
            ) from err

        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError as err:
            raise BoxDriverError(f"ZTE LTE [{goform_id}] invalid JSON: {err}") from err

        result = str(data.get("result") or "")
        if result in ("failure", "3", "4") and goform_id != "LOGIN":
            if retry_auth:
                await self.async_authenticate()
                return await self._set_cmd(goform_id, payload, retry_auth=False)
            raise BoxAuthError(f"ZTE LTE action {goform_id} unauthorized (result={result})")
        return data

    async def async_authenticate(self) -> None:
        """Authenticate against ZTE goform LOGIN using LD challenge hash."""
        async with self._auth_lock:
            chal = await self._get_cmd("LD,cr_version,wa_inner_version")
            self._wa_inner_version = str(chal.get("wa_inner_version") or "")
            self._cr_version = str(chal.get("cr_version") or "")
            ld = str(chal.get("LD") or "")

            if not self.password:
                return

            if ld:
                if "2" in self._cr_version or len(ld) == 64:
                    p_hash = hashlib.sha256(self.password.encode("utf-8")).hexdigest().upper()
                    final_pwd = (
                        hashlib.sha256((p_hash + ld).encode("utf-8")).hexdigest().upper()
                    )
                else:
                    p_hash = hashlib.md5(self.password.encode("utf-8")).hexdigest().upper()
                    final_pwd = (
                        hashlib.md5((p_hash + ld).encode("utf-8")).hexdigest().upper()
                    )
            else:
                final_pwd = base64.b64encode(self.password.encode("utf-8")).decode("utf-8")

            resp = await self._set_cmd(
                "LOGIN", {"password": final_pwd}, retry_auth=False
            )
            result = str(resp.get("result") or "")
            if result not in ("0", "success", ""):
                raise BoxAuthError(f"ZTE LTE login rejected (result={result})")

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch ZTE cellular, WAN, Wi-Fi, hosts, and SMS snapshot."""
        data = await self._get_cmd(_ZTE_GET_CMD_KEYS)

        # If protected keys came back empty, authenticate and retry once
        if not data.get("network_type") and not data.get("wa_inner_version") and self.password:
            await self.async_authenticate()
            data = await self._get_cmd(_ZTE_GET_CMD_KEYS)

        # Optional SMS fetch
        sms_messages: list[SmsMessage] = []
        supports_sms = False
        try:
            sms_resp = await self._get_cmd(
                "sms_data_total",
                {
                    "page": "0",
                    "data_per_page": "20",
                    "mem_store": "1",
                    "tags": "10",
                    "order_by": "order by id desc",
                },
            )
            raw_msgs = sms_resp.get("messages")
            if isinstance(raw_msgs, list):
                supports_sms = True
                for item in raw_msgs:
                    if not isinstance(item, dict):
                        continue
                    sms_messages.append(
                        SmsMessage(
                            id=str(item.get("id") or ""),
                            direction="sent" if str(item.get("tag")) == "2" else "inbox",
                            phone_number=str(item.get("number") or ""),
                            content=_decode_zte_sms_content(str(item.get("content") or "")),
                            timestamp_iso=str(item.get("date") or ""),
                            unread=str(item.get("tag")) == "1",
                        )
                    )
        except BoxDriverError:
            supports_sms = False

        model_name = str(data.get("model_name") or "ZTE 4G/5G")
        fw_ver = str(data.get("wa_inner_version") or "unknown")
        serial = str(data.get("serial_number") or data.get("imei") or self.host)

        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=model_name,
            firmware_version=fw_ver,
            serial_or_uid=serial,
            uptime_seconds=safe_int(data.get("realtime_time"), 0),
            lan_ip=str(data.get("lan_ipaddr") or self.host),
        )

        ppp_status = str(data.get("ppp_status") or "").lower()
        connected = ppp_status in ("ppp_connected", "ipv4_ipv6_connected", "ipv4_connected") or bool(
            data.get("wan_ipaddr")
        )
        net_type = _normalize_zte_network_type(str(data.get("network_type") or ""))
        if not connected and net_type == "unknown":
            net_type = "offline"

        rate_down_kbps = round(safe_float(data.get("realtime_rx_thrpt")) * 8.0 / 1000.0, 1)
        rate_up_kbps = round(safe_float(data.get("realtime_tx_thrpt")) * 8.0 / 1000.0, 1)
        month_rx = safe_int(data.get("monthly_rx_bytes"), 0)
        month_tx = safe_int(data.get("monthly_tx_bytes"), 0)
        month_total = (month_rx + month_tx) if (month_rx or month_tx) else None

        wan = WanStatus(
            connected=connected,
            link_type=net_type if net_type != "unknown" else "4G/5G",
            ipv4_address=str(data.get("wan_ipaddr") or "") or None,
            ipv6_address=str(data.get("ipv6_wan_ipaddr") or "") or None,
            rate_down_kbps=rate_down_kbps,
            rate_up_kbps=rate_up_kbps,
            bytes_down_total=month_rx or None,
            bytes_up_total=month_tx or None,
        )

        # Bands
        bands = [
            b
            for b in (
                str(data.get("lte_band") or "").strip(),
                str(data.get("nr5g_action_band") or "").strip(),
            )
            if b
        ]
        band_str = "+".join(bands) if bands else None

        sim_pin = str(data.get("sim_pin_status") or "").lower()
        modem_state = str(data.get("modem_main_state") or "").lower()
        if "pin" in sim_pin or "pin" in modem_state:
            sim_status = "pin_required"
        elif "puk" in sim_pin or "puk" in modem_state:
            sim_status = "puk_required"
        elif "no_sim" in modem_state or "absent" in sim_pin:
            sim_status = "absent"
        elif modem_state:
            sim_status = "ready"
        else:
            sim_status = "unknown"

        def _opt_float(key: str) -> float | None:
            raw_v = data.get(key)
            if raw_v in (None, "", "--"):
                return None
            val = safe_float(raw_v, default=float("nan"))
            return None if val != val else val

        cellular = CellularDiagnostics(
            network_type=net_type,
            operator_name=str(data.get("network_provider") or "") or None,
            sim_status=sim_status,
            mobile_data_enabled=connected if ppp_status else None,
            rsrp_dbm=_opt_float("lte_rsrp"),
            rsrq_db=_opt_float("lte_rsrq"),
            sinr_db=_opt_float("lte_snr"),
            rssi_dbm=_opt_float("rssi"),
            nr_rsrp_dbm=_opt_float("Z5g_rsrp"),
            nr_rsrq_db=_opt_float("Z5g_rsrq"),
            nr_sinr_db=_opt_float("Z5g_snr"),
            band=band_str,
            cell_id=str(data.get("cell_id") or "") or None,
            pci=safe_int(data.get("lte_pci")) if data.get("lte_pci") not in (None, "") else None,
            data_used_month_bytes=month_total,
            unread_sms_count=safe_int(
                data.get("sms_unread_num"),
                sum(1 for m in sms_messages if m.unread),
            ),
            imei=str(data.get("imei") or "") or None,
        )

        wifi_enabled = str(data.get("wifi_enable") or "1") == "1"
        guest_enabled = str(data.get("guest_switch") or "0") == "1"
        wifi = WifiStatus(
            enabled=wifi_enabled,
            bands_active=["2.4GHz", "5GHz"] if wifi_enabled else [],
            ssid_primary=str(data.get("SSID1") or "") or None,
            guest_enabled=guest_enabled,
        )

        hosts: list[LanHost] = []
        raw_stations = data.get("STATION_LIST")
        if isinstance(raw_stations, str) and raw_stations.strip().startswith("["):
            try:
                raw_stations = json.loads(raw_stations)
            except ValueError:
                raw_stations = []
        if isinstance(raw_stations, list):
            for st in raw_stations:
                if not isinstance(st, dict):
                    continue
                mac = str(st.get("mac_addr") or st.get("mac") or "").upper()
                if not mac:
                    continue
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(st.get("hostname") or mac),
                        ipv4=str(st.get("ip_addr") or st.get("ip") or "") or None,
                        active=True,
                        connection_type="wifi",
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi="guest_switch" in data,
            supports_cellular=True,
            supports_sms=supports_sms,
            supports_sms_send=supports_sms,
            supports_mobile_data_toggle=True,
            supports_band_info=band_str is not None,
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
        """Enable or disable primary or guest Wi-Fi on ZTE."""
        if guest:
            await self._set_cmd(
                "SET_GUEST_WIFI_INFO",
                {"guest_switch": "1" if enabled else "0"},
            )
        else:
            await self._set_cmd(
                "SET_WIFI_INFO",
                {"wifiEnabled": "1" if enabled else "0"},
            )

    async def async_reboot(self) -> None:
        """Trigger ZTE router reboot."""
        await self._set_cmd("REBOOT_DEVICE")

    async def async_set_mobile_data(self, enabled: bool) -> None:
        """Connect or disconnect cellular mobile data."""
        await self._set_cmd("CONNECT_NETWORK" if enabled else "DISCONNECT_NETWORK")

    async def async_send_sms(self, phone: str, message: str) -> None:
        """Send an SMS via the ZTE router."""
        encoded, encode_type = _encode_zte_sms_content(message)
        await self._set_cmd(
            "SEND_SMS",
            {
                "notCallback": "true",
                "Number": phone,
                "MessageBody": encoded,
                "ID": "-1",
                "encode_type": encode_type,
            },
        )

    async def async_delete_sms(self, sms_id: str) -> None:
        """Delete an SMS by ID."""
        await self._set_cmd("DELETE_SMS", {"msg_id": f"{sms_id};", "notCallback": "true"})
