"""Sensor platform for DomoLink Box (strictly zero PII in state attributes)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfDataRate,
    UnitOfTemperature,
)

try:
    from homeassistant.const import UnitOfInformation
    _UNIT_GB = UnitOfInformation.GIGABYTES
except ImportError:  # pragma: no cover - test stub fallback
    _UNIT_GB = "GB"
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkBoxCoordinator
from .models import BoxSnapshot, WifiRepeater


@dataclass(frozen=True, kw_only=True)
class DomoLinkBoxSensorDescription(SensorEntityDescription):
    """Describe a DomoLink Box sensor."""

    value_fn: Callable[[BoxSnapshot], Any]
    exists_fn: Callable[[BoxSnapshot], bool] = lambda _: True
    attrs_fn: Callable[[BoxSnapshot], dict[str, Any]] | None = None


_LAST_BOOT_CACHE: dict[str, datetime] = {}


def _uptime_timestamp(snap: BoxSnapshot) -> datetime | None:
    if snap.device.uptime_seconds <= 0:
        return None
    boot_dt = datetime.now(timezone.utc) - timedelta(seconds=snap.device.uptime_seconds)
    boot_min = boot_dt.replace(second=0, microsecond=0)
    cache_key = snap.device.serial_or_uid or snap.device.model_name
    prev = _LAST_BOOT_CACHE.get(cache_key)
    # Keep previous rounded boot timestamp if drift is < 2 minutes (prevents 1-min oscillation)
    if prev is not None and abs((boot_dt - prev).total_seconds()) < 120.0:
        return prev
    _LAST_BOOT_CACHE[cache_key] = boot_min
    return boot_min


SENSOR_DESCRIPTIONS: tuple[DomoLinkBoxSensorDescription, ...] = (
    DomoLinkBoxSensorDescription(
        key="down_rate",
        name="Débit Descendant",
        icon="mdi:download-network-outline",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda s: round(s.wan.rate_down_kbps, 1),
    ),
    DomoLinkBoxSensorDescription(
        key="up_rate",
        name="Débit Montant",
        icon="mdi:upload-network-outline",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda s: round(s.wan.rate_up_kbps, 1),
    ),
    DomoLinkBoxSensorDescription(
        key="connected_hosts",
        name="Appareils Connectés",
        icon="mdi:devices",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.active_hosts_count,
        attrs_fn=lambda s: {
            "wifi_count": s.active_wifi_hosts_count,
            "ethernet_count": s.active_ethernet_hosts_count,
            "direct_wifi_count": s.direct_wifi_hosts_count,
            "direct_ethernet_count": s.direct_ethernet_hosts_count,
            "known_total": len(s.hosts),
        },
    ),
    DomoLinkBoxSensorDescription(
        key="missed_calls",
        name="Appels Manqués",
        icon="mdi:phone-missed",
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda s: s.capabilities.supports_call_log,
        value_fn=lambda s: s.missed_calls_count,
    ),
    DomoLinkBoxSensorDescription(
        key="cpu_temperature",
        name="Température Box",
        icon="mdi:thermometer",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.capabilities.supports_temperature and s.device.cpu_temp_c is not None,
        value_fn=lambda s: s.device.cpu_temp_c,
    ),
    DomoLinkBoxSensorDescription(
        key="last_boot",
        name="Dernier Démarrage",
        icon="mdi:clock-check-outline",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: s.device.uptime_seconds > 0,
        value_fn=_uptime_timestamp,
    ),
    DomoLinkBoxSensorDescription(
        key="last_reboot_reason",
        name="Raison Dernier Redémarrage",
        icon="mdi:restart-alert",
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: s.device.last_reboot_reason is not None,
        value_fn=lambda s: s.device.last_reboot_reason,
    ),
    DomoLinkBoxSensorDescription(
        key="repeaters_online",
        name="Répéteurs Wi-Fi en ligne",
        icon="mdi:wifi-arrow-up-down",
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda s: s.capabilities.supports_repeaters or bool(s.repeaters),
        value_fn=lambda s: s.online_repeaters_count,
        attrs_fn=lambda s: {"total_known": len(s.repeaters)},
    ),
    DomoLinkBoxSensorDescription(
        key="players_online",
        name="Players TV actifs",
        icon="mdi:television-box",
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda s: s.capabilities.supports_tv_players or bool(s.players),
        value_fn=lambda s: s.online_players_count,
        attrs_fn=lambda s: {"total_known": len(s.players)},
    ),
    DomoLinkBoxSensorDescription(
        key="sfp_rx_power",
        name="Puissance Optique RX",
        icon="mdi:fiber-optic",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
        exists_fn=lambda s: s.line_diag.sfp_rx_power_dbm is not None,
        value_fn=lambda s: s.line_diag.sfp_rx_power_dbm,
        attrs_fn=lambda s: {
            "tx_dbm": s.line_diag.sfp_tx_power_dbm,
            "model": s.line_diag.sfp_model,
            "vendor": s.line_diag.sfp_vendor,
        },
    ),
    DomoLinkBoxSensorDescription(
        key="sfp_tx_power",
        name="Puissance Optique TX",
        icon="mdi:fiber-optic",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
        exists_fn=lambda s: s.line_diag.sfp_tx_power_dbm is not None,
        value_fn=lambda s: s.line_diag.sfp_tx_power_dbm,
    ),
    DomoLinkBoxSensorDescription(
        key="dsl_noise_down",
        name="Marge au bruit DSL",
        icon="mdi:sine-wave",
        native_unit_of_measurement="dB",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.wan.link_type != "ftth" and s.line_diag.dsl_noise_down_db is not None,
        value_fn=lambda s: s.line_diag.dsl_noise_down_db,
        attrs_fn=lambda s: {
            "noise_up_db": s.line_diag.dsl_noise_up_db,
            "attn_down_db": s.line_diag.dsl_attn_down_db,
            "attn_up_db": s.line_diag.dsl_attn_up_db,
        },
    ),
    DomoLinkBoxSensorDescription(
        key="wan_latency",
        name="Latence WAN",
        icon="mdi:speedometer",
        native_unit_of_measurement="ms",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda _: True,
        value_fn=lambda s: (
            s.wan.ping_ms
            if s.wan.ping_ms is not None
            else (s.last_speedtest.latency_ms if s.last_speedtest else None)
        ),
        attrs_fn=lambda s: {
            "download_mbps": s.last_speedtest.download_mbps if s.last_speedtest else None,
            "source": "probe" if s.wan.ping_ms is not None else ("speedtest" if s.last_speedtest else None),
        },
    ),
    DomoLinkBoxSensorDescription(
        key="network_health_score",
        name="Score Santé Réseau",
        icon="mdi:shield-check-outline",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.audit_score,
        attrs_fn=lambda s: {
            "issues_count": len(s.audit_issues),
            "unknown_devices": s.unknown_devices_count,
        },
    ),
    DomoLinkBoxSensorDescription(
        key="storage_used_percent",
        name="Stockage Box Utilisé",
        icon="mdi:harddisk",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda s: bool(s.disks) and s.max_storage_used_percent is not None,
        value_fn=lambda s: s.max_storage_used_percent,
        attrs_fn=lambda s: {
            "disks_count": len(s.disks),
            "total_gb": round(sum(d.total_bytes for d in s.disks) / (1024**3), 1),
            "used_gb": round(sum(d.used_bytes for d in s.disks) / (1024**3), 1),
        },
    ),
    DomoLinkBoxSensorDescription(
        key="storage_max_temp",
        name="Température Disque Box",
        icon="mdi:thermometer",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: any(d.temp_c is not None for d in s.disks),
        value_fn=lambda s: max((d.temp_c for d in s.disks if d.temp_c is not None), default=None),
    ),
    DomoLinkBoxSensorDescription(
        key="callers_count",
        name="Appels Récents",
        icon="mdi:phone-log",
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda s: s.capabilities.supports_call_log,
        value_fn=lambda s: len(s.calls),
    ),
    DomoLinkBoxSensorDescription(
        key="dhcp_leases_count",
        name="Baux DHCP Statiques",
        icon="mdi:ip-network-outline",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: s.capabilities.supports_dhcp_static or bool(s.dhcp_leases),
        value_fn=lambda s: len(s.dhcp_leases),
    ),
    DomoLinkBoxSensorDescription(
        key="port_forwards_count",
        name="Redirections de Ports",
        icon="mdi:lan-connect",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: s.capabilities.supports_nat_rules or bool(s.nat_rules),
        value_fn=lambda s: len(s.nat_rules),
    ),
    DomoLinkBoxSensorDescription(
        key="cellular_rsrp",
        name="Signal Cellulaire RSRP",
        icon="mdi:signal-cellular-3",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.cellular is not None,
        value_fn=lambda s: s.cellular.rsrp_dbm if s.cellular else None,
        attrs_fn=lambda s: (
            {"nr_rsrp_dbm": s.cellular.nr_rsrp_dbm}
            if s.cellular and s.cellular.nr_rsrp_dbm is not None
            else None
        ),
    ),
    DomoLinkBoxSensorDescription(
        key="cellular_rsrq",
        name="Qualité Cellulaire RSRQ",
        icon="mdi:signal-distance-variant",
        native_unit_of_measurement="dB",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.cellular is not None,
        value_fn=lambda s: s.cellular.rsrq_db if s.cellular else None,
    ),
    DomoLinkBoxSensorDescription(
        key="cellular_sinr",
        name="Rapport Signal/Bruit SINR",
        icon="mdi:sine-wave",
        native_unit_of_measurement="dB",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.cellular is not None,
        value_fn=lambda s: s.cellular.sinr_db if s.cellular else None,
    ),
    DomoLinkBoxSensorDescription(
        key="cellular_rssi",
        name="Signal Cellulaire RSSI",
        icon="mdi:signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.cellular is not None,
        value_fn=lambda s: s.cellular.rssi_dbm if s.cellular else None,
    ),
    DomoLinkBoxSensorDescription(
        key="cellular_network_type",
        name="Réseau Mobile",
        icon="mdi:signal-5g",
        exists_fn=lambda s: s.cellular is not None,
        value_fn=lambda s: s.cellular.network_type if s.cellular else None,
    ),
    DomoLinkBoxSensorDescription(
        key="cellular_band",
        name="Bande Fréquence 4G/5G",
        icon="mdi:radio-tower",
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: s.cellular is not None,
        value_fn=lambda s: s.cellular.band if s.cellular else None,
    ),
    DomoLinkBoxSensorDescription(
        key="cellular_operator",
        name="Opérateur SIM",
        icon="mdi:sim",
        exists_fn=lambda s: s.cellular is not None,
        value_fn=lambda s: s.cellular.operator_name if s.cellular else None,
        attrs_fn=lambda s: (
            {
                "sim_status": s.cellular.sim_status,
                "plmn": s.cellular.plmn,
            }
            if s.cellular
            else None
        ),
    ),
    DomoLinkBoxSensorDescription(
        key="cellular_data_used_month",
        name="Data Mensuelle Utilisée",
        icon="mdi:chart-donut",
        device_class=getattr(SensorDeviceClass, "DATA_SIZE", None),
        native_unit_of_measurement=_UNIT_GB,
        state_class=getattr(SensorStateClass, "TOTAL_INCREASING", SensorStateClass.MEASUREMENT),
        suggested_display_precision=2,
        exists_fn=lambda s: s.cellular is not None,
        value_fn=lambda s: (
            round(s.cellular.data_used_month_bytes / (1024**3), 2)
            if s.cellular and s.cellular.data_used_month_bytes is not None
            else None
        ),
    ),
    DomoLinkBoxSensorDescription(
        key="cellular_unread_sms",
        name="SMS Non Lus",
        icon="mdi:message-badge-outline",
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda s: s.cellular is not None,
        value_fn=lambda s: s.cellular.unread_sms_count if s.cellular else 0,
    ),
    DomoLinkBoxSensorDescription(
        key="wan_uptime_24h",
        name="Disponibilité WAN 24h",
        icon="mdi:chart-timeline-variant",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.wan_uptime is not None and s.wan_uptime.pct_24h is not None,
        value_fn=lambda s: s.wan_uptime.pct_24h if s.wan_uptime else None,
    ),
    DomoLinkBoxSensorDescription(
        key="wan_uptime_7d",
        name="Disponibilité WAN 7j",
        icon="mdi:chart-timeline-variant",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.wan_uptime is not None and s.wan_uptime.pct_7d is not None,
        value_fn=lambda s: s.wan_uptime.pct_7d if s.wan_uptime else None,
    ),
    DomoLinkBoxSensorDescription(
        key="wan_uptime_30d",
        name="Disponibilité WAN 30j",
        icon="mdi:chart-timeline-variant",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        exists_fn=lambda s: s.wan_uptime is not None and s.wan_uptime.pct_30d is not None,
        value_fn=lambda s: s.wan_uptime.pct_30d if s.wan_uptime else None,
    ),
)


class DomoLinkBoxSensor(CoordinatorEntity[DomoLinkBoxCoordinator], SensorEntity):
    """Representation of a DomoLink Box metric sensor."""

    _attr_has_entity_name = True
    entity_description: DomoLinkBoxSensorDescription

    def __init__(
        self,
        coordinator: DomoLinkBoxCoordinator,
        description: DomoLinkBoxSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.unique_box_id}_{description.key}"
        self._attr_device_info = coordinator.device_info

    @property
    def native_value(self) -> Any:
        snap = self.coordinator.data
        if snap is None:
            return None
        return self.entity_description.value_fn(snap)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        snap = self.coordinator.data
        if snap is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(snap)


class DomoLinkBoxRepeaterSensor(
    CoordinatorEntity[DomoLinkBoxCoordinator], SensorEntity
):
    """Metric sensor for a discovered Wi-Fi repeater sub-device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: DomoLinkBoxCoordinator,
        repeater: WifiRepeater,
        metric: str,
    ) -> None:
        super().__init__(coordinator)
        self._repeater_id = repeater.id
        self._metric = metric
        self._attr_unique_id = f"{coordinator.unique_box_id}_rep_{repeater.id}_{metric}"
        self._attr_device_info = coordinator.repeater_device_info(repeater)
        if metric == "clients":
            self._attr_name = "Appareils sur le répéteur"
            self._attr_icon = "mdi:devices"
            self._attr_state_class = SensorStateClass.MEASUREMENT
        else:
            self._attr_name = "Signal backhaul"
            self._attr_icon = "mdi:wifi-strength-3"
            self._attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
            self._attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> Any:
        snap = self.coordinator.data
        if snap is None:
            return None
        for r in snap.repeaters:
            if r.id == self._repeater_id:
                return r.connected_clients if self._metric == "clients" else r.signal_dbm
        return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Box sensors."""
    coord: DomoLinkBoxCoordinator = hass.data[DOMAIN][entry.entry_id]
    snap = coord.data
    entities: list[SensorEntity] = [
        DomoLinkBoxSensor(coord, desc)
        for desc in SENSOR_DESCRIPTIONS
        if snap is not None and desc.exists_fn(snap)
    ]
    async_add_entities(entities)

    if not coord.subdevices_enabled:
        return

    added_sub_keys: set[str] = set()

    @callback
    def _discover_repeater_sensors() -> None:
        cur = coord.data
        if cur is None:
            return
        new_entities: list[SensorEntity] = []
        for rep in cur.repeaters:
            if rep.connected_clients is not None:
                k = f"{rep.id}_clients"
                if k not in added_sub_keys:
                    added_sub_keys.add(k)
                    new_entities.append(DomoLinkBoxRepeaterSensor(coord, rep, "clients"))
            if rep.signal_dbm is not None:
                k = f"{rep.id}_signal"
                if k not in added_sub_keys:
                    added_sub_keys.add(k)
                    new_entities.append(DomoLinkBoxRepeaterSensor(coord, rep, "signal"))
        if new_entities:
            async_add_entities(new_entities)

    _discover_repeater_sensors()
    entry.async_on_unload(coord.async_add_listener(_discover_repeater_sensors))
