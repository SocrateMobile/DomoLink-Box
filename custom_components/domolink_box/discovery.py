"""Automatic LAN ISP router discovery engine for DomoLink Box."""
from __future__ import annotations

import asyncio
import json
import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

import aiohttp

from .const import OP_BBOX, OP_FREEBOX, OP_LIVEBOX, OP_SFR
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


async def async_discover_isp_box(
    session: aiohttp.ClientSession,
    custom_host: str | None = None,
    timeout_sec: float = 2.5,
) -> list[DiscoveredBox]:
    """Run parallel local probes to auto-detect Freebox, Livebox, Bbox, or SFR Box."""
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
