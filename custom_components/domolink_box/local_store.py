"""Persistent per-entry store for known LAN MACs, alerts, aliases, uptime, and profiles."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from .const import DOMAIN

MAX_WAN_BUCKETS = 720
MAX_WAN_EVENTS = 100
MAX_SPEEDTEST_HISTORY = 120
MAX_HOST_PRESENCE = 250
PRESENCE_HOURS = 24


def _current_hour_iso() -> str:
    """Return current UTC timestamp truncated to the hour in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0).isoformat()


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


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
            "wan_buckets": [],
            "wan_events": [],
            "speedtest_history": [],
            "host_presence": {},
            "family_profiles": {},
            "hw_schedules": {},
            "shield_snapshot": {"locked": False, "rule_ids": [], "reason": "", "until": None},
            "freebox_guest_key_ids": [],
            "host_last_ip": {},
            "alert_settings": {
                "notify_service": "",
                "alert_new_device": False,
                "alert_wan_outage": False,
                "alert_overheat": False,
                "overheat_temp_c": 75.0,
                "alert_missed_call": False,
                "wan_watchdog_enabled": False,
                "wan_watchdog_minutes": 5,
            },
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
            raw_gk = loaded.get("freebox_guest_key_ids")
            if isinstance(raw_gk, list):
                gk_ids: list[int] = []
                for x in raw_gk:
                    try:
                        gk_ids.append(int(x))
                    except (TypeError, ValueError):
                        continue
                self.data["freebox_guest_key_ids"] = sorted(set(gk_ids))
            aliases = loaded.get("aliases")
            if isinstance(aliases, dict):
                self.data["aliases"] = {
                    str(k).upper(): dict(v)
                    for k, v in aliases.items()
                    if isinstance(v, dict)
                }
            wan_buckets = loaded.get("wan_buckets")
            if isinstance(wan_buckets, list):
                self.data["wan_buckets"] = [
                    dict(b) for b in wan_buckets if isinstance(b, dict)
                ][-MAX_WAN_BUCKETS:]
            wan_events = loaded.get("wan_events")
            if isinstance(wan_events, list):
                self.data["wan_events"] = [
                    dict(e) for e in wan_events if isinstance(e, dict)
                ][-MAX_WAN_EVENTS:]
            st_history = loaded.get("speedtest_history")
            if isinstance(st_history, list):
                self.data["speedtest_history"] = [
                    dict(r) for r in st_history if isinstance(r, dict)
                ][-MAX_SPEEDTEST_HISTORY:]
            presence = loaded.get("host_presence")
            if isinstance(presence, dict):
                self.data["host_presence"] = {
                    str(k).upper(): dict(v)
                    for k, v in presence.items()
                    if isinstance(v, dict)
                }
            profiles = loaded.get("family_profiles")
            if isinstance(profiles, dict):
                self.data["family_profiles"] = {
                    str(k): dict(v)
                    for k, v in profiles.items()
                    if isinstance(v, dict)
                }
            hw_scheds = loaded.get("hw_schedules")
            if isinstance(hw_scheds, dict):
                self.data["hw_schedules"] = {
                    str(k): dict(v)
                    for k, v in hw_scheds.items()
                    if isinstance(v, dict)
                }
            shield_snap = loaded.get("shield_snapshot")
            if isinstance(shield_snap, dict):
                self.data["shield_snapshot"] = {
                    "locked": bool(shield_snap.get("locked", False)),
                    "rule_ids": [str(x) for x in (shield_snap.get("rule_ids") or [])],
                    "reason": str(shield_snap.get("reason") or ""),
                    "until": shield_snap.get("until"),
                }
            last_ips = loaded.get("host_last_ip")
            if isinstance(last_ips, dict):
                self.data["host_last_ip"] = {
                    str(k).upper(): str(v) for k, v in last_ips.items() if v
                }
            alerts = loaded.get("alert_settings")
            if isinstance(alerts, dict):
                self.data["alert_settings"].update(alerts)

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
        clean_tag = tag.strip()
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

    async def async_record_wan_sample(
        self,
        connected: bool,
        hour_iso: str | None = None,
        save_now: bool = False,
    ) -> None:
        """Record a WAN connectivity sample in the hourly bucket store (max 720 buckets)."""
        await self.async_load()
        target_hour = hour_iso or _current_hour_iso()
        buckets: list[dict[str, Any]] = self.data.setdefault("wan_buckets", [])
        new_bucket_created = False
        matched: dict[str, Any] | None = None
        if buckets and buckets[-1].get("hour_iso") == target_hour:
            matched = buckets[-1]
        else:
            for b in buckets:
                if b.get("hour_iso") == target_hour:
                    matched = b
                    break

        if matched is not None:
            matched["total_samples"] = int(matched.get("total_samples", 0)) + 1
            if connected:
                matched["ok_samples"] = int(matched.get("ok_samples", 0)) + 1
        else:
            buckets.append(
                {
                    "hour_iso": target_hour,
                    "ok_samples": 1 if connected else 0,
                    "total_samples": 1,
                }
            )
            new_bucket_created = True
            if len(buckets) > MAX_WAN_BUCKETS:
                self.data["wan_buckets"] = buckets[-MAX_WAN_BUCKETS:]

        if save_now or new_bucket_created:
            await self.async_save()

    async def async_append_wan_event(self, event: dict[str, Any]) -> None:
        """Append a WAN lifecycle/outage event (capped at 100 entries)."""
        await self.async_load()
        events: list[dict[str, Any]] = self.data.setdefault("wan_events", [])
        events.append(dict(event))
        if len(events) > MAX_WAN_EVENTS:
            self.data["wan_events"] = events[-MAX_WAN_EVENTS:]
        await self.async_save()

    def get_wan_uptime_summary(self) -> dict[str, Any]:
        """Compute 24h / 7d / 30d WAN uptime percentages, last 48h buckets, and recent events."""
        buckets: list[dict[str, Any]] = self.data.get("wan_buckets", [])
        events: list[dict[str, Any]] = self.data.get("wan_events", [])
        now = datetime.now(timezone.utc)

        def _calc_pct(hours: int) -> float | None:
            cutoff = now - timedelta(hours=hours)
            ok_sum = 0
            total_sum = 0
            for b in buckets:
                dt = _parse_iso(b.get("hour_iso"))
                if dt is not None and dt < cutoff:
                    continue
                ok_sum += int(b.get("ok_samples", 0))
                total_sum += int(b.get("total_samples", 0))
            if total_sum <= 0:
                return None
            return round((ok_sum / total_sum) * 100.0, 2)

        return {
            "pct_24h": _calc_pct(24),
            "pct_7d": _calc_pct(24 * 7),
            "pct_30d": _calc_pct(24 * 30),
            "buckets_48h": [dict(b) for b in buckets[-48:]],
            "recent_events": [dict(e) for e in events[-20:]],
        }

    async def async_append_speedtest(self, result_dict: dict[str, Any]) -> None:
        """Persist a speedtest result (capped at 120 entries)."""
        await self.async_load()
        history: list[dict[str, Any]] = self.data.setdefault("speedtest_history", [])
        history.append(dict(result_dict))
        if len(history) > MAX_SPEEDTEST_HISTORY:
            self.data["speedtest_history"] = history[-MAX_SPEEDTEST_HISTORY:]
        await self.async_save()

    def get_speedtest_history(self) -> list[dict[str, Any]]:
        """Return persisted speedtest history list."""
        return [dict(r) for r in self.data.get("speedtest_history", [])]

    async def async_update_presence(
        self, active_macs: list[str], hour_iso: str | None = None
    ) -> None:
        """Update 24h hourly presence slots and last_seen_iso for active MACs (capped at 250)."""
        await self.async_load()
        target_hour = hour_iso or _current_hour_iso()
        now_iso = datetime.now(timezone.utc).isoformat()
        presence: dict[str, dict[str, Any]] = self.data.setdefault("host_presence", {})
        dirty = False

        now_dt = _parse_iso(target_hour) or datetime.now(timezone.utc).replace(
            minute=0, second=0, microsecond=0
        )
        cutoff = now_dt - timedelta(hours=PRESENCE_HOURS - 1)

        for raw_mac in active_macs:
            mac = str(raw_mac).strip().upper()
            if not mac:
                continue
            entry = presence.get(mac)
            if entry is None:
                entry = {"last_seen_iso": now_iso, "slots": {}}
                presence[mac] = entry
                dirty = True
            else:
                entry["last_seen_iso"] = now_iso

            slots = entry.setdefault("slots", {})
            if not isinstance(slots, dict):
                slots = {}
                entry["slots"] = slots
            if target_hour not in slots:
                slots[target_hour] = 1
                dirty = True

            # Prune slots older than 24 hours
            stale = [
                k for k in slots
                if (_parse_iso(k) is not None and _parse_iso(k) < cutoff)  # type: ignore[operator]
            ]
            if stale:
                for k in stale:
                    slots.pop(k, None)
                dirty = True

        if len(presence) > MAX_HOST_PRESENCE:
            # Evict oldest-seen MACs beyond cap
            ordered = sorted(
                presence.items(),
                key=lambda item: str(item[1].get("last_seen_iso") or ""),
            )
            for mac_to_drop, _ in ordered[: len(presence) - MAX_HOST_PRESENCE]:
                presence.pop(mac_to_drop, None)
            dirty = True

        if dirty:
            await self.async_save()

    def get_host_presence(self, mac: str) -> dict[str, Any] | None:
        """Return last_seen_iso and 24-slot hourly presence list for a MAC."""
        entry = self.data.get("host_presence", {}).get(mac.strip().upper())
        if not isinstance(entry, dict):
            return None
        slots = entry.get("slots")
        if not isinstance(slots, dict):
            slots = {}
        now_hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        presence_24h: list[int] = []
        for offset in range(PRESENCE_HOURS - 1, -1, -1):
            h_iso = (now_hour - timedelta(hours=offset)).isoformat()
            presence_24h.append(1 if slots.get(h_iso) else 0)
        return {
            "last_seen_iso": entry.get("last_seen_iso"),
            "presence_24h": presence_24h,
        }

    async def async_save_family_profile(self, profile: dict[str, Any]) -> dict[str, Any]:
        """Create or update a family/parental control profile."""
        await self.async_load()
        profiles: dict[str, dict[str, Any]] = self.data.setdefault("family_profiles", {})
        profile_id = str(profile.get("id") or "").strip() or uuid.uuid4().hex[:8]
        clean_macs = [
            str(m).strip().upper()
            for m in (profile.get("macs") or [])
            if str(m).strip()
        ]
        normalized = {
            "id": profile_id,
            "name": str(profile.get("name") or "Profil").strip() or "Profil",
            "icon": str(profile.get("icon") or "👨‍👩‍👧‍👦"),
            "macs": list(dict.fromkeys(clean_macs)),
            "blocked": bool(profile.get("blocked", False)),
            "schedule_enabled": bool(profile.get("schedule_enabled", False)),
            "off_time": str(profile.get("off_time") or "22:00"),
            "on_time": str(profile.get("on_time") or "07:00"),
            "weekend_off_time": str(profile.get("weekend_off_time") or ""),
            "weekend_on_time": str(profile.get("weekend_on_time") or ""),
            "pause_until_iso": profile.get("pause_until_iso"),
        }
        profiles[profile_id] = normalized
        await self.async_save()
        return dict(normalized)

    async def async_set_family_profile_pause(
        self, profile_id: str, pause_until_iso: str | None, blocked: bool
    ) -> dict[str, Any] | None:
        """Set or clear a temporary pause window on a family profile."""
        await self.async_load()
        prof = self.data.get("family_profiles", {}).get(str(profile_id).strip())
        if not isinstance(prof, dict):
            return None
        prof["pause_until_iso"] = pause_until_iso
        prof["blocked"] = bool(blocked)
        await self.async_save()
        return dict(prof)

    async def async_reset_outages(self) -> None:
        """Clear recorded WAN outage events and uptime buckets."""
        await self.async_load()
        self.data["wan_events"] = []
        self.data["wan_buckets"] = []
        await self.async_save()

    async def async_forget_known_hosts(self) -> None:
        """Reset known/unacknowledged MAC lists so the next poll re-seeds cleanly."""
        await self.async_load()
        self.data["seeded"] = False
        self.data["known_macs"] = []
        self.data["unacknowledged_macs"] = []
        self.data["host_last_ip"] = {}
        await self.async_save()

    def get_outage_stats(self) -> dict[str, Any]:
        """Compute outage counts today/total and last outage metadata."""
        events = self.data.get("wan_events") or []
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        outages_total = 0
        outages_today = 0
        last_outage_ts: str | None = None
        last_outage_duration_s: int | None = None
        for ev in events:
            if not isinstance(ev, dict):
                continue
            et = ev.get("event_type")
            ts = str(ev.get("ts_iso") or "")
            if et == "outage_start":
                outages_total += 1
                if ts.startswith(today_str):
                    outages_today += 1
                last_outage_ts = ts or last_outage_ts
            elif et == "outage_end" and ev.get("duration_s") is not None:
                last_outage_duration_s = int(ev["duration_s"])
        return {
            "outages_today": outages_today,
            "outages_total": outages_total,
            "last_outage_ts": last_outage_ts,
            "last_outage_duration_s": last_outage_duration_s,
        }

    def get_alert_settings(self) -> dict[str, Any]:
        """Return persisted alert & WAN watchdog settings."""
        base = {
            "notify_service": "",
            "alert_new_device": False,
            "alert_wan_outage": False,
            "alert_overheat": False,
            "overheat_temp_c": 75.0,
            "alert_missed_call": False,
            "wan_watchdog_enabled": False,
            "wan_watchdog_minutes": 5,
        }
        cur = self.data.get("alert_settings")
        if isinstance(cur, dict):
            base.update(cur)
        return base

    async def async_save_alert_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Persist alert notification and WAN watchdog settings."""
        await self.async_load()
        cur = self.get_alert_settings()
        for key in (
            "notify_service",
            "alert_new_device",
            "alert_wan_outage",
            "alert_overheat",
            "alert_missed_call",
            "wan_watchdog_enabled",
        ):
            if key in settings:
                cur[key] = str(settings[key]).strip() if key == "notify_service" else bool(settings[key])
        if "overheat_temp_c" in settings:
            try:
                cur["overheat_temp_c"] = max(45.0, min(110.0, float(settings["overheat_temp_c"])))
            except (TypeError, ValueError):
                pass
        if "wan_watchdog_minutes" in settings:
            try:
                cur["wan_watchdog_minutes"] = max(2, min(60, int(settings["wan_watchdog_minutes"])))
            except (TypeError, ValueError):
                pass
        self.data["alert_settings"] = cur
        await self.async_save()
        return dict(cur)

    async def async_track_host_ips(self, host_ips: dict[str, str]) -> dict[str, str]:
        """Track last known IPv4 per MAC and return {mac: previous_ip} for changed IPs."""
        await self.async_load()
        stored: dict[str, str] = self.data.setdefault("host_last_ip", {})
        changed: dict[str, str] = {}
        dirty = False
        for mac, ip in host_ips.items():
            if not mac or not ip:
                continue
            mac_u = mac.strip().upper()
            ip_s = ip.strip()
            prev = stored.get(mac_u)
            if prev and prev != ip_s:
                changed[mac_u] = prev
                stored[mac_u] = ip_s
                dirty = True
            elif not prev:
                stored[mac_u] = ip_s
                dirty = True
        if dirty:
            await self.async_save()
        return changed

    async def async_delete_family_profile(self, profile_id: str) -> bool:
        """Delete a family profile by ID."""
        await self.async_load()
        profiles: dict[str, dict[str, Any]] = self.data.setdefault("family_profiles", {})
        existed = profiles.pop(str(profile_id).strip(), None) is not None
        if existed:
            await self.async_save()
        return existed

    def get_family_profiles(self) -> list[dict[str, Any]]:
        """Return all persisted family profiles."""
        return [dict(p) for p in self.data.get("family_profiles", {}).values()]

    def get_hw_schedules(self) -> list[dict[str, Any]]:
        """Return all persisted Wi-Fi and physical port (RJ45/SFP) schedule rules."""
        return [dict(s) for s in self.data.get("hw_schedules", {}).values()]

    async def async_save_hw_schedule(self, rule: dict[str, Any]) -> dict[str, Any]:
        """Create or update a multi-target, multi-slot Wi-Fi / RJ45 / SFP+ schedule rule."""
        await self.async_load()
        schedules: dict[str, dict[str, Any]] = self.data.setdefault("hw_schedules", {})
        sid = str(rule.get("id") or "").strip() or uuid.uuid4().hex[:8]
        valid_days = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

        # Normalize targets list (multi-select: all, wifi_all, wifi_primary, wifi_guest, rj_all, sfp_all, port:<id>)
        raw_targets = rule.get("targets")
        targets: list[str] = []
        if isinstance(raw_targets, list) and raw_targets:
            for t in raw_targets:
                ts = str(t or "").strip()
                if ts and ts not in targets:
                    targets.append(ts)
        else:
            tt = str(rule.get("target_type") or "wifi_primary").strip().lower()
            if tt == "port" and rule.get("port_id"):
                targets.append(f"port:{str(rule['port_id']).strip()}")
            elif tt in ("all", "wifi_all", "wifi_primary", "wifi_guest", "rj_all", "sfp_all"):
                targets.append(tt)
            else:
                targets.append("wifi_primary")

        schedule_mode = str(rule.get("schedule_mode") or "single_weekly").strip().lower()
        if schedule_mode not in ("single_weekly", "weekday_weekend", "daily_weekly"):
            schedule_mode = "single_weekly"

        # Normalize day_slots: { "mon": [{"off": "23:00", "on": "07:00"}, ...], ... }
        raw_day_slots = rule.get("day_slots")
        day_slots: dict[str, list[dict[str, str]]] = {}
        if isinstance(raw_day_slots, dict) and raw_day_slots:
            for d in valid_days:
                slots_in = raw_day_slots.get(d) or []
                clean_slots: list[dict[str, str]] = []
                if isinstance(slots_in, list):
                    for sl in slots_in:
                        if not isinstance(sl, dict):
                            continue
                        off_v = str(sl.get("off") or sl.get("off_time") or "").strip()
                        on_v = str(sl.get("on") or sl.get("on_time") or "").strip()
                        if off_v and on_v and off_v != on_v:
                            clean_slots.append({"off": off_v, "on": on_v})
                day_slots[d] = clean_slots
        else:
            raw_days = rule.get("days")
            days = (
                [str(d).strip().lower() for d in raw_days if str(d).strip().lower() in valid_days]
                if isinstance(raw_days, list) and raw_days
                else list(valid_days)
            )
            off_v = str(rule.get("off_time") or "23:00").strip()
            on_v = str(rule.get("on_time") or "07:00").strip()
            for d in valid_days:
                day_slots[d] = [{"off": off_v, "on": on_v}] if d in days else []

        target_labels = rule.get("target_labels")
        clean_labels = (
            [str(x).strip() for x in target_labels if str(x).strip()]
            if isinstance(target_labels, list)
            else []
        )

        normalized = {
            "id": sid,
            "name": str(rule.get("name") or "Planning horaire").strip() or "Planning horaire",
            "schedule_mode": schedule_mode,
            "targets": targets,
            "target_labels": clean_labels,
            "target_type": targets[0] if len(targets) == 1 and not targets[0].startswith("port:") else ("port" if len(targets) == 1 else "multi"),
            "port_id": targets[0][5:] if len(targets) == 1 and targets[0].startswith("port:") else str(rule.get("port_id") or ""),
            "port_label": str(rule.get("port_label") or "").strip(),
            "day_slots": day_slots,
            "days": [d for d in valid_days if day_slots.get(d)],
            "off_time": str(rule.get("off_time") or (next((s["off"] for d in valid_days for s in day_slots.get(d, [])), "23:00"))),
            "on_time": str(rule.get("on_time") or (next((s["on"] for d in valid_days for s in day_slots.get(d, [])), "07:00"))),
            "enabled": bool(rule.get("enabled", True)),
        }
        schedules[sid] = normalized
        await self.async_save()
        return dict(normalized)

    async def async_delete_hw_schedule(self, schedule_id: str) -> bool:
        """Delete a Wi-Fi or physical port schedule rule by ID."""
        await self.async_load()
        schedules: dict[str, dict[str, Any]] = self.data.setdefault("hw_schedules", {})
        existed = schedules.pop(str(schedule_id).strip(), None) is not None
        if existed:
            await self.async_save()
        return existed

    def get_shield_snapshot(self) -> dict[str, Any]:
        """Return persisted shield lockdown state and disabled NAT rule IDs."""
        snap = self.data.get("shield_snapshot")
        if not isinstance(snap, dict):
            return {"locked": False, "rule_ids": [], "reason": "", "until": None}
        return {
            "locked": bool(snap.get("locked", False)),
            "rule_ids": list(snap.get("rule_ids") or []),
            "reason": str(snap.get("reason") or ""),
            "until": snap.get("until"),
        }

    async def async_set_shield_snapshot(self, snapshot: dict[str, Any]) -> None:
        """Persist shield lockdown state."""
        await self.async_load()
        self.data["shield_snapshot"] = {
            "locked": bool(snapshot.get("locked", False)),
            "rule_ids": [str(x) for x in (snapshot.get("rule_ids") or [])],
            "reason": str(snapshot.get("reason") or ""),
            "until": snapshot.get("until"),
        }
        await self.async_save()

    def get_freebox_guest_key_ids(self) -> list[int]:
        """Return persisted DomoLink-created Freebox guest Wi-Fi key IDs."""
        raw = self.data.get("freebox_guest_key_ids")
        if not isinstance(raw, list):
            return []
        result: list[int] = []
        for x in raw:
            try:
                result.append(int(x))
            except (TypeError, ValueError):
                continue
        return sorted(set(result))

    async def async_set_freebox_guest_key_ids(self, key_ids: list[int] | set[int]) -> None:
        """Persist DomoLink-created Freebox guest Wi-Fi key IDs across restarts."""
        await self.async_load()
        clean: list[int] = []
        for x in key_ids or ():
            try:
                clean.append(int(x))
            except (TypeError, ValueError):
                continue
        self.data["freebox_guest_key_ids"] = sorted(set(clean))
        await self.async_save()
