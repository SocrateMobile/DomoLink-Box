"""MikroTik RouterOS v7 REST API (Chateau LTE12 / LTE18 / 5G ax) driver for DomoLink Box."""
from __future__ import annotations

import base64
import json
import re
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

_UPTIME_RE = re.compile(
    r"(?:(?P<w>\d+)w)?(?:(?P<d>\d+)d)?(?:(?P<h>\d+)h)?(?:(?P<m>\d+)m)?(?:(?P<s>\d+)s)?"
)


def _parse_routeros_uptime(raw: str) -> int:
    """Parse RouterOS uptime strings like '1w2d3h4m5s' into seconds."""
    if not raw:
        return 0
    m = _UPTIME_RE.fullmatch(raw.strip())
    if not m:
        return safe_int(raw, 0)
    weeks = int(m.group("w") or 0)
    days = int(m.group("d") or 0)
    hours = int(m.group("h") or 0)
    mins = int(m.group("m") or 0)
    secs = int(m.group("s") or 0)
    return ((weeks * 7 + days) * 86400) + (hours * 3600) + (mins * 60) + secs


def _opt_float(val: Any) -> float | None:
    if val in (None, "", "none"):
        return None
    f = safe_float(val, default=float("nan"))
    return None if f != f else f


class MikrotikDriver(BaseBoxDriver):
    """Async driver for MikroTik RouterOS v7 REST API (/rest/...)."""

    operator = "mikrotik"

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = "192.168.88.1",
        port: int = 80,
        use_https: bool = False,
        username: str = "admin",
        password: str = "",
    ) -> None:
        super().__init__(session, host=host, port=port, use_https=use_https)
        self.username = username or "admin"
        self.password = password
        self._lte_iface_id: str | None = None
        self._lte_iface_name: str = "lte1"

    def _auth_header(self) -> dict[str, str]:
        raw = f"{self.username}:{self.password}".encode("utf-8")
        return {"Authorization": f"Basic {base64.b64encode(raw).decode('ascii')}"}

    async def _rest_request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        """Execute a RouterOS v7 REST API call with HTTP Basic Auth."""
        try:
            async with self._session.request(
                method,
                f"{self.base_url}{path}",
                json=json_body,
                headers=self._auth_header(),
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                status = resp.status
                raw = await resp.text()
        except Exception as err:
            raise classify_network_error(
                err, f"MikroTik [{path}] connection error"
            ) from err

        if status in (401, 403):
            raise BoxAuthError("MikroTik RouterOS authentication failed (401/403)")
        if status == 404:
            raise BoxUnsupportedActionError(f"MikroTik endpoint not found: {path}")
        if status >= 400:
            raise BoxDriverError(f"MikroTik [{path}] HTTP {status}: {raw[:200]}")

        if not raw.strip():
            return {}
        try:
            return json.loads(raw)
        except ValueError as err:
            raise BoxDriverError(f"MikroTik [{path}] invalid JSON: {err}") from err

    async def _optional_get(self, path: str) -> Any:
        try:
            return await self._rest_request("GET", path)
        except (BoxAuthError, BoxDriverError):
            return None

    async def async_authenticate(self) -> None:
        """Verify RouterOS REST credentials via /rest/system/resource."""
        await self._rest_request("GET", "/rest/system/resource")

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch RouterOS system, LTE, IP, DHCP leases, and Wi-Fi state."""
        resource = await self._rest_request("GET", "/rest/system/resource")
        if not isinstance(resource, dict):
            resource = {}

        lte_list = await self._optional_get("/rest/interface/lte")
        lte_iface: dict[str, Any] = {}
        if isinstance(lte_list, list) and lte_list and isinstance(lte_list[0], dict):
            lte_iface = lte_list[0]
            self._lte_iface_id = str(lte_iface.get(".id") or "") or None
            self._lte_iface_name = str(lte_iface.get("name") or "lte1")

        lte_mon: dict[str, Any] = {}
        try:
            mon_res = await self._rest_request(
                "POST",
                "/rest/interface/lte/monitor",
                json_body={"numbers": self._lte_iface_name, "once": ""},
            )
            if isinstance(mon_res, list) and mon_res and isinstance(mon_res[0], dict):
                lte_mon = mon_res[0]
            elif isinstance(mon_res, dict):
                lte_mon = mon_res
        except BoxAuthError:
            raise
        except BoxDriverError:
            mon_get = await self._optional_get("/rest/interface/lte/monitor")
            if isinstance(mon_get, list) and mon_get and isinstance(mon_get[0], dict):
                lte_mon = mon_get[0]

        ip_addrs = await self._optional_get("/rest/ip/address")
        leases = await self._optional_get("/rest/ip/dhcp-server/lease")
        wifi_ifaces = await self._optional_get("/rest/interface/wifi")
        if wifi_ifaces is None:
            wifi_ifaces = await self._optional_get("/rest/interface/wireless")

        pkg_upd = await self._optional_get("/rest/system/package/update")
        fw_ver = str(resource.get("version") or "unknown")
        fw_upd_avail = False
        fw_latest: str | None = None
        if isinstance(pkg_upd, dict):
            cand = str(pkg_upd.get("latest-version") or "").strip()
            inst = str(pkg_upd.get("installed-version") or fw_ver).strip()
            status_txt = str(pkg_upd.get("status") or "").lower()
            if cand and (
                "new version is available" in status_txt
                or (cand != inst and cand.lower() not in ("unknown", "none"))
            ):
                from ..firmware_checker import is_newer_version

                if is_newer_version(inst, cand):
                    fw_upd_avail = True
                    fw_latest = cand

        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=str(resource.get("board-name") or "MikroTik RouterOS"),
            firmware_version=fw_ver,
            serial_or_uid=str(lte_iface.get("mac-address") or self.host),
            uptime_seconds=_parse_routeros_uptime(str(resource.get("uptime") or "")),
            lan_ip=self.host,
            firmware_update_available=fw_upd_avail,
            latest_firmware_version=fw_latest,
        )

        # WAN IP from /rest/ip/address matching LTE interface
        wan_ipv4 = None
        if isinstance(ip_addrs, list):
            for addr in ip_addrs:
                if not isinstance(addr, dict):
                    continue
                if addr.get("interface") == self._lte_iface_name:
                    wan_ipv4 = str(addr.get("address") or "").split("/")[0] or None
                    break

        lte_disabled = str(lte_iface.get("disabled") or "false").lower() == "true"
        lte_running = str(lte_iface.get("running") or "false").lower() == "true"
        connected = lte_running or bool(wan_ipv4)

        access_tech = str(lte_mon.get("access-technology") or "")
        if "5G" in access_tech.upper() or "NR" in access_tech.upper():
            net_type = "5G NSA" if "NSA" in access_tech.upper() else "5G SA"
        elif "LTE" in access_tech.upper():
            net_type = "4G+" if lte_mon.get("ca-band") else "4G"
        elif access_tech:
            net_type = access_tech
        else:
            net_type = "offline" if not connected else "unknown"

        wan = WanStatus(
            connected=connected,
            link_type=net_type if net_type != "unknown" else "4G/5G",
            ipv4_address=wan_ipv4,
        )

        primary_band = str(lte_mon.get("primary-band") or "").split("@")[0].strip()
        ca_band = str(lte_mon.get("ca-band") or "").split("@")[0].strip()
        band = "+".join(b for b in (primary_band, ca_band) if b) or None

        pin_status = str(lte_mon.get("pin-status") or "").lower()
        sim_status = (
            "ready"
            if "ok" in pin_status or "ready" in pin_status
            else ("pin_required" if "pin" in pin_status else "unknown")
        )

        cellular = CellularDiagnostics(
            network_type=net_type,
            operator_name=str(lte_mon.get("current-operator") or "") or None,
            sim_status=sim_status,
            mobile_data_enabled=not lte_disabled if lte_iface else None,
            rsrp_dbm=_opt_float(lte_mon.get("rsrp")),
            rsrq_db=_opt_float(lte_mon.get("rsrq")),
            sinr_db=_opt_float(lte_mon.get("sinr")),
            rssi_dbm=_opt_float(lte_mon.get("rssi")),
            band=band,
            cell_id=str(lte_mon.get("current-cellid") or "") or None,
            pci=safe_int(lte_mon.get("phy-cellid"))
            if lte_mon.get("phy-cellid") not in (None, "")
            else None,
            earfcn=safe_int(lte_mon.get("earfcn"))
            if lte_mon.get("earfcn") not in (None, "")
            else None,
            imei=str(lte_mon.get("imei") or "") or None,
        )

        # Wi-Fi
        wifi_enabled = False
        ssid_primary: str | None = None
        bands_active: list[str] = []
        if isinstance(wifi_ifaces, list):
            for iface in wifi_ifaces:
                if not isinstance(iface, dict):
                    continue
                disabled = str(iface.get("disabled") or "false").lower() == "true"
                if not disabled:
                    wifi_enabled = True
                    band_val = str(iface.get("channel.band") or iface.get("band") or "")
                    label = "5GHz" if "5ghz" in band_val.lower() else "2.4GHz"
                    if label not in bands_active:
                        bands_active.append(label)
                if not ssid_primary:
                    ssid_primary = (
                        str(iface.get("configuration.ssid") or iface.get("ssid") or "")
                        or None
                    )

        wifi = WifiStatus(
            enabled=wifi_enabled,
            bands_active=bands_active,
            ssid_primary=ssid_primary,
        )

        # DHCP Leases -> Hosts
        hosts: list[LanHost] = []
        if isinstance(leases, list):
            for lease in leases:
                if not isinstance(lease, dict):
                    continue
                mac = str(
                    lease.get("active-mac-address") or lease.get("mac-address") or ""
                ).upper()
                if not mac:
                    continue
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(lease.get("host-name") or mac),
                        ipv4=str(lease.get("address") or "") or None,
                        active=str(lease.get("status") or "").lower() == "bound",
                        connection_type="ethernet",
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=isinstance(wifi_ifaces, list) and len(wifi_ifaces) > 0,
            supports_cellular=True,
            supports_mobile_data_toggle=self._lte_iface_id is not None,
            supports_band_info=band is not None,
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
        """Enable or disable Wi-Fi interfaces via RouterOS REST PATCH."""
        if guest:
            raise BoxUnsupportedActionError("Guest Wi-Fi toggle is not supported on MikroTik")
        ifaces = await self._optional_get("/rest/interface/wifi")
        base_path = "/rest/interface/wifi"
        if ifaces is None:
            ifaces = await self._optional_get("/rest/interface/wireless")
            base_path = "/rest/interface/wireless"
        if not isinstance(ifaces, list) or not ifaces:
            raise BoxUnsupportedActionError("No Wi-Fi interfaces found on MikroTik")
        val = "false" if enabled else "true"
        for iface in ifaces:
            if isinstance(iface, dict) and iface.get(".id"):
                await self._rest_request(
                    "PATCH",
                    f"{base_path}/{iface['.id']}",
                    json_body={"disabled": val},
                )

    async def async_reboot(self) -> None:
        """Trigger MikroTik system reboot."""
        await self._rest_request("POST", "/rest/system/reboot", json_body={})

    async def async_set_mobile_data(self, enabled: bool) -> None:
        """Enable or disable the LTE interface on MikroTik."""
        iface_id = self._lte_iface_id or self._lte_iface_name
        await self._rest_request(
            "PATCH",
            f"/rest/interface/lte/{iface_id}",
            json_body={"disabled": "false" if enabled else "true"},
        )
