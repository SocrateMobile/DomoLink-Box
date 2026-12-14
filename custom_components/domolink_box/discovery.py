"""Automatic LAN ISP router discovery engine for DomoLink Box."""
from __future__ import annotations

import asyncio
import json
import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

import aiohttp

from .const import (
    OP_ALCATEL_TCL,
    OP_BBOX,
    OP_FREEBOX,
    OP_GLINET,
    OP_HUAWEI_LTE,
    OP_LIVEBOX,
    OP_MIKROTIK,
    OP_NETGEAR_LTE,
    OP_NOKIA_FASTMILE,
    OP_SFR,
    OP_TELTONIKA,
    OP_TPLINK_LTE,
    OP_ZTE_LTE,
)
from .models import OperatorType

_LOGGER = logging.getLogger(__name__)

DEFAULT_CANDIDATE_HOSTS: tuple[str, ...] = (
    "mafreebox.freebox.fr",
    "mabbox.bytel.fr",
    "livebox.home",
    "192.168.1.254",
    "192.168.1.1",
    "192.168.0.254",
    "192.168.0.1",
    "192.168.8.1",
    "192.168.88.1",
    "192.168.100.1",
)


@dataclass(slots=True)
class DiscoveredBox:
    """Metadata of a detected ISP router on the local network."""

    operator: OperatorType
    host: str
    port: int
    use_https: bool
    model_name: str
    unique_hint: str
    api_version: str = ""

    @property
    def label(self) -> str:
        """Human-readable label for ConfigFlow dropdown."""
        return f"{self.model_name} ({self.host})"


