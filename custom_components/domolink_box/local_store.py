"""Persistent per-entry store for known LAN MACs, unacknowledged alerts, and aliases."""
from __future__ import annotations

from typing import Any

from .const import DOMAIN


class DomoLinkBoxLocalStore:
    """Manage known devices, unacknowledged new devices, and custom aliases/tags."""

    def __init__(self, hass: Any, entry_id: str) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._store: Any = None
        self._loaded = False
        self.data: dict[str, Any] = {
            "seeded": False,
            "known_macs": [],
            "unacknowledged_macs": [],
            "aliases": {},
        }
        try:
            from homeassistant.helpers.storage import Store

            self._store = Store(hass, 1, f"{DOMAIN}.{entry_id}")
        except Exception:
            self._store = None

    async def async_load(self) -> None:
        """Load persisted store data once."""
        if self._loaded:
            return
        self._loaded = True
        if self._store is None:
            return
        loaded = await self._store.async_load()
        if isinstance(loaded, dict):
            self.data["seeded"] = bool(loaded.get("seeded", False))
            self.data["known_macs"] = [str(m).upper() for m in (loaded.get("known_macs") or [])]
            self.data["unacknowledged_macs"] = [
                str(m).upper() for m in (loaded.get("unacknowledged_macs") or [])
            ]
            aliases = loaded.get("aliases")
            if isinstance(aliases, dict):
                self.data["aliases"] = {
                    str(k).upper(): dict(v)
                    for k, v in aliases.items()
                    if isinstance(v, dict)
                }

    async def async_save(self) -> None:
        """Persist store data."""
        if self._store is not None:
            await self._store.async_save(self.data)

    async def async_process_hosts(self, macs: list[str]) -> list[str]:
        """Seed initial MACs silently; return newly discovered unknown MACs thereafter."""
        await self.async_load()
        known = set(self.data["known_macs"])
        unack = set(self.data["unacknowledged_macs"])
        clean_macs = [m.strip().upper() for m in macs if m and m.strip()]

        if not self.data["seeded"]:
            known.update(clean_macs)
            self.data["seeded"] = True
            self.data["known_macs"] = sorted(known)
            await self.async_save()
            return []

        newly_detected: list[str] = []
        for mac in clean_macs:
            if mac not in known and mac not in unack:
                unack.add(mac)
                newly_detected.append(mac)

        if newly_detected:
            self.data["unacknowledged_macs"] = sorted(unack)
            await self.async_save()

        return newly_detected

    async def async_acknowledge(self, mac: str) -> None:
        """Acknowledge one MAC (or 'ALL') as known."""
        await self.async_load()
        known = set(self.data["known_macs"])
        unack = set(self.data["unacknowledged_macs"])
        target = mac.strip().upper()

        if target == "ALL":
            known.update(unack)
            unack.clear()
        else:
            unack.discard(target)
            known.add(target)

        self.data["known_macs"] = sorted(known)
        self.data["unacknowledged_macs"] = sorted(unack)
        await self.async_save()

    async def async_set_alias(self, mac: str, name: str, tag: str) -> None:
        """Persist custom display name and tag for a MAC address."""
        await self.async_load()
        mac_up = mac.strip().upper()
        aliases = self.data.setdefault("aliases", {})
        clean_name = name.strip()
        clean_tag = tag.strip().lower()
        if not clean_name and not clean_tag:
            aliases.pop(mac_up, None)
        else:
            aliases[mac_up] = {"name": clean_name, "tag": clean_tag}
        await self.async_save()

    def get_alias(self, mac: str) -> dict[str, str] | None:
        """Return custom alias/tag dict for a MAC if set."""
        return self.data.get("aliases", {}).get(mac.strip().upper())

    def is_unacknowledged(self, mac: str) -> bool:
        """Return True if MAC is currently flagged as new/unacknowledged."""
        return mac.strip().upper() in self.data.get("unacknowledged_macs", [])
