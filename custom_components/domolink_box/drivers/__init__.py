"""Driver factory for DomoLink Box."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import aiohttp

from ..const import (
    CONF_API_VERSION,
    CONF_APP_ID,
    CONF_APP_TOKEN,
    CONF_ENABLE_SUBDEVICES,
    CONF_FREEBOX_REMOTE_CODE,
    CONF_HOST,
    CONF_OPERATOR,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_USE_HTTPS,
    DEFAULT_HOSTS_BY_OP,
    FREEBOX_APP_ID,
    OP_BBOX,
    OP_FREEBOX,
    OP_LIVEBOX,
    OP_SFR,
)
from .base import (
    BaseBoxDriver,
    BoxAuthError,
    BoxDnsError,
    BoxDriverError,
    BoxSslError,
    BoxUnsupportedActionError,
    classify_network_error,
    is_dns_error,
    is_ssl_error,
)
from .bbox import BboxDriver
from .freebox import FreeboxDriver
from .livebox import LiveboxDriver
from .sfrbox import SfrBoxDriver

__all__ = [
    "BaseBoxDriver",
    "BboxDriver",
    "BoxAuthError",
    "BoxDnsError",
    "BoxDriverError",
    "BoxSslError",
    "BoxUnsupportedActionError",
    "FreeboxDriver",
    "LiveboxDriver",
    "SfrBoxDriver",
    "classify_network_error",
    "create_box_driver",
    "is_dns_error",
    "is_ssl_error",
]


def create_box_driver(
    session: aiohttp.ClientSession, config: Mapping[str, Any]
) -> BaseBoxDriver:
    """Instantiate the appropriate ISP router driver from ConfigEntry data."""
    operator = str(config.get(CONF_OPERATOR) or "").lower()
    default_host, default_port, default_https = DEFAULT_HOSTS_BY_OP.get(
        operator, ("192.168.1.1", 80, False)
    )
    host = str(config.get(CONF_HOST) or default_host)
    use_https = (
        bool(config[CONF_USE_HTTPS])
        if CONF_USE_HTTPS in config and config[CONF_USE_HTTPS] is not None
        else default_https
    )
    fallback_port = 443 if use_https else default_port
    port = int(config.get(CONF_PORT) or fallback_port)

    if operator == OP_FREEBOX:
        return FreeboxDriver(
            session=session,
            host=host or "mafreebox.freebox.fr",
            port=port,
            use_https=use_https,
            app_id=str(config.get(CONF_APP_ID) or FREEBOX_APP_ID),
            app_token=str(config.get(CONF_APP_TOKEN) or ""),
            api_version=str(config.get(CONF_API_VERSION) or "v11"),
            remote_code=str(config.get(CONF_FREEBOX_REMOTE_CODE) or ""),
        )

    if operator == OP_LIVEBOX:
        return LiveboxDriver(
            session=session,
            host=host or "192.168.1.1",
            port=port,
            use_https=use_https,
            username=str(config.get(CONF_USERNAME) or "admin"),
            password=str(config.get(CONF_PASSWORD) or ""),
        )

    if operator == OP_BBOX:
        return BboxDriver(
            session=session,
            host=host or "mabbox.bytel.fr",
            port=port,
            use_https=use_https,
            password=str(config.get(CONF_PASSWORD) or ""),
        )

    if operator == OP_SFR:
        return SfrBoxDriver(
            session=session,
            host=host or "192.168.1.1",
            port=port,
            use_https=use_https,
            username=str(config.get(CONF_USERNAME) or "admin"),
            password=str(config.get(CONF_PASSWORD) or ""),
        )

    raise BoxDriverError(f"Unsupported ISP operator: {operator}")
