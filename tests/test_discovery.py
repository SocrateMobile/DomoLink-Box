"""Unit tests for automatic LAN ISP router discovery."""
from __future__ import annotations

import asyncio

from custom_components.domolink_box.const import OP_BBOX, OP_FREEBOX, OP_LIVEBOX, OP_SFR
from custom_components.domolink_box.discovery import async_discover_isp_box
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_discover_freebox_and_deduplicate_mdns_and_ip() -> None:
    """Freebox responding on both mafreebox.freebox.fr and 192.168.1.254 is deduplicated."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url in ("http://mafreebox.freebox.fr/api_version", "http://192.168.1.254/api_version"):
            return FakeHttpResponse(
                200,
                {
                    "uid": "fbx_ultra_998877",
                    "box_model_name": "Freebox v9 (r1)",
                    "api_version": "12.1",
                    "api_domain": "mafreebox.freebox.fr",
                },
            )
        return FakeHttpResponse(404, "Not found")

    found = asyncio.run(async_discover_isp_box(FakeClientSession(handler)))  # type: ignore[arg-type]
    assert len(found) == 1
    assert found[0].operator == OP_FREEBOX
    assert found[0].host == "mafreebox.freebox.fr"
    assert found[0].model_name == "Freebox v9 (r1)"
    assert found[0].api_version == "v12"


def test_discover_orange_livebox() -> None:
    """Livebox responding on 192.168.1.1/ws is detected as OP_LIVEBOX."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if method == "POST" and url == "http://192.168.1.1/ws":
            return FakeHttpResponse(
                200,
                {
                    "status": {
                        "Manufacturer": "Sagemcom",
                        "ProductClass": "Livebox 6",
                        "SerialNumber": "LB6_SN1234",
                    }
                },
            )
        return FakeHttpResponse(404, "")

    found = asyncio.run(async_discover_isp_box(FakeClientSession(handler)))  # type: ignore[arg-type]
    assert len(found) == 1
    assert found[0].operator == OP_LIVEBOX
    assert found[0].model_name == "Livebox 6"


def test_discover_bouygues_bbox() -> None:
    """Bbox responding on https://mabbox.bytel.fr/api/v1/device/summary is detected."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url == "https://mabbox.bytel.fr/api/v1/device/summary":
            return FakeHttpResponse(
                200,
                [{"device": {"modelname": "F@st5688b", "serialnumber": "BYT9988", "running": 1}}],
            )
        return FakeHttpResponse(404, "")

    found = asyncio.run(async_discover_isp_box(FakeClientSession(handler)))  # type: ignore[arg-type]
    assert len(found) == 1
    assert found[0].operator == OP_BBOX
    assert found[0].use_https is True
    assert "Bbox" in found[0].model_name


def test_discover_sfr_box_xml() -> None:
    """SFR Box responding with XML on /api/1.0/?method=system.getInfo is detected."""
    xml_body = '<?xml version="1.0"?><rsp stat="ok"><system product_id="NB6VAC-FXC-r0" mac_addr="AA:BB:CC:11:22:33"/></rsp>'

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url == "http://192.168.1.1/api/1.0/?method=system.getInfo":
            return FakeHttpResponse(200, xml_body)
        return FakeHttpResponse(404, "")

    found = asyncio.run(async_discover_isp_box(FakeClientSession(handler)))  # type: ignore[arg-type]
    assert len(found) == 1
    assert found[0].operator == OP_SFR
    assert "NB6VAC" in found[0].model_name


def test_discover_ignores_unrelated_lan_http_servers() -> None:
    """Non-router HTTP responses (e.g., NAS or AV receiver HTML) return empty list cleanly."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        return FakeHttpResponse(200, "<html><title>Onkyo TX-NR656</title></html>")

    found = asyncio.run(async_discover_isp_box(FakeClientSession(handler)))  # type: ignore[arg-type]
    assert found == []


def test_discover_livebox_https_and_livebox_home() -> None:
    """Livebox forcing HTTPS (443) on livebox.home is detected with ssl=False and use_https=True."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        assert kwargs.get("ssl") is False
        if method == "POST" and url == "https://livebox.home/ws":
            return FakeHttpResponse(
                200,
                {"status": {"Manufacturer": "Sagemcom", "ProductClass": "Livebox 7", "SerialNumber": "LB7_HTTPS"}},
            )
        return FakeHttpResponse(404, "")

    found = asyncio.run(async_discover_isp_box(FakeClientSession(handler)))  # type: ignore[arg-type]
    assert len(found) == 1
    assert found[0].operator == OP_LIVEBOX
    assert found[0].host == "livebox.home"
    assert found[0].port == 443
    assert found[0].use_https is True


def test_discover_sfr_box8_https_on_192_168_0_1() -> None:
    """SFR Box 8 forcing HTTPS (443) on 192.168.0.1 is detected with ssl=False and use_https=True."""
    xml_body = '<?xml version="1.0"?><rsp stat="ok"><system product_id="SFR-Box-8" mac_addr="11:22:33:44:55:66"/></rsp>'

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        assert kwargs.get("ssl") is False
        if url == "https://192.168.0.1/api/1.0/?method=system.getInfo":
            return FakeHttpResponse(200, xml_body)
        return FakeHttpResponse(404, "")

    found = asyncio.run(async_discover_isp_box(FakeClientSession(handler)))  # type: ignore[arg-type]
    assert len(found) == 1
    assert found[0].operator == OP_SFR
    assert found[0].host == "192.168.0.1"
    assert found[0].port == 443
    assert found[0].use_https is True
