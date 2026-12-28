"""Tests for Ookla-style multi-stream Speedtest engine, ISP server selection, and WS API."""
from __future__ import annotations

import asyncio
import types
from typing import Any
from unittest.mock import patch

from custom_components.domolink_box import _register_websocket_commands
from custom_components.domolink_box.const import (
    CONF_HOST,
    CONF_OPERATOR,
    DOMAIN,
    VERSION,
    WS_GET_SPEEDTEST_SERVERS,
    WS_GET_SPEEDTEST_STATUS,
    WS_RUN_SPEEDTEST,
)
from custom_components.domolink_box.coordinator import DomoLinkBoxCoordinator
from custom_components.domolink_box.models import (
    BoxCapabilities,
    BoxDeviceInfo,
    BoxSnapshot,
    SpeedTestResult,
    SpeedTestServer,
    WanStatus,
    WifiStatus,
)
from custom_components.domolink_box.network_tools import (
    CLOUDFLARE_DL_URL,
    CLOUDFLARE_UL_URL,
    OOKLA_SERVERS_URL,
    async_fetch_ookla_servers,
    async_run_ookla_speedtest,
    async_run_wan_probe,
    compute_bufferbloat_grade,
)
from tests.conftest import FakeClientSession, FakeHttpResponse


def _make_coord(session: Any, operator: str = "freebox") -> DomoLinkBoxCoordinator:
    from homeassistant.config_entries import ConfigEntry

    entry = ConfigEntry(
        entry_id="entry_1",
        data={CONF_OPERATOR: operator, CONF_HOST: "192.168.1.254"},
    )
    driver = types.SimpleNamespace(
        operator=operator,
        use_https=False,
        _session=session,
    )
    hass = types.SimpleNamespace(data={})
    coord = DomoLinkBoxCoordinator(hass, entry, driver)  # type: ignore[arg-type]
    coord.data = BoxSnapshot(
        device=BoxDeviceInfo(
            operator=operator,  # type: ignore[arg-type]
            model_name="Freebox Ultra",
            firmware_version="4.9",
            serial_or_uid="FBX123",
        ),
        capabilities=BoxCapabilities(),
        wan=WanStatus(connected=True),
        wifi=WifiStatus(enabled=True),
    )
    return coord


def test_compute_bufferbloat_grade() -> None:
    """Verify bufferbloat grading thresholds A+ through D and missing values."""
    assert compute_bufferbloat_grade(10.0, 12.0, 13.0) == "A+"
    assert compute_bufferbloat_grade(10.0, 25.0, 20.0) == "A"
    assert compute_bufferbloat_grade(10.0, 50.0, 30.0) == "B"
    assert compute_bufferbloat_grade(10.0, 150.0, 80.0) == "C"
    assert compute_bufferbloat_grade(10.0, 300.0, 100.0) == "D"
    assert compute_bufferbloat_grade(None, 20.0, 20.0) == "C"
    assert compute_bufferbloat_grade(10.0, None, None) == "C"


def test_isp_server_selection_and_sorting() -> None:
    """ISP-matching servers are flagged and sorted before closer non-ISP servers."""
    sample_servers = [
        {
            "id": "101",
            "name": "Paris",
            "sponsor": "Orange France",
            "country": "France",
            "cc": "FR",
            "distance": 5.0,
            "host": "speedtest.orange.fr:8080",
            "url": "https://speedtest.orange.fr:8080/speedtest/upload.php",
        },
        {
            "id": "102",
            "name": "Paris",
            "sponsor": "Scaleway / Iliad",
            "country": "France",
            "cc": "FR",
            "distance": 25.0,
            "host": "ookla.scaleway.com:8080",
            "url": "https://ookla.scaleway.com:8080/speedtest/upload.php",
        },
        {
            "id": "103",
            "name": "Lyon",
            "sponsor": "Bouygues Telecom",
            "country": "France",
            "cc": "FR",
            "distance": 400.0,
            "host": "speedtest.bouygues.fr:8080",
            "url": "https://speedtest.bouygues.fr:8080/speedtest/upload.php",
        },
    ]

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        if url == OOKLA_SERVERS_URL:
            return FakeHttpResponse(200, sample_servers)
        return FakeHttpResponse(200, "size=123\n")

    session = FakeClientSession(handler)
    free_servers = asyncio.run(async_fetch_ookla_servers(session, operator="freebox"))  # type: ignore[arg-type]
    assert len(free_servers) == 3
    assert free_servers[0].id == "102"
    assert free_servers[0].operator_match is True
    assert free_servers[0].ping_ms is not None
    assert {free_servers[1].id, free_servers[2].id} == {"101", "103"}
    assert free_servers[1].operator_match is False

    orange_servers = asyncio.run(async_fetch_ookla_servers(session, operator="livebox"))  # type: ignore[arg-type]
    assert orange_servers[0].id == "101"
    assert orange_servers[0].operator_match is True


