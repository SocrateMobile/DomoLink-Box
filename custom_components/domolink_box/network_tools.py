"""Local network diagnostic tools: Wake-on-LAN Magic Packet, Ookla Speedtest, and WAN probes."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
import inspect
import ipaddress
import re
import shutil
import socket
import statistics
import time
from typing import Any

import aiohttp

from .models import SpeedTestResult, SpeedTestServer, utc_now_iso

OOKLA_SERVERS_URL = "https://www.speedtest.net/api/js/servers?engine=js&https_functional=true&limit=25"
CLOUDFLARE_TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"
CLOUDFLARE_DL_URL = "https://speed.cloudflare.com/__down?bytes=25000000"
CLOUDFLARE_UL_URL = "https://speed.cloudflare.com/__up"
_DEFAULT_HEADERS = {"User-Agent": "DomoLink-Box/2.4.0"}

ISP_SERVER_KEYWORDS: dict[str, tuple[str, ...]] = {
    "freebox": ("free", "iliad", "proxad", "scaleway"),
    "free": ("free", "iliad", "proxad", "scaleway"),
    "livebox": ("orange", "wanadoo", "france telecom"),
    "orange": ("orange", "wanadoo", "france telecom"),
    "sosh": ("orange", "wanadoo", "france telecom"),
    "bbox": ("bouygues", "bbox", "bytel"),
    "bouygues": ("bouygues", "bbox", "bytel"),
    "sfr": ("sfr", "numericable", "completel", "altice"),
    "red": ("sfr", "numericable", "completel", "altice"),
}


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


def compute_bufferbloat_grade(
    idle_ms: float | None,
    loaded_dl_ms: float | None,
    loaded_ul_ms: float | None,
) -> str:
    """Compute bufferbloat grade (A+..D) from idle vs loaded latency."""
    loaded_vals = [v for v in (loaded_dl_ms, loaded_ul_ms) if v is not None]
    if idle_ms is None or not loaded_vals:
        return "C"
    delta = max(0.0, max(loaded_vals) - idle_ms)
    if delta < 5.0:
        return "A+"
    if delta < 30.0:
        return "A"
    if delta < 60.0:
        return "B"
    if delta < 200.0:
        return "C"
    return "D"


def _server_base_url(server: SpeedTestServer) -> str:
    """Return base directory URL for an Ookla speedtest server."""
    url = (server.url or "").strip()
    if url:
        if "://" in url:
            scheme, rest = url.split("://", 1)
            if "/" in rest:
                return f"{scheme}://{rest.rsplit('/', 1)[0]}"
        return url.rstrip("/")
    host = (server.host or "").strip()
    if host:
        return f"https://{host}/speedtest"
    return ""


async def _emit_progress(
    progress_cb: Callable[[str, int, float | None, float | None], Any] | None,
    phase: str,
    progress_pct: int,
    live_mbps: float | None,
    live_latency_ms: float | None,
) -> None:
    """Invoke sync or async progress callback safely."""
    if progress_cb is None:
        return
    try:
        ret = progress_cb(phase, progress_pct, live_mbps, live_latency_ms)
        if inspect.isawaitable(ret):
            await ret
    except Exception:
        pass


async def _http_latency_probe_ms(
    session: aiohttp.ClientSession,
    url: str,
    timeout: float = 2.0,
) -> float | None:
    """Measure a single HTTP GET RTT in milliseconds."""
    try:
        t0 = time.monotonic()
        async with session.get(
            url,
            headers=_DEFAULT_HEADERS,
            ssl=False,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            await _read_response_len(resp, time.monotonic() + timeout)
            if resp.status < 500:
                return round((time.monotonic() - t0) * 1000.0, 2)
    except Exception:
        return None
    return None


async def _read_response_len(
    resp: Any,
    deadline: float,
    on_chunk: Callable[[int], None] | None = None,
) -> int:
    """Read response bytes up to deadline, supporting both aiohttp and test doubles."""
    content = getattr(resp, "content", None)
    if content is not None and hasattr(content, "iter_chunked"):
        total = 0
        async for chunk in content.iter_chunked(65536):
            n = len(chunk)
            total += n
            if on_chunk is not None and n > 0:
                on_chunk(n)
            if time.monotonic() >= deadline:
                break
        return total
    if hasattr(resp, "read"):
        data = await resp.read()
        n = len(data)
        if on_chunk is not None and n > 0:
            on_chunk(n)
        return n
    if hasattr(resp, "text"):
        txt = await resp.text()
        n = len(txt.encode("utf-8", errors="ignore"))
        if on_chunk is not None and n > 0:
            on_chunk(n)
        return n
    return 0


async def _ping_ookla_server(
    session: aiohttp.ClientSession,
    server: SpeedTestServer,
) -> None:
    """Populate server.ping_ms using a quick HTTP probe."""
    base = _server_base_url(server)
    if not base:
        return
    server.ping_ms = await _http_latency_probe_ms(session, f"{base}/latency.txt", timeout=1.5)


async def async_fetch_ookla_servers(
    session: aiohttp.ClientSession,
    operator: str | None = None,
    limit: int = 20,
) -> list[SpeedTestServer]:
    """Fetch Ookla speedtest servers, mark ISP matches, and ping top candidates."""
    try:
        async with session.get(
            OOKLA_SERVERS_URL,
            headers=_DEFAULT_HEADERS,
            ssl=False,
            timeout=aiohttp.ClientTimeout(total=6),
        ) as resp:
            if resp.status >= 400:
                return []
            raw = await resp.json(content_type=None)
    except Exception:
        return []

    if not isinstance(raw, list):
        return []

    op_lower = (operator or "").strip().lower()
    keywords = ISP_SERVER_KEYWORDS.get(op_lower, ())
    if not keywords and op_lower:
        for key, kws in ISP_SERVER_KEYWORDS.items():
            if key in op_lower:
                keywords = kws
                break
    servers: list[SpeedTestServer] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("id") or "").strip()
        if not sid:
            continue
        name = str(item.get("name") or "")
        sponsor = str(item.get("sponsor") or "")
        host = str(item.get("host") or "")
        haystack = f"{sponsor} {name} {host}".lower()
        op_match = any(kw in haystack for kw in keywords) if keywords else False
        try:
            dist = float(item.get("distance") or 0.0)
        except (TypeError, ValueError):
            dist = 0.0
        servers.append(
            SpeedTestServer(
                id=sid,
                name=name,
                sponsor=sponsor,
                country=str(item.get("country") or ""),
                cc=str(item.get("cc") or ""),
                distance_km=round(dist, 1),
                host=host,
                url=str(item.get("url") or ""),
                operator_match=op_match,
            )
        )

    if not servers:
        return []

    servers.sort(key=lambda s: (not s.operator_match, s.distance_km))
    top_candidates = servers[:8]
    await asyncio.gather(*(_ping_ookla_server(session, srv) for srv in top_candidates))

    servers.sort(
        key=lambda s: (
            not s.operator_match,
            s.ping_ms if s.ping_ms is not None else 9999.0,
            s.distance_km,
        )
    )
    return servers[:limit]


async def _measure_idle_ping(
    session: aiohttp.ClientSession,
    probe_url: str,
    fallback_url: str,
    samples: int = 6,
) -> tuple[float | None, float | None, float | None]:
    """Measure idle latency (ms), jitter (ms), and packet loss (%)."""
    rtts: list[float] = []
    failures = 0
    active_url = probe_url
    for idx in range(samples):
        rtt = await _http_latency_probe_ms(session, active_url, timeout=2.0)
        if rtt is None and idx == 0 and active_url != fallback_url:
            active_url = fallback_url
            rtt = await _http_latency_probe_ms(session, active_url, timeout=2.0)
        if rtt is None:
            failures += 1
        else:
            rtts.append(rtt)

    loss_pct = round((failures / samples) * 100.0, 1)
    if not rtts:
        return None, None, loss_pct
    latency_ms = round(min(rtts), 1)
    if len(rtts) >= 2:
        diffs = [abs(rtts[i] - rtts[i - 1]) for i in range(1, len(rtts))]
        jitter_ms = round(sum(diffs) / len(diffs), 2)
    else:
        jitter_ms = 0.0
    return latency_ms, jitter_ms, loss_pct


async def _run_multistream_download(
    session: aiohttp.ClientSession,
    primary_url: str,
    probe_url: str,
    duration_s: float,
    num_streams: int,
    progress_cb: Callable[[str, int, float | None, float | None], Any] | None,
) -> tuple[float | None, float | None]:
    """Run bounded multi-stream download with concurrent loaded latency probes."""
    total_bytes = 0
    loaded_rtts: list[float] = []
    active_url = primary_url
    fallback_switched = False
    start = time.monotonic()
    deadline = start + max(0.05, duration_s)
    done_evt = asyncio.Event()

    def _add_bytes(n: int) -> None:
        nonlocal total_bytes
        total_bytes += n

    async def _worker(stream_idx: int) -> None:
        nonlocal active_url, fallback_switched
        while time.monotonic() < deadline:
            url = active_url
            try:
                async with session.get(
                    url,
                    headers=_DEFAULT_HEADERS,
                    ssl=False,
                    timeout=aiohttp.ClientTimeout(total=max(3.0, duration_s + 2.0)),
                ) as resp:
                    if resp.status < 400:
                        nbytes = await _read_response_len(resp, deadline, on_chunk=_add_bytes)
                        if nbytes > 0:
                            continue
            except Exception:
                pass
            if not fallback_switched and active_url != CLOUDFLARE_DL_URL:
                fallback_switched = True
                active_url = CLOUDFLARE_DL_URL
                continue
            if stream_idx == 0:
                await asyncio.sleep(0.02)
            break

    async def _probe_and_report() -> None:
        while not done_evt.is_set() and time.monotonic() < deadline:
            rtt = await _http_latency_probe_ms(session, probe_url, timeout=1.5)
            if rtt is not None:
                loaded_rtts.append(rtt)
            elapsed = max(0.001, time.monotonic() - start)
            live_mbps = round((total_bytes * 8.0) / (elapsed * 1_000_000.0), 2) if total_bytes > 0 else None
            pct = min(54, 15 + int((elapsed / max(0.05, duration_s)) * 40))
            await _emit_progress(progress_cb, "download", pct, live_mbps, rtt)
            await asyncio.sleep(min(0.25, max(0.05, duration_s / 6.0)))

    probe_task = asyncio.create_task(_probe_and_report())
    try:
        await asyncio.gather(*(_worker(i) for i in range(max(1, num_streams))))
    finally:
        done_evt.set()
        await probe_task

    elapsed = max(0.001, time.monotonic() - start)
    dl_mbps = round((total_bytes * 8.0) / (elapsed * 1_000_000.0), 2) if total_bytes > 0 else None
    loaded_dl_ms = round(statistics.median(loaded_rtts), 1) if loaded_rtts else None
    await _emit_progress(progress_cb, "download", 55, dl_mbps, loaded_dl_ms)
    return dl_mbps, loaded_dl_ms


async def _run_multistream_upload(
    session: aiohttp.ClientSession,
    primary_url: str,
    probe_url: str,
    duration_s: float,
    num_streams: int,
    progress_cb: Callable[[str, int, float | None, float | None], Any] | None,
) -> tuple[float | None, float | None]:
    """Run bounded multi-stream upload with concurrent loaded latency probes."""
    payload = b"0" * 262_144  # 256 KiB chunk per POST
    total_bytes = 0
    loaded_rtts: list[float] = []
    active_url = primary_url
    fallback_switched = False
    start = time.monotonic()
    deadline = start + max(0.05, duration_s)
    done_evt = asyncio.Event()

    async def _worker(stream_idx: int) -> None:
        nonlocal total_bytes, active_url, fallback_switched
        while time.monotonic() < deadline:
            url = active_url
            try:
                async with session.post(
                    url,
                    data=payload,
                    headers=_DEFAULT_HEADERS,
                    ssl=False,
                    timeout=aiohttp.ClientTimeout(total=max(3.0, duration_s + 2.0)),
                ) as resp:
                    await _read_response_len(resp, deadline)
                    if resp.status < 400:
                        total_bytes += len(payload)
                        continue
            except Exception:
                pass
            if not fallback_switched and active_url != CLOUDFLARE_UL_URL:
                fallback_switched = True
                active_url = CLOUDFLARE_UL_URL
                continue
            if stream_idx == 0:
                await asyncio.sleep(0.02)
            break

    async def _probe_and_report() -> None:
        while not done_evt.is_set() and time.monotonic() < deadline:
            rtt = await _http_latency_probe_ms(session, probe_url, timeout=1.5)
            if rtt is not None:
                loaded_rtts.append(rtt)
            elapsed = max(0.001, time.monotonic() - start)
            live_mbps = round((total_bytes * 8.0) / (elapsed * 1_000_000.0), 2) if total_bytes > 0 else None
            pct = min(94, 55 + int((elapsed / max(0.05, duration_s)) * 40))
            await _emit_progress(progress_cb, "upload", pct, live_mbps, rtt)
            await asyncio.sleep(min(0.25, max(0.05, duration_s / 6.0)))

    probe_task = asyncio.create_task(_probe_and_report())
    try:
        await asyncio.gather(*(_worker(i) for i in range(max(1, num_streams))))
    finally:
        done_evt.set()
        await probe_task

    elapsed = max(0.001, time.monotonic() - start)
    ul_mbps = round((total_bytes * 8.0) / (elapsed * 1_000_000.0), 2) if total_bytes > 0 else None
    loaded_ul_ms = round(statistics.median(loaded_rtts), 1) if loaded_rtts else None
    await _emit_progress(progress_cb, "upload", 95, ul_mbps, loaded_ul_ms)
    return ul_mbps, loaded_ul_ms


async def async_run_ookla_speedtest(
    session: aiohttp.ClientSession,
    server: SpeedTestServer | None = None,
    operator: str | None = None,
    progress_cb: Callable[[str, int, float | None, float | None], Any] | None = None,
    *,
    dl_duration_s: float = 6.0,
    ul_duration_s: float = 6.0,
    num_streams: int = 4,
) -> SpeedTestResult:
    """Run an Ookla-style multi-stream speedtest with ISP server selection and bufferbloat grading."""
    await _emit_progress(progress_cb, "server_select", 2, None, None)
    selected = server
    if selected is None:
        servers = await async_fetch_ookla_servers(session, operator=operator, limit=8)
        if servers:
            selected = servers[0]

    base = _server_base_url(selected) if selected is not None else ""
    probe_url = f"{base}/latency.txt" if base else CLOUDFLARE_TRACE_URL
    dl_url = f"{base}/random4000x4000.jpg" if base else CLOUDFLARE_DL_URL
    ul_url = (selected.url if selected and selected.url else "") or CLOUDFLARE_UL_URL

    await _emit_progress(progress_cb, "ping", 5, None, None)
    latency_ms, jitter_ms, packet_loss_pct = await _measure_idle_ping(
        session, probe_url, CLOUDFLARE_TRACE_URL
    )
    await _emit_progress(progress_cb, "ping", 15, None, latency_ms)

    download_mbps, loaded_dl_ms = await _run_multistream_download(
        session, dl_url, probe_url, dl_duration_s, num_streams, progress_cb
    )
    upload_mbps, loaded_ul_ms = await _run_multistream_upload(
        session, ul_url, probe_url, ul_duration_s, num_streams, progress_cb
    )

    grade = compute_bufferbloat_grade(latency_ms, loaded_dl_ms, loaded_ul_ms)
    await _emit_progress(progress_cb, "done", 100, download_mbps, latency_ms)

    target_label = (
        f"{selected.sponsor} ({selected.name})"
        if selected is not None and (selected.sponsor or selected.name)
        else "cloudflare"
    )
    return SpeedTestResult(
        ts_iso=utc_now_iso(),
        latency_ms=latency_ms,
        download_mbps=download_mbps,
        target=target_label,
        ok=(latency_ms is not None or download_mbps is not None or upload_mbps is not None),
        upload_mbps=upload_mbps,
        jitter_ms=jitter_ms,
        loaded_latency_dl_ms=loaded_dl_ms,
        loaded_latency_ul_ms=loaded_ul_ms,
        packet_loss_pct=packet_loss_pct,
        server_id=selected.id if selected else None,
        server_name=selected.name if selected else None,
        server_sponsor=selected.sponsor if selected else None,
        server_distance_km=selected.distance_km if selected else None,
        bufferbloat_grade=grade,
    )


_RFC1123_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_FORBIDDEN_DIAG_CHARS = set(";|&$<>(){}[]!#*?\\'\"\t\r\n ")
_DEFAULT_SCAN_PORTS = [22, 53, 80, 443, 445, 554, 8000, 8080, 8443]
_PING_RTT_RE = re.compile(r"time[=<]\s*([\d.]+)\s*ms", re.IGNORECASE)
_PING_LOSS_RE = re.compile(r"([\d.]+)%\s*packet loss", re.IGNORECASE)


def _validate_diag_target(target: str) -> str:
    """Validate and sanitize a diagnostic target (IPv4, IPv6, or RFC-1123 hostname)."""
    clean = (target or "").strip()
    if not clean or len(clean) > 253 or clean.startswith("-"):
        raise ValueError(f"Invalid diagnostic target: {target!r}")
    if any(ch in _FORBIDDEN_DIAG_CHARS for ch in clean):
        raise ValueError(f"Invalid diagnostic target: {target!r}")
    try:
        ipaddress.ip_address(clean)
        return clean
    except ValueError:
        pass

    host_check = clean.rstrip(".")
    if not host_check:
        raise ValueError(f"Invalid diagnostic target: {target!r}")
    labels = host_check.split(".")
    if not all(_RFC1123_LABEL_RE.match(lbl) for lbl in labels):
        raise ValueError(f"Invalid diagnostic target: {target!r}")
    return clean


async def async_diag_ping(target: str, count: int = 4) -> dict[str, Any]:
    """Run an ICMP ping diagnostic against a validated IP or hostname."""
    clean = _validate_diag_target(target)
    cnt = max(1, min(10, int(count)))
    ping_bin = shutil.which("ping")
    if not ping_bin:
        return {
            "ok": False,
            "target": clean,
            "count": cnt,
            "error": "ping_unavailable",
            "rtts_ms": [],
        }

    proc = await asyncio.create_subprocess_exec(
        ping_bin,
        "-c",
        str(cnt),
        clean,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=15.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return {
            "ok": False,
            "target": clean,
            "count": cnt,
            "error": "timeout",
            "rtts_ms": [],
        }

    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace")
    rtts = [round(float(m), 2) for m in _PING_RTT_RE.findall(stdout)]
    loss_match = _PING_LOSS_RE.search(stdout)
    packet_loss_pct = float(loss_match.group(1)) if loss_match else (0.0 if rtts else 100.0)
    return {
        "ok": proc.returncode == 0 or bool(rtts),
        "target": clean,
        "count": cnt,
        "received": len(rtts),
        "packet_loss_pct": packet_loss_pct,
        "min_ms": min(rtts) if rtts else None,
        "avg_ms": round(sum(rtts) / len(rtts), 2) if rtts else None,
        "max_ms": max(rtts) if rtts else None,
        "rtts_ms": rtts,
        "raw": (stdout or stderr)[:2000],
    }


async def async_diag_dns(hostname: str) -> dict[str, Any]:
    """Resolve a validated hostname via system DNS and measure lookup latency."""
    clean = _validate_diag_target(hostname)
    loop = asyncio.get_running_loop()
    t0 = time.monotonic()
    try:
        infos = await asyncio.wait_for(
            loop.getaddrinfo(clean, None),
            timeout=8.0,
        )
    except Exception as err:
        return {
            "ok": False,
            "hostname": clean,
            "addresses": [],
            "ipv4": [],
            "ipv6": [],
            "error": str(err),
        }

    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    ipv4: list[str] = []
    ipv6: list[str] = []
    for family, _, _, _, sockaddr in infos:
        addr = str(sockaddr[0])
        if family == socket.AF_INET and addr not in ipv4:
            ipv4.append(addr)
        elif family == socket.AF_INET6 and addr not in ipv6:
            ipv6.append(addr)

    addresses = ipv4 + ipv6
    return {
        "ok": bool(addresses),
        "hostname": clean,
        "addresses": addresses,
        "ipv4": ipv4,
        "ipv6": ipv6,
        "latency_ms": latency_ms,
    }


async def async_diag_port_scan(
    target: str, ports: list[int] | None = None
) -> dict[str, Any]:
    """Probe up to 20 TCP ports on a validated target host."""
    clean = _validate_diag_target(target)
    raw_ports = ports if ports is not None else _DEFAULT_SCAN_PORTS
    valid_ports: list[int] = []
    for p in raw_ports:
        try:
            pi = int(p)
        except (TypeError, ValueError):
            continue
        if 1 <= pi <= 65535 and pi not in valid_ports:
            valid_ports.append(pi)
        if len(valid_ports) >= 20:
            break

    async def _probe_port(port: int) -> dict[str, Any]:
        t0 = time.monotonic()
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(clean, port),
                timeout=1.5,
            )
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            return {"port": port, "open": True, "latency_ms": latency_ms}
        except Exception:
            return {"port": port, "open": False, "latency_ms": None}

    results = await asyncio.gather(*(_probe_port(p) for p in valid_ports))
    open_ports = [r["port"] for r in results if r["open"]]
    return {
        "ok": True,
        "target": clean,
        "open_ports": open_ports,
        "results": list(results),
    }


async def async_diag_traceroute(target: str, max_hops: int = 12) -> dict[str, Any]:
    """Run traceroute against a validated target with graceful fallback if unavailable."""
    clean = _validate_diag_target(target)
    hops_limit = max(1, min(30, int(max_hops)))
    tr_bin = shutil.which("traceroute")
    if not tr_bin:
        return {
            "ok": False,
            "target": clean,
            "available": False,
            "error": "traceroute_unavailable",
            "hops": [],
        }

    proc = await asyncio.create_subprocess_exec(
        tr_bin,
        "-m",
        str(hops_limit),
        "-w",
        "2",
        "-n",
        clean,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=25.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return {
            "ok": False,
            "target": clean,
            "available": True,
            "error": "timeout",
            "hops": [],
        }

    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace")
    hops: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower().startswith("traceroute"):
            continue
        parts = stripped.split(None, 2)
        if parts and parts[0].isdigit():
            hop_num = int(parts[0])
            rest = parts[1:] if len(parts) > 1 else []
            hops.append({"hop": hop_num, "detail": " ".join(rest)})

    return {
        "ok": proc.returncode == 0 or bool(hops),
        "target": clean,
        "available": True,
        "hops": hops,
        "raw": (stdout or stderr)[:3000],
    }


_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")

# Official French ARCEP telemarketing prefixes (2023+ numbering plan, 100% local)
_ARCEP_SPAM_PREFIXES_4 = (
    "0162",
    "0163",
    "0270",
    "0271",
    "0377",
    "0378",
    "0424",
    "0425",
    "0568",
    "0569",
    "0948",
    "0949",
)
_ARCEP_SPAM_PREFIXES_5 = ("09475", "09476", "09477", "09478", "09479")

_COMMON_LAN_PORTS: tuple[tuple[int, str], ...] = (
    (22, "SSH"),
    (53, "DNS"),
    (80, "HTTP"),
    (443, "HTTPS"),
    (445, "SMB"),
    (554, "RTSP"),
    (1883, "MQTT"),
    (3389, "RDP"),
    (5000, "UPnP / Synology"),
    (8000, "HTTP Alt"),
    (8080, "HTTP Proxy"),
    (8123, "Home Assistant"),
    (8443, "HTTPS Alt"),
)


def classify_wan_ipv4(ip: str | None) -> tuple[bool | None, str | None]:
    """Classify WAN IPv4 as Full-Stack public, CGNAT (100.64.0.0/10), or private RFC1918."""
    if not ip:
        return None, None
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return None, None
    if not isinstance(addr, ipaddress.IPv4Address):
        return None, None
    if addr in _CGNAT_NET:
        return True, "cgnat"
    if addr.is_private or addr.is_loopback or addr.is_link_local:
        return True, "private"
    return False, "full_stack"


def extract_ipv6_prefix(ipv6: str | None) -> str | None:
    """Derive a /64 display prefix from a global WAN IPv6 address."""
    if not ipv6:
        return None
    raw = ipv6.strip()
    if "/" in raw:
        return raw
    try:
        addr = ipaddress.ip_address(raw)
        if isinstance(addr, ipaddress.IPv6Address) and not addr.is_link_local:
            net = ipaddress.ip_network(f"{addr}/64", strict=False)
            return str(net)
    except ValueError:
        return None
    return None


def is_arcep_spam_number(number: str | None) -> tuple[bool, str | None]:
    """Detect French ARCEP telemarketing prefixes 100% locally (zero external API)."""
    if not number:
        return False, None
    digits = re.sub(r"\D+", "", number.strip())
    if digits.startswith("0033"):
        digits = "0" + digits[4:]
    elif digits.startswith("33") and len(digits) == 11:
        digits = "0" + digits[2:]
    if len(digits) < 9:
        return False, None
    if digits.startswith(_ARCEP_SPAM_PREFIXES_5):
        return True, f"Préfixe démarchage ARCEP ({digits[:5]})"
    if digits.startswith(_ARCEP_SPAM_PREFIXES_4):
        return True, f"Préfixe démarchage ARCEP ({digits[:4]})"
    return False, None


async def async_scan_lan_ports(
    ip: str,
    ports: tuple[tuple[int, str], ...] = _COMMON_LAN_PORTS,
    timeout: float = 0.5,
) -> list[dict[str, Any]]:
    """Scan common TCP ports on a strictly private LAN IPv4 host (never scans public WAN)."""
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError as err:
        raise ValueError(f"Invalid IP address: {ip}") from err
    if not (addr.is_private or addr.is_link_local):
        raise ValueError("LAN port scan is strictly restricted to private LAN addresses")

    async def _probe(port: int, service: str) -> dict[str, Any] | None:
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(str(addr), port),
                timeout=timeout,
            )
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=0.2)
            except Exception:
                pass
            return {"port": port, "service": service, "open": True}
        except Exception:
            return None

    results = await asyncio.gather(*(_probe(p, svc) for p, svc in ports))
    return [r for r in results if r is not None]


def compute_wifi_channel_advice(
    radios: list[Any],
    neighbors: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Compute actionable Wi-Fi channel optimization advice from radios and optional neighbor scan."""
    advice: list[dict[str, Any]] = []
    neighbor_counts: dict[int, int] = {}
    for nb in neighbors or []:
        if not isinstance(nb, dict):
            continue
        ch = nb.get("channel")
        if isinstance(ch, int) and ch > 0:
            neighbor_counts[ch] = neighbor_counts.get(ch, 0) + 1

    for radio in radios or []:
        band = str(getattr(radio, "band", "") or "")
        ch = getattr(radio, "channel", None)
        width = getattr(radio, "width_mhz", None)
        if not ch:
            continue
        band_l = band.lower()
        if "2.4" in band_l or "2d4" in band_l:
            if ch not in (1, 6, 11):
                best = min((1, 6, 11), key=lambda c: neighbor_counts.get(c, 0))
                advice.append(
                    {
                        "band": band,
                        "current_channel": ch,
                        "status": "warning",
                        "recommended_channel": best,
                        "detail": (
                            f"Canal {ch} en 2.4 GHz chevauche les canaux voisins ; "
                            f"privilégiez le canal {best} (1, 6 ou 11 uniquement)."
                        ),
                    }
                )
            elif neighbor_counts.get(ch, 0) >= 4:
                best = min((1, 6, 11), key=lambda c: neighbor_counts.get(c, 0))
                advice.append(
                    {
                        "band": band,
                        "current_channel": ch,
                        "status": "warning" if best != ch else "ok",
                        "recommended_channel": best,
                        "detail": (
                            f"{neighbor_counts[ch]} réseaux voisins sur le canal {ch}"
                            + (f" — canal {best} moins encombré ({neighbor_counts.get(best, 0)} voisins)." if best != ch else ".")
                        ),
                    }
                )
            else:
                advice.append(
                    {
                        "band": band,
                        "current_channel": ch,
                        "status": "ok",
                        "recommended_channel": ch,
                        "detail": f"Canal {ch} optimal en 2.4 GHz ({width or 20} MHz).",
                    }
                )
        elif "5" in band_l:
            is_dfs = 52 <= ch <= 144
            advice.append(
                {
                    "band": band,
                    "current_channel": ch,
                    "status": "info" if is_dfs else "ok",
                    "recommended_channel": 36 if is_dfs and neighbor_counts.get(36, 0) <= neighbor_counts.get(ch, 0) else ch,
                    "detail": (
                        f"Canal DFS {ch} (5 GHz, {width or 80} MHz) — peut couper brièvement en cas de radar météo."
                        if is_dfs
                        else f"Canal {ch} non-DFS optimal en 5 GHz ({width or 80} MHz)."
                    ),
                }
            )
    return advice
