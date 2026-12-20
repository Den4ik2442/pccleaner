"""Сглаженная растеризация без зависимостей: скруглённые углы, кольца, диски и иконки.

Всё рисуется в память по формулам расстояний (SDF) и кодируется в PNG (zlib + struct из стандартной
библиотеки). Результат — base64-строка для ``tk.PhotoImage(data=...)``. Прозрачные края сглажены, поэтому
фигуры выглядят одинаково на любом фоне и при любом масштабе. Ни Tk, ни Pillow здесь не нужны.
"""

from __future__ import annotations

import base64
import math
import struct
import zlib

RGB = tuple[int, int, int]
TAU = 2 * math.pi


def hex_to_rgb(value: str) -> RGB:
    v = value.lstrip("#")
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def rgb_to_hex(rgb: RGB) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def mix(a: str, b: str, t: float) -> str:
    """Смешать два цвета: t=0 → a, t=1 → b."""
    ra, rb = hex_to_rgb(a), hex_to_rgb(b)
    return rgb_to_hex(tuple(round(ra[i] + (rb[i] - ra[i]) * t) for i in range(3)))  # type: ignore[arg-type]


def _cov(sd: float) -> float:
    """Покрытие пикселя по знаковому расстоянию до края (в пикселях)."""
    v = 0.5 - sd
    return 0.0 if v <= 0 else 1.0 if v >= 1 else v


class Img:
    __slots__ = ("h", "px", "w")

    def __init__(self, w: int, h: int) -> None:
        self.w, self.h = w, h
        self.px = [0.0] * (w * h * 4)

    def blend(self, x: int, y: int, rgb: RGB, cov: float) -> None:
        if cov <= 0.0:
            return
        i = (y * self.w + x) * 4
        px = self.px
        a0 = px[i + 3]
        a = cov + a0 * (1.0 - cov)
        k0 = a0 * (1.0 - cov)
        px[i] = (rgb[0] * cov + px[i] * k0) / a
        px[i + 1] = (rgb[1] * cov + px[i + 1] * k0) / a
        px[i + 2] = (rgb[2] * cov + px[i + 2] * k0) / a
        px[i + 3] = a

    def crop(self, x0: int, y0: int, w: int, h: int) -> Img:
        out = Img(w, h)
        for y in range(h):
            s = ((y0 + y) * self.w + x0) * 4
            out.px[y * w * 4 : (y + 1) * w * 4] = self.px[s : s + w * 4]
        return out

    def png(self) -> bytes:
        raw = bytearray()
        px = self.px
        for y in range(self.h):
            raw.append(0)
            base = y * self.w * 4
            for x in range(self.w):
                i = base + x * 4
                a = px[i + 3]
                if a <= 0.002:
                    raw += b"\x00\x00\x00\x00"
                else:
                    raw += bytes((int(px[i] + 0.5), int(px[i + 1] + 0.5), int(px[i + 2] + 0.5), int(a * 255 + 0.5)))

        def chunk(tag: bytes, data: bytes) -> bytes:
            body = tag + data
            return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

        header = struct.pack(">IIBBBBB", self.w, self.h, 8, 6, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 3))
            + chunk(b"IEND", b"")
        )

    def b64(self) -> str:
        return base64.b64encode(self.png()).decode("ascii")


# --------------------------------------------------------------------------- #
# Углы карточек и кнопок
# --------------------------------------------------------------------------- #
def corners_b64(r: int, fill: RGB, border: RGB | None = None, bw: float = 1.0) -> tuple[str, str, str, str]:
    """Четыре угла (tl, tr, bl, br) скруглённого прямоугольника радиуса r, размером r×r каждый."""
    n = 2 * r
    img = Img(n, n)
    for y in range(n):
        for x in range(n):
            sd = math.hypot(x + 0.5 - r, y + 0.5 - r) - r
            if sd > 1.0:
                continue
            if border is not None:
                img.blend(x, y, border, _cov(sd))
                img.blend(x, y, fill, _cov(sd + bw))
            else:
                img.blend(x, y, fill, _cov(sd))
    return (
        img.crop(0, 0, r, r).b64(),
        img.crop(r, 0, r, r).b64(),
        img.crop(0, r, r, r).b64(),
        img.crop(r, r, r, r).b64(),
    )


def disc_b64(d: int, rgb: RGB) -> str:
    img = Img(d, d)
    c = d / 2
    for y in range(d):
        for x in range(d):
            img.blend(x, y, rgb, _cov(math.hypot(x + 0.5 - c, y + 0.5 - c) - c))
    return img.b64()


