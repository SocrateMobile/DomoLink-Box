"""Config flow and Options flow for DomoLink Box."""
from __future__ import annotations

import logging
from typing import Any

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
    CONF_ENABLE_TRACKERS,
    CONF_HOST,
    CONF_MODEL_NAME,
    CONF_OPERATOR,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL,
    CONF_TRACKED_MACS,
    CONF_USERNAME,
    CONF_USE_HTTPS,
    DEFAULT_ENABLE_TRACKERS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FREEBOX_APP_ID,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    OP_BBOX,
    OP_FREEBOX,
    OP_LIVEBOX,
    OP_SFR,
    SUPPORTED_OPERATORS,
)
from .coordinator import DomoLinkBoxCoordinator
from .discovery import DiscoveredBox, async_discover_isp_box
from .drivers import BoxAuthError, BoxDriverError, FreeboxDriver, create_box_driver

_LOGGER = logging.getLogger(__name__)

MANUAL_CHOICE = "__manual__"

DEFAULT_HOSTS_BY_OP: dict[str, tuple[str, int, bool]] = {
    OP_FREEBOX: ("mafreebox.freebox.fr", 80, False),
    OP_LIVEBOX: ("192.168.1.1", 80, False),
    OP_BBOX: ("mabbox.bytel.fr", 443, True),
    OP_SFR: ("192.168.1.1", 80, False),
}


class DomoLinkBoxConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle setup flow for DomoLink Box with automatic ISP router detection."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize transient flow state."""
        self._discovered: list[DiscoveredBox] = []
        self._draft: dict[str, Any] = {}
        self._freebox_track_id: int | None = None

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
                label="Configuration manuelle (Autre IP / Opérateur)",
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
        """Manual selection of ISP operator, host/IP, port, and HTTPS."""
        errors: dict[str, str] = {}
        if user_input is not None:
            op = str(user_input[CONF_OPERATOR])
            default_host, default_port, default_https = DEFAULT_HOSTS_BY_OP.get(
                op, ("192.168.1.1", 80, False)
            )
            host = str(user_input.get(CONF_HOST) or default_host).strip()
            use_https = bool(user_input.get(CONF_USE_HTTPS, default_https))
            port = int(user_input.get(CONF_PORT) or (443 if use_https else default_port))

            self._draft = {
                CONF_OPERATOR: op,
                CONF_HOST: host,
                CONF_PORT: port,
                CONF_USE_HTTPS: use_https,
                CONF_MODEL_NAME: SUPPORTED_OPERATORS.get(op, "DomoLink Box"),
                CONF_API_VERSION: "v11",
            }
            return await self._route_auth_step()

        op_options = [
            selector.SelectOptionDict(value=k, label=v)
            for k, v in SUPPORTED_OPERATORS.items()
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_OPERATOR, default=OP_LIVEBOX): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=op_options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_HOST, default=""): str,
                vol.Optional(CONF_PORT, default=80): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Optional(CONF_USE_HTTPS, default=False): bool,
            }
        )
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    async def _route_auth_step(self) -> ConfigFlowResult:
        if self._draft.get(CONF_OPERATOR) == OP_FREEBOX:
            return await self.async_step_freebox_link()
        return await self.async_step_credentials()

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
            except BoxDriverError as err:
                _LOGGER.warning("Freebox pairing start failed: %s", err)
                errors["base"] = "cannot_connect"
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
            except BoxDriverError:
                status = "error"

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

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect admin credentials for Livebox, Bbox, or SFR Box."""
        errors: dict[str, str] = {}
        op = str(self._draft[CONF_OPERATOR])

        if user_input is not None:
            self._draft[CONF_USERNAME] = str(user_input.get(CONF_USERNAME) or "admin").strip()
            self._draft[CONF_PASSWORD] = str(user_input.get(CONF_PASSWORD) or "")
            res = await self._validate_and_create_entry(errors, step_id="credentials")
            if not errors:
                return res

        fields: dict[Any, Any] = {}
        if op in (OP_LIVEBOX, OP_SFR):
            fields[vol.Optional(CONF_USERNAME, default="admin")] = str
        fields[vol.Required(CONF_PASSWORD)] = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        )

        return self.async_show_form(
            step_id="credentials",
            data_schema=vol.Schema(fields),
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
        try:
            snap = await driver.async_fetch_snapshot()
        except BoxAuthError:
            errors["base"] = "invalid_auth"
            return self.async_show_form(step_id=step_id, data_schema=vol.Schema({}), errors=errors)
        except BoxDriverError:
            errors["base"] = "cannot_connect"
            return self.async_show_form(step_id=step_id, data_schema=vol.Schema({}), errors=errors)

        serial = snap.device.serial_or_uid or str(self._draft.get(CONF_SERIAL) or self._draft[CONF_HOST])
        unique_id = f"{self._draft[CONF_OPERATOR]}_{serial}".lower()
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()

        self._draft[CONF_SERIAL] = serial
        self._draft[CONF_MODEL_NAME] = snap.device.model_name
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
        current_macs = list(opts.get(CONF_TRACKED_MACS) or [])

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

        schema = vol.Schema(
            {
                vol.Required(CONF_SCAN_INTERVAL, default=current_interval): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                ),
                vol.Required(CONF_ENABLE_TRACKERS, default=current_enable): bool,
                vol.Optional(CONF_TRACKED_MACS, default=current_macs): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=host_options,
                        multiple=True,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
