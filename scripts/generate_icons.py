#!/usr/bin/env python3
"""Generate the PWA icon set with only the Python standard library.

Writes into ``frontend/public/icons``:
  * icon.svg                 - vector favicon / manifest entry
  * icon-192.png             - Chromium "any" icon
  * icon-512.png             - Chromium "any" icon
  * icon-maskable-512.png    - full-bleed background, art inside the 65% safe circle
  * apple-touch-icon-180.png - opaque iOS home-screen icon

The artwork mirrors the showcase favicon: an indigo->cyan rounded tile with
five white equalizer bars.  No third-party imaging packages are required
(``Pillow`` is intentionally not a project dependency).

Usage:  .venv/bin/python scripts/generate_icons.py
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "frontend" / "public" / "icons"

# Brand palette (matches the indigo/cyan acoustic identity).
BG_FROM = (0x48, 0x58, 0xCC)  # #4858cc
BG_TO = (0x22, 0xD3, 0xEE)  # #22d3ee
FG = (255, 255, 255)

# Equalizer bars in the 40x40 favicon coordinate space:
# x positions, half-heights (round line caps included), stroke width 3.
BAR_X = (8.0, 14.0, 20.0, 26.0, 32.0)
BAR_HALF_H = (5.5, 10.5, 14.5, 8.5, 5.5)
BAR_HALF_W = 1.5
BAR_CENTER_Y = 20.0

# Bounding box of the artwork in favicon units (x0, y0, x1, y1).
ART_BOX = (6.5, 5.5, 33.5, 34.5)

SUPERSAMPLE = 3  # 3x3 coverage sampling keeps edges smooth without deps.


# --------------------------------------------------------------------------- #
# PNG encoding (stdlib only)
# --------------------------------------------------------------------------- #
def _chunk(tag: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + tag
        + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


def write_png(path: Path, width: int, height: int, rgba: bytes) -> None:
    """Write an 8-bit RGBA PNG. ``rgba`` is width*height*4 bytes, row-major."""
    if len(rgba) != width * height * 4:
        raise ValueError("rgba buffer size mismatch")
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # filter type 0 (None)
        raw += rgba[y * stride : (y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    data = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(data)


# --------------------------------------------------------------------------- #
# Drawing
# --------------------------------------------------------------------------- #
def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _rounded_rect_inside(px: float, py: float, size: float, radius: float) -> bool:
    if px < 0 or py < 0 or px > size or py > size:
        return False
    r = radius
    # Corner regions only.
    if px < r and py < r:
        return (px - r) ** 2 + (py - r) ** 2 <= r * r
    if px > size - r and py < r:
        return (px - (size - r)) ** 2 + (py - r) ** 2 <= r * r
    if px < r and py > size - r:
        return (px - r) ** 2 + (py - (size - r)) ** 2 <= r * r
    if px > size - r and py > size - r:
        return (px - (size - r)) ** 2 + (py - (size - r)) ** 2 <= r * r
    return True


def _bar_inside(px: float, py: float, cx: float, half_h: float) -> bool:
    """Capsule: within BAR_HALF_W of the segment that forms the bar spine."""
    # Spine runs from the top cap centre to the bottom cap centre.
    y0 = BAR_CENTER_Y - (half_h - BAR_HALF_W)
    y1 = BAR_CENTER_Y + (half_h - BAR_HALF_W)
    dy = min(max(py, y0), y1) - py  # 0 when inside the spine's y-range
    dx = px - cx
    return dx * dx + dy * dy <= BAR_HALF_W * BAR_HALF_W


def _art_scale(size: int, maskable: bool) -> tuple[float, float, float]:
    """Return (scale, origin_x, origin_y) mapping favicon units to pixels."""
    x0, y0, x1, y1 = ART_BOX
    box_w = x1 - x0
    box_h = y1 - y0
    if maskable:
        # Fit the whole artwork (including its diagonal) inside the centred
        # circle covering 65% of the icon width.
        half_diag = math.hypot(box_w, box_h) / 2.0
        scale = (0.325 * size) / half_diag
    else:
        scale = (0.60 * size) / box_h
    origin_x = size / 2.0 - scale * (x0 + x1) / 2.0
    origin_y = size / 2.0 - scale * (y0 + y1) / 2.0
    return scale, origin_x, origin_y


def render_icon(size: int, maskable: bool = False, radius_frac: float = 0.22) -> bytes:
    """Render one icon and return raw RGBA bytes."""
    scale, origin_x, origin_y = _art_scale(size, maskable)
    # Maskable / Apple touch icons are full-bleed: the OS applies its own mask.
    radius = 0.0 if maskable else size * radius_frac
    step = 1.0 / SUPERSAMPLE
    offset = step / 2.0
    buf = bytearray(size * size * 4)
    inv = 1.0 / (SUPERSAMPLE * SUPERSAMPLE)

    for y in range(size):
        base = y * size * 4
        for x in range(size):
            hits_fg = 0
            hits_bg = 0
            for sy in range(SUPERSAMPLE):
                py = y + offset + sy * step
                for sx in range(SUPERSAMPLE):
                    px = x + offset + sx * step
                    if _rounded_rect_inside(px, py, size, radius):
                        hits_bg += 1
                        # Equalizer bars in artwork space.
                        ax = (px - origin_x) / scale
                        ay = (py - origin_y) / scale
                        for cx, half_h in zip(BAR_X, BAR_HALF_H):
                            if _bar_inside(ax, ay, cx, half_h):
                                hits_fg += 1
                                break
            if hits_bg == 0:
                continue  # fully transparent
            bg_t = min(1.0, max(0.0, ((x / size) + (y / size)) / 2.0))
            bg = (
                _lerp(BG_FROM[0], BG_TO[0], bg_t),
                _lerp(BG_FROM[1], BG_TO[1], bg_t),
                _lerp(BG_FROM[2], BG_TO[2], bg_t),
            )
            # Composite: background under white bars, both antialiased.
            fg_cov = hits_fg * inv
            bg_cov = hits_bg * inv
            # Effective coverage of the tile itself.
            cover = bg_cov
            if cover <= 0:
                continue
            # Within covered area, fraction painted white.
            white = min(1.0, fg_cov / cover) if cover else 0.0
            r = bg[0] * (1 - white) + FG[0] * white
            g = bg[1] * (1 - white) + FG[1] * white
            b = bg[2] * (1 - white) + FG[2] * white
            i = base + x * 4
            buf[i] = int(round(r))
            buf[i + 1] = int(round(g))
            buf[i + 2] = int(round(b))
            buf[i + 3] = int(round(cover * 255))
    return bytes(buf)


def write_svg(path: Path) -> None:
    """Vector version of the artwork (gradient tile + equalizer bars)."""
    bars = []
    for cx, half_h in zip(BAR_X, BAR_HALF_H):
        x = cx - BAR_HALF_W
        y = BAR_CENTER_Y - half_h
        w = BAR_HALF_W * 2
        h = half_h * 2
        bars.append(
            f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" '
            f'rx="{BAR_HALF_W:g}" fill="#fff"/>'
        )
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" '
        'role="img" aria-label="Qwen3-TTS Studio">\n'
        '  <defs>\n'
        '    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">\n'
        f'      <stop offset="0" stop-color="#{BG_FROM[0]:02x}{BG_FROM[1]:02x}{BG_FROM[2]:02x}"/>\n'
        f'      <stop offset="1" stop-color="#{BG_TO[0]:02x}{BG_TO[1]:02x}{BG_TO[2]:02x}"/>\n'
        "    </linearGradient>\n"
        "  </defs>\n"
        '  <rect width="40" height="40" rx="9" fill="url(#g)"/>\n'
        f'  <g fill="#fff">{"".join(bars)}</g>\n'
        "</svg>\n"
    )
    path.write_text(svg, encoding="utf-8")


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_svg(OUT_DIR / "icon.svg")
    print(f"wrote {OUT_DIR / 'icon.svg'}")

    targets = [
        ("icon-192.png", 192, False, 0.22),
        ("icon-512.png", 512, False, 0.22),
        ("icon-maskable-512.png", 512, True, 0.0),
        ("apple-touch-icon-180.png", 180, True, 0.0),
    ]
    for name, size, maskable, radius_frac in targets:
        rgba = render_icon(size, maskable=maskable, radius_frac=radius_frac)
        write_png(OUT_DIR / name, size, size, rgba)
        print(f"wrote {OUT_DIR / name} ({size}x{size})")


if __name__ == "__main__":
    main()
