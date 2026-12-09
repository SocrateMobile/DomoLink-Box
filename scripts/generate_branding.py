#!/usr/bin/env python3
"""Generate Hassfest-compliant brand PNG assets for DomoLink Box (pure Python, zero external deps)."""
from __future__ import annotations

import math
from pathlib import Path
import struct
import zlib

BRAND_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "domolink_box"
    / "brand"
)

# Operator accent dots: Free (#ef4444), Orange (#f97316), Bouygues (#06b6d4), SFR (#e11d48)
OP_COLORS = [
    (239, 68, 68),
    (249, 115, 22),
    (6, 182, 212),
    (225, 29, 72),
]


def _write_png(path: Path, width: int, height: int, rgba_rows: list[bytes]) -> None:
    """Write an 8-bit RGBA PNG file using stdlib zlib."""
    raw = b"".join(b"\x00" + row for row in rgba_rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, level=9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def _render_icon(size: int) -> list[bytes]:
    """Render a rounded dark glassmorphism DomoLink router icon with 4 ISP LEDs & Wi-Fi arcs."""
    rows: list[bytes] = []
    cx = size / 2.0
    cy = size / 2.0
    pad = size * 0.06
    rad = size * 0.22

    # Router body rectangle
    bx0, bx1 = size * 0.18, size * 0.82
    by0, by1 = size * 0.56, size * 0.76
    brad = size * 0.055

    # Wi-Fi origin
    wx, wy = cx, size * 0.50

    for y in range(size):
        row = bytearray(size * 4)
        for x in range(size):
            idx = x * 4
            # Rounded square clip
            in_x = max(pad + rad - x, 0.0, x - (size - 1 - pad - rad))
            in_y = max(pad + rad - y, 0.0, y - (size - 1 - pad - rad))
            if x < pad or x > size - 1 - pad or y < pad or y > size - 1 - pad:
                continue
            if math.hypot(in_x, in_y) > rad:
                continue

            # Dark DomoLink gradient background (#0d1117 -> #161b22)
            t = y / max(1, size - 1)
            r = int(13 + 12 * (1.0 - t))
            g = int(17 + 16 * (1.0 - t))
            b = int(23 + 24 * (1.0 - t))

            # Subtle border glow
            edge_d = min(x - pad, (size - 1 - pad) - x, y - pad, (size - 1 - pad) - y)
            if edge_d < max(2.0, size * 0.015):
                r, g, b = 56, 189, 248

            # Wi-Fi signal arcs above router body
            dx = x - wx
            dy = wy - y
            dist = math.hypot(dx, dy)
            if dy > 0 and abs(dx) <= dy * 1.05:
                for arc_r in (size * 0.12, size * 0.21, size * 0.30):
                    if abs(dist - arc_r) <= max(2.0, size * 0.022):
                        r, g, b = 56, 189, 248

            # Router chassis
            if bx0 <= x <= bx1 and by0 <= y <= by1:
                rx = max(bx0 + brad - x, 0.0, x - (bx1 - brad))
                ry = max(by0 + brad - y, 0.0, y - (by1 - brad))
                if math.hypot(rx, ry) <= brad:
                    r, g, b = 30, 41, 59
                    # 4 ISP status LEDs
                    led_y = (by0 + by1) / 2.0
                    led_r = size * 0.028
                    for i, col in enumerate(OP_COLORS):
                        led_x = bx0 + (bx1 - bx0) * (0.22 + i * 0.185)
                        if math.hypot(x - led_x, y - led_y) <= led_r:
                            r, g, b = col

            row[idx : idx + 4] = bytes((r, g, b, 255))
        rows.append(bytes(row))
    return rows


def _render_logo(width: int, height: int) -> list[bytes]:
    """Render horizontal banner logo embedding the icon on the left + 4 ISP accent bars."""
    icon_rows = _render_icon(height)
    rows: list[bytes] = []
    bar_x0 = int(height * 1.08)
    bar_x1 = int(width * 0.94)
    bar_h = max(4, int(height * 0.085))
    gap = int(height * 0.055)
    start_y = (height - (4 * bar_h + 3 * gap)) // 2

    for y in range(height):
        row = bytearray(width * 4)
        # Copy icon into left square
        row[0 : height * 4] = icon_rows[y]
        for b_idx, col in enumerate(OP_COLORS):
            y0 = start_y + b_idx * (bar_h + gap)
            y1 = y0 + bar_h
            if y0 <= y < y1:
                span_end = bar_x1 - int((3 - b_idx) * width * 0.05)
                for x in range(bar_x0, span_end):
                    p = x * 4
                    row[p : p + 4] = bytes((*col, 245))
        rows.append(bytes(row))
    return rows


def main() -> None:
    """Generate all 4 Hassfest-required brand PNG images."""
    BRAND_DIR.mkdir(parents=True, exist_ok=True)
    _write_png(BRAND_DIR / "icon.png", 256, 256, _render_icon(256))
    _write_png(BRAND_DIR / "icon@2x.png", 512, 512, _render_icon(512))
    _write_png(BRAND_DIR / "logo.png", 750, 240, _render_logo(750, 240))
    _write_png(BRAND_DIR / "logo@2x.png", 1500, 480, _render_logo(1500, 480))
    print("Generated Hassfest brand assets in", BRAND_DIR)


if __name__ == "__main__":
    main()
