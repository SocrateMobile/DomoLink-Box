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
    OP_UNIFI,
    OP_ZTE_LTE,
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
from .alcatel_tcl import AlcatelTclDriver
from .bbox import BboxDriver
from .freebox import FreeboxDriver
from .glinet import GlinetDriver
from .huawei_lte import HuaweiLteDriver
from .livebox import LiveboxDriver
from .mikrotik import MikrotikDriver
from .netgear_lte import NetgearLteDriver
from .nokia_fastmile import NokiaFastmileDriver
from .sfrbox import SfrBoxDriver
from .teltonika import TeltonikaDriver
from .tplink_lte import TplinkLteDriver
from .unifi import UniFiDriver
from .zte_lte import ZteLteDriver

__all__ = [
    "AlcatelTclDriver",
    "BaseBoxDriver",
    "BboxDriver",
    "BoxAuthError",
    "BoxDnsError",
    "BoxDriverError",
    "BoxSslError",
    "BoxUnsupportedActionError",
    "FreeboxDriver",
    "GlinetDriver",
    "HuaweiLteDriver",
    "LiveboxDriver",
    "MikrotikDriver",
    "NetgearLteDriver",
    "NokiaFastmileDriver",
    "SfrBoxDriver",
    "TeltonikaDriver",
    "TplinkLteDriver",
    "UniFiDriver",
    "ZteLteDriver",
    "classify_network_error",
    "create_box_driver",
    "is_dns_error",
    "is_ssl_error",
]

_CELLULAR_DRIVERS: dict[str, type[Any]] = {
    OP_HUAWEI_LTE: HuaweiLteDriver,
    OP_ZTE_LTE: ZteLteDriver,
    OP_TELTONIKA: TeltonikaDriver,
    OP_GLINET: GlinetDriver,
    OP_MIKROTIK: MikrotikDriver,
    OP_ALCATEL_TCL: AlcatelTclDriver,
    OP_NOKIA_FASTMILE: NokiaFastmileDriver,
    OP_TPLINK_LTE: TplinkLteDriver,
    OP_NETGEAR_LTE: NetgearLteDriver,
}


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
            auth_token=str(config.get(CONF_APP_TOKEN) or ""),
        )

    if operator == OP_UNIFI:
        return UniFiDriver(
            session=session,
            host=host or "192.168.1.1",
            port=port,
            use_https=use_https,
            username=str(config.get(CONF_USERNAME) or "admin"),
            password=str(config.get(CONF_PASSWORD) or ""),
        )

    cellular_cls = _CELLULAR_DRIVERS.get(operator)
    if cellular_cls is not None:
        return cellular_cls(
            session=session,
            host=host or default_host,
            port=port,
            use_https=use_https,
            username=str(config.get(CONF_USERNAME) or "admin"),
            password=str(config.get(CONF_PASSWORD) or ""),
        )

    raise BoxDriverError(f"Unsupported ISP operator: {operator}")