def ring_b64(size: int, width: int, frac: float, track: RGB, fg: RGB, start_deg: float = -90.0) -> str:
    """Кольцевой индикатор: фон-дорожка и дуга с круглыми концами, сглаженный."""
    img = Img(size, size)
    c = size / 2
    hw = width / 2
    radius = (size - width) / 2
    frac = max(0.0, min(1.0, frac))
    start = math.radians(start_deg)
    sweep = frac * TAU
    sx, sy = c + radius * math.cos(start), c + radius * math.sin(start)
    ex, ey = c + radius * math.cos(start + sweep), c + radius * math.sin(start + sweep)
    lo, hi = radius - hw - 1.0, radius + hw + 1.0
    for y in range(size):
        dy = y + 0.5 - c
        for x in range(size):
            dx = x + 0.5 - c
            d = math.hypot(dx, dy)
            if d < lo or d > hi:
                continue
            ring = _cov(abs(d - radius) - hw)
            img.blend(x, y, track, ring)
            if frac <= 0.0:
                continue
            if frac >= 0.9999:
                a = ring
            else:
                rel = (math.atan2(dy, dx) - start) % TAU
                a = ring if rel <= sweep else 0.0
                a = max(
                    a,
                    _cov(math.hypot(x + 0.5 - sx, y + 0.5 - sy) - hw),
                    _cov(math.hypot(x + 0.5 - ex, y + 0.5 - ey) - hw),
                )
            img.blend(x, y, fg, a)
    return img.b64()


# --------------------------------------------------------------------------- #
# Иконки: сетка 24×24, обводка со скруглёнными концами (в духе Fluent)
# --------------------------------------------------------------------------- #
def _seg(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    ll = dx * dx + dy * dy
    t = 0.0 if ll == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / ll))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _rr(px: float, py: float, x: float, y: float, w: float, h: float, r: float) -> float:
    """Знаковое расстояние до скруглённого прямоугольника (x, y, w, h)."""
    cx, cy = x + w / 2, y + h / 2
    qx, qy = abs(px - cx) - w / 2 + r, abs(py - cy) - h / 2 + r
    return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - r


