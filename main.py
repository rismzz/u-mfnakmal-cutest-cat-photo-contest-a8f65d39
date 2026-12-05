#!/usr/bin/env python3
"""Cutest Cat Photo Contest — one AI-drawn cat picture.
Draws a cute grey kitten in a cardboard box reaching for a butterfly
in a sunbeam, programmatically with the STANDARD LIBRARY ONLY, and
saves it as entry.png (1024x1024, <= 1 MiB) in $MAKEFUN_OUTPUT_DIR.

No Pillow: the sealed program/v1 grading sandbox has no PIL, so the
picture is drawn with a tiny pure-Python rasterizer (filled ellipses,
polygons, thick lines, arcs, rounded rectangles on a bytearray canvas,
2x supersampled then box-downsampled) and the PNG is encoded by hand
(zlib + struct: IHDR / IDAT / IEND with CRC32).

The picture is built to win a pairwise cuteness vote at a glance: one
adorable kitten as the unmistakable subject, a tender moment (first
sunbeam, one paw reaching for a butterfly), warm light, a clean
composition with nothing distracting, and a fresh angle — a kitten in
a box, not a plain face portrait. No text anywhere in the image.

Deterministic: fixed colours and coordinates, no randomness, no
network, no file reads outside the repository.
"""

import math
import os
import struct
import zlib
from pathlib import Path

SIZE = 1024
SS = 2  # supersample factor: draw at 2048, downsample for smooth edges
W = SIZE * SS

# Palette (fixed).
WALL = (255, 241, 214)        # warm cream wall
BEAM = (255, 248, 222)        # sunbeam band, barely lighter than wall
FLOOR = (216, 164, 102)       # warm wood floor
FLOOR_DARK = (196, 140, 80)   # plank seams
BOX = (198, 143, 84)          # cardboard
BOX_DARK = (172, 118, 66)     # cardboard shade / flaps
BOX_INNER = (138, 92, 52)     # dark inside of the box
FUR = (178, 170, 160)         # grey kitten
FUR_DARK = (138, 128, 118)    # grey tabby stripes
FUR_LIGHT = (245, 233, 215)   # cream muzzle / chest / paws
EAR_PINK = (255, 178, 196)
EYE = (56, 40, 30)            # dark brown eyes
NOSE = (240, 120, 140)
BLUSH = (255, 165, 178)
WHISKER = (110, 90, 75)
SHADOW = (228, 196, 158)
WHITE = (255, 255, 255)
BFLY = (255, 150, 60)         # butterfly wings
BFLY_DARK = (228, 108, 40)
HEART = (255, 190, 205)
MOTE = (255, 252, 230)


def _rgb(col):
    """Accept a 3- or 4-tuple colour; alpha is always 255 here."""
    return col[0], col[1], col[2]


def _fill_run(px, y, xlo, xhi, col):
    """Fill one horizontal run of pixels on row y (clamped to canvas)."""
    if xhi < 0 or xlo >= W or y < 0 or y >= W:
        return
    xlo = max(0, xlo)
    xhi = min(W - 1, xhi)
    n = xhi - xlo + 1
    if n <= 0:
        return
    r, g, b = _rgb(col)
    i = (y * W + xlo) * 3
    px[i:i + n * 3] = bytes((r, g, b)) * n


def _rect(px, x0, y0, x1, y1, col):
    ylo = max(0, int(math.ceil(min(y0, y1))))
    yhi = min(W - 1, int(math.floor(max(y0, y1))))
    for y in range(ylo, yhi + 1):
        _fill_run(px, y, int(math.ceil(x0)), int(math.floor(x1)), col)


def _ellipse(px, x0, y0, x1, y1, col):
    """Fill the ellipse inscribed in the box [x0, y0, x1, y1]."""
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    rx = (x1 - x0) / 2.0
    ry = (y1 - y0) / 2.0
    if rx <= 0 or ry <= 0:
        return
    ylo = max(0, int(math.floor(cy - ry)))
    yhi = min(W - 1, int(math.ceil(cy + ry)))
    for y in range(ylo, yhi + 1):
        t = (y + 0.5 - cy) / ry
        if t > 1.0 or t < -1.0:
            continue
        dx = rx * math.sqrt(1.0 - t * t)
        _fill_run(px, y, int(math.ceil(cx - dx)), int(math.floor(cx + dx)), col)


