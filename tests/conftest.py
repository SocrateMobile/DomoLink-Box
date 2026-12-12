"""Shared pytest fixtures, mock HTTP session, and lightweight HA stubs when running outside HA Core."""
from __future__ import annotations

from collections.abc import Callable
from http.cookies import SimpleCookie
import json
from pathlib import Path
import sys
import types
from typing import Any

# Ensure repository root is importable
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _install_ha_stubs_if_missing() -> None:
    """Provide minimal Home Assistant module stubs when testing standalone without homeassistant installed."""
    try:
        import homeassistant  # noqa: F401
        return
    except ImportError:
        pass

    def _mk_mod(name: str) -> types.ModuleType:
        m = types.ModuleType(name)
        sys.modules[name] = m
        return m

    _mk_mod("homeassistant")
    core = _mk_mod("homeassistant.core")
    core.HomeAssistant = object
    core.ServiceCall = object
    core.callback = lambda fn: fn

    exc = _mk_mod("homeassistant.exceptions")

    class ConfigEntryAuthFailed(Exception):
        pass

    exc.ConfigEntryAuthFailed = ConfigEntryAuthFailed

    ce = _mk_mod("homeassistant.config_entries")

    class ConfigEntry:
        def __init__(self, entry_id: str = "test_entry", data: dict | None = None, options: dict | None = None) -> None:
            self.entry_id = entry_id
            self.data = data or {}
            self.options = options or {}

        def add_update_listener(self, fn: Any) -> Any:
            return fn

        def async_on_unload(self, fn: Any) -> None:
            return None

    class ConfigFlow:
        def __init_subclass__(cls, **kwargs: Any) -> None:
            super().__init_subclass__()

        async def async_set_unique_id(self, uid: str) -> None:
            self._unique_id = uid

        def _abort_if_unique_id_configured(self) -> None:
            return None

        def async_show_form(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "form", **kwargs}

        def async_create_entry(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "create_entry", **kwargs}

    class OptionsFlow:
        @property
        def config_entry(self) -> ConfigEntry:
            return self._config_entry

        def async_show_form(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "form", **kwargs}

        def async_create_entry(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "create_entry", **kwargs}

    ce.ConfigEntry = ConfigEntry
    ce.ConfigFlow = ConfigFlow
    ce.OptionsFlow = OptionsFlow
    ce.ConfigFlowResult = dict

    const = _mk_mod("homeassistant.const")

    class EntityCategory:
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    class UnitOfDataRate:
        KILOBITS_PER_SECOND = "kbit/s"

    class UnitOfTemperature:
        CELSIUS = "°C"

    const.EntityCategory = EntityCategory
    const.UnitOfDataRate = UnitOfDataRate
    const.UnitOfTemperature = UnitOfTemperature
    const.SIGNAL_STRENGTH_DECIBELS_MILLIWATT = "dBm"

    _mk_mod("homeassistant.helpers")
    aio_cli = _mk_mod("homeassistant.helpers.aiohttp_client")
    aio_cli.async_get_clientsession = lambda hass, verify_ssl=True: getattr(hass, "_session", None)

    dr = _mk_mod("homeassistant.helpers.device_registry")
    dr.DeviceInfo = dict

    ep = _mk_mod("homeassistant.helpers.entity_platform")
    ep.AddEntitiesCallback = Callable

    sel = _mk_mod("homeassistant.helpers.selector")
    sel.SelectOptionDict = lambda **kw: kw
    sel.SelectSelector = lambda cfg=None: (lambda v: v)
    sel.SelectSelectorConfig = lambda **kw: kw
    sel.SelectSelectorMode = types.SimpleNamespace(DROPDOWN="dropdown")
    sel.TextSelector = lambda cfg=None: str
    sel.TextSelectorConfig = lambda **kw: kw
    sel.TextSelectorType = types.SimpleNamespace(PASSWORD="password")

    uc = _mk_mod("homeassistant.helpers.update_coordinator")

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator:
        def __class_getitem__(cls, item: Any) -> Any:
            return cls

        def __init__(self, hass: Any, logger: Any, name: str, update_interval: Any = None) -> None:
            self.hass = hass
            self.name = name
            self.update_interval = update_interval
            self.data = None

        async def async_request_refresh(self) -> None:
            self.data = await self._async_update_data()

        async def async_config_entry_first_refresh(self) -> None:
            self.data = await self._async_update_data()

        def async_set_updated_data(self, data: Any) -> None:
            self.data = data

        def async_add_listener(self, fn: Any) -> Any:
            return lambda: None

    class CoordinatorEntity:
        def __class_getitem__(cls, item: Any) -> Any:
            return cls

        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator

    uc.UpdateFailed = UpdateFailed
    uc.DataUpdateCoordinator = DataUpdateCoordinator
    uc.CoordinatorEntity = CoordinatorEntity

    _mk_mod("homeassistant.components")
    diag = _mk_mod("homeassistant.components.diagnostics")

    def _redact(data: Any, to_redact: set[str]) -> Any:
        if isinstance(data, dict):
            return {
                k: ("**REDACTED**" if k in to_redact else _redact(v, to_redact))
                for k, v in data.items()
            }
        if isinstance(data, list):
            return [_redact(i, to_redact) for i in data]
        return data

    diag.async_redact_data = _redact

    ws = _mk_mod("homeassistant.components.websocket_api")
    ws.ActiveConnection = object

    def _ws_cmd(schema: Any) -> Any:
        def dec(fn: Any) -> Any:
            fn._ws_schema = schema
            return fn
        return dec

    def _req_admin(fn: Any) -> Any:
        fn._ws_require_admin = True
        return fn

    ws.websocket_command = _ws_cmd
    ws.require_admin = _req_admin
    ws.async_response = lambda fn: fn
    ws.async_register_command = lambda hass, fn: hass.data.setdefault("_ws_cmds", []).append(fn)

    fe = _mk_mod("homeassistant.components.frontend")
    fe.add_extra_js_url = lambda hass, url: None
    fe.async_register_built_in_panel = lambda hass, **kw: hass.data.setdefault("_panels", []).append(kw)

    http_m = _mk_mod("homeassistant.components.http")
    http_m.StaticPathConfig = lambda *a, **kw: (a, kw)

    sens = _mk_mod("homeassistant.components.sensor")
    sens.SensorDeviceClass = types.SimpleNamespace(
        DATA_RATE="data_rate",
        TEMPERATURE="temperature",
        TIMESTAMP="timestamp",
        SIGNAL_STRENGTH="signal_strength",
    )
    sens.SensorStateClass = types.SimpleNamespace(MEASUREMENT="measurement")

    class SensorEntityDescription:
        def __init__(self, **kw: Any) -> None:
            for k, v in kw.items():
                setattr(self, k, v)

    from dataclasses import dataclass

    @dataclass(frozen=True, kw_only=True)
    class _DescBase:
        key: str
        name: str | None = None
        icon: str | None = None
        device_class: Any = None
        native_unit_of_measurement: str | None = None
        state_class: Any = None
        entity_category: Any = None
        suggested_display_precision: int | None = None

    sens.SensorEntityDescription = _DescBase
    sens.SensorEntity = object

    bsens = _mk_mod("homeassistant.components.binary_sensor")
    bsens.BinarySensorDeviceClass = types.SimpleNamespace(
        CONNECTIVITY="connectivity", RUNNING="running", PROBLEM="problem"
    )
    bsens.BinarySensorEntityDescription = _DescBase
    bsens.BinarySensorEntity = object

    sw = _mk_mod("homeassistant.components.switch")
    sw.SwitchEntityDescription = _DescBase
    sw.SwitchEntity = object

    btn = _mk_mod("homeassistant.components.button")
    btn.ButtonDeviceClass = types.SimpleNamespace(RESTART="restart")
    btn.ButtonEntityDescription = _DescBase
    btn.ButtonEntity = object

    dt = _mk_mod("homeassistant.components.device_tracker")
    dt.SourceType = types.SimpleNamespace(ROUTER="router")
    dt_ce = _mk_mod("homeassistant.components.device_tracker.config_entry")
    dt_ce.ScannerEntity = object

    mp = _mk_mod("homeassistant.components.media_player")
    mp.MediaPlayerDeviceClass = types.SimpleNamespace(RECEIVER="receiver", TV="tv")
    mp.MediaPlayerEntity = object
    mp.MediaPlayerEntityFeature = types.SimpleNamespace(
        PLAY=1,
        PAUSE=2,
        NEXT_TRACK=4,
        PREVIOUS_TRACK=8,
        TURN_ON=16,
        TURN_OFF=32,
        VOLUME_STEP=64,
        VOLUME_MUTE=128,
    )
    mp.MediaPlayerState = types.SimpleNamespace(
        ON="on",
        OFF="off",
        STANDBY="standby",
        IDLE="idle",
    )

    cal = _mk_mod("homeassistant.components.calendar")
    cal.CalendarEntity = object

    @dataclass
    class CalendarEvent:
        start: Any
        end: Any
        summary: str
        description: str | None = None

    cal.CalendarEvent = CalendarEvent


