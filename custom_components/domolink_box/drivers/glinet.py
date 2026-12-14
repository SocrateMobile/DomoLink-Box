"""GL.iNet JSON-RPC v4 (Spitz AX GL-X3000 / Puli AX GL-XE3000) driver for DomoLink Box."""
from __future__ import annotations

import asyncio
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

# Pure-Python MD5-crypt ($1$) implementation (Python 3.13 removed stdlib `crypt`)
_ITOA64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _to64(v: int, n: int) -> str:
    out = []
    for _ in range(n):
        out.append(_ITOA64[v & 0x3F])
        v >>= 6
    return "".join(out)


def _md5_crypt(password: str, salt: str) -> str:
    """Compute Unix $1$ MD5-crypt hash compatible with GL.iNet JSON-RPC v4."""
    pw = password.encode("utf-8")
    s = salt[:8].encode("utf-8")

    alt = hashlib.md5(pw + s + pw).digest()
    ctx = hashlib.md5(pw + b"$1$" + s)
    pw_len = len(pw)
    for i in range(pw_len, 0, -16):
        ctx.update(alt[: min(16, i)])
    i = pw_len
    while i:
        ctx.update(b"\x00" if (i & 1) else pw[:1])
        i >>= 1
    final = ctx.digest()

    for i in range(1000):
        c = hashlib.md5()
        c.update(pw if (i & 1) else final)
        if i % 3:
            c.update(s)
        if i % 7:
            c.update(pw)
        c.update(final if (i & 1) else pw)
        final = c.digest()

    rearranged = (
        _to64((final[0] << 16) | (final[6] << 8) | final[12], 4)
        + _to64((final[1] << 16) | (final[7] << 8) | final[13], 4)
        + _to64((final[2] << 16) | (final[8] << 8) | final[14], 4)
        + _to64((final[3] << 16) | (final[9] << 8) | final[15], 4)
        + _to64((final[4] << 16) | (final[10] << 8) | final[5], 4)
        + _to64(final[11], 2)
    )
    return f"$1${salt[:8]}${rearranged}"


def _opt_float(val: Any) -> float | None:
    if val in (None, "", "N/A", "--"):
        return None
    f = safe_float(val, default=float("nan"))
    return None if f != f else f