def test_ookla_speedtest_multistream_and_progress() -> None:
    """Multi-stream speedtest computes throughput, jitter, loaded latency, and progress."""
    payload_chunk = "X" * 65536
    events: list[tuple[str, int, float | None, float | None]] = []

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        if "latency.txt" in url:
            return FakeHttpResponse(200, "test=test")
        if method == "GET" and "random4000x4000" in url:
            return FakeHttpResponse(200, payload_chunk)
        if method == "POST" and "upload.php" in url:
            return FakeHttpResponse(200, "size=262144")
        return FakeHttpResponse(200, "ok")

    srv = SpeedTestServer(
        id="555",
        name="Paris",
        sponsor="Free Pro",
        country="France",
        cc="FR",
        distance_km=12.3,
        host="sp.free.fr:8080",
        url="https://sp.free.fr:8080/speedtest/upload.php",
        ping_ms=8.5,
        operator_match=True,
    )
    session = FakeClientSession(handler)
    res = asyncio.run(
        async_run_ookla_speedtest(
            session,  # type: ignore[arg-type]
            server=srv,
            operator="freebox",
            progress_cb=lambda p, pct, mbps, lat: events.append((p, pct, mbps, lat)),
            dl_duration_s=0.08,
            ul_duration_s=0.08,
            num_streams=2,
        )
    )
    assert res.ok is True
    assert res.server_id == "555"
    assert res.server_sponsor == "Free Pro"
    assert res.latency_ms is not None
    assert res.jitter_ms is not None
    assert res.packet_loss_pct == 0.0
    assert res.download_mbps is not None and res.download_mbps > 0
    assert res.upload_mbps is not None and res.upload_mbps > 0
    assert res.bufferbloat_grade in ("A+", "A", "B", "C", "D")
    phases = [e[0] for e in events]
    assert "server_select" in phases
    assert "ping" in phases
    assert "download" in phases
    assert "upload" in phases
    assert phases[-1] == "done"
    assert events[-1][1] == 100


def test_ookla_speedtest_cloudflare_fallback_and_wan_probe() -> None:
    """When Ookla host fails, speedtest falls back cleanly to Cloudflare."""
    called_urls: list[str] = []

    class _BytesFakeResponse(FakeHttpResponse):
        async def read(self) -> bytes:
            txt = await self.text()
            return txt.encode("utf-8")

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        called_urls.append(url)
        if "broken.example" in url:
            return _BytesFakeResponse(503, "error")
        if url == CLOUDFLARE_DL_URL or "__down" in url:
            return _BytesFakeResponse(200, "D" * 32768)
        if url == CLOUDFLARE_UL_URL:
            return _BytesFakeResponse(200, "ok")
        return _BytesFakeResponse(200, "ts=1")

    srv = SpeedTestServer(
        id="999",
        name="Broken",
        sponsor="BrokenHost",
        country="FR",
        cc="FR",
        distance_km=5.0,
        host="broken.example:8080",
        url="https://broken.example:8080/speedtest/upload.php",
    )
    session = FakeClientSession(handler)
    res = asyncio.run(
        async_run_ookla_speedtest(
            session,  # type: ignore[arg-type]
            server=srv,
            dl_duration_s=0.06,
            ul_duration_s=0.06,
            num_streams=2,
        )
    )
    assert res.ok is True
    assert any(CLOUDFLARE_DL_URL in u for u in called_urls)
    assert any(CLOUDFLARE_UL_URL in u for u in called_urls)
    assert res.download_mbps is not None and res.download_mbps > 0
    assert res.upload_mbps is not None and res.upload_mbps > 0

    # Backward-compatible async_run_wan_probe still works
    probe = asyncio.run(async_run_wan_probe(session))  # type: ignore[arg-type]
    assert probe.ok is True
    assert probe.target == "cloudflare"


