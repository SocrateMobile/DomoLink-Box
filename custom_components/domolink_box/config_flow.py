"""Config flow and Options flow for DomoLink Box."""
from __future__ import annotations

import logging
import socket
import ssl
from collections.abc import Mapping
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

try:
    from homeassistant.config_entries import ConfigFlowResult
except ImportError:
    ConfigFlowResult = Any  # type: ignore[misc,assignment]

from .const import (
    CONF_API_VERSION,
    CONF_APP_ID,
    CONF_APP_TOKEN,
    CONF_ENABLE_FIRMWARE_UPDATE_CHECK,
    CONF_ENABLE_SUBDEVICES,
    CONF_ENABLE_TRACKERS,
    CONF_FREEBOX_REMOTE_CODE,
    CONF_HOST,
    CONF_MODEL_NAME,
    CONF_OPERATOR,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL,
    CONF_SHOW_SIDEBAR_PANEL,
    CONF_TRACKED_MACS,
    CONF_USERNAME,
    CONF_USE_HTTPS,
    CONF_WIFI_SCHEDULE_ENABLED,
    CONF_WIFI_SCHEDULE_OFF_TIME,
    CONF_WIFI_SCHEDULE_ON_TIME,
    CONF_WIFI_SCHEDULE_TARGET,
    DEFAULT_ENABLE_FIRMWARE_UPDATE_CHECK,
    DEFAULT_ENABLE_SUBDEVICES,
    DEFAULT_ENABLE_TRACKERS,
    DEFAULT_HOSTS_BY_OP,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SHOW_SIDEBAR_PANEL,
    DEFAULT_WIFI_SCHEDULE_ENABLED,
    DEFAULT_WIFI_SCHEDULE_OFF_TIME,
    DEFAULT_WIFI_SCHEDULE_ON_TIME,
    DEFAULT_WIFI_SCHEDULE_TARGET,
    DOMAIN,
    FREEBOX_APP_ID,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    OP_ALCATEL_TCL,
    OP_BBOX,
    OP_FREEBOX,
    OP_GLINET,
    OP_HUAWEI_LTE,
    OP_LIVEBOX,
    OP_UNIFI,
    OP_MIKROTIK,
    OP_NETGEAR_LTE,
    OP_NOKIA_FASTMILE,
    OP_SFR,
    OP_TELTONIKA,
    OP_TPLINK_LTE,
    OP_ZTE_LTE,
    SUPPORTED_OPERATORS,
)
from .coordinator import DomoLinkBoxCoordinator
from .discovery import DiscoveredBox, async_discover_isp_box
from .drivers import (
    BoxAuthError,
    BoxDnsError,
    BoxDriverError,
    BoxSslError,
    FreeboxDriver,
    SfrBoxDriver,
    create_box_driver,
    is_dns_error,
    is_ssl_error,
)

_LOGGER = logging.getLogger(__name__)

MANUAL_CHOICE = "__manual__"


def _error_key_for_exception(err: BaseException) -> str:
    """Map a network/driver exception to a localized config flow error key."""
    if isinstance(err, BoxDnsError) or is_dns_error(err):
        return "dns_resolution_failed"
    if isinstance(err, BoxSslError) or is_ssl_error(err):
        return "ssl_error"
    return "cannot_connect"


class DomoLinkBoxConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle setup flow for DomoLink Box with automatic ISP router detection."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize transient flow state."""
        self._discovered: list[DiscoveredBox] = []
        self._draft: dict[str, Any] = {}
        self._freebox_track_id: int | None = None
        self._sfr_button_token: str | None = None
        self._is_reauth: bool = False

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Probe LAN for ISP boxes automatically; offer choice or manual fallback."""
        if user_input is not None:
            choice = user_input.get("box_choice", MANUAL_CHOICE)
            if choice == MANUAL_CHOICE:
                return await self.async_step_manual()

            idx = int(choice)
            box = self._discovered[idx]
            self._draft = {
                CONF_OPERATOR: box.operator,
                CONF_HOST: box.host,
                CONF_PORT: box.port,
                CONF_USE_HTTPS: box.use_https,
                CONF_MODEL_NAME: box.model_name,
                CONF_SERIAL: box.unique_hint,
                CONF_API_VERSION: box.api_version or "v11",
            }
            return await self._route_auth_step()

        session = async_get_clientsession(self.hass, verify_ssl=False)
        self._discovered = await async_discover_isp_box(session)

        if not self._discovered:
            return await self.async_step_manual()

        options = [
            selector.SelectOptionDict(value=str(i), label=box.label)
            for i, box in enumerate(self._discovered)
        ]
        options.append(
            selector.SelectOptionDict(
                value=MANUAL_CHOICE,
                label="Configuration manuelle (Autre IP / Tailscale / Opérateur)",
            )
        )

        schema = vol.Schema(
            {
                vol.Required("box_choice", default="0"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manual step 1: select ISP operator before pre-filling connection defaults."""
        errors: dict[str, str] = {}
        if user_input is not None:
            op = str(user_input[CONF_OPERATOR])
            self._draft[CONF_OPERATOR] = op

            # Support direct submission with connection fields if provided programmatically
            if any(k in user_input for k in (CONF_HOST, CONF_PORT, CONF_USE_HTTPS)):
                return await self.async_step_manual_connection(user_input)

            return await self.async_step_manual_connection()

        op_options = [
            selector.SelectOptionDict(value=k, label=v)
            for k, v in SUPPORTED_OPERATORS.items()
        ]
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_OPERATOR,
                    default=str(self._draft.get(CONF_OPERATOR) or OP_LIVEBOX),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=op_options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    async def async_step_manual_connection(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manual step 2: host/IP, port, and HTTPS pre-filled from DEFAULT_HOSTS_BY_OP."""
        errors: dict[str, str] = {}
        op = str(self._draft.get(CONF_OPERATOR) or OP_LIVEBOX)
        default_host, default_port, default_https = DEFAULT_HOSTS_BY_OP.get(
            op, ("192.168.1.1", 80, False)
        )

        if user_input is not None:
            host = str(user_input.get(CONF_HOST) or "").strip() or default_host
            raw_https = user_input.get(CONF_USE_HTTPS)
            use_https = default_https if raw_https is None else bool(raw_https)
            raw_port = user_input.get(CONF_PORT)
            if raw_port is None or str(raw_port).strip() == "":
                port = 443 if use_https else default_port
            else:
                port = int(raw_port)

            self._draft = {
                CONF_OPERATOR: op,
                CONF_HOST: host,
                CONF_PORT: port,
                CONF_USE_HTTPS: use_https,
                CONF_MODEL_NAME: SUPPORTED_OPERATORS.get(op, "DomoLink Box"),
                CONF_API_VERSION: "v11",
            }
            return await self._route_auth_step()

        schema = vol.Schema(
            {
                vol.Optional(CONF_HOST, default=default_host): str,
                vol.Optional(CONF_PORT, default=default_port): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Optional(CONF_USE_HTTPS, default=default_https): bool,
            }
        )
        return self.async_show_form(
            step_id="manual_connection",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "operator": SUPPORTED_OPERATORS.get(op, op),
                "default_host": default_host,
            },
        )

    async def _route_auth_step(self) -> ConfigFlowResult:
        op = self._draft.get(CONF_OPERATOR)
        if op == OP_FREEBOX:
            return await self.async_step_freebox_link()
        if op == OP_SFR:
            return await self.async_step_sfr_auth_method()
        return await self.async_step_credentials()

    async def async_step_sfr_auth_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pair an SFR Box via physical WPS/service button or admin password."""
        if user_input is not None:
            mode = str(user_input.get("auth_method") or "button")
            if mode == "button":
                self._sfr_button_token = None
                return await self.async_step_sfr_button_link()
            if mode == "readonly":
                self._draft[CONF_USERNAME] = "__readonly__"
                self._draft[CONF_PASSWORD] = ""
                self._draft[CONF_APP_TOKEN] = ""
                errors: dict[str, str] = {}
                return await self._validate_and_create_entry(
                    errors, step_id="sfr_auth_method"
                )
            return await self.async_step_credentials()

        schema = vol.Schema(
            {
                vol.Required("auth_method", default="button"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value="button",
                                label="Bouton physique WPS / Service de la box (sans mot de passe)",
                            ),
                            selector.SelectOptionDict(
                                value="password",
                                label="Identifiant & mot de passe administrateur",
                            ),
                            selector.SelectOptionDict(
                                value="readonly",
                                label="Lecture seule (sans mot de passe ni appairage)",
                            ),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="sfr_auth_method",
            data_schema=schema,
            description_placeholders={"host": str(self._draft.get(CONF_HOST, ""))},
        )

    async def async_step_sfr_button_link(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle SFR Box physical WPS/service button pairing (passwordless)."""
        errors: dict[str, str] = {}
        session = async_get_clientsession(self.hass, verify_ssl=False)
        host = str(self._draft[CONF_HOST])
        port = int(self._draft[CONF_PORT])
        use_https = bool(self._draft[CONF_USE_HTTPS])

        if self._sfr_button_token is None:
            try:
                token, _method = await SfrBoxDriver.async_request_button_token(
                    session, host, port, use_https
                )
                self._sfr_button_token = token
            except (BoxDriverError, aiohttp.ClientError, socket.gaierror, ssl.SSLError) as err:
                _LOGGER.warning(
                    "Échec de connexion à la box (%s:%s) : %s", host, port, err
                )
                errors["base"] = _error_key_for_exception(err)
                return self.async_show_form(
                    step_id="sfr_button_link",
                    data_schema=vol.Schema({}),
                    errors=errors,
                    description_placeholders={"host": host},
                )

        if user_input is not None and self._sfr_button_token is not None:
            try:
                status, validated = await SfrBoxDriver.async_check_button_token(
                    session, host, port, use_https, self._sfr_button_token
                )
            except (BoxDriverError, aiohttp.ClientError, socket.gaierror, ssl.SSLError) as err:
                _LOGGER.warning(
                    "Échec de connexion à la box (%s:%s) : %s", host, port, err
                )
                errors["base"] = _error_key_for_exception(err)
                return self.async_show_form(
                    step_id="sfr_button_link",
                    data_schema=vol.Schema({}),
                    errors=errors,
                    description_placeholders={"host": host},
                )

            if status == "granted" and validated:
                self._draft[CONF_APP_TOKEN] = validated
                self._draft[CONF_PASSWORD] = ""
                return await self._validate_and_create_entry(
                    errors, step_id="sfr_button_link"
                )
            if status == "pending":
                errors["base"] = "sfr_button_pending"
            else:
                self._sfr_button_token = None
                errors["base"] = "sfr_button_denied"

        return self.async_show_form(
            step_id="sfr_button_link",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"host": host},
        )

    async def async_step_freebox_link(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle Freebox physical button pairing on the box LCD screen."""
        errors: dict[str, str] = {}
        session = async_get_clientsession(self.hass, verify_ssl=False)
        host = str(self._draft[CONF_HOST])
        port = int(self._draft[CONF_PORT])
        use_https = bool(self._draft[CONF_USE_HTTPS])
        api_ver = str(self._draft.get(CONF_API_VERSION) or "v11")

        if self._freebox_track_id is None:
            try:
                app_token, track_id = await FreeboxDriver.async_request_authorization(
                    session, host, port, use_https, api_ver
                )
                self._draft[CONF_APP_ID] = FREEBOX_APP_ID
                self._draft[CONF_APP_TOKEN] = app_token
                self._freebox_track_id = track_id
            except (BoxDriverError, aiohttp.ClientError, socket.gaierror, ssl.SSLError) as err:
                _LOGGER.warning(
                    "Échec de connexion à la box (%s:%s) : %s", host, port, err
                )
                errors["base"] = _error_key_for_exception(err)
                return self.async_show_form(
                    step_id="freebox_link",
                    data_schema=vol.Schema({}),
                    errors=errors,
                    description_placeholders={"host": host},
                )

        if user_input is not None and self._freebox_track_id is not None:
            try:
                status = await FreeboxDriver.async_check_authorization(
                    session, host, port, use_https, api_ver, self._freebox_track_id
                )
            except (BoxDriverError, aiohttp.ClientError, socket.gaierror, ssl.SSLError) as err:
                _LOGGER.warning(
                    "Échec de connexion à la box (%s:%s) : %s", host, port, err
                )
                errors["base"] = _error_key_for_exception(err)
                return self.async_show_form(
                    step_id="freebox_link",
                    data_schema=vol.Schema({}),
                    errors=errors,
                    description_placeholders={"host": host},
                )

            if status == "granted":
                return await self._validate_and_create_entry(errors, step_id="freebox_link")
            if status == "pending":
                errors["base"] = "pairing_pending"
            elif status in ("denied", "timeout"):
                self._freebox_track_id = None
                errors["base"] = "pairing_denied"
            else:
                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="freebox_link",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"host": host},
        )

    def _credentials_schema(self, op: str, default_username: str | None = None) -> vol.Schema:
        """Build credential form schema for ISP boxes and 4G/5G routers."""
        fields: dict[Any, Any] = {}
        if op in (
            OP_LIVEBOX,
    OP_UNIFI,
            OP_SFR,
            OP_HUAWEI_LTE,
            OP_TELTONIKA,
            OP_MIKROTIK,
            OP_ALCATEL_TCL,
            OP_NOKIA_FASTMILE,
            OP_NETGEAR_LTE,
            OP_UNIFI,
        ):
            fields[vol.Optional(CONF_USERNAME, default=default_username or "admin")] = str
        fields[vol.Required(CONF_PASSWORD)] = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        )
        return vol.Schema(fields)

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect admin credentials for ISP boxes and 4G/5G routers."""
        errors: dict[str, str] = {}
        op = str(self._draft[CONF_OPERATOR])

        if user_input is not None:
            default_user = "root" if op == OP_GLINET else "admin"
            self._draft[CONF_USERNAME] = str(
                user_input.get(CONF_USERNAME) or default_user
            ).strip()
            self._draft[CONF_PASSWORD] = str(user_input.get(CONF_PASSWORD) or "")
            res = await self._validate_and_create_entry(errors, step_id="credentials")
            if not errors:
                return res

        return self.async_show_form(
            step_id="credentials",
            data_schema=self._credentials_schema(op),
            errors=errors,
            description_placeholders={
                "operator": SUPPORTED_OPERATORS.get(op, op),
                "host": str(self._draft.get(CONF_HOST, "")),
            },
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauthentication when the router rejects stored credentials."""
        reauth_entry = self._get_reauth_entry()
        self._draft = dict(reauth_entry.data)
        self._freebox_track_id = None
        self._sfr_button_token = None
        self._is_reauth = True
        if self._draft.get(CONF_OPERATOR) == OP_FREEBOX:
            return await self.async_step_freebox_link()
        if (
            self._draft.get(CONF_OPERATOR) == OP_SFR
            and self._draft.get(CONF_APP_TOKEN)
            and not self._draft.get(CONF_PASSWORD)
        ):
            return await self.async_step_sfr_button_link()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Prompt user for updated router credentials and reload the entry."""
        errors: dict[str, str] = {}
        op = str(self._draft.get(CONF_OPERATOR) or OP_LIVEBOX)
        default_user = str(
            self._draft.get(CONF_USERNAME) or ("root" if op == OP_GLINET else "admin")
        )

        if user_input is not None:
            self._draft[CONF_USERNAME] = str(
                user_input.get(CONF_USERNAME) or default_user
            ).strip()
            self._draft[CONF_PASSWORD] = str(user_input.get(CONF_PASSWORD) or "")
            res = await self._validate_and_create_entry(errors, step_id="reauth_confirm")
            if not errors:
                return res

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self._credentials_schema(op, default_username=default_user),
            errors=errors,
            description_placeholders={
                "operator": SUPPORTED_OPERATORS.get(op, op),
                "host": str(self._draft.get(CONF_HOST, "")),
            },
        )

    async def _validate_and_create_entry(
        self, errors: dict[str, str], step_id: str
    ) -> ConfigFlowResult:
        """Verify connection + auth against the box and create the ConfigEntry."""
        session = async_get_clientsession(self.hass, verify_ssl=False)
        driver = create_box_driver(session, self._draft)
        host = str(self._draft.get(CONF_HOST) or "")
        port = int(self._draft.get(CONF_PORT) or 0)
        placeholders = (
            {"host": host}
            if step_id in ("freebox_link", "sfr_button_link")
            else None
        )
        try:
            await driver.async_authenticate()
            self._draft[CONF_HOST] = driver.host
            self._draft[CONF_PORT] = driver.port
            self._draft[CONF_USE_HTTPS] = driver.use_https
            snap = await driver.async_fetch_snapshot()
        except BoxAuthError as err:
            _LOGGER.error(
                "Échec d'authentification à la box (%s:%s) : %s", host, port, err
            )
            errors["base"] = "invalid_auth"
            return self.async_show_form(
                step_id=step_id,
                data_schema=vol.Schema({}),
                errors=errors,
                description_placeholders=placeholders,
            )
        except (BoxDriverError, aiohttp.ClientError, socket.gaierror, ssl.SSLError) as err:
            _LOGGER.error("Échec de connexion à la box (%s:%s) : %s", host, port, err)
            errors["base"] = _error_key_for_exception(err)
            return self.async_show_form(
                step_id=step_id,
                data_schema=vol.Schema({}),
                errors=errors,
                description_placeholders=placeholders,
            )

        serial = snap.device.serial_or_uid or str(self._draft.get(CONF_SERIAL) or self._draft[CONF_HOST])
        self._draft[CONF_SERIAL] = serial
        self._draft[CONF_MODEL_NAME] = snap.device.model_name

        if self._is_reauth or getattr(self, "source", None) == getattr(config_entries, "SOURCE_REAUTH", "reauth"):
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(),
                data_updates=self._draft,
            )

        unique_id = f"{self._draft[CONF_OPERATOR]}_{serial}".lower()
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()

        return self.async_create_entry(title=snap.device.model_name, data=self._draft)

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return OptionsFlow handler (without passing config_entry to __init__)."""
        return DomoLinkBoxOptionsFlow()