class GlinetDriver(BaseBoxDriver):
    """Async driver for GL.iNet JSON-RPC v4 (/rpc)."""

    operator = "glinet"

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = "192.168.8.1",
        port: int = 80,
        use_https: bool = False,
        username: str = "root",
        password: str = "",
    ) -> None:
        super().__init__(session, host=host, port=port, use_https=use_https)
        self.username = username or "root"
        self.password = password
        self._sid: str | None = None
        self._rpc_id = 0
        self._auth_lock = asyncio.Lock()

    def _next_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    async def _raw_rpc(self, method: str, params: dict[str, Any]) -> Any:
        """Send a single JSON-RPC 2.0 POST to /rpc."""
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": method,
            "params": params,
        }
        try:
            async with self._session.post(
                f"{self.base_url}/rpc",
                json=payload,
                ssl=False,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                raw = await resp.text()
        except Exception as err:
            raise classify_network_error(
                err, f"GL.iNet RPC [{method}] connection error"
            ) from err

        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError as err:
            raise BoxDriverError(f"GL.iNet RPC [{method}] invalid JSON: {err}") from err

        if isinstance(data, dict) and data.get("error"):
            err_obj = data["error"]
            code = err_obj.get("code") if isinstance(err_obj, dict) else None
            msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
            if code in (-32000, -32002):
                raise _GlinetSessionExpiredError(str(msg))
            if code == -32601:
                raise BoxUnsupportedActionError(f"GL.iNet RPC method {method} not supported")
            raise BoxDriverError(f"GL.iNet RPC [{method}] error ({code}): {msg}")

        return data.get("result") if isinstance(data, dict) else data

    async def _rpc_call(
        self, method: str, extra_params: dict[str, Any] | None = None
    ) -> Any:
        """Execute an authenticated JSON-RPC call with automatic re-auth on -32000."""
        if not self._sid:
            await self.async_authenticate()
        params: dict[str, Any] = {"sid": self._sid}
        if extra_params:
            params.update(extra_params)
        try:
            return await self._raw_rpc(method, params)
        except _GlinetSessionExpiredError:
            self._sid = None
            await self.async_authenticate()
            params["sid"] = self._sid
            return await self._raw_rpc(method, params)

    async def _optional_rpc(
        self, method: str, extra_params: dict[str, Any] | None = None
    ) -> Any:
        try:
            return await self._rpc_call(method, extra_params)
        except BoxAuthError:
            raise
        except (BoxDriverError, _GlinetSessionExpiredError):
            return None

    async def async_authenticate(self) -> None:
        """Authenticate via GL.iNet challenge + login JSON-RPC."""
        async with self._auth_lock:
            chal = await self._raw_rpc("challenge", {"username": self.username})
            if not isinstance(chal, dict):
                raise BoxDriverError("GL.iNet challenge returned unexpected payload")
            salt = str(chal.get("salt") or "")
            nonce = str(chal.get("nonce") or "")
            cipher = _md5_crypt(self.password, salt) if salt else self.password
            auth_hash = hashlib.md5(
                f"{self.username}:{cipher}:{nonce}".encode("utf-8")
            ).hexdigest()

            try:
                res = await self._raw_rpc(
                    "login", {"username": self.username, "hash": auth_hash}
                )
            except (_GlinetSessionExpiredError, BoxDriverError) as err:
                raise BoxAuthError(f"GL.iNet authentication failed: {err}") from err

            sid = str(res.get("sid") or "") if isinstance(res, dict) else ""
            if not sid:
                raise BoxAuthError("GL.iNet login did not return a session ID")
            self._sid = sid

    async def async_fetch_snapshot(self) -> BoxSnapshot:
        """Fetch GL.iNet modem, network, clients, and Wi-Fi state."""
        modem_res = await self._optional_rpc("modem/get_status")
        net_res = await self._optional_rpc("network/get_status")
        clients_res = await self._optional_rpc("clients/get_list")
        wifi_res = await self._optional_rpc("wifi/get_config")
        sys_res = await self._optional_rpc("system/get_info")

        sys_info = sys_res if isinstance(sys_res, dict) else {}
        device = BoxDeviceInfo(
            operator=self.operator,
            model_name=str(sys_info.get("model") or "GL.iNet 4G/5G"),
            firmware_version=str(sys_info.get("firmware_version") or "unknown"),
            serial_or_uid=str(sys_info.get("mac") or self.host),
            uptime_seconds=safe_int(sys_info.get("uptime"), 0),
            lan_ip=self.host,
        )

        # Modem
        modem: dict[str, Any] = {}
        if isinstance(modem_res, dict):
            modems = modem_res.get("modems")
            if isinstance(modems, list) and modems and isinstance(modems[0], dict):
                modem = modems[0]
            else:
                modem = modem_res

        net_info = net_res if isinstance(net_res, dict) else {}
        wan_up = bool(net_info.get("up", False)) or bool(modem.get("up", False))
        net_type = str(modem.get("network_type") or modem.get("mode") or "unknown")
        if not wan_up and net_type == "unknown":
            net_type = "offline"

        wan = WanStatus(
            connected=wan_up,
            link_type=net_type if net_type != "unknown" else "4G/5G",
            ipv4_address=str(net_info.get("ipv4") or "") or None,
            ipv6_address=str(net_info.get("ipv6") or "") or None,
            rate_down_kbps=round(safe_float(net_info.get("rx_rate")) * 8.0 / 1000.0, 1),
            rate_up_kbps=round(safe_float(net_info.get("tx_rate")) * 8.0 / 1000.0, 1),
            bytes_down_total=safe_int(modem.get("rx_bytes"), 0) or None,
            bytes_up_total=safe_int(modem.get("tx_bytes"), 0) or None,
        )

        band = str(modem.get("band") or "") or None
        cellular = CellularDiagnostics(
            network_type=net_type,
            operator_name=str(modem.get("operator") or modem.get("carrier") or "") or None,
            sim_status=str(modem.get("sim_status") or "ready" if modem else "unknown"),
            mobile_data_enabled=bool(modem.get("enabled", True)) if modem else None,
            rsrp_dbm=_opt_float(modem.get("rsrp")),
            rsrq_db=_opt_float(modem.get("rsrq")),
            sinr_db=_opt_float(modem.get("sinr")),
            rssi_dbm=_opt_float(modem.get("rssi")),
            band=band,
            cell_id=str(modem.get("cell_id") or "") or None,
            pci=safe_int(modem.get("pci")) if modem.get("pci") not in (None, "") else None,
            imei=str(modem.get("imei") or "") or None,
        )

        # Wi-Fi
        wifi_enabled = False
        ssid_primary: str | None = None
        guest_enabled = False
        guest_ssid: str | None = None
        bands_active: list[str] = []

        if isinstance(wifi_res, dict):
            ifaces = wifi_res.get("res") or wifi_res.get("interfaces") or []
            if isinstance(ifaces, list):
                for iface in ifaces:
                    if not isinstance(iface, dict):
                        continue
                    en = bool(iface.get("enabled", False))
                    ssid = str(iface.get("ssid") or "") or None
                    if iface.get("guest"):
                        guest_enabled = en
                        guest_ssid = ssid
                    else:
                        wifi_enabled = wifi_enabled or en
                        if not ssid_primary:
                            ssid_primary = ssid
                    if en:
                        b = str(iface.get("band") or "2.4GHz")
                        if b not in bands_active:
                            bands_active.append(b)

        wifi = WifiStatus(
            enabled=wifi_enabled,
            bands_active=bands_active,
            ssid_primary=ssid_primary,
            guest_enabled=guest_enabled,
            guest_ssid=guest_ssid,
        )

        # Clients
        hosts: list[LanHost] = []
        raw_clients = (
            clients_res.get("clients")
            if isinstance(clients_res, dict)
            else clients_res
        )
        if isinstance(raw_clients, list):
            for c in raw_clients:
                if not isinstance(c, dict):
                    continue
                mac = str(c.get("mac") or "").upper()
                if not mac:
                    continue
                ctype = str(c.get("type") or "").lower()
                hosts.append(
                    LanHost(
                        mac=mac,
                        hostname=str(c.get("name") or c.get("hostname") or mac),
                        ipv4=str(c.get("ip") or "") or None,
                        active=bool(c.get("online", True)),
                        connection_type="wifi" if "wifi" in ctype or "wlan" in ctype else "ethernet",
                        rssi_dbm=safe_int(c.get("rssi")) if c.get("rssi") is not None else None,
                    )
                )

        capabilities = BoxCapabilities(
            supports_wifi_toggle=wifi_res is not None,
            supports_guest_wifi=guest_ssid is not None,
            supports_cellular=True,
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
        """Enable or disable primary or guest Wi-Fi via wifi/set_config."""
        wifi_res = await self._rpc_call("wifi/get_config")
        ifaces = (
            (wifi_res.get("res") or wifi_res.get("interfaces") or [])
            if isinstance(wifi_res, dict)
            else []
        )
        if not ifaces:
            raise BoxUnsupportedActionError("No Wi-Fi interfaces found on GL.iNet")
        for iface in ifaces:
            if not isinstance(iface, dict):
                continue
            if bool(iface.get("guest")) == guest:
                iface_name = iface.get("iface") or iface.get("name")
                if iface_name:
                    await self._rpc_call(
                        "wifi/set_config",
                        {"iface": iface_name, "enabled": enabled},
                    )

    async def async_reboot(self) -> None:
        """Trigger GL.iNet system reboot."""
        await self._rpc_call("system/reboot")


class _GlinetSessionExpiredError(Exception):
    """Internal sentinel for GL.iNet JSON-RPC session expiration."""
