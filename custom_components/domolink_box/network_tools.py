"""Local network diagnostic tools: Wake-on-LAN Magic Packet and bounded WAN probe."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
import time

import aiohttp

from .models import SpeedTestResult, utc_now_iso


def build_wol_magic_packet(mac: str) -> bytes:
    """Validate MAC address and build a 102-byte Wake-on-LAN magic packet."""
    clean = mac.strip().replace(":", "").replace("-", "").replace(".", "")
    if len(clean) != 12:
        raise ValueError(f"Invalid MAC address for WoL: {mac}")
    try:
        mac_bytes = bytes.fromhex(clean)
    except ValueError as err:
        raise ValueError(f"Invalid hex MAC address for WoL: {mac}") from err
    return b"\xff" * 6 + mac_bytes * 16


def _send_udp_packet_sync(packet: bytes, broadcast_ip: str, port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast_ip, port))


async def async_send_wol(
    mac: str, broadcast_ip: str = "255.255.255.255", port: int = 9
) -> None:
    """Send a Wake-on-LAN UDP magic packet without blocking the event loop."""
    packet = build_wol_magic_packet(mac)
    await asyncio.to_thread(_send_udp_packet_sync, packet, broadcast_ip, port)


async def async_run_wan_probe(session: aiohttp.ClientSession) -> SpeedTestResult:
    """Measure WAN HTTP latency and a bounded 1 MB throughput probe on demand."""
    latency_ms: float | None = None
    download_mbps: float | None = None
    target = "https://speed.cloudflare.com/__down?bytes=1000000"

    try:
        t0 = time.monotonic()
        async with session.get(
            "https://www.cloudflare.com/cdn-cgi/trace",
            ssl=False,
            timeout=aiohttp.ClientTimeout(total=5),
        ) as resp:
            await resp.read()
            if resp.status < 400:
                latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
    except Exception:
        latency_ms = None

    try:
        t1 = time.monotonic()
        async with session.get(
            target,
            ssl=False,
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            payload = await resp.read()
            elapsed = max(0.001, time.monotonic() - t1)
            if resp.status < 400 and len(payload) > 0:
                download_mbps = round((len(payload) * 8.0) / (elapsed * 1_000_000.0), 2)
    except Exception:
        download_mbps = None

    return SpeedTestResult(
        ts_iso=utc_now_iso(),
        latency_ms=latency_ms,
        download_mbps=download_mbps,
        target="cloudflare",
        ok=(latency_ms is not None or download_mbps is not None),
    )


def is_ipv4_address(value: str | None) -> bool:
    """Return True if value is a valid IPv4 address string."""
    if not value:
        return False
    try:
        return isinstance(ipaddress.ip_address(value.strip()), ipaddress.IPv4Address)
    except ValueError:
        return False


async def _measure_tcp_ping_ms(timeout: float = 1.5) -> float | None:
    """Measure TCP handshake RTT in ms to public anycast resolvers without ICMP."""
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            t0 = time.monotonic()
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port),
                timeout=timeout,
            )
            rtt = round((time.monotonic() - t0) * 1000.0, 2)
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=0.3)
            except Exception:
                pass
            return rtt
        except Exception:
            continue
    return None


async def _check_dns_resolution(timeout: float = 1.5) -> bool:
    """Verify local DNS resolution works."""
    loop = asyncio.get_running_loop()
    for hostname in ("one.one.one.one", "cloudflare.com"):
        try:
            res = await asyncio.wait_for(
                loop.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM),
                timeout=timeout,
            )
            if res:
                return True
        except Exception:
            continue
    return False


async def async_probe_ping_and_dns(timeout: float = 1.5) -> tuple[float | None, bool]:
    """Run lightweight concurrent WAN ping and DNS resolution checks."""
    ping_ms, dns_ok = await asyncio.gather(
        _measure_tcp_ping_ms(timeout=timeout),
        _check_dns_resolution(timeout=timeout),
    )
    return ping_ms, bool(dns_ok)
