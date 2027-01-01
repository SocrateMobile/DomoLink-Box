"""Ubiquiti UniFi local driver (UniFi OS UDM/UCG/Express/CK & Legacy Controller)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from ..const import OP_UNIFI
from ..models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    LanHost,
    LineDiagnostics,
    OperatorType,
    PhysicalPort,
    PortForwardRule,
    RepeaterLinkType,
    StaticDhcpLease,
    WifiRadioInfo,
    WifiRepeater,
    WifiStatus,
    WanStatus,
)
from .base import (
    BaseBoxDriver,
    BoxAuthError,
    BoxDriverError,
    BoxUnsupportedActionError,
    safe_float,
    safe_int,
)

_LOGGER = logging.getLogger(__name__)


def _unifi_band(radio: str | None, channel: int | None) -> str | None:
    """Normalize UniFi radio/channel into 2.4GHz / 5GHz / 6GHz."""
    r = str(radio or "").lower()
    if r == "6e" or "6g" in r:
        return "6GHz"
    if r == "na" or "5g" in r:
        return "5GHz"
    if r == "ng" or "2g" in r:
        return "2.4GHz"
    if channel is not None:
        if channel > 180:
            return "6GHz"
        if channel >= 32:
            return "5GHz"
        if 1 <= channel <= 14:
            return "2.4GHz"
    return None


class UniFiDriver(BaseBoxDriver):
    """100% local driver for Ubiquiti UniFi gateways & controllers."""

    operator: OperatorType = OP_UNIFI  # type: ignore[assignment]

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = "192.168.1.1",
        port: int = 443,
        use_https: bool = True,
        username: str = "admin",
        password: str = "",
        site: str = "default",
    ) -> None:
        super().__init__(session, host, port, use_https)
        self.username = (username or "").strip()
        self.password = password or ""
        self.site = (site or "default").strip() or "default"
        self._is_unifi_os: bool = True
        self._use_api_key: bool = self.username.lower() in ("", "api", "apikey", "api_key", "x-api-key")
        self._csrf_token: str | None = None
        self._cookies: dict[str, str] = {}
        self._req_sem = asyncio.Semaphore(4)
        self._auth_lock = asyncio.Lock()
        self._gateway_mac: str | None = None
        self._gateway_id: str | None = None
        self._gateway_port_overrides: list[dict[str, Any]] = []
        self._wlan_ids_primary: list[str] = []
        self._wlan_ids_guest: list[str] = []
        self._rep_id_to_mac: dict[str, str] = {}

    def _api_prefix(self) -> str:
        if self._is_unifi_os:
            return f"{self.base_url}/proxy/network/api/s/{self.site}"
        return f"{self.base_url}/api/s/{self.site}"

    def _headers(self) -> dict[str, str]:
        hdrs: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self._use_api_key and self.password:
            hdrs["X-API-KEY"] = self.password
        if self._csrf_token:
            hdrs["X-CSRF-Token"] = self._csrf_token
        if self._cookies:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        return hdrs

    async def async_authenticate(self) -> None:
        """Authenticate against UniFi OS (UDM/UCG/CK) or legacy UniFi Controller."""
        async with self._auth_lock:
            if self._use_api_key:
                if not self.password:
                    raise BoxAuthError("UniFi API key is empty")
                # Validate API key against stat/health
                self._is_unifi_os = True
                try:
                    await self._api_request("GET", "stat/health", retry_auth=False)
                    return
                except BoxDriverError:
                    # Fallback to legacy path if hosted on non-UniFi-OS controller
                    self._is_unifi_os = False
                    await self._api_request("GET", "stat/health", retry_auth=False)
                    return

            # Try UniFi OS login first (/api/auth/login)
            self._cookies = {}
            self._csrf_token = None
            login_payload = {
                "username": self.username,
                "password": self.password,
                "rememberMe": True,
            }
            try:
                async with self._req_sem:
                    async with self._session.post(
                        f"{self.base_url}/api/auth/login",
                        json=login_payload,
                        ssl=False,
                        timeout=aiohttp.ClientTimeout(total=12),
                    ) as resp:
                        if resp.status == 200:
                            self._is_unifi_os = True
                            self._extract_session(resp)
                            return
                        if resp.status in (401, 403):
                            raise BoxAuthError(f"UniFi authentication failed (HTTP {resp.status})")
                        if resp.status != 404:
                            raise BoxDriverError(f"UniFi login error (HTTP {resp.status})")
            except BoxAuthError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                raise BoxDriverError(f"UniFi connection error: {err}") from err

            # Fallback to Legacy UniFi Controller (/api/login)
            try:
                async with self._req_sem:
                    async with self._session.post(
                        f"{self.base_url}/api/login",
                        json={"username": self.username, "password": self.password, "remember": True},
                        ssl=False,
                        timeout=aiohttp.ClientTimeout(total=12),
                    ) as resp:
                        if resp.status == 200:
                            self._is_unifi_os = False
                            self._extract_session(resp)
                            return
                        if resp.status in (400, 401, 403):
                            raise BoxAuthError(f"UniFi legacy login failed (HTTP {resp.status})")
                        raise BoxDriverError(f"UniFi legacy login error (HTTP {resp.status})")
            except BoxAuthError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                raise BoxDriverError(f"UniFi connection error: {err}") from err

    def _extract_session(self, resp: Any) -> None:
        """Capture session cookies and CSRF token from UniFi login response."""
        hdrs = getattr(resp, "headers", None) or {}
        csrf = hdrs.get("X-CSRF-Token") or hdrs.get("x-csrf-token")
        if csrf:
            self._csrf_token = str(csrf)
        cookies = getattr(resp, "cookies", None)
        if cookies:
            for k, v in cookies.items():
                self._cookies[k] = getattr(v, "value", str(v))

    async def _api_request(
        self,
        method: str,
        endpoint: str,
        *,
        json_body: dict[str, Any] | None = None,
        retry_auth: bool = True,
    ) -> list[dict[str, Any]]:
        """Execute an authenticated UniFi Network API call."""
        url = f"{self._api_prefix()}/{endpoint.lstrip('/')}"
        for attempt in range(2 if retry_auth else 1):
            try:
                async with self._req_sem:
                    async with self._session.request(
                        method,
                        url,
                        json=json_body,
                        headers=self._headers(),
                        ssl=False,
                        timeout=aiohttp.ClientTimeout(total=12),
                    ) as resp:
                        if resp.status in (401, 403):
                            if attempt == 0 and retry_auth and not self._use_api_key:
                                await self.async_authenticate()
                                url = f"{self._api_prefix()}/{endpoint.lstrip('/')}"
                                continue
                            raise BoxAuthError(f"UniFi API unauthorized (HTTP {resp.status})")
                        if resp.status >= 400:
                            raise BoxDriverError(f"UniFi API HTTP {resp.status} on {endpoint}")
                        payload = await resp.json(content_type=None)
                        if isinstance(payload, dict):
                            data = payload.get("data")
                            if isinstance(data, list):
                                return [x for x in data if isinstance(x, dict)]
                            if isinstance(data, dict):
                                return [data]
                        return []
            except (BoxAuthError, BoxDriverError):
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
                raise BoxDriverError(f"UniFi API error on {endpoint}: {err}") from err
        return []

    async def _optional_get(self, endpoint: str) -> list[dict[str, Any]]:
        """Best-effort GET returning an empty list on non-fatal errors."""
        try:
            return await self._api_request("GET", endpoint)
        except BoxAuthError:
            raise
        except Exception as err:
            _LOGGER.debug("UniFi optional endpoint %s skipped: %s", endpoint, err)
            return []

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch complete router, APs, VLAN clients, Wi-Fi, NAT, and DHCP snapshot."""
        if not self._use_api_key and not self._cookies:
            await self.async_authenticate()

        health_list, devices_list, clients_list, wlans_list, nat_list, users_list, mgmt_list = (
            await asyncio.gather(
                self._api_request("GET", "stat/health"),
                self._optional_get("stat/device"),
                self._optional_get("stat/sta"),
                self._optional_get("rest/wlanconf"),
                self._optional_get("rest/portforward"),
                self._optional_get("rest/user"),
                self._optional_get("rest/setting/mgmt"),
            )
        )

        health_by_sub = {
            str(h.get("subsystem") or "").lower(): h for h in health_list
        }
        wan_h = health_by_sub.get("wan", {})
        www_h = health_by_sub.get("www", {})

        # Locate primary gateway device (UDM / UCG / UXG / USG)
        gw_dev: dict[str, Any] = {}
        ap_devs: list[dict[str, Any]] = []
        for d in devices_list:
            dtype = str(d.get("type") or "").lower()
            if dtype in ("udm", "ugw", "uxg", "uck"):
                if not gw_dev or dtype in ("udm", "ugw", "uxg"):
                    gw_dev = d
            elif dtype == "uap":
                ap_devs.append(d)

        if not gw_dev and devices_list:
            gw_dev = devices_list[0]

        gw_mac = str(gw_dev.get("mac") or "").upper() or None
        self._gateway_mac = gw_mac
        self._gateway_id = str(gw_dev.get("_id") or "").strip() or None
        self._gateway_port_overrides = [
            dict(po) for po in (gw_dev.get("port_overrides") or []) if isinstance(po, dict)
        ]
        gw_model = str(
            gw_dev.get("name")
            or gw_dev.get("model_in_lts")
            or gw_dev.get("model")
            or wan_h.get("gw_name")
            or "Ubiquiti UniFi"
        )
        gw_fw = str(gw_dev.get("version") or wan_h.get("gw_version") or "")
        gw_upgradable = bool(gw_dev.get("upgradable", False))
        gw_upgrade_to = str(gw_dev.get("upgrade_to_firmware") or "").strip() or None
        gw_uptime = safe_int(gw_dev.get("uptime") or wan_h.get("uptime"), 0)

        cpu_temp: float | None = None
        if gw_dev.get("general_temperature") is not None:
            cpu_temp = round(safe_float(gw_dev.get("general_temperature")), 1)
        elif isinstance(gw_dev.get("temps"), dict):
            t_cpu = gw_dev["temps"].get("CPU") or gw_dev["temps"].get("Board (CPU)")
            if t_cpu is not None:
                cpu_temp = round(safe_float(t_cpu), 1)

        sys_stats = gw_dev.get("system-stats") if isinstance(gw_dev.get("system-stats"), dict) else {}
        fan_rpm = safe_int(gw_dev.get("fan_level"), 0) or None

        led_enabled: bool | None = None
        led_assumed = False
        for item in mgmt_list or []:
            if isinstance(item, dict) and item.get("led_enabled") is not None:
                led_enabled = bool(item["led_enabled"])
                self._last_led_enabled = led_enabled
                break
        if led_enabled is None:
            led_ovr = str(gw_dev.get("led_override") or "").strip().lower()
            if led_ovr in ("on", "off"):
                led_enabled = led_ovr == "on"
                self._last_led_enabled = led_enabled
            elif getattr(self, "_last_led_enabled", None) is not None:
                led_enabled = self._last_led_enabled
                led_assumed = True
            else:
                led_assumed = True

        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=gw_model,
            firmware_version=gw_fw,
            serial_or_uid=str(gw_dev.get("serial") or gw_mac or self.host),
            uptime_seconds=gw_uptime,
            cpu_temp_c=cpu_temp,
            fan_rpm=fan_rpm,
            led_enabled=led_enabled,
            led_assumed=led_assumed,
            lan_ip=str(gw_dev.get("ip") or self.host),
            firmware_update_available=gw_upgradable,
            latest_firmware_version=gw_upgrade_to if gw_upgradable else None,
        )

        # WAN metrics
        wan_status_str = str(wan_h.get("status") or "").lower()
        wan_connected = wan_status_str in ("ok", "up", "connected", "") and bool(
            wan_h.get("wan_ip") or wan_status_str == "ok" or gw_dev.get("state") == 1
        )
        rx_bps = safe_float(wan_h.get("rx_bytes-r")) * 8.0
        tx_bps = safe_float(wan_h.get("tx_bytes-r")) * 8.0
        if rx_bps <= 0 and isinstance(gw_dev.get("uplink"), dict):
            rx_bps = safe_float(gw_dev["uplink"].get("rx_bytes-r")) * 8.0
            tx_bps = safe_float(gw_dev["uplink"].get("tx_bytes-r")) * 8.0

        ping_ms_raw = www_h.get("latency") or wan_h.get("latency")
        ping_ms = round(safe_float(ping_ms_raw), 1) if ping_ms_raw is not None else None

        wan = WanStatus(
            connected=wan_connected,
            link_type="ethernet",
            ipv4_address=str(wan_h.get("wan_ip") or (gw_dev.get("wan1") or {}).get("ip") or "") or None,
            rate_down_kbps=round(rx_bps / 1000.0, 1),
            rate_up_kbps=round(tx_bps / 1000.0, 1),
            ping_ms=ping_ms,
            dns_ok=wan_connected if ping_ms is not None else None,
        )

        # Wi-Fi configuration (primary & guest WLANs)
        self._wlan_ids_primary = []
        self._wlan_ids_guest = []
        primary_enabled = False
        guest_enabled = False
        ssid_primary: str | None = None
        guest_ssid: str | None = None
        for w in wlans_list:
            wid = str(w.get("_id") or "")
            enabled = bool(w.get("enabled", True))
            is_guest = bool(w.get("is_guest", False))
            name = str(w.get("name") or "") or None
            if is_guest:
                if wid:
                    self._wlan_ids_guest.append(wid)
                if enabled:
                    guest_enabled = True
                if not guest_ssid and name:
                    guest_ssid = name
            else:
                if wid:
                    self._wlan_ids_primary.append(wid)
                if enabled:
                    primary_enabled = True
                if not ssid_primary and name:
                    ssid_primary = name

        # Radios & bands from gateway + APs
        radios: list[WifiRadioInfo] = []
        bands_set: set[str] = set()
        for dev_item in [gw_dev, *ap_devs]:
            for r_tab in (dev_item.get("radio_table") or []):
                if not isinstance(r_tab, dict):
                    continue
                ch = safe_int(r_tab.get("channel"), 0) or None
                band = _unifi_band(r_tab.get("radio"), ch)
                if band:
                    bands_set.add(band)
                    if len(radios) < 6:
                        radios.append(
                            WifiRadioInfo(
                                band=band,
                                channel=ch,
                                width_mhz=safe_int(r_tab.get("ht"), 0) or None,
                            )
                        )

        wifi = WifiStatus(
            enabled=primary_enabled or bool(ap_devs),
            bands_active=sorted(bands_set),
            ssid_primary=ssid_primary,
            guest_enabled=guest_enabled,
            guest_ssid=guest_ssid,
            radios=radios,
        )

        # UniFi Access Points -> WifiRepeater list
        repeaters: list[WifiRepeater] = []
        rep_by_mac: dict[str, WifiRepeater] = {}
        self._rep_id_to_mac = {}
        for ap in ap_devs:
            ap_mac = str(ap.get("mac") or "").upper()
            if not ap_mac:
                continue
            ap_id = ap_mac.replace(":", "").lower()
            uplink = ap.get("uplink") if isinstance(ap.get("uplink"), dict) else {}
            up_type = str(uplink.get("type") or "").lower()
            link_t: RepeaterLinkType = (
                "wifi" if up_type == "wireless" else ("ethernet" if up_type in ("wire", "ethernet", "") else "unknown")
            )
            ap_upgradable = bool(ap.get("upgradable", False))
            ap_upgrade_to = str(ap.get("upgrade_to_firmware") or "").strip() or None
            ap_ch = None
            for rt in (ap.get("radio_table") or []):
                if isinstance(rt, dict) and rt.get("channel"):
                    ap_ch = safe_int(rt.get("channel"), 0) or None
                    break
            ap_stats = ap.get("system-stats") if isinstance(ap.get("system-stats"), dict) else {}
            ap_cpu = safe_float(ap_stats.get("cpu"), -1.0)
            ap_mem = safe_float(ap_stats.get("mem"), -1.0)
            ap_retries = safe_float(ap.get("tx_retries_pct"), -1.0)
            rep_obj = WifiRepeater(
                id=ap_id,
                name=str(ap.get("name") or ap.get("model") or f"UniFi AP {ap_mac[-5:]}"),
                model=str(ap.get("model") or "UniFi Access Point"),
                mac=ap_mac,
                ipv4=str(ap.get("ip") or "") or None,
                online=(safe_int(ap.get("state"), 0) == 1),
                link_type=link_t,
                signal_dbm=safe_int(uplink.get("rssi"), 0) or None,
                connected_clients=safe_int(ap.get("num_sta"), 0),
                firmware_version=str(ap.get("version") or "") or None,
                firmware_update_available=ap_upgradable,
                latest_firmware_version=ap_upgrade_to if ap_upgradable else None,
                uptime_seconds=safe_int(ap.get("uptime"), 0) or None,
                can_reboot=True,
                wifi_channel=ap_ch,
                cpu_pct=round(ap_cpu, 1) if ap_cpu >= 0 else None,
                mem_pct=round(ap_mem, 1) if ap_mem >= 0 else None,
                tx_retries_pct=round(ap_retries, 1) if ap_retries >= 0 else None,
                can_locate=True,
            )
            repeaters.append(rep_obj)
            rep_by_mac[ap_mac] = rep_obj
            self._rep_id_to_mac[ap_id] = ap_mac

        # Active clients across all VLANs (stat/sta)
        hosts: list[LanHost] = []
        active_macs: set[str] = set()
        active_per_rep: dict[str, int] = {r.id: 0 for r in repeaters}
        for sta in clients_list:
            c_mac = str(sta.get("mac") or "").upper()
            if not c_mac:
                continue
            active_macs.add(c_mac)
            is_wired = bool(sta.get("is_wired", False))
            conn_type = "ethernet" if is_wired else "wifi"
            ap_mac = str(sta.get("ap_mac") or "").upper()
            parent_rep = rep_by_mac.get(ap_mac) if (not is_wired and ap_mac) else None
            if parent_rep is not None:
                parent_id = parent_rep.id
                parent_name = parent_rep.name
                active_per_rep[parent_rep.id] = active_per_rep.get(parent_rep.id, 0) + 1
            else:
                parent_id = "gateway"
                parent_name = gw_model

            ch_val = safe_int(sta.get("channel"), 0) or None
            band = _unifi_band(sta.get("radio"), ch_val) if not is_wired else None
            rssi = safe_int(sta.get("signal"), 0) or None
            tx_rate_mbps = safe_int(sta.get("tx_rate"), 0)
            link_mbps = (tx_rate_mbps // 1000) if tx_rate_mbps > 10000 else (tx_rate_mbps or None)
            rx_kbps = round(safe_float(sta.get("rx_bytes-r")) * 8.0 / 1000.0, 1) if sta.get("rx_bytes-r") is not None else None
            tx_kbps = round(safe_float(sta.get("tx_bytes-r")) * 8.0 / 1000.0, 1) if sta.get("tx_bytes-r") is not None else None

            hosts.append(
                LanHost(
                    mac=c_mac,
                    hostname=str(sta.get("name") or sta.get("hostname") or sta.get("oui") or c_mac),
                    ipv4=str(sta.get("ip") or "") or None,
                    active=True,
                    connection_type=conn_type,
                    rssi_dbm=rssi,
                    vendor=str(sta.get("oui") or "") or None,
                    wifi_band=band,
                    link_speed_mbps=link_mbps,
                    port_type="wifi" if not is_wired else "rj45",
                    parent_node_id=parent_id,
                    parent_node_name=parent_name,
                    blocked=bool(sta.get("blocked", False)),
                    rx_rate_kbps=rx_kbps,
                    tx_rate_kbps=tx_kbps,
                    vlan=str(sta.get("network") or sta.get("vlan") or "").strip() or None,
                )
            )

        for r in repeaters:
            if active_per_rep.get(r.id, 0) > 0:
                r.connected_clients = active_per_rep[r.id]

        # Known offline clients from rest/user (fixed IPs, named or recently seen clients)
        for u in users_list:
            u_mac = str(u.get("mac") or "").upper()
            if not u_mac or u_mac in active_macs:
                continue
            u_name = str(u.get("name") or u.get("hostname") or "").strip()
            u_ip = str(u.get("fixed_ip") or u.get("last_ip") or "").strip() or None
            if not u_name and not u_ip and not u.get("blocked"):
                continue
            is_wired_u = bool(u.get("is_wired", False))
            hosts.append(
                LanHost(
                    mac=u_mac,
                    hostname=u_name or str(u.get("oui") or u_mac),
                    ipv4=u_ip,
                    active=False,
                    connection_type="ethernet" if is_wired_u else "wifi",
                    vendor=str(u.get("oui") or "") or None,
                    port_type="rj45" if is_wired_u else "wifi",
                    parent_node_id="gateway",
                    parent_node_name=gw_model,
                    blocked=bool(u.get("blocked", False)),
                )
            )

        # NAT / Port forwarding rules
        nat_rules: list[PortForwardRule] = []
        for pf in nat_list:
            nat_rules.append(
                PortForwardRule(
                    id=str(pf.get("_id") or ""),
                    comment=str(pf.get("name") or ""),
                    protocol=str(pf.get("proto") or "tcp_udp").lower(),
                    wan_port_start=safe_int(str(pf.get("dst_port") or "0").split("-")[0]),
                    wan_port_end=safe_int(str(pf.get("dst_port") or "0").split("-")[-1]),
                    lan_ip=str(pf.get("fwd") or ""),
                    lan_port=safe_int(str(pf.get("fwd_port") or "0").split("-")[0]),
                    enabled=bool(pf.get("enabled", True)),
                )
            )

        # Static DHCP leases (fixed IP reservations)
        static_leases: list[StaticDhcpLease] = []
        for u in users_list:
            if not u.get("use_fixedip") or not u.get("fixed_ip"):
                continue
            static_leases.append(
                StaticDhcpLease(
                    mac=str(u.get("mac") or "").upper(),
                    ip=str(u.get("fixed_ip") or ""),
                    hostname=str(u.get("name") or u.get("hostname") or ""),
                )
            )

        # Physical ports on gateway
        physical_ports: list[PhysicalPort] = []
        for pt in (gw_dev.get("port_table") or []):
            if not isinstance(pt, dict):
                continue
            p_idx = safe_int(pt.get("port_idx"), 0)
            p_name = str(pt.get("name") or f"Port {p_idx}")
            speed = safe_int(pt.get("speed"), 0)
            poe_capable = bool(pt.get("port_poe", False))
            poe_on = bool(pt.get("poe_enable", False)) if poe_capable else None
            poe_w = safe_float(pt.get("poe_power"), -1.0)
            op_mode = str(pt.get("op_mode") or "switch").lower()
            is_wan_port = bool(pt.get("is_uplink")) or "wan" in p_name.lower()
            physical_ports.append(
                PhysicalPort(
                    id=f"port_{p_idx}",
                    name=p_name,
                    link_up=bool(pt.get("up", False)),
                    speed_mbps=speed if speed > 0 else None,
                    port_type="sfp+" if "sfp" in str(pt.get("media") or "").lower() else "rj45",
                    duplex="full" if pt.get("full_duplex") else None,
                    poe_enabled=poe_on,
                    poe_power_w=round(poe_w, 1) if poe_capable and poe_w >= 0 else None,
                    port_idx=p_idx if p_idx > 0 else None,
                    can_poe_cycle=poe_capable and p_idx > 0,
                    admin_enabled=(op_mode != "off"),
                    can_toggle=False,
                )
            )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=bool(self._wlan_ids_primary),
            supports_guest_wifi=bool(self._wlan_ids_guest),
            supports_led_toggle=True,
            supports_temperature=(cpu_temp is not None),
            supports_host_block=True,
            supports_wol=True,
            supports_call_log=False,
            supports_repeaters=True,
            supports_repeater_reboot=True,
            supports_tv_players=False,
            supports_nat_rules=True,
            supports_nat_toggle=True,
            supports_dhcp_static=True,
            supports_line_diagnostics=False,
            supports_exposure_audit=True,
            supports_poe_cycle=any(p.can_poe_cycle for p in physical_ports),
            supports_locate=True,
            supports_port_control=False,
        )

        return BoxSnapshot(
            device=device,
            wan=wan,
            wifi=wifi,
            hosts=hosts,
            repeaters=repeaters,
            nat_rules=nat_rules,
            dhcp_leases=static_leases,
            physical_ports=physical_ports,
            line_diag=LineDiagnostics(),
            capabilities=capabilities,
        )

    async def async_set_wifi(self, enabled: bool, guest: bool = False) -> None:
        """Enable or disable primary or guest UniFi WLANs."""
        target_ids = self._wlan_ids_guest if guest else self._wlan_ids_primary
        if not target_ids:
            raise BoxUnsupportedActionError("No matching UniFi WLAN found to toggle")
        for wid in target_ids:
            await self._api_request("PUT", f"rest/wlanconf/{wid}", json_body={"enabled": bool(enabled)})

    async def async_set_led(self, enabled: bool) -> None:
        """Toggle site-wide UniFi device LEDs."""
        await self._api_request("PUT", "rest/setting/mgmt", json_body={"led_enabled": bool(enabled)})
        self._last_led_enabled = bool(enabled)

    async def async_reboot(self) -> None:
        """Reboot the primary UniFi gateway."""
        if not self._gateway_mac:
            raise BoxUnsupportedActionError("UniFi gateway MAC not known yet")
        await self._api_request(
            "POST",
            "cmd/devmgr",
            json_body={"cmd": "restart", "mac": self._gateway_mac.lower()},
        )

    async def async_reboot_repeater(self, repeater: Any) -> None:
        """Reboot a specific UniFi Access Point (accepts WifiRepeater or repeater_id str)."""
        if isinstance(repeater, str):
            mac = self._rep_id_to_mac.get(repeater) or (repeater if ":" in repeater else None)
            rep_label = repeater
        else:
            rep_id = str(getattr(repeater, "id", "") or "")
            rep_mac = str(getattr(repeater, "mac", "") or "")
            mac = self._rep_id_to_mac.get(rep_id) or (rep_mac if rep_mac else None)
            rep_label = rep_id or rep_mac
        if not mac:
            raise BoxUnsupportedActionError(f"Unknown UniFi AP: {rep_label}")
        await self._api_request(
            "POST",
            "cmd/devmgr",
            json_body={"cmd": "restart", "mac": mac.lower()},
        )

    async def async_set_host_blocked(self, mac: str, blocked: bool) -> None:
        """Block or unblock a client MAC on the UniFi network."""
        cmd = "block-sta" if blocked else "unblock-sta"
        await self._api_request(
            "POST",
            "cmd/stamgr",
            json_body={"cmd": cmd, "mac": mac.strip().lower()},
        )

    async def async_set_nat_rule_enabled(self, rule_id: str, enabled: bool) -> None:
        """Enable or disable a UniFi port forwarding rule."""
        if not rule_id:
            raise BoxDriverError("Missing UniFi port forwarding rule id")
        await self._api_request(
            "PUT",
            f"rest/portforward/{rule_id}",
            json_body={"enabled": bool(enabled)},
        )

    async def async_power_cycle_poe(self, device_mac: str, port_idx: int) -> None:
        """Power-cycle a PoE port on the UniFi gateway or switch."""
        target_mac = (device_mac or self._gateway_mac or "").strip().lower()
        if not target_mac or port_idx <= 0:
            raise BoxDriverError("Missing UniFi device MAC or port_idx for PoE cycle")
        await self._api_request(
            "POST",
            "cmd/devmgr",
            json_body={"cmd": "power-cycle", "mac": target_mac, "port_idx": int(port_idx)},
        )

    async def async_locate_device(self, device_mac: str, enabled: bool = True) -> None:
        """Toggle LED locate flashing mode on a UniFi gateway, switch, or AP."""
        target_mac = (device_mac or self._gateway_mac or "").strip().lower()
        if not target_mac:
            raise BoxDriverError("Missing UniFi device MAC for locate")
        await self._api_request(
            "POST",
            "cmd/devmgr",
            json_body={
                "cmd": "set-locate" if enabled else "unset-locate",
                "mac": target_mac,
            },
        )