_install_ha_stubs_if_missing()


class FakeHttpResponse:
    """Async context-manager HTTP response double for aiohttp."""

    def __init__(
        self,
        status: int = 200,
        body: Any = "",
        cookies: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._body = body
        self.headers = dict(headers or {})
        self.cookies = SimpleCookie()
        for k, v in (cookies or {}).items():
            self.cookies[k] = v

    async def __aenter__(self) -> FakeHttpResponse:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def text(self) -> str:
        if isinstance(self._body, str):
            return self._body
        return json.dumps(self._body)

    async def json(self, content_type: Any = None) -> Any:
        if isinstance(self._body, str):
            return json.loads(self._body)
        return self._body


class FakeClientSession:
    """Programmable aiohttp.ClientSession double recording calls."""

    def __init__(self, handler: Callable[[str, str, dict[str, Any]], FakeHttpResponse]) -> None:
        self._handler = handler
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> FakeHttpResponse:
        self.calls.append((method.upper(), url, kwargs))
        return self._handler(method.upper(), url, kwargs)

    def get(self, url: str, **kwargs: Any) -> FakeHttpResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> FakeHttpResponse:
        return self.request("POST", url, **kwargs)

    def ws_connect(self, url: str, **kwargs: Any) -> FakeHttpResponse:
        return self.request("WS", url, **kwargs)
