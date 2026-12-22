"""Nokia FastMile / Box 5G Free local CGI (*_app.cgi) driver."""
from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from ..models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    CellularDiagnostics,
    LanHost,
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


def _first_dict(val: Any) -> dict[str, Any]:
    """Return the dict itself or the first dict element of a list."""
    if isinstance(val, dict):
        return val
    if isinstance(val, list) and val and isinstance(val[0], dict):
        return val[0]
    return {}


class NokiaFastmileDriver(BaseBoxDriver):
    """Async driver for Nokia FastMile / Box 5G Free local CGI endpoints."""

    operator = "nokia_fastmile"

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
        self._authenticated = False
        self._sid: str | None = None
        self._auth_lock = asyncio.Lock()
        self._req_sem = asyncio.Semaphore(4)

    def _origin(self, use_https: bool, port: int) -> str:
        scheme = "https" if use_https else "http"
        default_port = 443 if use_https else 80
        if port and port != default_port:
            return f"{scheme}://{self.host}:{port}"
        return f"{scheme}://{self.host}"

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        data: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        require_auth: bool = True,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        if require_auth and not self._authenticated:
            await self.async_authenticate()

        endpoints = [(self.use_https, self.port), *self._alternate_endpoints()]
        last_err: BaseException | None = None
        headers: dict[str, str] = {"Accept": "application/json, text/plain, */*"}
        if self._sid:
            headers["Cookie"] = f"sid={self._sid}"

        for idx, (use_https, port) in enumerate(endpoints):
            url = f"{self._origin(use_https, port)}/{endpoint.lstrip('/')}"
            try:
                async with self._req_sem, self._session.request(
                    method,
                    url,
                    data=data,
                    json=json_body,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=10),
                    ssl=False,
                ) as resp:
                    if resp.status in (401, 403):
                        if retry_auth and require_auth:
                            self._authenticated = False
                            await self.async_authenticate()
                            return await self._request(
                                method,
                                endpoint,
                                data=data,
                                json_body=json_body,
                                require_auth=require_auth,
                                retry_auth=False,
                            )
                        raise BoxAuthError(f"Nokia FastMile HTTP {resp.status} on {endpoint}")

                    if resp.status >= 400:
                        raise BoxDriverError(
                            f"Nokia FastMile HTTP {resp.status} on {endpoint}"
                        )

                    if use_https != self.use_https or port != self.port:
                        self.use_https = use_https
                        self.port = port

                    if "sid" in resp.cookies:
                        self._sid = resp.cookies["sid"].value

                    text = await resp.text()
                    if not text.strip():
                        return {}
                    try:
                        parsed = await resp.json(content_type=None)
                    except Exception:
                        return {"raw": text}

                    if isinstance(parsed, dict):
                        # Some Nokia CGI endpoints return {"result": "fail"} or {"errno": 1} on expired session
                        err_msg = str(parsed.get("errmsg") or parsed.get("error") or "").lower()
                        if (
                            parsed.get("result") in ("fail", "auth_fail")
                            or "session" in err_msg
                            or "login" in err_msg
                        ) and require_auth and retry_auth:
                            self._authenticated = False
                            await self.async_authenticate()
                            return await self._request(
                                method,
                                endpoint,
                                data=data,
                                json_body=json_body,
                                require_auth=require_auth,
                                retry_auth=False,
                            )
                        return parsed
                    return {"items": parsed}
            except (BoxAuthError, BoxDriverError):
                raise
            except (aiohttp.ClientConnectorError, asyncio.TimeoutError) as err:
                last_err = err
                if idx < len(endpoints) - 1:
                    continue
                raise classify_network_error(err, f"Nokia FastMile {endpoint}") from err
            except Exception as err:
                raise classify_network_error(err, f"Nokia FastMile {endpoint}") from err

        raise classify_network_error(
            last_err or BoxDriverError("Connection failed"), f"Nokia FastMile {endpoint}"
        )

    async def _safe_get(self, endpoint: str) -> dict[str, Any]:
        try:
            return await self._request("GET", endpoint)
        except BoxAuthError:
            raise
        except BoxDriverError:
            return {}

    async def async_authenticate(self) -> None:
        """Authenticate against Nokia FastMile login_app.cgi & websoc_session_app.cgi."""
        async with self._auth_lock:
            self._authenticated = False
            res = await self._request(
                "POST",
                "login_app.cgi",
                data={"name": self.username, "pswd": self.password},
                require_auth=False,
                retry_auth=False,
            )
            login_ok = True
            if res:
                if res.get("result") in ("fail", "false", False, 0):
                    login_ok = False
                if safe_int(res.get("errno"), 0) != 0:
                    login_ok = False
                if res.get("sid"):
                    self._sid = str(res["sid"])

            if not login_ok:
                raise BoxAuthError("Nokia FastMile login failed (invalid credentials)")

            # Initialize/verify WebSocket/CGI session if supported
            try:
                await self._request(
                    "POST",
                    "websoc_session_app.cgi",
                    data={"action": "Session_START"},
                    require_auth=False,
                    retry_auth=False,
                )
            except BoxDriverError:
                pass

            self._authenticated = True

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch cellular, WAN, device, Wi-Fi, and LAN host state from Nokia CGI."""
        if not self._authenticated:
            await self.async_authenticate()

        cell_raw, wan_raw, dev_raw, wlan_raw, wlan_devs, lan_devs = await asyncio.gather(
            self._safe_get("cell_status_app.cgi"),
            self._safe_get("wan_internet_status_app.cgi"),
            self._safe_get("device_status_app.cgi"),
            self._safe_get("wlan_status_app.cgi"),
            self._safe_get("wlan_devices_app.cgi"),
            self._safe_get("lan_devices_app.cgi"),
        )

        # Device info
        dev_info = _first_dict(
            dev_raw.get("device_app_status")
            or dev_raw.get("system_status")
            or dev_raw
        )
        model_name = str(
            dev_info.get("ModelName")
            or dev_info.get("ProductClass")
            or "Nokia FastMile 5G"
        )
        firmware = str(
            dev_info.get("SoftwareVersion")
            or dev_info.get("SwVersion")
            or "unknown"
        )
        serial = str(
            dev_info.get("SerialNumber")
            or dev_info.get("MACAddress")
            or self.host
        )
        uptime = safe_int(dev_info.get("UpTime") or dev_info.get("Uptime"), 0)
        lan_ip = str(dev_info.get("LANIPv4Address") or self.host)

        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=model_name,
            firmware_version=firmware,
            serial_or_uid=serial,
            uptime_seconds=uptime,
            lan_ip=lan_ip,
        )

        # Cellular diagnostics (generic + LTE + 5G NR)
        generic = _first_dict(cell_raw.get("cell_stat_generic") or cell_raw)
        lte = _first_dict(cell_raw.get("cell_stat_lte"))
        nr5g = _first_dict(cell_raw.get("cell_stat_5G") or cell_raw.get("cell_stat_nr"))

        rsrp = safe_float(
            lte.get("RSRPCurrent", lte.get("RSRP", generic.get("RSRP"))), None  # type: ignore[arg-type]
        )
        rsrq = safe_float(
            lte.get("RSRQCurrent", lte.get("RSRQ", generic.get("RSRQ"))), None  # type: ignore[arg-type]
        )
        sinr = safe_float(
            lte.get("SNRCurrent", lte.get("SINR", lte.get("SNR", generic.get("SNR")))),
            None,  # type: ignore[arg-type]
        )
        rssi = safe_float(
            lte.get("RSSICurrent", lte.get("RSSI", generic.get("RSSI"))), None  # type: ignore[arg-type]
        )

        nr_rsrp = safe_float(
            nr5g.get("RSRPCurrent", nr5g.get("RSRP")), None  # type: ignore[arg-type]
        )
        nr_rsrq = safe_float(
            nr5g.get("RSRQCurrent", nr5g.get("RSRQ")), None  # type: ignore[arg-type]
        )
        nr_sinr = safe_float(
            nr5g.get("SNRCurrent", nr5g.get("SINR", nr5g.get("SNR"))), None  # type: ignore[arg-type]
        )

        lte_band = str(lte.get("Band") or generic.get("Band") or "").strip()
        nr_band = str(nr5g.get("Band") or "").strip()
        bands_joined = "+".join(b for b in (lte_band, nr_band) if b) or None

        has_5g = any(v is not None for v in (nr_rsrp, nr_rsrq, nr_sinr)) or bool(nr_band)
        has_lte = any(v is not None for v in (rsrp, rsrq, sinr)) or bool(lte_band)
        if has_5g and has_lte:
            network_type = "5G NSA"
        elif has_5g:
            network_type = "5G SA"
        elif has_lte:
            network_type = "4G"
        else:
            network_type = str(generic.get("AccessTechnology") or "unknown")

        raw_sim = str(generic.get("SIMStatus") or cell_raw.get("SIMStatus") or "unknown").lower()
        if "ready" in raw_sim or raw_sim in ("1", "ok", "valid"):
            sim_status = "ready"
        elif "pin" in raw_sim:
            sim_status = "pin_required"
        elif "puk" in raw_sim:
            sim_status = "puk_required"
        elif "absent" in raw_sim or "no" in raw_sim:
            sim_status = "absent"
        else:
            sim_status = raw_sim or "unknown"

        pci = safe_int(
            nr5g.get("PhysicalCellID", nr5g.get("PCI", lte.get("PhysicalCellID", lte.get("PCI")))),
            None,  # type: ignore[arg-type]
        )
        earfcn = safe_int(
            lte.get("EARFCN", lte.get("EUTRA_ARFCN", nr5g.get("NR_ARFCN"))),
            None,  # type: ignore[arg-type]
        )
        cell_id = str(
            nr5g.get("GNB")
            or nr5g.get("gNBId")
            or lte.get("CellID")
            or lte.get("ECGI")
            or generic.get("CellID")
            or ""
        ) or None

        cellular = CellularDiagnostics(
            network_type=network_type,
            operator_name=str(generic.get("Operator") or generic.get("OperatorName") or "") or None,
            plmn=str(generic.get("PLMN") or "") or None,
            sim_status=sim_status,
            mobile_data_enabled=True if (has_5g or has_lte) else None,
            signal_bars=safe_int(generic.get("SignalStrength"), None),  # type: ignore[arg-type]
            rsrp_dbm=rsrp,
            rsrq_db=rsrq,
            sinr_db=sinr,
            rssi_dbm=rssi,
            nr_rsrp_dbm=nr_rsrp,
            nr_rsrq_db=nr_rsrq,
            nr_sinr_db=nr_sinr,
            band=bands_joined,
            bandwidth_mhz=safe_float(lte.get("Bandwidth", generic.get("Bandwidth")), None),  # type: ignore[arg-type]
            cell_id=cell_id,
            pci=pci,
            earfcn=earfcn,
            imei=str(dev_info.get("IMEI") or generic.get("IMEI") or "") or None,
        )

        # WAN status
        wan_info = _first_dict(wan_raw.get("wan_internet_status") or wan_raw)
        wan_conn_raw = wan_info.get("ConnectionStatus", wan_info.get("connected", has_5g or has_lte))
        wan_connected = str(wan_conn_raw).lower() in ("1", "true", "connected", "up")
        wan = WanStatus(
            connected=wan_connected,
            link_type=network_type if network_type != "unknown" else "cellular",
            ipv4_address=str(wan_info.get("ExternalIPAddress") or wan_info.get("wan_ip") or "") or None,
            ipv6_address=str(wan_info.get("ExternalIPv6Address") or wan_info.get("ipv6") or "") or None,
            rate_down_kbps=safe_float(wan_info.get("DownlinkRate") or wan_info.get("rx_rate"), 0.0),
            rate_up_kbps=safe_float(wan_info.get("UplinkRate") or wan_info.get("tx_rate"), 0.0),
            bytes_down_total=safe_int(wan_info.get("BytesReceived") or wan_info.get("bytes_rx"), None),  # type: ignore[arg-type]
            bytes_up_total=safe_int(wan_info.get("BytesSent") or wan_info.get("bytes_tx"), None),  # type: ignore[arg-type]
        )

        # Wi-Fi status
        wlan_info = _first_dict(wlan_raw.get("wlan_status") or wlan_raw.get("wifi_status") or wlan_raw)
        wifi_enabled = str(wlan_info.get("Enable", wlan_info.get("enabled", "1"))).lower() in (
            "1",
            "true",
            "on",
            "up",
        )
        bands_active: list[str] = []
        if str(wlan_info.get("Enable2G", "1")).lower() in ("1", "true"):
            bands_active.append("2.4GHz")
        if str(wlan_info.get("Enable5G", "1")).lower() in ("1", "true"):
            bands_active.append("5GHz")
        wifi = WifiStatus(
            enabled=wifi_enabled,
            bands_active=bands_active if wifi_enabled else [],
            ssid_primary=str(wlan_info.get("SSID") or wlan_info.get("ssid_2g") or "") or None,
            guest_enabled=str(wlan_info.get("GuestEnable", "0")).lower() in ("1", "true"),
            guest_ssid=str(wlan_info.get("GuestSSID") or "") or None,
        )

        # LAN & WLAN hosts
        hosts: list[LanHost] = []
        seen_macs: set[str] = set()
        for raw_group, conn_type in (
            (wlan_devs.get("wlan_devices") or wlan_devs.get("items") or [], "wifi"),
            (lan_devs.get("lan_devices") or lan_devs.get("items") or [], "ethernet"),
        ):
            if not isinstance(raw_group, list):
                continue
            for item in raw_group:
                if not isinstance(item, dict):
                    continue
                mac = str(item.get("MACAddress") or item.get("mac") or "").lower()
                if not mac or mac in seen_macs:
                    continue
                seen_macs.add(mac)
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(item.get("HostName") or item.get("name") or mac),
                        ipv4=str(item.get("IPAddress") or item.get("ip") or "") or None,
                        active=str(item.get("Active", "1")).lower() in ("1", "true", "online"),
                        connection_type=conn_type,
                        rssi_dbm=safe_int(item.get("RSSI") or item.get("SignalStrength"), None),  # type: ignore[arg-type]
                        link_speed_mbps=safe_int(item.get("Speed"), None),  # type: ignore[arg-type]
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=False,
            supports_guest_wifi=False,
            supports_cellular=True,
            supports_sms=False,
            supports_sms_send=False,
            supports_mobile_data_toggle=False,
            supports_band_info=bands_joined is not None,
        )

        return BoxSnapshot(
            device=device,
            capabilities=capabilities,
            wan=wan,
            wifi=wifi,
            hosts=hosts,
            cellular=cellular,
        )

    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Toggle Wi-Fi if supported by Nokia FastMile CGI, else raise BoxUnsupportedActionError."""
        raise BoxUnsupportedActionError(
            "Wi-Fi toggle is not supported via local CGI on this Nokia FastMile firmware"
        )

    async def async_reboot(self) -> None:
        """Trigger Nokia FastMile reboot via service_function2_app.cgi."""
        await self._request(
            "POST",
            "service_function2_app.cgi",
            data={"reboot_root_local": "1"},
        )
