"""Netgear Nighthawk (M1/M2/M5/M6) & Orbi 4G/5G dual-mode (JSON + SOAP) driver."""
from __future__ import annotations

import asyncio
import html
import re
import xml.etree.ElementTree as ET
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


def _xml_text(root: ET.Element, tag: str, default: str = "") -> str:
    """Find first element matching tag (ignoring XML namespaces) and return stripped text."""
    for elem in root.iter():
        local = elem.tag.split("}", 1)[-1]
        if local == tag and elem.text is not None:
            return elem.text.strip()
    return default


class NetgearLteDriver(BaseBoxDriver):
    """Async dual-mode driver for Netgear Nighthawk (/api/model.json) & SOAP."""

    operator = "netgear_lte"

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
        self._mode: str | None = None  # "json" or "soap"
        self._sec_token: str | None = None
        self._session_id: str | None = None
        self._soap_authed: bool = False
        self._auth_lock = asyncio.Lock()
        self._req_sem = asyncio.Semaphore(4)

    def _alternate_endpoints(self) -> list[tuple[bool, int]]:
        """Include Netgear Orbi LBR20 SOAP port 5000 alongside HTTP 80 and HTTPS 443."""
        alts = list(super()._alternate_endpoints())
        if (False, 5000) not in alts and not (not self.use_https and self.port == 5000):
            alts.append((False, 5000))
        return alts

    def _origin(self, use_https: bool, port: int) -> str:
        scheme = "https" if use_https else "http"
        default_port = 443 if use_https else 80
        if port and port != default_port:
            return f"{scheme}://{self.host}:{port}"
        return f"{scheme}://{self.host}"

    async def _http_request(
        self,
        method: str,
        path: str,
        *,
        data: Any = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str, dict[str, str]]:
        endpoints = [(self.use_https, self.port), *self._alternate_endpoints()]
        last_err: BaseException | None = None
        req_headers = dict(headers or {})
        if self._session_id:
            existing_cookie = req_headers.get("Cookie", "")
            sid_cookie = f"sessionId={self._session_id}"
            req_headers["Cookie"] = f"{existing_cookie}; {sid_cookie}".strip("; ")

        for idx, (use_https, port) in enumerate(endpoints):
            url = f"{self._origin(use_https, port)}{path}"
            try:
                async with self._req_sem, self._session.request(
                    method,
                    url,
                    data=data,
                    headers=req_headers,
                    timeout=aiohttp.ClientTimeout(total=10),
                    ssl=False,
                ) as resp:
                    if use_https != self.use_https or port != self.port:
                        self.use_https = use_https
                        self.port = port
                    if "sessionId" in resp.cookies:
                        self._session_id = resp.cookies["sessionId"].value
                    text = await resp.text()
                    return resp.status, text, dict(resp.headers)
            except (aiohttp.ClientConnectorError, asyncio.TimeoutError) as err:
                last_err = err
                if idx < len(endpoints) - 1:
                    continue
                raise classify_network_error(err, f"Netgear {path}") from err
            except Exception as err:
                raise classify_network_error(err, f"Netgear {path}") from err

        raise classify_network_error(
            last_err or BoxDriverError("Connection failed"), f"Netgear {path}"
        )

    async def _fetch_model_json(self) -> dict[str, Any]:
        status, text, _ = await self._http_request("GET", "/api/model.json")
        if status == 404:
            raise FileNotFoundError("Nighthawk /api/model.json not found")
        if status in (401, 403):
            raise BoxAuthError(f"Netgear WebUI HTTP {status}")
        if status >= 400:
            raise BoxDriverError(f"Netgear WebUI HTTP {status}")
        try:
            import json

            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else {}
        except Exception as err:
            raise BoxDriverError(f"Invalid JSON from Netgear /api/model.json: {err}") from err

    async def _forms_config(self, fields: dict[str, str]) -> None:
        if not self._sec_token:
            await self.async_authenticate()
        payload = {"token": self._sec_token or "", **fields}
        status, _, _ = await self._http_request(
            "POST",
            "/Forms/config",
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if status in (401, 403):
            raise BoxAuthError(f"Netgear /Forms/config HTTP {status}")
        if status >= 400:
            raise BoxDriverError(f"Netgear /Forms/config HTTP {status}")

    async def _soap_call(
        self,
        service: str,
        action: str,
        params: dict[str, str] | None = None,
        *,
        require_auth: bool = True,
        retry_auth: bool = True,
    ) -> ET.Element:
        if require_auth and not self._soap_authed:
            await self._soap_login()

        body_params = "".join(
            f"<{k}>{html.escape(str(v))}</{k}>" for k, v in (params or {}).items()
        )
        envelope = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/">'
            "<SOAP-ENV:Header>"
            "<SessionID>58888888888888888888</SessionID>"
            "</SOAP-ENV:Header>"
            "<SOAP-ENV:Body>"
            f'<M1:{action} xmlns:M1="urn:NETGEAR-ROUTER:service:{service}">'
            f"{body_params}"
            f"</M1:{action}>"
            "</SOAP-ENV:Body>"
            "</SOAP-ENV:Envelope>"
        )
        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": f'"urn:NETGEAR-ROUTER:service:{service}#{action}"',
        }
        status, text, _ = await self._http_request(
            "POST", "/soap/server_sa/", data=envelope, headers=headers
        )
        if status in (401, 403):
            if require_auth and retry_auth:
                self._soap_authed = False
                await self._soap_login()
                return await self._soap_call(
                    service, action, params, require_auth=require_auth, retry_auth=False
                )
            raise BoxAuthError(f"Netgear SOAP HTTP {status} on {action}")
        if status >= 400:
            raise BoxDriverError(f"Netgear SOAP HTTP {status} on {action}")

        try:
            root = ET.fromstring(text)
        except ET.ParseError as err:
            raise BoxDriverError(f"Invalid XML from Netgear SOAP {action}: {err}") from err

        resp_code = _xml_text(root, "ResponseCode")
        if resp_code in ("401", "403") or "auth" in _xml_text(root, "faultstring").lower():
            if require_auth and retry_auth:
                self._soap_authed = False
                await self._soap_login()
                return await self._soap_call(
                    service, action, params, require_auth=require_auth, retry_auth=False
                )
            raise BoxAuthError(f"Netgear SOAP auth error on {action} (code={resp_code})")
        if resp_code and resp_code not in ("000", "0"):
            raise BoxDriverError(f"Netgear SOAP error on {action} (code={resp_code})")
        return root

    async def _soap_login(self) -> None:
        try:
            await self._soap_call(
                "DeviceConfig:1",
                "SOAPLogin",
                {"Username": self.username, "Password": self.password},
                require_auth=False,
                retry_auth=False,
            )
            self._soap_authed = True
        except BoxDriverError as err:
            raise BoxAuthError(f"Netgear SOAP login failed: {err}") from err

    async def async_authenticate(self) -> None:
        """Authenticate via Nighthawk WebUI (/api/model.json + /Forms/config) or SOAP fallback."""
        async with self._auth_lock:
            self._sec_token = None
            self._soap_authed = False

            # Try Nighthawk JSON WebUI first
            try:
                model = await self._fetch_model_json()
                self._mode = "json"
                session_obj = model.get("session") if isinstance(model.get("session"), dict) else {}
                if session_obj.get("secToken"):
                    self._sec_token = str(session_obj["secToken"])
                else:
                    # Try extracting secToken from index.html if not in model.json
                    st, html_text, _ = await self._http_request("GET", "/index.html")
                    if st == 200:
                        m = re.search(r'"secToken"\s*:\s*"([^"]+)"', html_text)
                        if m:
                            self._sec_token = m.group(1)

                user_role = str(session_obj.get("userRole") or "").lower()
                if self.password and user_role != "admin":
                    status, _, _ = await self._http_request(
                        "POST",
                        "/Forms/config",
                        data={
                            "token": self._sec_token or "",
                            "session.password": self.password,
                        },
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
                    if status in (401, 403):
                        raise BoxAuthError("Netgear Nighthawk WebUI login failed")
                return
            except FileNotFoundError:
                self._mode = "soap"
            except BoxAuthError:
                raise

            # Fallback to SOAP /soap/server_sa/
            await self._soap_login()

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch Netgear Nighthawk/Orbi snapshot via JSON WebUI or SOAP fallback."""
        if self._mode is None:
            await self.async_authenticate()

        if self._mode == "json":
            return await self._fetch_snapshot_json()
        return await self._fetch_snapshot_soap()

    async def _fetch_snapshot_json(self) -> BoxSnapshot:
        model = await self._fetch_model_json()
        session_obj = model.get("session") if isinstance(model.get("session"), dict) else {}
        if session_obj.get("secToken"):
            self._sec_token = str(session_obj["secToken"])

        general = model.get("general") if isinstance(model.get("general"), dict) else {}
        wwan = model.get("wwan") if isinstance(model.get("wwan"), dict) else {}
        sim = model.get("sim") if isinstance(model.get("sim"), dict) else {}
        wifi_obj = model.get("wifi") if isinstance(model.get("wifi"), dict) else {}
        router_obj = model.get("router") if isinstance(model.get("router"), dict) else {}
        sms_obj = model.get("sms") if isinstance(model.get("sms"), dict) else {}

        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=str(general.get("model") or "Netgear Nighthawk"),
            firmware_version=str(general.get("FWversion") or "unknown"),
            serial_or_uid=str(general.get("FSN") or general.get("serial") or general.get("MAC") or self.host),
            uptime_seconds=safe_int(general.get("upTime"), 0),
            lan_ip=str(router_obj.get("gatewayIP") or self.host),
        )

        # Cellular
        sig = wwan.get("signalStrength") if isinstance(wwan.get("signalStrength"), dict) else {}
        diag = wwan.get("diagInfo") if isinstance(wwan.get("diagInfo"), list) else []
        diag0 = diag[0] if diag and isinstance(diag[0], dict) else {}
        data_usage = wwan.get("dataUsage") if isinstance(wwan.get("dataUsage"), dict) else {}
        generic_usage = (
            data_usage.get("generic") if isinstance(data_usage.get("generic"), dict) else {}
        )

        raw_sim = str(sim.get("status") or wwan.get("simStatus") or "unknown").lower()
        if "ready" in raw_sim:
            sim_status = "ready"
        elif "pin" in raw_sim:
            sim_status = "pin_required"
        elif "puk" in raw_sim:
            sim_status = "puk_required"
        elif "absent" in raw_sim or "no" in raw_sim:
            sim_status = "absent"
        else:
            sim_status = raw_sim or "unknown"

        wwanadv = model.get("wwanadv") if isinstance(model.get("wwanadv"), dict) else {}
        net_type = str(wwan.get("currentNWserviceType") or "unknown")
        band = str(wwanadv.get("curBand") or wwan.get("curBand") or sig.get("band") or diag0.get("band") or "") or None
        conn_text = str(wwan.get("connectionText") or wwan.get("connection") or "").lower()
        connected = conn_text in ("connected", "1", "true", "up")

        # SMS
        sms_messages: list[SmsMessage] = []
        raw_msgs = sms_obj.get("msgs")
        sms_supported = isinstance(raw_msgs, list) or "unreadMsgs" in sms_obj
        if isinstance(raw_msgs, list):
            for item in raw_msgs:
                if not isinstance(item, dict):
                    continue
                sms_messages.append(
                    SmsMessage(
                        id=str(item.get("id") or ""),
                        direction="inbox",
                        phone_number=str(item.get("sender") or ""),
                        content=str(item.get("text") or ""),
                        timestamp_iso=str(item.get("rxTime") or ""),
                        unread=not bool(item.get("read", True)),
                    )
                )

        unread_count = safe_int(
            sms_obj.get("unreadMsgs"), sum(1 for m in sms_messages if m.unread)
        )

        cellular = CellularDiagnostics(
            network_type=net_type,
            operator_name=str(wwan.get("registerNetworkDisplay") or "") or None,
            plmn=str(sim.get("plmn") or "") or None,
            sim_status=sim_status,
            mobile_data_enabled=connected,
            signal_bars=safe_int(sig.get("bars"), None),  # type: ignore[arg-type]
            rsrp_dbm=safe_float(sig.get("rsrp") or diag0.get("rsrp"), None),  # type: ignore[arg-type]
            rsrq_db=safe_float(sig.get("rsrq") or diag0.get("rsrq"), None),  # type: ignore[arg-type]
            sinr_db=safe_float(sig.get("sinr") or diag0.get("sinr"), None),  # type: ignore[arg-type]
            rssi_dbm=safe_float(sig.get("rssi") or diag0.get("rssi"), None),  # type: ignore[arg-type]
            band=band,
            cell_id=str(wwan.get("cellId") or diag0.get("cellId") or "") or None,
            pci=safe_int(diag0.get("pci") or sig.get("pci"), None),  # type: ignore[arg-type]
            earfcn=safe_int(diag0.get("earfcn") or sig.get("earfcn"), None),  # type: ignore[arg-type]
            data_used_month_bytes=safe_int(generic_usage.get("dataTransferred"), None),  # type: ignore[arg-type]
            data_limit_month_bytes=safe_int(generic_usage.get("dataLimit"), None),  # type: ignore[arg-type]
            unread_sms_count=unread_count,
            imei=str(general.get("IMEI") or "") or None,
        )

        wan = WanStatus(
            connected=connected,
            link_type=net_type if net_type != "unknown" else "cellular",
            ipv4_address=str(wwan.get("IP") or "") or None,
            ipv6_address=str(wwan.get("IPv6") or "") or None,
            bytes_down_total=safe_int(generic_usage.get("dataTransferredRx"), None),  # type: ignore[arg-type]
            bytes_up_total=safe_int(generic_usage.get("dataTransferredTx"), None),  # type: ignore[arg-type]
        )

        guest_obj = wifi_obj.get("guest") if isinstance(wifi_obj.get("guest"), dict) else {}
        wifi_enabled = bool(wifi_obj.get("enabled", True))
        wifi = WifiStatus(
            enabled=wifi_enabled,
            bands_active=["2.4GHz", "5GHz"] if wifi_enabled else [],
            ssid_primary=str(wifi_obj.get("SSID") or "") or None,
            guest_enabled=bool(guest_obj.get("enabled", False)),
            guest_ssid=str(guest_obj.get("SSID") or "") or None,
        )

        hosts: list[LanHost] = []
        raw_clients = router_obj.get("clientList") or []
        if isinstance(raw_clients, list):
            for item in raw_clients:
                if not isinstance(item, dict):
                    continue
                mac = str(item.get("MAC") or "").lower()
                if not mac:
                    continue
                src = str(item.get("source") or "").lower()
                conn_type = "wifi" if "wifi" in src else ("ethernet" if "eth" in src or "lan" in src else "unknown")
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(item.get("name") or mac),
                        ipv4=str(item.get("IP") or "") or None,
                        active=bool(item.get("active", True)),
                        connection_type=conn_type,
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=bool(guest_obj),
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

    async def _safe_soap(self, service: str, action: str) -> ET.Element | None:
        try:
            return await self._soap_call(service, action)
        except BoxAuthError:
            raise
        except BoxDriverError:
            return None

    async def _fetch_snapshot_soap(self) -> BoxSnapshot:
        info_xml, bars_xml, sim_xml, traffic_xml, devices_xml, sms_xml = await asyncio.gather(
            self._safe_soap("DeviceInfo:1", "GetInfo"),
            self._safe_soap("DeviceConfig:1", "GetSignalStrengthBars"),
            self._safe_soap("DeviceConfig:1", "GetSIMStatus"),
            self._safe_soap("DeviceConfig:1", "GetTrafficMeterStatistics"),
            self._safe_soap("DeviceInfo:1", "GetAttachDevice2"),
            self._safe_soap("DeviceConfig:1", "GetSMSInfo"),
        )

        model_name = _xml_text(info_xml, "ModelName", "Netgear 4G/5G") if info_xml is not None else "Netgear 4G/5G"
        firmware = _xml_text(info_xml, "Firmwareversion", "unknown") if info_xml is not None else "unknown"
        serial = _xml_text(info_xml, "SerialNumber", self.host) if info_xml is not None else self.host

        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=model_name,
            firmware_version=firmware,
            serial_or_uid=serial,
            lan_ip=self.host,
        )

        bars = safe_int(_xml_text(bars_xml, "SignalStrengthBars"), None) if bars_xml is not None else None  # type: ignore[arg-type]
        raw_sim = _xml_text(sim_xml, "SIMStatus", "unknown").lower() if sim_xml is not None else "unknown"
        sim_status = "ready" if "ready" in raw_sim else (raw_sim or "unknown")
        unread_sms = safe_int(_xml_text(sms_xml, "UnreadSMSCount"), 0) if sms_xml is not None else 0

        used_mb = (
            safe_float(_xml_text(traffic_xml, "NewTodayDownload"), 0.0)
            + safe_float(_xml_text(traffic_xml, "NewTodayUpload"), 0.0)
            if traffic_xml is not None
            else 0.0
        )
        used_bytes = int(used_mb * 1024 * 1024) if used_mb > 0 else None

        cellular = CellularDiagnostics(
            network_type="4G",
            sim_status=sim_status,
            signal_bars=bars,
            data_used_month_bytes=used_bytes,
            unread_sms_count=unread_sms,
        )

        wan = WanStatus(
            connected=sim_status == "ready" or (bars is not None and bars > 0),
            link_type="cellular",
        )
        wifi = WifiStatus(enabled=True)

        hosts: list[LanHost] = []
        if devices_xml is not None:
            raw_dev = _xml_text(devices_xml, "NewAttachDevice")
            for entry in raw_dev.split("@"):
                parts = entry.split(";")
                if len(parts) >= 4:
                    ip = parts[1].strip() or None
                    name = parts[2].strip() or parts[3].strip()
                    mac = parts[3].strip().lower()
                    if mac:
                        hosts.append(
                            LanHost(
                                mac=mac,
                                hostname=name or mac,
                                ipv4=ip,
                                active=True,
                                connection_type="wifi" if "wireless" in entry.lower() else "unknown",
                            )
                        )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=True,
            supports_guest_wifi=False,
            supports_cellular=True,
            supports_sms=sms_xml is not None,
            supports_sms_send=False,
            supports_mobile_data_toggle=False,
            supports_band_info=False,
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
        """Enable or disable primary or guest Wi-Fi on Netgear."""
        if self._mode is None:
            await self.async_authenticate()
        if self._mode == "json":
            key = "wifi.guest.enabled" if guest else "wifi.enabled"
            await self._forms_config({key: "true" if enabled else "false"})
            return
        if guest:
            raise BoxUnsupportedActionError(
                "Guest Wi-Fi toggle is not supported in Netgear SOAP mode"
            )
        await self._soap_call(
            "WLANConfiguration:1",
            "SetEnable",
            {"NewEnable": "1" if enabled else "0"},
        )

    async def async_set_mobile_data(self, enabled: bool) -> None:
        """Enable or disable mobile data on Netgear Nighthawk WebUI."""
        if self._mode is None:
            await self.async_authenticate()
        if self._mode != "json":
            raise BoxUnsupportedActionError(
                "Mobile data toggle is not supported in Netgear SOAP mode"
            )
        await self._forms_config({"wwan.autoconnect": "HomeNetwork" if enabled else "Never"})

    async def async_send_sms(self, phone: str, message: str) -> None:
        """Send an SMS via Netgear Nighthawk WebUI."""
        if not phone or not message:
            raise BoxDriverError("Phone number and message are required to send SMS")
        if self._mode is None:
            await self.async_authenticate()
        if self._mode != "json":
            raise BoxUnsupportedActionError(
                "SMS sending is not supported in Netgear SOAP mode"
            )
        await self._forms_config(
            {
                "sms.sendMsg.receiver": phone,
                "sms.sendMsg.text": message,
            }
        )

    async def async_delete_sms(self, sms_id: str) -> None:
        """Delete an SMS via Netgear Nighthawk WebUI."""
        if self._mode is None:
            await self.async_authenticate()
        if self._mode != "json":
            raise BoxUnsupportedActionError(
                "SMS deletion is not supported in Netgear SOAP mode"
            )
        await self._forms_config({"sms.deleteId": sms_id})

    async def async_reboot(self) -> None:
        """Trigger Netgear router reboot."""
        if self._mode is None:
            await self.async_authenticate()
        if self._mode == "json":
            await self._forms_config({"general.reboot": "true"})
            return
        await self._soap_call("DeviceConfig:1", "Reboot")
