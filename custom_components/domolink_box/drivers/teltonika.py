"""Teltonika RutOS REST API (RUT240/241/950/955/RUTX11/RUTX50) driver for DomoLink Box."""
from __future__ import annotations

import asyncio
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
    BoxUnsupportedActionError,
    classify_network_error,
    safe_float,
    safe_int,
)


def _normalize_rutos_net_type(raw: str) -> str:
    """Normalize Teltonika RutOS connection type string."""
    val = (raw or "").strip().upper()
    if not val:
        return "unknown"
    if "5G" in val or "NR" in val:
        return "5G SA" if "SA" in val and "NSA" not in val else "5G NSA"
    if "LTE-A" in val or "4G+" in val or "CA" in val:
        return "4G+"
    if "LTE" in val or "4G" in val:
        return "4G"
    if "WCDMA" in val or "HSPA" in val or "UMTS" in val or "3G" in val:
        return "3G"
    if "GSM" in val or "EDGE" in val or "2G" in val:
        return "2G"
    return raw


def _opt_float(val: Any) -> float | None:
    if val in (None, "", "N/A", "--"):
        return None
    f = safe_float(val, default=float("nan"))
    return None if f != f else f


class TeltonikaDriver(BaseBoxDriver):
    """Async driver for Teltonika RutOS REST API (/api/...)."""

    operator = "teltonika"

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
        self._modem_id: str | None = None
        self._mobile_iface: str | None = None
        self._auth_lock = asyncio.Lock()

    async def async_authenticate(self) -> None:
        """Obtain Bearer JWT from RutOS /api/login."""
        async with self._auth_lock:
            payload = {"username": self.username, "password": self.password}
            try:
                async with self._session.post(
                    f"{self.base_url}/api/login",
                    json=payload,
                    ssl=False,
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    raw = await resp.text()
                    status = resp.status
            except Exception as err:
                raise classify_network_error(
                    err, "Teltonika RutOS login connection error"
                ) from err

            try:
                data = json.loads(raw) if raw.strip() else {}
            except ValueError as err:
                raise BoxDriverError(f"Teltonika invalid login JSON: {err}") from err

            if status in (401, 403):
                raise BoxAuthError("Teltonika RutOS authentication failed (invalid credentials)")

            token = ""
            if isinstance(data, dict):
                token = str(
                    (data.get("data") or {}).get("token")
                    if isinstance(data.get("data"), dict)
                    else data.get("token") or ""
                )
            if not token:
                raise BoxAuthError("Teltonika RutOS login did not return a JWT token")
            self._token = token

    async def _api_request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        """Execute an authenticated RutOS REST API call with automatic 401 refresh."""
        if not self._token:
            await self.async_authenticate()

        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            async with self._session.request(
                method,
                f"{self.base_url}{path}",
                json=json_body,
                headers=headers,
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                status = resp.status
                raw = await resp.text()
        except Exception as err:
            raise classify_network_error(
                err, f"Teltonika [{path}] connection error"
            ) from err

        if status == 401:
            if retry_auth:
                self._token = None
                await self.async_authenticate()
                return await self._api_request(
                    method, path, json_body=json_body, retry_auth=False
                )
            raise BoxAuthError(f"Teltonika [{path}] unauthorized (401)")

        if status >= 400:
            raise BoxDriverError(f"Teltonika [{path}] HTTP {status}: {raw[:200]}")

        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except ValueError as err:
            raise BoxDriverError(f"Teltonika [{path}] invalid JSON: {err}") from err
        return parsed if isinstance(parsed, dict) else {"data": parsed}

    async def _optional_get(self, path: str) -> dict[str, Any] | None:
        try:
            return await self._api_request("GET", path)
        except BoxAuthError:
            raise
        except BoxDriverError:
            return None

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch RutOS modem, interfaces, wireless, SMS, and device state."""
        modems_resp = await self._optional_get("/api/modems/status")
        ifaces_resp = await self._optional_get("/api/interfaces/status")
        wifi_resp = await self._optional_get("/api/wireless/devices/status")
        sys_resp = await self._optional_get("/api/system/device/status")
        sms_resp = await self._optional_get("/api/messages/status")
        dhcp_resp = await self._optional_get("/api/dhcp/leases/status")

        # Device info
        sys_data = (sys_resp or {}).get("data")
        if not isinstance(sys_data, dict):
            sys_data = sys_resp or {}
        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=str(sys_data.get("model") or sys_data.get("device_name") or "Teltonika RUT"),
            firmware_version=str(sys_data.get("fw_version") or "unknown"),
            serial_or_uid=str(sys_data.get("serial") or self.host),
            uptime_seconds=safe_int(sys_data.get("uptime"), 0),
            cpu_temp_c=_opt_float(sys_data.get("temperature")),
            lan_ip=self.host,
        )

        # Modem / Cellular
        modem_list = (modems_resp or {}).get("data")
        modem: dict[str, Any] = (
            modem_list[0]
            if isinstance(modem_list, list) and modem_list and isinstance(modem_list[0], dict)
            else (modem_list if isinstance(modem_list, dict) else {})
        )
        if modem.get("id"):
            self._modem_id = str(modem["id"])

        net_type = _normalize_rutos_net_type(
            str(modem.get("conntype") or modem.get("netstate") or "")
        )
        mcc = str(modem.get("mcc") or "")
        mnc = str(modem.get("mnc") or "")
        plmn = f"{mcc}{mnc}" if (mcc and mnc) else None

        sim_raw = str(modem.get("simstate") or "").lower()
        if "inserted" in sim_raw or "ready" in sim_raw or sim_raw == "1":
            sim_status = "ready"
        elif "pin" in sim_raw:
            sim_status = "pin_required"
        elif "puk" in sim_raw:
            sim_status = "puk_required"
        elif "not" in sim_raw or "absent" in sim_raw:
            sim_status = "absent"
        else:
            sim_status = "unknown"

        band = str(modem.get("band") or modem.get("active_sim_band") or "") or None

        # WAN interface
        iface_list = (ifaces_resp or {}).get("data")
        wan_iface: dict[str, Any] = {}
        if isinstance(iface_list, list):
            for item in iface_list:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("id") or item.get("name") or "")
                proto = str(item.get("proto") or "").lower()
                if "mob" in name or "wwan" in proto or name.startswith("wan"):
                    wan_iface = item
                    if "mob" in name:
                        self._mobile_iface = name
                    if item.get("up"):
                        break

        ipaddrs = wan_iface.get("ipaddrs") or []
        ipv4 = None
        if isinstance(ipaddrs, list) and ipaddrs:
            first = ipaddrs[0]
            ipv4 = str(first.get("address") if isinstance(first, dict) else first).split("/")[0]
        elif wan_iface.get("ipv4"):
            ipv4 = str(wan_iface["ipv4"])

        connected = bool(wan_iface.get("up")) or (net_type not in ("unknown", "offline"))
        bytes_rx = safe_int(wan_iface.get("rx_bytes"), 0) or None
        bytes_tx = safe_int(wan_iface.get("tx_bytes"), 0) or None
        if device.uptime_seconds == 0 and wan_iface.get("uptime"):
            device.uptime_seconds = safe_int(wan_iface.get("uptime"), 0)

        wan = WanStatus(
            connected=connected,
            link_type=net_type if net_type != "unknown" else "4G/5G",
            ipv4_address=ipv4,
            bytes_down_total=bytes_rx,
            bytes_up_total=bytes_tx,
        )

        # SMS
        sms_messages: list[SmsMessage] = []
        supports_sms = sms_resp is not None
        raw_msgs = (sms_resp or {}).get("data")
        if isinstance(raw_msgs, list):
            for item in raw_msgs:
                if not isinstance(item, dict):
                    continue
                sms_messages.append(
                    SmsMessage(
                        id=str(item.get("id") or ""),
                        direction="inbox",
                        phone_number=str(item.get("sender") or item.get("number") or ""),
                        content=str(item.get("message") or item.get("text") or ""),
                        timestamp_iso=str(item.get("date") or ""),
                        unread=not bool(item.get("read", True)),
                    )
                )

        cellular = CellularDiagnostics(
            network_type=net_type,
            operator_name=str(modem.get("operator") or "") or None,
            plmn=plmn,
            sim_status=sim_status,
            mobile_data_enabled=bool(wan_iface.get("enabled", True)) if wan_iface else None,
            signal_bars=safe_int(modem.get("signal")) if modem.get("signal") is not None else None,
            rsrp_dbm=_opt_float(modem.get("rsrp")),
            rsrq_db=_opt_float(modem.get("rsrq")),
            sinr_db=_opt_float(modem.get("sinr")),
            rssi_dbm=_opt_float(modem.get("rssi")),
            band=band,
            cell_id=str(modem.get("cellid") or "") or None,
            pci=safe_int(modem.get("pcid")) if modem.get("pcid") not in (None, "") else None,
            earfcn=safe_int(modem.get("earfcn")) if modem.get("earfcn") not in (None, "") else None,
            unread_sms_count=sum(1 for m in sms_messages if m.unread),
            imei=str(modem.get("imei") or "") or None,
        )

        # Wi-Fi
        wifi_data = (wifi_resp or {}).get("data")
        wifi_enabled = False
        ssid_primary: str | None = None
        bands_active: list[str] = []
        hosts: list[LanHost] = []
        seen_macs: set[str] = set()

        if isinstance(wifi_data, list):
            for radio in wifi_data:
                if not isinstance(radio, dict):
                    continue
                if radio.get("up") or radio.get("enabled"):
                    wifi_enabled = True
                    band_str = str(radio.get("band") or "2.4GHz")
                    if band_str not in bands_active:
                        bands_active.append(band_str)
                for iface in radio.get("interfaces") or []:
                    if not isinstance(iface, dict):
                        continue
                    if not ssid_primary and iface.get("ssid"):
                        ssid_primary = str(iface["ssid"])
                    for client in iface.get("assoclist") or iface.get("clients") or []:
                        if not isinstance(client, dict):
                            continue
                        mac = str(client.get("mac") or "").upper()
                        if mac and mac not in seen_macs:
                            seen_macs.add(mac)
                            hosts.append(
                                LanHost(
                                    mac=mac,
                                    hostname=str(client.get("hostname") or mac),
                                    ipv4=str(client.get("ip") or "") or None,
                                    active=True,
                                    connection_type="wifi",
                                    rssi_dbm=safe_int(client.get("signal"))
                                    if client.get("signal") is not None
                                    else None,
                                )
                            )

        # DHCP leases fallback/supplement
        dhcp_data = (dhcp_resp or {}).get("data")
        if isinstance(dhcp_data, list):
            for lease in dhcp_data:
                if not isinstance(lease, dict):
                    continue
                mac = str(lease.get("mac") or lease.get("macaddr") or "").upper()
                if not mac or mac in seen_macs:
                    continue
                seen_macs.add(mac)
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(lease.get("hostname") or mac),
                        ipv4=str(lease.get("ip") or lease.get("ipaddr") or "") or None,
                        active=True,
                        connection_type="ethernet",
                    )
                )

        wifi = WifiStatus(
            enabled=wifi_enabled,
            bands_active=bands_active,
            ssid_primary=ssid_primary,
        )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=wifi_resp is not None,
            supports_temperature=device.cpu_temp_c is not None,
            supports_cellular=True,
            supports_sms=supports_sms,
            supports_sms_send=supports_sms,
            supports_mobile_data_toggle=self._mobile_iface is not None,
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
        """Enable or disable Wi-Fi radios via RutOS REST API."""
        if guest:
            raise BoxUnsupportedActionError("Guest Wi-Fi toggle is not supported on Teltonika")
        wifi_resp = await self._api_request("GET", "/api/wireless/devices/status")
        radios = wifi_resp.get("data")
        if not isinstance(radios, list) or not radios:
            raise BoxUnsupportedActionError("No wireless devices found on Teltonika router")
        for radio in radios:
            if not isinstance(radio, dict):
                continue
            radio_id = str(radio.get("id") or radio.get("name") or "")
            if radio_id:
                await self._api_request(
                    "PUT",
                    f"/api/wireless/devices/config/{radio_id}",
                    json_body={"data": {"enabled": "1" if enabled else "0"}},
                )

    async def async_reboot(self) -> None:
        """Trigger Teltonika router reboot."""
        await self._api_request("POST", "/api/system/actions/reboot", json_body={})

    async def async_set_mobile_data(self, enabled: bool) -> None:
        """Enable or disable mobile WAN interface."""
        iface = self._mobile_iface or "mob1s1a1"
        await self._api_request(
            "PUT",
            f"/api/interfaces/config/{iface}",
            json_body={"data": {"enabled": "1" if enabled else "0"}},
        )

    async def async_send_sms(self, phone: str, message: str) -> None:
        """Send an SMS via Teltonika RutOS API."""
        payload: dict[str, Any] = {
            "data": {
                "number": phone,
                "message": message,
                "modem": self._modem_id or "1-1",
            }
        }
        await self._api_request("POST", "/api/messages/actions/send", json_body=payload)

    async def async_delete_sms(self, sms_id: str) -> None:
        """Delete an SMS from Teltonika RutOS."""
        await self._api_request("DELETE", f"/api/messages/config/{sms_id}")
