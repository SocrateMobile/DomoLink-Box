"""Unit tests for FreeboxDriver."""
from __future__ import annotations

import asyncio
import socket

import pytest

from custom_components.domolink_box.drivers.base import BoxDnsError
from custom_components.domolink_box.drivers.freebox import FreeboxDriver, compute_freebox_hmac
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_freebox_hmac_and_snapshot_and_relogin() -> None:
    """Verify HMAC-SHA1 login, automatic relogin on auth_required, and BoxSnapshot parsing."""
    expired_once = {"triggered": False}

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url.endswith("/login/"):
            return FakeHttpResponse(200, {"success": True, "result": {"challenge": "ch_123"}})
        if url.endswith("/login/session/"):
            sent_pwd = (kwargs.get("json") or {}).get("password")
            assert sent_pwd == compute_freebox_hmac("tok_secret", "ch_123")
            return FakeHttpResponse(200, {"success": True, "result": {"session_token": "sess_abc"}})
        if url.endswith("/connection/"):
            if not expired_once["triggered"]:
                expired_once["triggered"] = True
                return FakeHttpResponse(200, {"success": False, "error_code": "auth_required", "msg": "Expired"})
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": {
                        "state": "up",
                        "media": "ftth",
                        "ipv4": "82.64.10.20",
                        "rate_down": 1250000,  # 10,000 kbps
                        "rate_up": 250000,     # 2,000 kbps
                        "bandwidth_down": 8000000000,
                    },
                },
            )
        if url.endswith("/system/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": {
                        "model_info": {"pretty_name": "Freebox Ultra"},
                        "firmware_version": "4.8.15",
                        "serial": "FBX_SN_01",
                        "uptime_val": 7200,
                        "sensors": [{"id": "temp_cpu", "value": 51.4}],
                    },
                },
            )
        if url.endswith("/wifi/config/"):
            if method == "PUT":
                return FakeHttpResponse(200, {"success": True, "result": kwargs.get("json")})
            return FakeHttpResponse(200, {"success": True, "result": {"enabled": True}})
        if url.endswith("/wifi/bss/"):
            return FakeHttpResponse(
                200,
                {"success": True, "result": [{"config": {"enabled": True, "ssid": "Freebox-Maison"}}]},
            )
        if url.endswith("/wifi/custom_key/"):
            return FakeHttpResponse(
                200,
                {"success": True, "result": [{"id": 7, "params": {"key": "GuestPass123"}}]},
            )
        if url.endswith("/lan/browser/pub/"):
            return FakeHttpResponse(
                200,
                {
                    "success": True,
                    "result": [
                        {
                            "primary_name": "MacBook-JF",
                            "active": True,
                            "l2ident": {"id": "aa:bb:cc:dd:ee:01"},
                            "l3connectivities": [{"af": "ipv4", "addr": "192.168.1.42", "reachable": True}],
                            "access_point": {"connectivity_type": "wifi", "wifi_information": {"signal": -54}},
                        }
                    ],
                },
            )
        if url.endswith("/call/log/"):
            return FakeHttpResponse(
                200,
                {"success": True, "result": [{"type": "missed", "number": "0601020304", "datetime": 1700000000, "duration": 0}]},
            )
        if url.endswith("/system/reboot/"):
            return FakeHttpResponse(200, {"success": True, "result": {}})
        return FakeHttpResponse(404, {"success": False})

    sess = FakeClientSession(handler)
    drv = FreeboxDriver(sess, host="mafreebox.freebox.fr", app_token="tok_secret")  # type: ignore[arg-type]

    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.device.model_name == "Freebox Ultra"
    assert snap.device.cpu_temp_c == 51.4
    assert snap.wan.connected is True
    assert snap.wan.rate_down_kbps == 10000.0
    assert snap.wan.rate_up_kbps == 2000.0
    assert snap.wifi.enabled is True
    assert snap.wifi.guest_enabled is True
    assert snap.wifi.guest_key == "GuestPass123"
    assert snap.active_hosts_count == 1
    assert snap.missed_calls_count == 1

    asyncio.run(drv.async_set_wifi(False))
    asyncio.run(drv.async_reboot())