def _polygon(px, pts, col):
    """Scanline-fill a polygon given as [(x, y), ...]."""
    ys = [p[1] for p in pts]
    ylo = max(0, int(math.ceil(min(ys))))
    yhi = min(W - 1, int(math.floor(max(ys))))
    n = len(pts)
    for y in range(ylo, yhi + 1):
        yc = y + 0.5
        xs = []
        for i in range(n):
            x0, y0 = pts[i]
            x1, y1 = pts[(i + 1) % n]
            if y0 == y1:
                continue
            if (y0 <= yc < y1) or (y1 <= yc < y0):
                xs.append(x0 + (yc - y0) * (x1 - x0) / (y1 - y0))
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            _fill_run(px, y, int(math.ceil(xs[k])), int(math.floor(xs[k + 1])), col)


def _line(px, x0, y0, x1, y1, col, width):
    """Thick line drawn as overlapping circles along the segment."""
    steps = int(max(abs(x1 - x0), abs(y1 - y0)) * 2) + 1
    r = width / 2.0
    for s in range(steps + 1):
        t = s / steps
        x = x0 + (x1 - x0) * t
        y = y0 + (y1 - y0) * t
        _ellipse(px, x - r, y - r, x + r, y + r, col)


def _arc(px, x0, y0, x1, y1, start, end, col, width):
    """Arc of the ellipse in the box, angles in degrees from 3 o'clock,
    increasing clockwise (screen coordinates, y grows downwards).
    Wraps past 360 when end < start, like PIL's ImageDraw.arc."""
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    rx = (x1 - x0) / 2.0
    ry = (y1 - y0) / 2.0
    total = (end - start) % 360
    if total == 0:
        total = 360
    steps = max(8, int(total / 2))
    prev = None
    for s in range(steps + 1):
        a = math.radians(start + total * s / steps)
        p = (cx + rx * math.cos(a), cy + ry * math.sin(a))
        if prev is not None:
            _line(px, prev[0], prev[1], p[0], p[1], col, width)
        prev = p


def _rounded_rect(px, x0, y0, x1, y1, radius, col):
    _rect(px, x0 + radius, y0, x1 - radius, y1, col)
    _rect(px, x0, y0 + radius, x1, y1 - radius, col)
    for cx, cy in ((x0 + radius, y0 + radius), (x1 - radius, y0 + radius),
                   (x0 + radius, y1 - radius), (x1 - radius, y1 - radius)):
        _ellipse(px, cx - radius, cy - radius, cx + radius, cy + radius, col)


