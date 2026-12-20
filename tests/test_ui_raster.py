"""Тесты v2.2 без Tk: растеризатор иконок/углов/колец и безопасные функции оформления окна в winapi."""

from __future__ import annotations

import base64
import struct
import sys
import zlib
from pathlib import Path

import pytest

import winapi
from ui import raster

ROOT = Path(__file__).resolve().parent.parent


def _decode_png(b64: str) -> tuple[int, int, bytes]:
    raw = base64.b64decode(b64)
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", raw[16:24])
    pos, idat = 8, b""
    while pos < len(raw):
        ln = struct.unpack(">I", raw[pos : pos + 4])[0]
        tag = raw[pos + 4 : pos + 8]
        if tag == b"IDAT":
            idat += raw[pos + 8 : pos + 8 + ln]
        pos += 12 + ln
    return w, h, zlib.decompress(idat)


# ------------------------------------------------------------------ растеризатор
def test_mix_and_hex_roundtrip():
    assert raster.hex_to_rgb("#102030") == (16, 32, 48)
    assert raster.rgb_to_hex((16, 32, 48)) == "#102030"
    assert raster.mix("#000000", "#ffffff", 0.5) == "#808080"
    assert raster.mix("#112233", "#112233", 0.7) == "#112233"


def test_corners_are_valid_png_with_transparent_outside():
    tl, tr, bl, br = raster.corners_b64(10, (30, 30, 40), (60, 60, 70))
    for b64 in (tl, tr, bl, br):
        w, h, data = _decode_png(b64)
        assert (w, h) == (10, 10)
        assert len(data) == h * (1 + w * 4)
    w, h, data = _decode_png(tl)
    # верхний левый пиксель вне скругления — полностью прозрачный (фильтр 0 в начале строки)
    assert data[1 + 3] == 0


def test_ring_and_disc_and_checkbox_render():
    for b64 in (
        raster.ring_b64(64, 8, 0.0, (40, 40, 50), (80, 140, 255)),
        raster.ring_b64(64, 8, 0.5, (40, 40, 50), (80, 140, 255)),
        raster.ring_b64(64, 8, 1.0, (40, 40, 50), (80, 140, 255)),
        raster.disc_b64(20, (255, 255, 255)),
        raster.checkbox_b64(18, True, (76, 141, 255), (120, 120, 130)),
        raster.checkbox_b64(18, False, (76, 141, 255), (120, 120, 130)),
    ):
        w, h, data = _decode_png(b64)
        assert len(data) == h * (1 + w * 4)


def test_all_icons_render_and_have_content():
    assert len(raster.ICONS) >= 25
    for name in raster.ICONS:
        w, h, data = _decode_png(raster.icon_b64(name, 24, (200, 210, 230)))
        assert (w, h) == (24, 24)
        alpha = [data[y * (1 + 24 * 4) + 1 + x * 4 + 3] for y in range(24) for x in range(24)]
        assert max(alpha) > 200, name  # иконка не пустая
        assert min(alpha) == 0, name  # и не залита целиком


# ------------------------------------------------------------------ оформление окна
@pytest.mark.skipif(sys.platform == "win32", reason="проверка для Linux")
def test_window_style_functions_are_safe_noops_on_linux():
    if sys.platform == "win32":
        pytest.skip("проверка для не-Windows")
    assert winapi.toplevel_hwnd(12345) == 0
    assert winapi.apply_window_style(0, True) == {}
    assert winapi.apply_window_style(777, False, (1, 2, 3), mica=True) == {}
    winapi.refresh_window_frame(0)
    winapi.enable_dpi_awareness()


def test_window_style_uses_documented_dwm_attributes():
    assert winapi.DWMWA_USE_IMMERSIVE_DARK_MODE == 20
    assert winapi.DWMWA_USE_IMMERSIVE_DARK_MODE_OLD == 19
    assert winapi.DWMWA_SYSTEMBACKDROP_TYPE == 38
    assert winapi._colorref((1, 2, 3)) == 1 | (2 << 8) | (3 << 16)


def test_ui_package_has_no_ctypes_or_network_imports():
    banned = (
        "import ctypes",
        "from ctypes",
        "windll",
        "import socket",
        "import urllib",
        "import requests",
        "http.client",
    )
    for path in (ROOT / "ui").glob("*.py"):
        src = path.read_text(encoding="utf-8")
        for token in banned:
            assert token not in src, (path.name, token)