def test_coordinator_lock_history_and_ws_commands() -> None:
    """Coordinator caches servers, guards concurrency with Lock, caps history at 15, and WS API works."""
    assert VERSION.startswith("4.")

    sample_servers = [
        {
            "id": "42",
            "name": "Paris",
            "sponsor": "Freebox Server",
            "country": "France",
            "cc": "FR",
            "distance": 10.0,
            "host": "free.example:8080",
            "url": "https://free.example:8080/speedtest/upload.php",
        }
    ]

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> FakeHttpResponse:
        if url == OOKLA_SERVERS_URL:
            return FakeHttpResponse(200, sample_servers)
        return FakeHttpResponse(200, "ok")

    session = FakeClientSession(handler)
    coord = _make_coord(session, operator="freebox")

    # 1. Server cache & refresh (using verified HA clientsession)
    with patch("custom_components.domolink_box.coordinator.async_get_clientsession", return_value=session):
        servers1 = asyncio.run(coord.async_get_speedtest_servers())
        assert len(servers1) == 1
        assert servers1[0].id == "42"
        calls_before = len(session.calls)
        servers2 = asyncio.run(coord.async_get_speedtest_servers(refresh=False))
        assert len(servers2) == 1
        assert len(session.calls) == calls_before  # served from cache

    # 2. History cap at 15 & lock serialization
    active_runs = 0
    max_concurrent = 0

    async def fake_speedtest(sess: Any, server: Any = None, operator: Any = None, progress_cb: Any = None) -> SpeedTestResult:
        nonlocal active_runs, max_concurrent
        active_runs += 1
        max_concurrent = max(max_concurrent, active_runs)
        if progress_cb:
            progress_cb("download", 40, 500.0, 11.0)
        await asyncio.sleep(0.02)
        active_runs -= 1
        return SpeedTestResult(
            ts_iso="2026-12-13T23:00:00+00:00",
            latency_ms=9.5,
            download_mbps=920.0,
            upload_mbps=610.0,
            jitter_ms=1.2,
            loaded_latency_dl_ms=12.0,
            loaded_latency_ul_ms=14.0,
            packet_loss_pct=0.0,
            server_id=server.id if server else "42",
            server_name="Paris",
            server_sponsor="Freebox Server",
            server_distance_km=10.0,
            bufferbloat_grade="A+",
            target="Freebox Server (Paris)",
            ok=True,
        )

    async def _run_concurrent() -> None:
        with patch("custom_components.domolink_box.coordinator.async_run_ookla_speedtest", side_effect=fake_speedtest):
            await asyncio.gather(
                coord.async_run_speedtest(server_id="42"),
                coord.async_run_speedtest(server_id="42"),
            )
            for _ in range(16):
                await coord.async_run_speedtest(server_id="42")

    asyncio.run(_run_concurrent())
    assert max_concurrent == 1
    assert len(coord.speedtest_history) == 18
    assert coord.speedtest_progress["running"] is False
    assert coord.speedtest_progress["phase"] == "done"

    snap = coord.get_admin_snapshot()
    assert snap is not None
    assert len(snap["speedtest_history"]) == 18
    assert len(snap["speedtest_servers"]) == 1
    assert snap["speedtest_progress"]["phase"] == "done"

    # 3. WS commands registration & execution
    hass = types.SimpleNamespace(data={DOMAIN: {"entry_1": coord}})
    _register_websocket_commands(hass)  # type: ignore[arg-type]
    ws_cmds = {fn.__name__: fn for fn in hass.data.get("_ws_cmds", [])}

    for fn_name in ("ws_get_speedtest_servers", "ws_get_speedtest_status", "ws_run_speedtest"):
        assert fn_name in ws_cmds
        assert getattr(ws_cmds[fn_name], "_ws_require_admin", False) is True

    sent: list[tuple[int, Any]] = []
    conn = types.SimpleNamespace(
        send_result=lambda msg_id, payload: sent.append((msg_id, payload)),
        send_error=lambda msg_id, code, err: sent.append((msg_id, {"error": code, "msg": err})),
    )

    asyncio.run(ws_cmds["ws_get_speedtest_servers"](hass, conn, {"id": 1, "type": WS_GET_SPEEDTEST_SERVERS}))
    assert sent[-1][1]["servers"][0]["id"] == "42"

    asyncio.run(ws_cmds["ws_get_speedtest_status"](hass, conn, {"id": 2, "type": WS_GET_SPEEDTEST_STATUS}))
    assert len(sent[-1][1]["history"]) == 18
    assert sent[-1][1]["last_speedtest"]["bufferbloat_grade"] == "A+"

    with patch("custom_components.domolink_box.coordinator.async_run_ookla_speedtest", side_effect=fake_speedtest):
        asyncio.run(ws_cmds["ws_run_speedtest"](hass, conn, {"id": 3, "type": WS_RUN_SPEEDTEST, "server_id": "42"}))
    assert sent[-1][1]["ok"] is True
    assert sent[-1][1]["upload_mbps"] == 610.0
    assert sent[-1][1]["server_id"] == "42"
