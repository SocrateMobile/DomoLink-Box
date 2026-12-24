"""Firmware update detection for DomoLink Box (100% local + optional ISP check)."""
from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

import aiohttp

from .const import OP_FREEBOX
from .models import BoxSnapshot

_LOGGER = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 6 * 3600  # 6 hours
_FREEBOX_RSS_URL = "https://dev.freebox.fr/blog/?feed=rss2"

_VER_NUM_RE = re.compile(r"\d+")
_SEMVER_RE = re.compile(r"\b(\d+\.\d+(?:\.\d+){0,2})\b")
_RSS_ITEM_RE = re.compile(r"<item\b[^>]*>(.*?)</item>", re.IGNORECASE | re.DOTALL)
_RSS_TITLE_RE = re.compile(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", re.IGNORECASE | re.DOTALL)
_RSS_LINK_RE = re.compile(r"<link>(.*?)</link>", re.IGNORECASE | re.DOTALL)


def _version_tuple(version: str | None) -> tuple[int, ...]:
    """Extract numeric components from a firmware version string."""
    if not version:
        return ()
    cleaned = str(version).strip()
    if not cleaned or cleaned.lower() in ("unknown", "none", "n/a", "—", "-"):
        return ()
    nums = _VER_NUM_RE.findall(cleaned)
    if not nums:
        return ()
    return tuple(int(n) for n in nums)


def is_newer_version(current: str | None, candidate: str | None) -> bool:
    """Return True if candidate version is strictly newer than current."""
    cur_t = _version_tuple(current)
    cand_t = _version_tuple(candidate)
    if not cur_t or not cand_t:
        return False
    # Pad shorter tuple with zeros for fair comparison (e.g. 4.9 vs 4.9.1)
    max_len = max(len(cur_t), len(cand_t))
    cur_pad = cur_t + (0,) * (max_len - len(cur_t))
    cand_pad = cand_t + (0,) * (max_len - len(cand_t))
    return cand_pad > cur_pad


def apply_local_peer_firmware_checks(snap: BoxSnapshot) -> None:
    """Detect outdated repeaters or TV players locally by comparing identical models."""
    # Group repeaters by normalized model name
    rep_groups: dict[str, list[Any]] = {}
    for rep in snap.repeaters:
        if not rep.firmware_version or not _version_tuple(rep.firmware_version):
            continue
        key = re.sub(r"\s+", " ", (rep.model or "repeater").strip().lower())
        rep_groups.setdefault(key, []).append(rep)

    for group in rep_groups.values():
        if len(group) < 2:
            continue
        best_ver = max(
            (r.firmware_version for r in group if r.firmware_version),
            key=lambda v: _version_tuple(v),
        )
        for rep in group:
            if is_newer_version(rep.firmware_version, best_ver):
                rep.firmware_update_available = True
                if not rep.latest_firmware_version or is_newer_version(
                    rep.latest_firmware_version, best_ver
                ):
                    rep.latest_firmware_version = best_ver

    # Group TV players by normalized model name
    pl_groups: dict[str, list[Any]] = {}
    for pl in snap.players:
        if not pl.firmware_version or not _version_tuple(pl.firmware_version):
            continue
        key = re.sub(r"\s+", " ", (pl.model or "player").strip().lower())
        pl_groups.setdefault(key, []).append(pl)

    for group in pl_groups.values():
        if len(group) < 2:
            continue
        best_ver = max(
            (p.firmware_version for p in group if p.firmware_version),
            key=lambda v: _version_tuple(v),
        )
        for pl in group:
            if is_newer_version(pl.firmware_version, best_ver):
                pl.firmware_update_available = True
                if not pl.latest_firmware_version or is_newer_version(
                    pl.latest_firmware_version, best_ver
                ):
                    pl.latest_firmware_version = best_ver


def _is_safe_http_url(url: str | None) -> bool:
    """Validate that a release URL uses https:// or http://."""
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
        return parsed.scheme in ("https", "http") and bool(parsed.netloc)
    except ValueError:
        return False


def parse_freebox_rss_versions(xml_text: str) -> dict[str, tuple[str, str | None]]:
    """Parse latest Freebox Server / Repeater / Player versions from dev.freebox.fr RSS."""
    found: dict[str, tuple[str, str | None]] = {}
    for match in _RSS_ITEM_RE.finditer(xml_text):
        block = match.group(1)
        t_m = _RSS_TITLE_RE.search(block)
        if not t_m:
            continue
        title = re.sub(r"\s+", " ", t_m.group(1)).strip()
        l_m = _RSS_LINK_RE.search(block)
        link = l_m.group(1).strip() if l_m else None
        if link and not _is_safe_http_url(link):
            link = None

        low = title.lower()
        ver_m = _SEMVER_RE.search(title)
        if not ver_m:
            continue
        ver = ver_m.group(1)

        # Freebox Server OS (e.g. "Mise à jour du Freebox Server 4.9.12")
        if ("freebox server" in low or "freebox os" in low) and "server" not in found:
            found["server"] = (ver, link)
        elif ("répéteur" in low or "repeteur" in low) and "repeater" not in found:
            found["repeater"] = (ver, link)
        elif "freebox player" in low and "player" not in found:
            found["player"] = (ver, link)

        if len(found) >= 3:
            break
    return found


async def async_check_optional_operator_firmware(
    session: aiohttp.ClientSession,
    snap: BoxSnapshot,
    cache: dict[str, Any],
) -> None:
    """Optionally check official ISP release feeds (opt-in only, 6h cache)."""
    op = str(snap.device.operator or "").lower()
    if op != OP_FREEBOX:
        return

    now = time.monotonic()
    cached_at = float(cache.get("fetched_at") or 0.0)
    versions: dict[str, tuple[str, str | None]] = cache.get("versions") or {}

    if not versions or (now - cached_at) >= _CACHE_TTL_SECONDS:
        try:
            async with session.get(
                _FREEBOX_RSS_URL,
                timeout=aiohttp.ClientTimeout(total=6),
            ) as resp:
                if resp.status == 200:
                    text = await resp.text()
                    parsed = parse_freebox_rss_versions(text)
                    if parsed:
                        versions = parsed
                        cache["versions"] = parsed
                        cache["fetched_at"] = now
        except Exception as err:
            _LOGGER.debug("Optional Freebox firmware feed check skipped: %s", err)
            # Avoid hammering on transient offline/DNS failure: retry in 30 min
            cache["fetched_at"] = now - _CACHE_TTL_SECONDS + 1800
            return

    if "server" in versions:
        latest_srv, url_srv = versions["server"]
        if is_newer_version(snap.device.firmware_version, latest_srv):
            snap.device.firmware_update_available = True
            snap.device.latest_firmware_version = latest_srv
            snap.device.firmware_release_url = url_srv

    if "repeater" in versions:
        latest_rep, _ = versions["repeater"]
        for rep in snap.repeaters:
            if is_newer_version(rep.firmware_version, latest_rep):
                rep.firmware_update_available = True
                if not rep.latest_firmware_version or is_newer_version(
                    rep.latest_firmware_version, latest_rep
                ):
                    rep.latest_firmware_version = latest_rep

    if "player" in versions:
        latest_pl, _ = versions["player"]
        for pl in snap.players:
            if is_newer_version(pl.firmware_version, latest_pl):
                pl.firmware_update_available = True
                if not pl.latest_firmware_version or is_newer_version(
                    pl.latest_firmware_version, latest_pl
                ):
                    pl.latest_firmware_version = latest_pl


def detect_integration_update(
    hass: Any,
    installed_version: str,
) -> dict[str, Any] | None:
    """Read local HA update.* entities (e.g. HACS) for DomoLink Box without network I/O."""
    states = getattr(hass, "states", None)
    if states is None or not hasattr(states, "async_all"):
        return None
    try:
        update_states = states.async_all("update")
    except Exception:
        return None

    for st in update_states:
        eid = str(getattr(st, "entity_id", "") or "").lower()
        attrs = getattr(st, "attributes", None) or {}
        title = str(attrs.get("title") or attrs.get("friendly_name") or "").lower()
        if "domolink_box" not in eid and "domolink-box" not in eid and "domolink box" not in title:
            continue
        # Skip our own firmware update entities (they represent router/repeater firmware, not the integration)
        if attrs.get("domolink_box_firmware_entity"):
            continue
        latest = str(attrs.get("latest_version") or "").lstrip("vV").strip()
        inst = str(attrs.get("installed_version") or installed_version).lstrip("vV").strip()
        release_url = attrs.get("release_url")
        if release_url and not _is_safe_http_url(str(release_url)):
            release_url = None
        state_val = str(getattr(st, "state", "") or "").lower()
        available = state_val == "on" or is_newer_version(inst, latest)
        if available and latest:
            return {
                "available": True,
                "installed_version": inst or installed_version,
                "latest_version": latest,
                "release_url": str(release_url) if release_url else None,
                "entity_id": getattr(st, "entity_id", None),
            }
    return None
