"""Alcatel / TCL LinkHub (Orange Flybox 4G) JSON-RPC 2.0 driver."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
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
    BoxUnsupportedActionError,
    classify_network_error,
    safe_float,
    safe_int,
)

_TCL_VERIFICATION_KEY = "KWebUI"

_NETWORK_TYPE_MAP: dict[int, str] = {
    0: "offline",
    1: "2G",
    2: "2G",
    3: "3G",
    4: "3G",
    5: "3G",
    6: "4G",
    7: "4G",
    8: "4G+",
    9: "4G+",
    10: "5G NSA",
    11: "5G SA",
}

_SIM_STATE_MAP: dict[int, str] = {
    0: "absent",
    1: "pin_required",
    2: "puk_required",
    3: "pin_locked",
    4: "initializing",
    5: "unknown",
    6: "invalid",
    7: "ready",
}


class AlcatelTclDriver(BaseBoxDriver):
    """Async driver for Alcatel / TCL LinkHub routers (/jrd/webapi JSON-RPC 2.0)."""

    operator = "alcatel_tcl"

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
        self._token: str | None = None
        self._rpc_id: int = 0
        self._auth_lock = asyncio.Lock()
        self._req_sem = asyncio.Semaphore(4)

    def _next_id(self) -> str:
        self._rpc_id += 1
        return str(self._rpc_id)

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Referer": f"{self.base_url}/index.html",
            "_TclRequestVerificationKey": _TCL_VERIFICATION_KEY,
            "_TclRequestVerificationToken": self._token or "null",
        }

    async def _raw_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "id": self._next_id(),
            "jsonrpc": "2.0",
            "method": method,
            "params": params if params is not None else {},
        }
        endpoints = [(self.use_https, self.port), *self._alternate_endpoints()]
        last_err: BaseException | None = None

        for idx, (use_https, port) in enumerate(endpoints):
            scheme = "https" if use_https else "http"
            default_port = 443 if use_https else 80
            origin = (
                f"{scheme}://{self.host}:{port}"
                if port and port != default_port
                else f"{scheme}://{self.host}"
            )
            url = f"{origin}/jrd/webapi"
            try:
                async with self._req_sem, self._session.post(
                    url,
                    json=payload,
                    headers=self._headers(),
                    timeout=aiohttp.ClientTimeout(total=10),
                    ssl=False,
                ) as resp:
                    if resp.status in (401, 403):
                        raise BoxAuthError(f"Alcatel/TCL HTTP {resp.status} on {method}")
                    if resp.status >= 400:
                        raise BoxDriverError(f"Alcatel/TCL HTTP {resp.status} on {method}")

                    hdr_token = resp.headers.get("_TclRequestVerificationToken")
                    if hdr_token and hdr_token not in ("null", "None"):
                        self._token = hdr_token

                    data = await resp.json(content_type=None)
                    if use_https != self.use_https or port != self.port:
                        self.use_https = use_https
                        self.port = port
                    return data if isinstance(data, dict) else {}
            except (BoxAuthError, BoxDriverError):
                raise
            except (aiohttp.ClientConnectorError, asyncio.TimeoutError) as err:
                last_err = err
                if idx < len(endpoints) - 1:
                    continue
                raise classify_network_error(err, f"Alcatel/TCL RPC {method}") from err
            except Exception as err:
                raise classify_network_error(err, f"Alcatel/TCL RPC {method}") from err

        raise classify_network_error(
            last_err or BoxDriverError("Connection failed"), f"Alcatel/TCL RPC {method}"
        )

    async def _rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        require_auth: bool = True,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        if require_auth and not self._token:
            await self.async_authenticate()

        data = await self._raw_rpc(method, params)
        err = data.get("error")
        if isinstance(err, dict):
            code = str(err.get("code", ""))
            msg = str(err.get("message", "Unknown RPC error"))
            if code in ("-32604", "-32000", "010101", "010601", "100101", "100201"):
                if retry_auth:
                    self._token = None
                    await self.async_authenticate()
                    return await self._rpc(
                        method, params, require_auth=require_auth, retry_auth=False
                    )
                raise BoxAuthError(f"Alcatel/TCL auth error on {method} ({code}): {msg}")
            raise BoxDriverError(f"Alcatel/TCL RPC error on {method} ({code}): {msg}")

        result = data.get("result")
        return result if isinstance(result, dict) else {}

    async def _safe_rpc(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            return await self._rpc(method, params)
        except BoxAuthError:
            raise
        except BoxDriverError:
            return {}

    async def async_authenticate(self) -> None:
        """Authenticate against Alcatel/TCL /jrd/webapi via Login RPC."""
        async with self._auth_lock:
            self._token = None
            data = await self._raw_rpc(
                "Login",
                {
                    "UserName": self.username,
                    "Password": self.password,
                },
            )
            err = data.get("error")
            if isinstance(err, dict):
                code = str(err.get("code", ""))
                msg = str(err.get("message", "Authentication failed"))
                # Some Alcatel firmwares allow read-only access when already logged in or no password
                if not self.password and code in ("010101", "-32604"):
                    state = await self._raw_rpc("GetLoginState", {})
                    st_res = state.get("result")
                    if isinstance(st_res, dict) and safe_int(st_res.get("State")) == 1:
                        self._token = str(st_res.get("token") or "1")
                        return
                raise BoxAuthError(f"Alcatel/TCL login failed ({code}): {msg}")

            result = data.get("result")
            if isinstance(result, dict) and result.get("token") is not None:
                self._token = str(result["token"])
            elif not self._token:
                # Some units return empty result {} and rely on session cookie
                self._token = "1"

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch system, cellular, WAN, Wi-Fi, LAN hosts, and SMS data."""
        if not self._token:
            await self.async_authenticate()

        sys_info, sys_status, net_info, sim_info, conn_state, usage_rec, wlan_cfg, hosts_res = (
            await asyncio.gather(
                self._safe_rpc("GetSystemInfo"),
                self._safe_rpc("GetSystemStatus"),
                self._safe_rpc("GetNetworkInfo"),
                self._safe_rpc("GetSimStatus"),
                self._safe_rpc("GetConnectionState"),
                self._safe_rpc("GetUsageRecord"),
                self._safe_rpc("GetWlanSettings"),
                self._safe_rpc("GetConnectedDeviceList"),
            )
        )

        # SMS list (inbox + sent) — optional depending on operator firmware
        sms_messages: list[SmsMessage] = []
        sms_supported = False
        for key, direction in (("inbox", "inbox"), ("sent", "sent")):
            res = await self._safe_rpc("GetSMSContentList", {"Page": 0, "key": key})
            raw_list = res.get("SMSList")
            if isinstance(raw_list, list):
                sms_supported = True
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    sms_type = safe_int(item.get("SMSType"), 1)
                    sms_messages.append(
                        SmsMessage(
                            id=str(item.get("SMSId") or ""),
                            direction="sent" if direction == "sent" or sms_type == 2 else "inbox",
                            phone_number=str(item.get("PhoneNumber") or ""),
                            content=str(item.get("SMSContent") or ""),
                            timestamp_iso=str(item.get("SMSTime") or ""),
                            unread=(direction == "inbox" and sms_type == 0),
                        )
                    )

        # Device info
        model_name = str(
            sys_info.get("DeviceName")
            or sys_info.get("ModelName")
            or "Alcatel / TCL LinkHub"
        )
        firmware = str(sys_info.get("SwVersion") or sys_info.get("FirmwareVersion") or "unknown")
        serial = str(
            sys_info.get("MacAddress")
            or sys_info.get("SerialNumber")
            or sys_info.get("IMEI")
            or self.host
        )
        uptime = safe_int(
            sys_status.get("RunTime")
            or sys_status.get("UpTime")
            or conn_state.get("ConnectionTime"),
            0,
        )
        lan_ip = str(sys_info.get("LanIP") or sys_info.get("IPv4Addr") or self.host)

        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=model_name,
            firmware_version=firmware,
            serial_or_uid=serial,
            uptime_seconds=uptime,
            lan_ip=lan_ip,
        )

        # Cellular diagnostics
        raw_net_type = net_info.get("NetworkType", sys_status.get("NetworkType"))
        if isinstance(raw_net_type, str) and not raw_net_type.isdigit():
            network_type = raw_net_type
        else:
            network_type = _NETWORK_TYPE_MAP.get(safe_int(raw_net_type, -1), "unknown")

        raw_sim_state = safe_int(sim_info.get("SIMState"), -1)
        sim_status = _SIM_STATE_MAP.get(raw_sim_state, "unknown")

        conn_status_code = safe_int(
            conn_state.get("ConnectionStatus", sys_status.get("ConnectionStatus")), 0
        )
        connected = conn_status_code == 2

        rsrp = safe_float(net_info.get("RSRP"), None)  # type: ignore[arg-type]
        rsrq = safe_float(net_info.get("RSRQ"), None)  # type: ignore[arg-type]
        sinr = safe_float(net_info.get("SINR"), None)  # type: ignore[arg-type]
        rssi = safe_float(net_info.get("RSSI"), None)  # type: ignore[arg-type]
        pci = safe_int(net_info.get("PCI"), None)  # type: ignore[arg-type]
        earfcn = safe_int(net_info.get("EARFCN"), None)  # type: ignore[arg-type]
        band_raw = net_info.get("Band")
        band = str(band_raw) if band_raw not in (None, "", 0) else None

        used_bytes = safe_int(
            usage_rec.get("UsedData") or usage_rec.get("MonthlyUsedData") or usage_rec.get("HUseData"),
            None,  # type: ignore[arg-type]
        )
        limit_bytes = safe_int(
            usage_rec.get("MonthlyDataPlan") or usage_rec.get("DataLimit"),
            None,  # type: ignore[arg-type]
        )
        unread_count = sum(1 for m in sms_messages if m.unread)

        cellular = CellularDiagnostics(
            network_type=network_type,
            operator_name=str(net_info.get("NetworkName") or "") or None,
            plmn=str(net_info.get("PLMN") or sim_info.get("PLMN") or "") or None,
            sim_status=sim_status,
            mobile_data_enabled=connected if conn_status_code in (0, 2) else None,
            signal_bars=safe_int(
                net_info.get("SignalStrength", sys_status.get("SignalStrength")),
                None,  # type: ignore[arg-type]
            ),
            rsrp_dbm=rsrp,
            rsrq_db=rsrq,
            sinr_db=sinr,
            rssi_dbm=rssi,
            band=band,
            cell_id=str(net_info.get("CellId") or "") or None,
            pci=pci,
            earfcn=earfcn,
            data_used_month_bytes=used_bytes,
            data_limit_month_bytes=limit_bytes,
            unread_sms_count=unread_count,
            imei=str(sys_info.get("IMEI") or "") or None,
        )

        # WAN status
        dl_rate_bps = safe_float(conn_state.get("DlRate"), 0.0)
        ul_rate_bps = safe_float(conn_state.get("UlRate"), 0.0)
        ipv4 = str(
            conn_state.get("IPv4Adrress") or conn_state.get("IPv4Address") or ""
        ) or None
        ipv6 = str(conn_state.get("IPv6Address") or "") or None
        wan = WanStatus(
            connected=connected,
            link_type=network_type if network_type != "offline" else "cellular",
            ipv4_address=ipv4,
            ipv6_address=ipv6,
            rate_down_kbps=round((dl_rate_bps * 8.0) / 1000.0, 2),
            rate_up_kbps=round((ul_rate_bps * 8.0) / 1000.0, 2),
            bytes_down_total=safe_int(conn_state.get("DlBytes"), None),  # type: ignore[arg-type]
            bytes_up_total=safe_int(conn_state.get("UlBytes"), None),  # type: ignore[arg-type]
        )

        # Wi-Fi status
        ap_status = safe_int(
            wlan_cfg.get("ApStatus", wlan_cfg.get("WlanAPMode", sys_status.get("WlanState"))),
            1,
        )
        guest_status = safe_int(
            wlan_cfg.get("GuestApStatus", wlan_cfg.get("GuestEnable")), 0
        )
        bands: list[str] = []
        if wlan_cfg.get("WlanAPMode2G", 1):
            bands.append("2.4GHz")
        if wlan_cfg.get("WlanAPMode5G"):
            bands.append("5GHz")
        wifi = WifiStatus(
            enabled=bool(ap_status),
            bands_active=bands or (["2.4GHz"] if ap_status else []),
            ssid_primary=str(wlan_cfg.get("Ssid") or wlan_cfg.get("SSID") or "") or None,
            guest_enabled=bool(guest_status),
            guest_ssid=str(wlan_cfg.get("GuestSsid") or "") or None,
        )

        # LAN hosts
        hosts: list[LanHost] = []
        raw_hosts = hosts_res.get("ConnectedList") or hosts_res.get("DeviceList") or []
        if isinstance(raw_hosts, list):
            for item in raw_hosts:
                if not isinstance(item, dict):
                    continue
                mac = str(item.get("MacAddress") or "").lower()
                if not mac:
                    continue
                conn_mode = safe_int(item.get("ConnectMode"), -1)
                conn_type = "wifi" if conn_mode == 1 else ("ethernet" if conn_mode in (0, 2) else "unknown")
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(item.get("DeviceName") or mac),
                        ipv4=str(item.get("IPAddress") or "") or None,
                        active=bool(item.get("IsActive", True)),
                        connection_type=conn_type,
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi="GuestApStatus" in wlan_cfg or "GuestEnable" in wlan_cfg,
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
        """Enable or disable primary or guest Wi-Fi on Alcatel/TCL."""
        current = await self._safe_rpc("GetWlanSettings")
        if guest:
            if "GuestApStatus" not in current and "GuestEnable" not in current:
                raise BoxUnsupportedActionError(
                    "Guest Wi-Fi toggle is not supported on this Alcatel/TCL firmware"
                )
            payload = dict(current)
            if "GuestApStatus" in current:
                payload["GuestApStatus"] = 1 if enabled else 0
            else:
                payload["GuestEnable"] = 1 if enabled else 0
            await self._rpc("SetWlanSettings", payload)
            return

        payload = dict(current)
        if "ApStatus" in current:
            payload["ApStatus"] = 1 if enabled else 0
        else:
            payload["WlanAPMode"] = 1 if enabled else 0
        await self._rpc("SetWlanSettings", payload)

    async def async_set_mobile_data(self, enabled: bool) -> None:
        """Enable or disable cellular mobile data connection."""
        await self._rpc(
            "SetConnectionSettings",
            {
                "ConnectMode": 1 if enabled else 0,
                "RoamingConnect": 0,
            },
        )

    async def async_send_sms(self, phone: str, message: str) -> None:
        """Send an SMS via the Alcatel/TCL router SIM card."""
        if not phone or not message:
            raise BoxDriverError("Phone number and message are required to send SMS")
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        await self._rpc(
            "SendSMS",
            {
                "SMSId": -1,
                "SMSContent": message,
                "PhoneNumber": [phone],
                "SMSTime": now_str,
            },
        )

    async def async_delete_sms(self, sms_id: str) -> None:
        """Delete an SMS from Alcatel/TCL router memory."""
        parsed_id: int | str = safe_int(sms_id, -1)
        if parsed_id == -1:
            parsed_id = sms_id
        await self._rpc(
            "DeleteSMS",
            {
                "DelFlag": 1,
                "SMSArray": [parsed_id],
            },
        )

    async def async_reboot(self) -> None:
        """Trigger an Alcatel/TCL router reboot."""
        await self._rpc("SetDeviceReboot", {})