ICONS: dict[str, list[tuple]] = {
    "overview": [
        ("r", 4, 4, 6.5, 6.5, 1.8),
        ("r", 13.5, 4, 6.5, 6.5, 1.8),
        ("r", 4, 13.5, 6.5, 6.5, 1.8),
        ("r", 13.5, 13.5, 6.5, 6.5, 1.8),
    ],
    "clean": [("l", [(12, 3), (14.2, 9.8), (21, 12), (14.2, 14.2), (12, 21), (9.8, 14.2), (3, 12), (9.8, 9.8)], True)],
    "large": [
        ("l", [(6, 3), (14, 3), (19, 8), (19, 21), (6, 21)], True),
        ("l", [(14, 3), (14, 8), (19, 8)], False),
        ("l", [(9.5, 13), (15.5, 13)], False),
        ("l", [(9.5, 16.5), (15.5, 16.5)], False),
    ],
    "dups": [("r", 9, 9, 11, 11, 2.4), ("l", [(5, 15), (5, 7.4), (7.4, 5), (15, 5)], False)],
    "disk": [("c", 12, 12, 8.5), ("l", [(12, 3.5), (12, 12), (19.4, 16.2)], False)],
    "memory": [
        ("r", 7, 7, 10, 10, 2.2),
        ("l", [(10, 3.5), (10, 7)], False),
        ("l", [(14, 3.5), (14, 7)], False),
        ("l", [(10, 17), (10, 20.5)], False),
        ("l", [(14, 17), (14, 20.5)], False),
        ("l", [(3.5, 10), (7, 10)], False),
        ("l", [(3.5, 14), (7, 14)], False),
        ("l", [(17, 10), (20.5, 10)], False),
        ("l", [(17, 14), (20.5, 14)], False),
    ],
    "startup": [("a", 12, 13, 7.5, -55, 235), ("l", [(12, 3.5), (12, 12)], False)],
    "schedule": [("c", 12, 12, 8.5), ("l", [(12, 7), (12, 12), (15.6, 14.2)], False)],
    "history": [
        ("l", [(6.5, 19), (6.5, 12)], False, 3.0),
        ("l", [(12, 19), (12, 5.5)], False, 3.0),
        ("l", [(17.5, 19), (17.5, 14)], False, 3.0),
    ],
    "advice": [
        ("a", 12, 10, 6, 135, 405),
        ("l", [(7.76, 14.24), (9.4, 17.2), (14.6, 17.2), (16.24, 14.24)], False),
        ("l", [(10, 20.2), (14, 20.2)], False),
    ],
    "apps": [
        ("r", 4, 4, 6.6, 6.6, 1.9),
        ("r", 13.4, 4, 6.6, 6.6, 1.9),
        ("r", 4, 13.4, 6.6, 6.6, 1.9),
        ("r", 13.4, 13.4, 6.6, 6.6, 1.9),
    ],
    "driver": [
        ("r", 4, 4.5, 16, 11.5, 2.4),
        ("l", [(8, 16), (8, 20)], False),
        ("l", [(12, 16), (12, 20)], False),
        ("l", [(16, 16), (16, 20)], False),
        ("l", [(13, 7), (10.4, 10.6), (13.6, 10.6), (11, 14)], False),
    ],
    "search": [("c", 10.5, 10.5, 6.2), ("l", [(15.2, 15.2), (20, 20)], False)],
    "trash": [
        ("l", [(4.5, 7), (19.5, 7)], False),
        ("l", [(9.5, 7), (9.5, 4.5), (14.5, 4.5), (14.5, 7)], False),
        ("l", [(6.5, 7), (7.5, 20), (16.5, 20), (17.5, 7)], False),
        ("l", [(10.2, 11), (10.2, 16)], False),
        ("l", [(13.8, 11), (13.8, 16)], False),
    ],
    "refresh": [("a", 12, 12, 7.5, -40, 250), ("l", [(17.2, 3.6), (18.1, 7.6), (14.1, 8.2)], False)],
    "folder": [("l", [(3.5, 7), (3.5, 18.5), (20.5, 18.5), (20.5, 8.5), (11.5, 8.5), (9.8, 6), (4.5, 6)], True)],
    "arrow_up": [("l", [(12, 19), (12, 5.5)], False), ("l", [(6, 11), (12, 5), (18, 11)], False)],
    "plus": [("l", [(12, 5), (12, 19)], False), ("l", [(5, 12), (19, 12)], False)],
    "close": [("l", [(6, 6), (18, 18)], False), ("l", [(18, 6), (6, 18)], False)],
    "check": [("l", [(5, 12.5), (10, 17.5), (19, 7)], False, 2.3)],
    "play": [("l", [(8, 5.5), (18.5, 12), (8, 18.5)], True)],
    "eye": [
        ("l", [(2.8, 12), (7, 7.2), (12, 5.6), (17, 7.2), (21.2, 12), (17, 16.8), (12, 18.4), (7, 16.8)], True),
        ("c", 12, 12, 2.9),
    ],
    "shield": [
        ("l", [(12, 3.2), (19, 6), (19, 12), (16.5, 16.8), (12, 20.8), (7.5, 16.8), (5, 12), (5, 6)], True),
        ("l", [(9, 12), (11.2, 14.2), (15.2, 10)], False),
    ],
    "info": [("c", 12, 12, 8.5), ("l", [(12, 11), (12, 16.5)], False), ("d", 12, 7.9, 1.1)],
    "warn": [("l", [(12, 4), (21, 19.5), (3, 19.5)], True), ("l", [(12, 10), (12, 14.5)], False), ("d", 12, 17.1, 1.0)],
    "compress": [
        ("l", [(5, 9), (9, 9), (9, 5)], False),
        ("l", [(19, 9), (15, 9), (15, 5)], False),
        ("l", [(5, 15), (9, 15), (9, 19)], False),
        ("l", [(19, 15), (15, 15), (15, 19)], False),
    ],
    "sun": [
        ("c", 12, 12, 4),
        ("l", [(12, 2.8), (12, 5)], False),
        ("l", [(12, 19), (12, 21.2)], False),
        ("l", [(2.8, 12), (5, 12)], False),
        ("l", [(19, 12), (21.2, 12)], False),
        ("l", [(5.5, 5.5), (7.1, 7.1)], False),
        ("l", [(16.9, 16.9), (18.5, 18.5)], False),
        ("l", [(5.5, 18.5), (7.1, 16.9)], False),
        ("l", [(16.9, 7.1), (18.5, 5.5)], False),
    ],
    "moon": [("a", 12, 12, 8.5, 60, 300), ("a", 19, 12, 7.9, 110.4, 249.6)],
    "chevron": [("l", [(9, 5.5), (15.5, 12), (9, 18.5)], False)],
    "chevron_down": [("l", [(5.5, 9), (12, 15.5), (18.5, 9)], False)],
}


