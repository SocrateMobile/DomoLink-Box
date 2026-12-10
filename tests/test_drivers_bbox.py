"""Unit tests for BboxDriver."""
from __future__ import annotations

import asyncio
import socket

import pytest

from custom_components.domolink_box.drivers.base import BoxDnsError
from custom_components.domolink_box.drivers.bbox import BboxDriver
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_bbox_cookie_auth_led_and_reboot() -> None:
    """Verify Bbox /api/v1 login, snapshot parsing, LED toggle, and btoken reboot."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url.endswith("/api/v1/login"):
            return FakeHttpResponse(200, {}, cookies={"BBOX_ID": "cookie_99"})
        if url.endswith("/api/v1/device"):
            return FakeHttpResponse(
                200,
                [{"device": {"modelname": "Bbox Ultym Wi-Fi 7", "mainfirmwareversion": "24.3.8", "serialnumber": "BBX77", "uptime": 86400, "temperature": {"current": 44.2}}}],
            )
        if url.endswith("/api/v1/wan/ip"):
            return FakeHttpResponse(200, [{"wan": {"ip": {"address": "176.150.1.2", "state": "Up", "linktype": "FTTH"}}}])
        if url.endswith("/api/v1/wan/ip/stats"):
            return FakeHttpResponse(200, [{"wan": {"ip": {"stats": {"rx": {"bandwidth": 88000}, "tx": {"bandwidth": 21000}}}}}])
        if url.endswith("/api/v1/wireless"):
            if method == "PUT":
                return FakeHttpResponse(200, {})
            return FakeHttpResponse(
                200,
                [{"wireless": {"radio": {"24": {"enable": 1}, "5": {"enable": 1}}, "ssid": {"24": {"ssid": "Bbox-WiFi7"}, "guest": {"enable": 0, "ssid": "Bbox-Inv"}}}}],
            )
        if url.endswith("/api/v1/hosts"):
            return FakeHttpResponse(
                200,
                [{"hosts": {"list": [{"macaddress": "aa:11:22:33:44:55", "hostname": "iPhone", "ipaddress": "192.168.1.15", "active": 1, "link": "Wifi 5"}]}}],
            )
        if url.endswith("/api/v1/device/display"):
            return FakeHttpResponse(200, [{"display": {"luminosity": 100}}])
        if url.endswith("/api/v1/voip/fullcalllog"):
            return FakeHttpResponse(200, [{"calllog": [{"answered": 1, "type": "in", "number": "0987654321", "date": 1700000100, "duree": 65}]}])
        if url.endswith("/api/v1/device/token"):
            return FakeHttpResponse(200, [{"device": {"token": "btok_xyz"}}])
        if "/api/v1/device/reboot" in url:
            assert (kwargs.get("params") or {}).get("btoken") == "btok_xyz"
            return FakeHttpResponse(200, {})
        return FakeHttpResponse(404, {})

    sess = FakeClientSession(handler)
    drv = BboxDriver(sess, host="mabbox.bytel.fr", password="secret")  # type: ignore[arg-type]

    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.device.model_name == "Bbox Ultym Wi-Fi 7"
    assert snap.device.cpu_temp_c == 44.2
    assert snap.device.led_enabled is True
    assert snap.capabilities.supports_led_toggle is True
    assert snap.wan.rate_down_kbps == 88000.0
    assert snap.active_wifi_hosts_count == 1
    assert snap.missed_calls_count == 0

    asyncio.run(drv.async_set_led(False))
    asyncio.run(drv.async_reboot())


def test_bbox_ip_redirect_302_to_mabbox_dns_failure_raises_box_dns_error() -> None:
    """When Bbox on 192.168.1.254 returns 302 -> https://mabbox.bytel.fr:443/... and DNS fails, raise BoxDnsError."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        assert kwargs.get("ssl") is False
        if url == "https://192.168.1.254/api/v1/login":
            return FakeHttpResponse(
                302,
                "",
                headers={"Location": "https://mabbox.bytel.fr:443/api/v1/login"},
            )
        if url == "https://mabbox.bytel.fr:443/api/v1/login":
            raise socket.gaierror(-2, "Name or service not known")
        return FakeHttpResponse(404, {})

    sess = FakeClientSession(handler)
    drv = BboxDriver(sess, host="192.168.1.254", port=443, use_https=True, password="secret")  # type: ignore[arg-type]

    with pytest.raises(BoxDnsError) as exc_info:
        asyncio.run(drv.async_authenticate())
    assert "mabbox.bytel.fr" in str(exc_info.value)


def test_bbox_ip_redirect_302_to_mabbox_succeeds_when_dns_works() -> None:
    """When Bbox on 192.168.1.254 returns 302 -> https://mabbox.bytel.fr:443/... and DNS resolves, login succeeds."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        assert kwargs.get("ssl") is False
        if url == "http://192.168.1.254/api/v1/login":
            return FakeHttpResponse(
                302,
                "",
                headers={"Location": "https://mabbox.bytel.fr:443/api/v1/login"},
            )
        if url == "https://mabbox.bytel.fr:443/api/v1/login":
            assert (kwargs.get("data") or {}).get("password") == "secret"
            return FakeHttpResponse(200, {}, cookies={"BBOX_ID": "cookie_redir"})
        return FakeHttpResponse(404, {})

    sess = FakeClientSession(handler)
    drv = BboxDriver(sess, host="192.168.1.254", port=80, use_https=False, password="secret")  # type: ignore[arg-type]

    asyncio.run(drv.async_authenticate())
    assert drv.use_https is True
    assert drv.host == "mabbox.bytel.fr"
    assert drv.port == 443
