"""Тема оформления: палитры (тёмная/светлая), шрифты, масштаб, стиль таблиц, настройки вида.

Один акцентный цвет, скруглённые карточки, спокойная иерархия шрифтов. Тёмная тема по умолчанию.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from ui.raster import mix

DARK: dict[str, str] = {
    "bg": "#15171c",
    "sidebar": "#101216",
    "card": "#1d2027",
    "card2": "#23272f",  # приподнятый слой внутри карточки, чётные строки
    "border": "#2c3039",
    "text": "#f2f4f7",
    "muted": "#a0a8b6",
    "faint": "#6c7585",
    "accent": "#4c8dff",
    "accent_hover": "#6ba1ff",
    "accent_press": "#3b78e6",
    "hero": "#2d63d6",
    "hero_hover": "#3a70e4",
    "on_accent": "#ffffff",
    "on_accent_muted": "#d3e0fc",
    "btn": "#2a2e38",
    "btn_hover": "#343946",
    "btn_press": "#3d4351",
    "track": "#2f343e",
    "nav_hover": "#1a1d23",
    "nav_active": "#20242c",
    "danger": "#e5604f",
    "danger_hover": "#ef7766",
    "danger_press": "#cc4c3c",
    "ok": "#4cc38a",
    "teal": "#2fb7a4",
    "warn": "#e7ae45",
    "disabled_fg": "#5d6574",
    "disabled_bg": "#22252c",
}
LIGHT: dict[str, str] = {
    "bg": "#f1f3f7",
    "sidebar": "#e7eaf0",
    "card": "#ffffff",
    "card2": "#f5f7fa",
    "border": "#dde1e8",
    "text": "#1a1d23",
    "muted": "#5c6575",
    "faint": "#8b93a2",
    "accent": "#2563eb",
    "accent_hover": "#3b78f5",
    "accent_press": "#1d4fc4",
    "hero": "#2563eb",
    "hero_hover": "#3270f0",
    "on_accent": "#ffffff",
    "on_accent_muted": "#d3e0fc",
    "btn": "#e9ecf2",
    "btn_hover": "#dfe3ec",
    "btn_press": "#d3d8e3",
    "track": "#e1e5ec",
    "nav_hover": "#dde1e9",
    "nav_active": "#ffffff",
    "danger": "#d64533",
    "danger_hover": "#e2584a",
    "danger_press": "#b93928",
    "ok": "#1f9d68",
    "teal": "#14a090",
    "warn": "#c98a14",
    "disabled_fg": "#a5acb9",
    "disabled_bg": "#eceff4",
}
TREEMAP_DARK = ("#4c8dff", "#2fb7a4", "#9b7bff", "#ee9a4d", "#58c47f", "#e0698f", "#6fa0d6", "#c7b24e")
TREEMAP_LIGHT = ("#2563eb", "#14a090", "#7c5cf0", "#e0802c", "#2e9e5b", "#d04a78", "#4f86c0", "#b09a2a")

_state = {"mode": "dark", "scale": 1.0}
PALETTE: dict[str, str] = dict(DARK)

FONT_NAMES = ("title", "h1", "h2", "body", "strong", "small", "small_strong", "big", "huge", "mono")
FONTS: dict[str, tkfont.Font] = {}
FONT_FAMILY = "Segoe UI"


def color(role: str) -> str:
    return PALETTE[role]


def mode() -> str:
    return _state["mode"]


def set_mode(m: str) -> None:
    _state["mode"] = "light" if m == "light" else "dark"
    PALETTE.clear()
    PALETTE.update(LIGHT if _state["mode"] == "light" else DARK)


def treemap_colors() -> tuple[str, ...]:
    return TREEMAP_LIGHT if _state["mode"] == "light" else TREEMAP_DARK


def S(n: float) -> int:
    """Пиксели с учётом масштаба экрана (DPI)."""
    return max(1, round(n * _state["scale"])) if n else 0


def scale() -> float:
    return _state["scale"]


def resource_path(*parts: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, *parts)


# --------------------------------------------------------------------------- #
# Настройки вида (тема) — отдельный файл, ядро настроек не трогаем
# --------------------------------------------------------------------------- #
def prefs_path(log_dir: str | None) -> str | None:
    return os.path.join(log_dir, "ui_prefs.json") if log_dir else None


def load_mode(log_dir: str | None) -> str:
    path = prefs_path(log_dir)
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and data.get("theme") in ("dark", "light"):
                return data["theme"]
        except (OSError, ValueError):
            pass
    return "dark"


def save_mode(log_dir: str | None, m: str) -> None:
    path = prefs_path(log_dir)
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"theme": m}, fh)
        os.replace(tmp, path)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Инициализация: масштаб, шрифты, ttk-стиль таблиц
# --------------------------------------------------------------------------- #
def _pick(families: set[str], names: tuple[str, ...], default: str) -> str:
    for n in names:
        if n.lower() in families:
            return n
    return default


def init(root: tk.Tk) -> None:
    """Вызвать один раз после создания окна: определяет масштаб и создаёт шрифты."""
    global FONT_FAMILY
    with contextlib.suppress(tk.TclError):
        _state["scale"] = max(1.0, float(root.tk.call("tk", "scaling")) * 72.0 / 96.0)
    fams = {f.lower() for f in tkfont.families(root)}
    body = _pick(
        fams, ("Segoe UI Variable Text", "Segoe UI", "Inter", "DejaVu Sans", "Noto Sans", "Arial"), "TkDefaultFont"
    )
    head = _pick(fams, ("Segoe UI Variable Display", "Segoe UI", "Inter", "DejaVu Sans", "Noto Sans", "Arial"), body)
    semibold = "Segoe UI Semibold" if "segoe ui semibold" in fams and body == "Segoe UI" else None
    mono = _pick(fams, ("Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New"), "TkFixedFont")
    FONT_FAMILY = body

    def mk(family: str, size: float, bold: bool = False) -> tkfont.Font:
        return tkfont.Font(root=root, family=family, size=-S(size), weight="bold" if bold else "normal")

    strong_family, strong_bold = (semibold, False) if semibold else (body, True)
    head_family, head_bold = (semibold, False) if semibold else (head, True)
    FONTS.clear()
    FONTS.update(
        {
            "title": mk(head_family, 24, head_bold),
            "h1": mk(head_family, 18, head_bold),
            "h2": mk(head_family, 15, head_bold),
            "body": mk(body, 13.5),
            "strong": mk(strong_family, 13.5, strong_bold),
            "small": mk(body, 12),
            "small_strong": mk(strong_family, 12, strong_bold),
            "big": mk(head_family, 34, head_bold),
            "huge": mk(head_family, 52, head_bold),
            "mono": mk(mono, 12),
        }
    )
    root.option_add("*Font", FONTS["body"])
    for name in ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkMenuFont"):
        with contextlib.suppress(tk.TclError):
            tkfont.nametofont(name).configure(family=body, size=-S(13.5))


def font(name: str) -> tkfont.Font:
    return FONTS[name]


def apply_ttk(root: tk.Misc) -> None:
    """Стиль таблиц (Treeview) и прочих редких ttk-виджетов под текущую палитру."""
    st = ttk.Style(root)
    st.theme_use("clam")
    c = PALETTE
    sel = mix(c["card"], c["accent"], 0.32)
    st.configure(
        "Modern.Treeview",
        background=c["card"],
        fieldbackground=c["card"],
        foreground=c["text"],
        borderwidth=0,
        relief="flat",
        rowheight=S(36),
        font=FONTS["body"],
        indent=S(20),
    )
    st.map(
        "Modern.Treeview",
        background=[("selected", sel)],
        foreground=[("selected", c["text"]), ("disabled", c["faint"])],
    )
    st.layout("Modern.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    st.configure(
        "Modern.Treeview.Heading",
        background=c["card"],
        foreground=c["muted"],
        relief="flat",
        borderwidth=0,
        bordercolor=c["card"],
        lightcolor=c["card"],
        darkcolor=c["card"],
        font=FONTS["small_strong"],
        padding=(S(10), S(10)),
    )
    st.map("Modern.Treeview.Heading", background=[("active", c["card"])], foreground=[("active", c["text"])])
    st.configure("TProgressbar", background=c["accent"], troughcolor=c["track"], borderwidth=0)


def set_window_icon(root: tk.Tk) -> None:
    ico, png = resource_path("assets", "icon.ico"), resource_path("assets", "icon.png")
    try:
        if sys.platform == "win32" and os.path.exists(ico):
            root.iconbitmap(default=ico)
        if os.path.exists(png):
            root._icon_img = tk.PhotoImage(file=png)  # type: ignore[attr-defined]
            root.iconphoto(True, root._icon_img)  # type: ignore[attr-defined]
    except tk.TclError:
        pass