async def _probe_freebox(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe Freebox /api_version endpoint over HTTP and HTTPS (self-signed tolerated)."""

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/api_version"
        try:
            async with session.get(
                url,
                timeout=timeout,
                allow_redirects=True,
                ssl=False,
            ) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
                data: dict[str, Any] = json.loads(raw)
        except Exception:
            return None

        if not isinstance(data, dict):
            return None
        uid = str(data.get("uid") or "").strip()
        box_model = str(data.get("box_model_name") or data.get("box_model") or "").strip()
        if not uid and "freebox" not in box_model.lower() and "api_domain" not in data:
            return None

        api_ver = str(data.get("api_version") or "11.0").split(".")[0]
        return DiscoveredBox(
            operator=OP_FREEBOX,
            host=host,
            port=port,
            use_https=(scheme == "https"),
            model_name=box_model or "Freebox",
            unique_hint=uid or f"freebox_{host}",
            api_version=f"v{api_ver}",
        )

    attempts = await asyncio.gather(
        _try_one("http", 80),
        _try_one("https", 443),
        return_exceptions=True,
    )
    for res in attempts:
        if isinstance(res, DiscoveredBox):
            return res
    return None


async def _probe_bbox(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe Bouygues Bbox /api/v1/device/summary or /api/v1/device endpoint concurrently."""

    async def _try_one(scheme: str, port: int, suffix: str) -> DiscoveredBox | None:
        url = f"{scheme}://{host}{suffix}"
        try:
            async with session.get(
                url,
                timeout=timeout,
                ssl=False,
            ) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
                parsed = json.loads(raw)
        except Exception:
            return None

        item = parsed[0] if isinstance(parsed, list) and parsed else parsed
        if not isinstance(item, dict):
            return None
        dev = item.get("device")
        if not isinstance(dev, dict):
            return None
        model = str(dev.get("modelname") or "Bbox").strip()
        serial = str(dev.get("serialnumber") or f"bbox_{host}").strip()
        if "modelname" in dev or "numberofboots" in dev or "running" in dev:
            return DiscoveredBox(
                operator=OP_BBOX,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name=model if "bbox" in model.lower() else f"Bbox ({model})",
                unique_hint=serial,
            )
        return None

    attempts = await asyncio.gather(
        _try_one("https", 443, "/api/v1/device/summary"),
        _try_one("https", 443, "/api/v1/device"),
        _try_one("http", 80, "/api/v1/device/summary"),
        _try_one("http", 80, "/api/v1/device"),
        return_exceptions=True,
    )
    for res in attempts:
        if isinstance(res, DiscoveredBox):
            return res
    return None


async def _probe_livebox(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe Orange Livebox SoftAtHome /ws endpoint over HTTP and HTTPS (self-signed tolerated)."""
    headers = {
        "Content-Type": "application/x-sah-ws-4-call+json",
        "Accept": "application/json",
    }
    payload = {
        "service": "DeviceInfo",
        "method": "get",
        "parameters": {},
    }

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/ws"
        try:
            async with session.post(
                url,
                json=payload,
                headers=headers,
                timeout=timeout,
                ssl=False,
            ) as resp:
                raw = await resp.text()
                if resp.status not in (200, 401, 403):
                    return None
                data = json.loads(raw)
        except Exception:
            return None

        if not isinstance(data, dict):
            return None

        status = data.get("status")
        if isinstance(status, dict):
            prod = str(
                status.get("ProductClass")
                or status.get("ModelName")
                or ""
            ).strip()
            mfr = str(status.get("Manufacturer") or "").strip()
            serial = str(status.get("SerialNumber") or f"livebox_{host}").strip()
            if prod or mfr.lower() in ("sagemcom", "arcadyan", "orange", "sercomm"):
                label = prod if "livebox" in prod.lower() else f"Livebox {prod}".strip()
                return DiscoveredBox(
                    operator=OP_LIVEBOX,
                    host=host,
                    port=port,
                    use_https=(scheme == "https"),
                    model_name=label or "Orange Livebox",
                    unique_hint=serial,
                )

        # Some newer Livebox firmwares return a SAH error envelope on unauthenticated DeviceInfo:get
        result = data.get("result")
        if isinstance(result, dict) and isinstance(result.get("errors"), list):
            err_blob = json.dumps(result["errors"]).lower()
            if "sah" in err_blob or "permission" in err_blob or "access denied" in err_blob:
                return DiscoveredBox(
                    operator=OP_LIVEBOX,
                    host=host,
                    port=port,
                    use_https=(scheme == "https"),
                    model_name="Orange Livebox",
                    unique_hint=f"livebox_{host}",
                )
        return None

    attempts = await asyncio.gather(
        _try_one("http", 80),
        _try_one("https", 443),
        return_exceptions=True,
    )
    for res in attempts:
        if isinstance(res, DiscoveredBox):
            return res
    return None


async def _probe_sfr(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe SFR Box XML /api/1.0/?method=system.getInfo over HTTP and HTTPS (NB6 & Box 8)."""

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/api/1.0/?method=system.getInfo"
        try:
            async with session.get(url, timeout=timeout, ssl=False) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
        except Exception:
            return None

        if "<rsp" not in raw or len(raw) > 65536:
            return None

        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            return None

        if root.tag != "rsp" or root.attrib.get("stat") != "ok":
            return None

        sys_el = root.find("system")
        if sys_el is None:
            return None

        product_id = str(sys_el.attrib.get("product_id") or "SFR Box").strip()
        mac = str(sys_el.attrib.get("mac_addr") or f"sfr_{host}").strip()
        model = f"SFR Box ({product_id})" if not product_id.lower().startswith("sfr") else product_id
        return DiscoveredBox(
            operator=OP_SFR,
            host=host,
            port=port,
            use_https=(scheme == "https"),
            model_name=model,
            unique_hint=mac,
        )

    attempts = await asyncio.gather(
        _try_one("http", 80),
        _try_one("https", 443),
        return_exceptions=True,
    )
    for res in attempts:
        if isinstance(res, DiscoveredBox):
            return res
    return None


async def _first_discovered(attempts: list[DiscoveredBox | BaseException | None]) -> DiscoveredBox | None:
    """Return the first DiscoveredBox from parallel scheme attempts."""
    for res in attempts:
        if isinstance(res, DiscoveredBox):
            return res
    return None


async def _probe_huawei_lte(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe Huawei / Brovi HiLink /api/webserver/SesTokInfo endpoint."""

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/api/webserver/SesTokInfo"
        try:
            async with session.get(url, timeout=timeout, ssl=False) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
        except Exception:
            return None

        if "<SesInfo>" in raw or "<TokInfo>" in raw:
            return DiscoveredBox(
                operator=OP_HUAWEI_LTE,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name="Huawei / Brovi 4G/5G",
                unique_hint=f"huawei_{host}",
            )
        return None

    attempts = await asyncio.gather(
        _try_one("http", 80),
        _try_one("https", 443),
        return_exceptions=True,
    )
    return await _first_discovered(attempts)


async def _probe_zte_lte(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe ZTE /goform/goform_get_cmd_process endpoint."""

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/goform/goform_get_cmd_process?cmd=wa_inner_version,network_type&multi_data=1"
        try:
            async with session.get(url, timeout=timeout, ssl=False) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
                data = json.loads(raw)
        except Exception:
            return None

        if isinstance(data, dict) and ("wa_inner_version" in data or "network_type" in data):
            ver = str(data.get("wa_inner_version") or "").strip()
            return DiscoveredBox(
                operator=OP_ZTE_LTE,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name=f"ZTE 4G/5G ({ver})" if ver else "ZTE 4G/5G",
                unique_hint=f"zte_{host}",
            )
        return None

    attempts = await asyncio.gather(
        _try_one("http", 80),
        _try_one("https", 443),
        return_exceptions=True,
    )
    return await _first_discovered(attempts)


async def _probe_alcatel_tcl(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe Alcatel / TCL LinkHub /jrd/webapi JSON-RPC endpoint."""
    payload = {"id": "1", "jsonrpc": "2.0", "method": "GetSystemStatus", "params": {}}

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/jrd/webapi"
        try:
            async with session.post(url, json=payload, timeout=timeout, ssl=False) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
                data = json.loads(raw)
        except Exception:
            return None

        if isinstance(data, dict) and data.get("jsonrpc") == "2.0" and (
            "result" in data or "error" in data
        ):
            return DiscoveredBox(
                operator=OP_ALCATEL_TCL,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name="Alcatel / TCL LinkHub",
                unique_hint=f"alcatel_{host}",
            )
        return None

    attempts = await asyncio.gather(
        _try_one("http", 80),
        _try_one("https", 443),
        return_exceptions=True,
    )
    return await _first_discovered(attempts)


async def _probe_nokia_fastmile(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe Nokia FastMile / Box 5G CGI endpoints."""

    async def _try_one(scheme: str, port: int, suffix: str) -> DiscoveredBox | None:
        url = f"{scheme}://{host}{suffix}"
        try:
            async with session.get(url, timeout=timeout, ssl=False) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
                data = json.loads(raw)
        except Exception:
            return None

        if isinstance(data, dict) and (
            "nonce" in data or "login" in data or "result" in data or "pub_key" in data
        ):
            return DiscoveredBox(
                operator=OP_NOKIA_FASTMILE,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name="Nokia FastMile 4G/5G",
                unique_hint=f"nokia_{host}",
            )
        return None

    attempts = await asyncio.gather(
        _try_one("http", 80, "/login_app.cgi?chk"),
        _try_one("https", 443, "/login_app.cgi?chk"),
        _try_one("http", 80, "/whw_onboarding_app.cgi?nonce"),
        _try_one("https", 443, "/whw_onboarding_app.cgi?nonce"),
        return_exceptions=True,
    )
    return await _first_discovered(attempts)


async def _probe_teltonika(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe Teltonika RutOS /api/login endpoint."""

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/api/login"
        try:
            async with session.get(url, timeout=timeout, ssl=False) as resp:
                if resp.status not in (200, 400, 405):
                    return None
                raw = await resp.text()
                data = json.loads(raw)
        except Exception:
            return None

        if isinstance(data, dict) and ("success" in data or "errors" in data):
            return DiscoveredBox(
                operator=OP_TELTONIKA,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name="Teltonika RutOS",
                unique_hint=f"teltonika_{host}",
            )
        return None

    attempts = await asyncio.gather(
        _try_one("https", 443),
        _try_one("http", 80),
        return_exceptions=True,
    )
    return await _first_discovered(attempts)


async def _probe_glinet(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe GL.iNet JSON-RPC v4 /rpc endpoint."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "challenge",
        "params": {"username": "root"},
    }

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/rpc"
        try:
            async with session.post(url, json=payload, timeout=timeout, ssl=False) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
                data = json.loads(raw)
        except Exception:
            return None

        result = data.get("result") if isinstance(data, dict) else None
        if isinstance(result, dict) and ("salt" in result or "nonce" in result):
            return DiscoveredBox(
                operator=OP_GLINET,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name="GL.iNet Router",
                unique_hint=f"glinet_{host}",
            )
        return None

    attempts = await asyncio.gather(
        _try_one("https", 443),
        _try_one("http", 80),
        return_exceptions=True,
    )
    return await _first_discovered(attempts)


async def _probe_mikrotik(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe MikroTik RouterOS v7 /rest/system/resource endpoint."""

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/rest/system/resource"
        try:
            async with session.get(url, timeout=timeout, ssl=False) as resp:
                www_auth = str(resp.headers.get("WWW-Authenticate") or "").lower()
                if resp.status == 401 and "routeros" in www_auth:
                    return DiscoveredBox(
                        operator=OP_MIKROTIK,
                        host=host,
                        port=port,
                        use_https=(scheme == "https"),
                        model_name="MikroTik RouterOS",
                        unique_hint=f"mikrotik_{host}",
                    )
                if resp.status != 200:
                    return None
                raw = await resp.text()
                data = json.loads(raw)
        except Exception:
            return None

        if isinstance(data, dict) and ("board-name" in data or "architecture-name" in data):
            board = str(data.get("board-name") or "").strip()
            return DiscoveredBox(
                operator=OP_MIKROTIK,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name=f"MikroTik {board}" if board else "MikroTik RouterOS",
                unique_hint=f"mikrotik_{host}",
            )
        return None

    attempts = await asyncio.gather(
        _try_one("https", 443),
        _try_one("http", 80),
        return_exceptions=True,
    )
    return await _first_discovered(attempts)


async def _probe_tplink_lte(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe TP-Link Archer / Deco LuCI endpoint."""

    async def _try_one(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/cgi-bin/luci/;stok=/login"
        try:
            async with session.get(url, timeout=timeout, ssl=False) as resp:
                if resp.status not in (200, 403):
                    return None
                raw = await resp.text()
        except Exception:
            return None

        lower = raw.lower()
        if "tp-link" in lower or "tplink" in lower:
            return DiscoveredBox(
                operator=OP_TPLINK_LTE,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name="TP-Link 4G/5G",
                unique_hint=f"tplink_{host}",
            )
        return None

    attempts = await asyncio.gather(
        _try_one("http", 80),
        _try_one("https", 443),
        return_exceptions=True,
    )
    return await _first_discovered(attempts)


async def _probe_netgear_lte(
    session: aiohttp.ClientSession, host: str, timeout: aiohttp.ClientTimeout
) -> DiscoveredBox | None:
    """Probe Netgear Nighthawk / Orbi /api/model.json or /currentsetting.htm."""

    async def _try_model_json(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/api/model.json"
        try:
            async with session.get(url, timeout=timeout, ssl=False) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
                data = json.loads(raw)
        except Exception:
            return None

        if isinstance(data, dict) and ("wwan" in data or "general" in data):
            gen = data.get("general") if isinstance(data.get("general"), dict) else {}
            model = str(gen.get("model") or "").strip()
            return DiscoveredBox(
                operator=OP_NETGEAR_LTE,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name=f"Netgear {model}" if model else "Netgear Nighthawk 4G/5G",
                unique_hint=f"netgear_{host}",
            )
        return None

    async def _try_currentsetting(scheme: str, port: int) -> DiscoveredBox | None:
        url = f"{scheme}://{host}/currentsetting.htm"
        try:
            async with session.get(url, timeout=timeout, ssl=False) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.text()
        except Exception:
            return None

        lower = raw.lower()
        if "model=" in lower and "firmware=" in lower:
            return DiscoveredBox(
                operator=OP_NETGEAR_LTE,
                host=host,
                port=port,
                use_https=(scheme == "https"),
                model_name="Netgear 4G/5G",
                unique_hint=f"netgear_{host}",
            )
        return None

    attempts = await asyncio.gather(
        _try_model_json("http", 80),
        _try_model_json("https", 443),
        _try_currentsetting("http", 80),
        _try_currentsetting("https", 443),
        return_exceptions=True,
    )
    return await _first_discovered(attempts)


async def async_discover_isp_box(
    session: aiohttp.ClientSession,
    custom_host: str | None = None,
    timeout_sec: float = 2.5,
) -> list[DiscoveredBox]:
    """Run parallel local probes to auto-detect Fibre/xDSL and 4G/5G routers."""
    candidates: list[str] = []
    if custom_host and custom_host.strip():
        candidates.append(custom_host.strip())
    else:
        candidates.extend(DEFAULT_CANDIDATE_HOSTS)

    client_timeout = aiohttp.ClientTimeout(total=timeout_sec)
    tasks = []
    for host in candidates:
        tasks.append(_probe_freebox(session, host, client_timeout))
        tasks.append(_probe_bbox(session, host, client_timeout))
        tasks.append(_probe_livebox(session, host, client_timeout))
        tasks.append(_probe_sfr(session, host, client_timeout))
        tasks.append(_probe_huawei_lte(session, host, client_timeout))
        tasks.append(_probe_zte_lte(session, host, client_timeout))
        tasks.append(_probe_alcatel_tcl(session, host, client_timeout))
        tasks.append(_probe_nokia_fastmile(session, host, client_timeout))
        tasks.append(_probe_teltonika(session, host, client_timeout))
        tasks.append(_probe_glinet(session, host, client_timeout))
        tasks.append(_probe_mikrotik(session, host, client_timeout))
        tasks.append(_probe_tplink_lte(session, host, client_timeout))
        tasks.append(_probe_netgear_lte(session, host, client_timeout))

    results = await asyncio.gather(*tasks, return_exceptions=True)

    discovered: list[DiscoveredBox] = []
    seen_keys: set[str] = set()

    # Prefer named hosts (mafreebox.freebox.fr, mabbox.bytel.fr) as they are probed first
    for res in results:
        if not isinstance(res, DiscoveredBox):
            continue
        dedup_key = f"{res.operator}:{res.unique_hint}"
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        discovered.append(res)

    return discovered