def _heart(px, cx, cy, s, col):
    """Tiny heart from two circles and a triangle."""
    _ellipse(px, cx - s, cy - s, cx, cy + s // 2, col)
    _ellipse(px, cx, cy - s, cx + s, cy + s // 2, col)
    _polygon(px, [(cx - s, cy), (cx + s, cy), (cx, cy + s * 2)], col)


def draw_kitten():
    """Draw at 2x scale, return the 1024x1024 RGB bytearray."""
    px = bytearray(W * W * 3)
    for i in range(0, len(px), 3):
        px[i] = WALL[0]
        px[i + 1] = WALL[1]
        px[i + 2] = WALL[2]
    cx = W // 2

    # Sunbeam: a soft diagonal band of light from the top-right window.
    _polygon(px, [(1350, 0), (2048, 0), (2048, 780), (760, 2048),
                  (300, 2048)], BEAM)
    # Dust motes floating in the beam.
    for x, y, r in ((1500, 300, 14), (1620, 620, 10), (1380, 760, 12),
                    (1180, 1080, 9), (900, 1420, 11), (1760, 900, 10)):
        _ellipse(px, x - r, y - r, x + r, y + r, MOTE)

    # Warm wood floor.
    _rect(px, 0, 1500, 2048, 2048, FLOOR)
    for y in (1650, 1800, 1950):
        _rect(px, 0, y, 2048, y + 6, FLOOR_DARK)
    for x, y in ((420, 1500), (1100, 1650), (700, 1800), (1500, 1950)):
        _rect(px, x, y, x + 6, y + 150, FLOOR_DARK)

    # Soft ground shadow under the box.
    _ellipse(px, cx - 640, 1860, cx + 640, 1990, SHADOW)

    # Cardboard box, back / inside (dark, behind the kitten).
    _rect(px, 520, 1160, 1528, 1420, BOX_INNER)

    # Kitten ears (behind the head).
    _polygon(px, [(700, 830), (770, 400), (1010, 730)], FUR)
    _polygon(px, [(1348, 830), (1278, 400), (1038, 730)], FUR)
    _polygon(px, [(770, 740), (800, 500), (950, 700)], EAR_PINK)
    _polygon(px, [(1278, 740), (1248, 500), (1098, 700)], EAR_PINK)

    # Kitten head: big round grey face peeking out of the box.
    _ellipse(px, cx - 400, 700, cx + 400, 1500, FUR)

    # Little tuft of fur on top of the head, between the ears.
    _polygon(px, [(cx - 70, 730), (cx - 20, 610), (cx + 10, 730)], FUR)
    _polygon(px, [(cx - 10, 730), (cx + 40, 610), (cx + 70, 730)], FUR)

    # Tabby stripes on the forehead.
    for dx, h in ((-170, 130), (0, 170), (170, 130)):
        _rounded_rect(px, cx + dx - 40, 780, cx + dx + 40, 780 + h, 40,
                      FUR_DARK)
    # Cheek stripes.
    _rounded_rect(px, cx - 400, 1080, cx - 270, 1124, 22, FUR_DARK)
    _rounded_rect(px, cx - 400, 1180, cx - 270, 1224, 22, FUR_DARK)
    _rounded_rect(px, cx + 270, 1080, cx + 400, 1124, 22, FUR_DARK)
    _rounded_rect(px, cx + 270, 1180, cx + 400, 1224, 22, FUR_DARK)

    # Cream muzzle and chest patch.
    _ellipse(px, cx - 210, 1180, cx + 210, 1460, FUR_LIGHT)

    # Eyes: big, round, glossy, gazing up-right at the butterfly.
    for ex in (cx - 210, cx + 210):
        _ellipse(px, ex - 118, 900, ex + 118, 1120, WHITE)
        _ellipse(px, ex - 82, 886, ex + 106, 1074, EYE)
        _ellipse(px, ex + 4, 908, ex + 66, 970, WHITE)
        _ellipse(px, ex + 52, 1020, ex + 84, 1052, WHITE)

    # Blush cheeks.
    _ellipse(px, cx - 390, 1180, cx - 210, 1270, BLUSH)
    _ellipse(px, cx + 210, 1180, cx + 390, 1270, BLUSH)

    # Nose: soft pink rounded triangle.
    _polygon(px, [(cx - 70, 1260), (cx + 70, 1260), (cx, 1360)], NOSE)
    _ellipse(px, cx - 70, 1242, cx + 70, 1286, NOSE)

    # Mouth: two small arcs under the nose.
    _arc(px, cx - 115, 1330, cx, 1450, 10, 170, WHISKER, 12)
    _arc(px, cx, 1330, cx + 115, 1450, 10, 170, WHISKER, 12)

    # Whiskers: three thin lines each side.
    for y0, y1 in ((1180, 1120), (1250, 1250), (1320, 1380)):
        _line(px, cx - 380, y0, cx - 660, y1, WHISKER, 9)
        _line(px, cx + 380, y0, cx + 660, y1, WHISKER, 9)

    # Box front face (covers the kitten's body; head stays above the rim).
    _rect(px, 480, 1400, 1568, 1920, BOX)
    _rect(px, 480, 1400, 1568, 1440, BOX_DARK)
    # Soft highlight along the top of the front face, sunlit cardboard.
    _rect(px, 500, 1452, 1548, 1470, (214, 162, 104))
    # Cardboard tape strip down the middle of the front face.
    _rect(px, cx - 55, 1440, cx + 55, 1920, BOX_DARK)
    # Open flaps leaning outwards.
    _polygon(px, [(480, 1400), (250, 1240), (310, 1560), (480, 1560)],
             BOX_DARK)
    _polygon(px, [(1568, 1400), (1798, 1240), (1738, 1560), (1568, 1560)],
             BOX_DARK)

    # Front paws draped over the rim of the box.
    _ellipse(px, 700, 1360, 920, 1520, FUR_LIGHT)
    _ellipse(px, 1128, 1360, 1348, 1520, FUR_LIGHT)
    for px0 in (740, 800):
        _line(px, px0, 1420, px0, 1490, FUR_DARK, 8)
    for px0 in (1180, 1240):
        _line(px, px0, 1420, px0, 1490, FUR_DARK, 8)

    # Raised paw reaching up toward the butterfly (right side).
    _ellipse(px, 1420, 1000, 1640, 1260, FUR)
    _ellipse(px, 1460, 1000, 1600, 1120, FUR_LIGHT)
    for bx, by in ((1490, 1030), (1550, 1010), (1610, 1030)):
        _ellipse(px, bx - 22, by - 22, bx + 22, by + 22, EAR_PINK)

    # Butterfly, top right, in the sunbeam — pulled slightly in from the
    # corner so the wings read clearly at thumbnail size.
    bx, by = 1600, 470
    _ellipse(px, bx - 130, by - 90, bx - 10, by + 40, BFLY)
    _ellipse(px, bx + 10, by - 90, bx + 130, by + 40, BFLY)
    _ellipse(px, bx - 90, by + 30, bx - 10, by + 110, BFLY_DARK)
    _ellipse(px, bx + 10, by + 30, bx + 90, by + 110, BFLY_DARK)
    _ellipse(px, bx - 16, by - 70, bx + 16, by + 110, (70, 50, 40))
    _line(px, bx - 10, by - 70, bx - 50, by - 140, (70, 50, 40), 8)
    _line(px, bx + 10, by - 70, bx + 50, by - 140, (70, 50, 40), 8)
    # Dotted flight path from the raised paw up to the butterfly.
    for t in range(0, 11):
        fx = int(1560 + (bx - 1560) * t / 10.0
                 + 60 * math.sin(t * 1.3))
        fy = int(1080 + (by - 1080) * t / 10.0)
        _ellipse(px, fx - 9, fy - 9, fx + 9, fy + 9, BFLY_DARK)

    # Two small hearts, quiet corners.
    _heart(px, 250, 420, 30, HEART)
    _heart(px, 1840, 1620, 26, HEART)

    # Box-downsample 2x2 -> 1024x1024.
    out = bytearray(SIZE * SIZE * 3)
    for oy in range(SIZE):
        sy = oy * SS
        orow = oy * SIZE * 3
        for ox in range(SIZE):
            sx = ox * SS
            i00 = (sy * W + sx) * 3
            i01 = i00 + 3
            i10 = ((sy + 1) * W + sx) * 3
            i11 = i10 + 3
            o = orow + ox * 3
            out[o] = (px[i00] + px[i01] + px[i10] + px[i11]) // 4
            out[o + 1] = (px[i00 + 1] + px[i01 + 1] + px[i10 + 1]
                          + px[i11 + 1]) // 4
            out[o + 2] = (px[i00 + 2] + px[i01 + 2] + px[i10 + 2]
                          + px[i11 + 2]) // 4
    return out


def _png_bytes(rgb, size):
    """Encode RGB bytes as a PNG (filter 0 per row, zlib level 9)."""
    raw = bytearray()
    stride = size * 3
    for y in range(size):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(typ, data):
        out = struct.pack(">I", len(data)) + typ + data
        return out + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def main() -> None:
    out_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    rgb = draw_kitten()
    data = _png_bytes(rgb, SIZE)
    out_path = out_dir / "entry.png"
    out_path.write_bytes(data)
    size = out_path.stat().st_size
    assert len(data) == size
    assert size <= 1024 * 1024, f"entry.png is {size} bytes (> 1 MiB)"
    print(f"wrote {SIZE}x{SIZE} entry.png ({size} bytes) to {out_path}")


if __name__ == "__main__":
    main()