def icon_b64(name: str, px: int, rgb: RGB, alpha: float = 1.0, stroke: float = 1.8) -> str:
    shapes = ICONS[name]
    img = Img(px, px)
    k = px / 24.0
    for shape in shapes:
        kind = shape[0]
        sw = stroke
        if kind == "l" and len(shape) > 3:
            sw = shape[3]
        hw = sw / 2
        if kind == "l":
            pts = list(shape[1])
            closed = shape[2]
            segs = list(zip(pts, pts[1:], strict=False))
            if closed:
                segs.append((pts[-1], pts[0]))
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            bb = (min(xs) - hw, min(ys) - hw, max(xs) + hw, max(ys) + hw)

            def dist(ux: float, uy: float, segs=segs, hw=hw) -> float:
                return min(_seg(ux, uy, a[0], a[1], b[0], b[1]) for a, b in segs) - hw
        elif kind == "c":
            _, cx, cy, r = shape
            bb = (cx - r - hw, cy - r - hw, cx + r + hw, cy + r + hw)

            def dist(ux: float, uy: float, cx=cx, cy=cy, r=r, hw=hw) -> float:
                return abs(math.hypot(ux - cx, uy - cy) - r) - hw
        elif kind == "d":
            _, cx, cy, r = shape
            bb = (cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1)

            def dist(ux: float, uy: float, cx=cx, cy=cy, r=r) -> float:
                return math.hypot(ux - cx, uy - cy) - r
        elif kind == "a":
            _, cx, cy, r, a0, a1 = shape
            bb = (cx - r - hw, cy - r - hw, cx + r + hw, cy + r + hw)
            span = a1 - a0
            p0 = (cx + r * math.cos(math.radians(a0)), cy + r * math.sin(math.radians(a0)))
            p1 = (cx + r * math.cos(math.radians(a1)), cy + r * math.sin(math.radians(a1)))

            def dist(ux: float, uy: float, cx=cx, cy=cy, r=r, a0=a0, span=span, p0=p0, p1=p1, hw=hw) -> float:
                ang = math.degrees(math.atan2(uy - cy, ux - cx))
                if (ang - a0) % 360.0 <= span:
                    return abs(math.hypot(ux - cx, uy - cy) - r) - hw
                return min(math.hypot(ux - p0[0], uy - p0[1]), math.hypot(ux - p1[0], uy - p1[1])) - hw
        elif kind == "r":
            _, x, y, w, h, rad = shape
            bb = (x - hw, y - hw, x + w + hw, y + h + hw)

            def dist(ux: float, uy: float, x=x, y=y, w=w, h=h, rad=rad, hw=hw) -> float:
                return abs(_rr(ux, uy, x, y, w, h, rad)) - hw
        else:
            continue
        x0, y0 = max(0, int(bb[0] * k) - 1), max(0, int(bb[1] * k) - 1)
        x1, y1 = min(px, int(bb[2] * k) + 2), min(px, int(bb[3] * k) + 2)
        for y in range(y0, y1):
            uy = (y + 0.5) / k
            for x in range(x0, x1):
                c = _cov(dist((x + 0.5) / k, uy) * k)
                if c > 0.0:
                    img.blend(x, y, rgb, c * alpha)
    return img.b64()


def checkbox_b64(n: int, checked: bool, accent: RGB, border: RGB, mark: RGB = (255, 255, 255)) -> str:
    """Флажок n×n: скруглённый квадрат (залитый с галочкой или пустой с рамкой) с прозрачным фоном."""
    img = Img(n, n)
    r = n * 0.28
    inset = 1.0
    segs = [(0.27 * n, 0.53 * n, 0.43 * n, 0.69 * n), (0.43 * n, 0.69 * n, 0.74 * n, 0.33 * n)]
    hw = max(0.9, n * 0.075)
    for y in range(n):
        for x in range(n):
            px, py = x + 0.5, y + 0.5
            sd = _rr(px, py, inset, inset, n - 2 * inset, n - 2 * inset, r)
            if checked:
                img.blend(x, y, accent, _cov(sd))
                d = min(_seg(px, py, *s) for s in segs) - hw
                img.blend(x, y, mark, _cov(d))
            else:
                img.blend(x, y, border, _cov(abs(sd + 0.8) - 0.8))
    return img.b64()