class DomoLinkBoxOptionsFlow(config_entries.OptionsFlow):
    """Manage DomoLink Box polling & optional LAN device_tracker options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Render options form."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        opts = self.config_entry.options or {}
        current_interval = int(opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        current_enable = bool(opts.get(CONF_ENABLE_TRACKERS, DEFAULT_ENABLE_TRACKERS))
        current_subdevices = bool(opts.get(CONF_ENABLE_SUBDEVICES, DEFAULT_ENABLE_SUBDEVICES))
        current_sidebar = bool(opts.get(CONF_SHOW_SIDEBAR_PANEL, DEFAULT_SHOW_SIDEBAR_PANEL))
        current_macs = list(opts.get(CONF_TRACKED_MACS) or [])
        current_remote_code = str(opts.get(CONF_FREEBOX_REMOTE_CODE) or "")
        current_sched_on = bool(opts.get(CONF_WIFI_SCHEDULE_ENABLED, DEFAULT_WIFI_SCHEDULE_ENABLED))
        current_sched_target = str(opts.get(CONF_WIFI_SCHEDULE_TARGET, DEFAULT_WIFI_SCHEDULE_TARGET))
        current_sched_off_t = str(opts.get(CONF_WIFI_SCHEDULE_OFF_TIME, DEFAULT_WIFI_SCHEDULE_OFF_TIME))
        current_sched_on_t = str(opts.get(CONF_WIFI_SCHEDULE_ON_TIME, DEFAULT_WIFI_SCHEDULE_ON_TIME))
        current_wan_switches = bool(opts.get("enable_wan_access_switches", False))
        current_fw_check = bool(
            opts.get(CONF_ENABLE_FIRMWARE_UPDATE_CHECK, DEFAULT_ENABLE_FIRMWARE_UPDATE_CHECK)
        )
        is_freebox = str(self.config_entry.data.get(CONF_OPERATOR) or "") == OP_FREEBOX

        # Collect known LAN hosts from live coordinator if loaded
        host_options: list[selector.SelectOptionDict] = []
        seen_macs: set[str] = set()
        coord = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id)
        if isinstance(coord, DomoLinkBoxCoordinator) and coord.data:
            for h in coord.data.hosts:
                seen_macs.add(h.mac)
                host_options.append(
                    selector.SelectOptionDict(
                        value=h.mac,
                        label=f"{h.hostname} ({h.mac})",
                    )
                )

        for m in current_macs:
            m_up = str(m).upper()
            if m_up and m_up not in seen_macs:
                host_options.append(selector.SelectOptionDict(value=m_up, label=m_up))

        fields: dict[Any, Any] = {
            vol.Required(CONF_SCAN_INTERVAL, default=current_interval): vol.All(
                vol.Coerce(int),
                vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
            ),
            vol.Required(CONF_ENABLE_SUBDEVICES, default=current_subdevices): bool,
            vol.Required(CONF_SHOW_SIDEBAR_PANEL, default=current_sidebar): bool,
            vol.Required(CONF_ENABLE_TRACKERS, default=current_enable): bool,
            vol.Optional(CONF_TRACKED_MACS, default=current_macs): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=host_options,
                    multiple=True,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_WIFI_SCHEDULE_ENABLED, default=current_sched_on): bool,
            vol.Required(CONF_WIFI_SCHEDULE_TARGET, default=current_sched_target): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        selector.SelectOptionDict(value="guest", label="Wi-Fi Invité"),
                        selector.SelectOptionDict(value="primary", label="Wi-Fi Principal"),
                    ],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_WIFI_SCHEDULE_OFF_TIME, default=current_sched_off_t): str,
            vol.Required(CONF_WIFI_SCHEDULE_ON_TIME, default=current_sched_on_t): str,
            vol.Optional("enable_wan_access_switches", default=current_wan_switches): bool,
            vol.Optional(CONF_ENABLE_FIRMWARE_UPDATE_CHECK, default=current_fw_check): bool,
        }
        if is_freebox:
            fields[vol.Optional(CONF_FREEBOX_REMOTE_CODE, default=current_remote_code)] = (
                selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                )
            )

        schema = vol.Schema(fields)
        return self.async_show_form(step_id="init", data_schema=schema)