def test_freebox_https_local_ip_disables_ssl_and_dns_failure_raises_box_dns_error() -> None:
    """Freebox HTTPS on local IP passes ssl=False; DNS failure on mafreebox.freebox.fr raises BoxDnsError."""

    def https_handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        assert kwargs.get("ssl") is False
        assert url == "https://192.168.0.254/api/v11/login/authorize/"
        return FakeHttpResponse(200, {"success": True, "result": {"app_token": "tok_1", "track_id": 42}})

    app_token, track_id = asyncio.run(
        FreeboxDriver.async_request_authorization(
            FakeClientSession(https_handler),  # type: ignore[arg-type]
            host="192.168.0.254",
            port=443,
            use_https=True,
            api_version="v11",
        )
    )
    assert app_token == "tok_1"
    assert track_id == 42

    def dns_fail(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        raise socket.gaierror(-2, "Name or service not known")

    with pytest.raises(BoxDnsError):
        asyncio.run(
            FreeboxDriver.async_request_authorization(
                FakeClientSession(dns_fail),  # type: ignore[arg-type]
                host="mafreebox.freebox.fr",
                port=80,
                use_https=False,
                api_version="v11",
            )
        )


def test_freebox_insufficient_rights_on_optional_endpoints_does_not_fail_auth() -> None:
    """Verify freshly paired Freebox apps with default rights don't fail with BoxAuthError."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url.endswith("/login/"):
            return FakeHttpResponse(200, {"success": True, "result": {"challenge": "ch1"}})
        if url.endswith("/login/session/"):
            return FakeHttpResponse(200, {"success": True, "result": {"session_token": "s1"}})
        if url.endswith("/connection/"):
            return FakeHttpResponse(200, {"success": True, "result": {"state": "up", "media": "ftth"}})
        if url.endswith("/system/"):
            return FakeHttpResponse(200, {"success": True, "result": {"board_name": "fbx9", "serial": "FBX9"}})
        return FakeHttpResponse(
            200,
            {"success": False, "error_code": "insufficient_rights", "msg": "Permission denied"},
        )

    drv = FreeboxDriver(FakeClientSession(handler), app_token="tok_default")  # type: ignore[arg-type]
    snap = asyncio.run(drv.async_fetch_snapshot())
    assert snap.device.model_name == "fbx9"
    assert snap.wan.connected is True
    assert snap.calls == []
    assert snap.players == []


def test_freebox_retries_empty_non_json_body() -> None:
    """Freebox Pop transient empty body on GET connection/ is retried cleanly without failing."""
    import asyncio

    class _EmptyThenJsonResp:
        def __init__(self, status: int, body: str) -> None:
            self.status = status
            self._body = body

        async def text(self) -> str:
            return self._body

        async def __aenter__(self) -> "_EmptyThenJsonResp":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

    calls = {"n": 0}

    class _FlakySession:
        def request(self, method: str, url: str, **kwargs: object) -> _EmptyThenJsonResp:
            calls["n"] += 1
            if calls["n"] == 1:
                return _EmptyThenJsonResp(200, "")
            return _EmptyThenJsonResp(200, '{"success": true, "result": {"state": "up"}}')

    drv = FreeboxDriver(_FlakySession(), app_token="tok")  # type: ignore[arg-type]
    drv.session_token = "sess"
    res = asyncio.run(drv._raw_request("GET", "connection/"))
    assert calls["n"] == 2
    assert res["result"]["state"] == "up"


def test_freebox_player_pop_classified_as_tv_player_not_repeater() -> None:
    """Freebox Player Pop (Android TV) is classified in players and never as a Wi-Fi repeater."""
    import asyncio
    from unittest.mock import AsyncMock

    drv = FreeboxDriver(session=None, app_token="tok")  # type: ignore[arg-type]
    drv.session_token = "sess"

    async def fake_raw(method: str, path: str, **kwargs):
        if path == "connection/":
            return {"success": True, "result": {"state": "up", "media": "ftth"}}
        if path == "system/":
            return {"success": True, "result": {"board_name": "fbxgw9r", "firmware_version": "4.8.15", "serial": "FBX9"}}
        return {"success": True, "result": None}

    async def fake_opt(path: str):
        if path == "lan/browser/pub/":
            return [
                {
                    "id": "ether-aa:bb:cc:dd:ee:01",
                    "primary_name": "Freebox Player Pop",
                    "host_type": "set_top_box",
                    "vendor_name": "Freebox SAS",
                    "active": True,
                    "l2ident": {"id": "AA:BB:CC:DD:EE:01"},
                    "l3connectivities": [{"af": "ipv4", "addr": "192.168.1.40"}],
                },
                {
                    "id": "ether-38:07:16:b2:bd:cb",
                    "primary_name": "Répéteur Wifi Entrée",
                    "host_type": "freebox_wifi",
                    "vendor_name": "Freebox SAS",
                    "active": True,
                    "l2ident": {"id": "38:07:16:B2:BD:CB"},
                    "l3connectivities": [{"af": "ipv4", "addr": "192.168.1.145"}],
                },
            ]
        return None

    drv._raw_request = AsyncMock(side_effect=fake_raw)  # type: ignore[method-assign]
    drv._optional_get = AsyncMock(side_effect=fake_opt)  # type: ignore[method-assign]

    snap = asyncio.run(drv.async_fetch_snapshot())
    assert len(snap.repeaters) == 1
    assert snap.repeaters[0].name == "Répéteur Wifi Entrée"
    assert len(snap.players) == 1
    assert snap.players[0].name == "Freebox Player Pop"
    assert snap.players[0].model == "Freebox Player Pop"


