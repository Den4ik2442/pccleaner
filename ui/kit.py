"""Собственные виджеты: скруглённые карточки и кнопки, кольца, переключатели, поля, полосы.

Только tkinter. Все скругления рисуются сглаженными PNG-углами (см. raster.py), поэтому края плавные
без Pillow и customtkinter. Цвета берутся из theme.PALETTE по имени роли и обновляются при смене темы
(метод ``_retheme``).
"""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from ui import raster, theme
from ui.theme import S

C = theme.color
F = theme.font

_IMG: dict[tuple, tk.PhotoImage] = {}


_OLD: list[tk.PhotoImage] = []  # старые картинки живут, пока на них ссылаются уже нарисованные виджеты


def reset_cache() -> None:
    _OLD.extend(_IMG.values())
    _IMG.clear()


def _role_of(master: tk.Misc) -> str:
    return getattr(master, "_bgrole", "bg")


def _rgb(role_or_hex: str) -> raster.RGB:
    return raster.hex_to_rgb(role_or_hex if role_or_hex.startswith("#") else C(role_or_hex))


def _photo(master: tk.Misc, key: tuple, b64: Callable[[], str]) -> tk.PhotoImage:
    img = _IMG.get(key)
    if img is None:
        img = tk.PhotoImage(master=master, data=b64())
        _IMG[key] = img
    return img


def icon_image(master: tk.Misc, name: str, size: float, color: str, alpha: float = 1.0, stroke: float = 1.8):
    px = max(8, S(size))
    col = color if color.startswith("#") else C(color)
    return _photo(
        master,
        ("icon", name, px, col, alpha, stroke),
        lambda: raster.icon_b64(name, px, raster.hex_to_rgb(col), alpha, stroke),
    )


def checkbox_image(master: tk.Misc, checked: bool, size: float = 18) -> tk.PhotoImage:
    px = max(12, S(size))
    acc, brd = C("accent"), C("faint")
    return _photo(
        master,
        ("cb", px, checked, acc, brd),
        lambda: raster.checkbox_b64(px, checked, raster.hex_to_rgb(acc), raster.hex_to_rgb(brd)),
    )


def draw_round(
    cv: tk.Canvas,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    r: float,
    fill: str,
    border: str | None = None,
    bw: int = 1,
    tag: str = "shape",
) -> None:
    """Скруглённый прямоугольник со сглаженными углами (9 частей: 4 угла-картинки + 3 прямоугольника)."""
    x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return
    r = int(max(0, min(r, w // 2, h // 2)))

    def rect(a: int, b: int, c: int, d: int, col: str) -> None:
        if c > a and d > b:
            cv.create_rectangle(a, b, c, d, fill=col, outline="", width=0, tags=tag)

    if r < 1:
        rect(x0, y0, x1, y1, border or fill)
        if border:
            rect(x0 + bw, y0 + bw, x1 - bw, y1 - bw, fill)
        return
    edge = border or fill
    rect(x0 + r - 1, y0, x1 - r + 1, y1, edge)
    rect(x0, y0 + r - 1, x0 + r, y1 - r + 1, edge)
    rect(x1 - r, y0 + r - 1, x1, y1 - r + 1, edge)
    if border:
        rect(x0 + r - 1, y0 + bw, x1 - r + 1, y1 - bw, fill)
        rect(x0 + bw, y0 + r - 1, x0 + r, y1 - r + 1, fill)
        rect(x1 - r, y0 + r - 1, x1 - bw, y1 - r + 1, fill)
    key = ("corner", r, fill, border, bw)
    imgs = []
    for i in range(4):
        img = _IMG.get(key + (i,))
        if img is None:  # углы строятся все четыре за один проход
            parts = raster.corners_b64(r, raster.hex_to_rgb(fill), raster.hex_to_rgb(border) if border else None, bw)
            for j, data in enumerate(parts):
                _IMG[key + (j,)] = tk.PhotoImage(master=cv, data=data)
            img = _IMG[key + (i,)]
        imgs.append(img)
    cv.create_image(x0, y0, anchor="nw", image=imgs[0], tags=tag)
    cv.create_image(x1 - r, y0, anchor="nw", image=imgs[1], tags=tag)
    cv.create_image(x0, y1 - r, anchor="nw", image=imgs[2], tags=tag)
    cv.create_image(x1 - r, y1 - r, anchor="nw", image=imgs[3], tags=tag)


# --------------------------------------------------------------------------- #
# Базовые виджеты
# --------------------------------------------------------------------------- #
class Frame(tk.Frame):
    def __init__(self, master: tk.Misc, bg: str | None = None, **kw) -> None:
        role = bg or _role_of(master)
        super().__init__(master, bg=C(role), highlightthickness=0, bd=0, **kw)
        self._bgrole = role

    def _retheme(self) -> None:
        self.configure(bg=C(self._bgrole))


class Label(tk.Label):
    def __init__(
        self, master: tk.Misc, text: str = "", font: str = "body", fg: str = "text", bg: str | None = None, **kw
    ) -> None:
        role = bg or _role_of(master)
        super().__init__(master, text=text, font=F(font), fg=C(fg), bg=C(role), bd=0, highlightthickness=0, **kw)
        self._bgrole, self._fgrole = role, fg

    def _retheme(self) -> None:
        self.configure(bg=C(self._bgrole), fg=C(self._fgrole))

    def set_fg(self, role: str) -> None:
        self._fgrole = role
        self.configure(fg=C(role))


class Card(Frame):
    """Скруглённая карточка. Содержимое кладут в ``card.body``."""

    def __init__(
        self, master: tk.Misc, role: str = "card", radius: float = 14, pad: float = 18, border: bool = True, **kw
    ) -> None:
        super().__init__(master)
        self._cardrole, self._radius, self._border = role, S(radius), border
        self.canvas = tk.Canvas(self, bg=C(self._bgrole), highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        inset = max(1, int(self._radius * 0.3) + 1)
        self.body = Frame(self, bg=role)
        self.body.pack(fill="both", expand=True, padx=inset + S(pad), pady=inset + S(pad))
        self.canvas.bind("<Configure>", lambda _e: self._paint())

    def _paint(self) -> None:
        cv = self.canvas
        cv.delete("all")
        w, h = cv.winfo_width(), cv.winfo_height()
        draw_round(cv, 0, 0, w, h, self._radius, C(self._cardrole), C("border") if self._border else None)

    def _retheme(self) -> None:
        super()._retheme()
        self.canvas.configure(bg=C(self._bgrole))
        self._paint()


class Button(tk.Canvas):
    STYLES = ("primary", "secondary", "ghost", "danger", "light", "hero_ghost")

    def __init__(
        self,
        master: tk.Misc,
        text: str = "",
        command: Callable[[], None] | None = None,
        style: str = "secondary",
        icon: str | None = None,
        height: float = 38,
        padx: float = 18,
        font: str = "strong",
        compact: bool = False,
    ) -> None:
        if compact:
            height, padx, font = 32, 14, "small_strong"
        self._bgrole = _role_of(master)
        super().__init__(master, bg=C(self._bgrole), highlightthickness=0, bd=0, cursor="hand2", takefocus=1)
        self._text, self._cmd, self._style, self._icon = text, command, style, icon
        self._fontname, self._h, self._padx = font, S(height), S(padx)
        self._state, self._hover, self._down, self._ring, self._mouse = "normal", False, False, False, False
        self._cw = 10
        self._layout()
        self.bind("<Configure>", self._on_resize)
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<space>", lambda _e: self.invoke())
        self.bind("<Return>", lambda _e: self.invoke())

    # --- оформление
    def _layout(self) -> None:
        fnt = F(self._fontname)
        icon_w = S(18) + S(8) if self._icon else 0
        self._tw = fnt.measure(self._text) if self._text else 0
        self._cw = self._padx * 2 + icon_w + self._tw if self._text else self._h
        tk.Canvas.configure(self, width=self._cw, height=self._h)
        self._paint()

    def _focus_in(self, _e: tk.Event) -> None:
        self._ring = not self._mouse  # рамка фокуса только при навигации с клавиатуры
        self._paint()

    def _focus_out(self, _e: tk.Event) -> None:
        self._ring = self._mouse = False
        self._paint()

    def _on_resize(self, e: tk.Event) -> None:
        if e.width != self._cw and e.width > 1:
            self._cw = e.width
            self._paint()

    def _colors(self) -> tuple[str | None, str]:
        st, dis = self._style, self._state == "disabled"
        if dis:
            return (None if st == "ghost" else C("disabled_bg")), C("disabled_fg")
        idx = 2 if self._down else 1 if self._hover else 0
        if st == "primary":
            return (C("accent"), C("accent_hover"), C("accent_press"))[idx], C("on_accent")
        if st == "danger":
            return (C("danger"), C("danger_hover"), C("danger_press"))[idx], "#ffffff"
        if st == "ghost":
            return (None, C("btn"), C("btn_hover"))[idx], C("text")
        if st == "light":
            return ("#ffffff", "#eaf0ff", "#d4e1ff")[idx], C("hero")
        if st == "hero_ghost":
            return raster.mix(C("hero"), "#ffffff", (0.16, 0.26, 0.10)[idx]), "#ffffff"
        return (C("btn"), C("btn_hover"), C("btn_press"))[idx], C("text")

    def _paint(self) -> None:
        self.delete("all")
        fill, fg = self._colors()
        if self._ring and self._state == "normal":
            draw_round(self, 0, 0, self._cw, self._h, S(10), fill or C(self._bgrole), C("accent"), bw=max(1, S(2)))
        elif fill is not None:
            draw_round(self, 0, 0, self._cw, self._h, S(10), fill)
        icon_w = S(18) + S(8) if self._icon else 0
        total = icon_w + self._tw
        x = (self._cw - total) / 2
        if self._icon:
            self.create_image(x, self._h / 2, anchor="w", image=icon_image(self, self._icon, 18, fg, stroke=2.0))
            x += icon_w
        if self._text:
            self.create_text(x, self._h / 2, anchor="w", text=self._text, font=F(self._fontname), fill=fg)

    def _retheme(self) -> None:
        tk.Canvas.configure(self, bg=C(self._bgrole))
        self._layout()

    def _set_hover(self, v: bool) -> None:
        self._hover = v
        if not v:
            self._down = False
        self._paint()

    def _press(self, _e: tk.Event) -> None:
        if self._state == "normal":
            self._down = True
            self._mouse = True
            self._paint()
            self.focus_set()

    def _release(self, e: tk.Event) -> None:
        was = self._down
        self._down = False
        self._paint()
        if was and 0 <= e.x <= self._cw and 0 <= e.y <= self._h:
            self.invoke()

    def invoke(self) -> None:
        if self._state == "normal" and self._cmd:
            self._cmd()

    # --- совместимость с ttk-стилем: configure(state=..., text=...)
    def configure(self, cnf=None, **kw):  # type: ignore[override]
        if cnf:
            kw.update(cnf)
        relayout = False
        for key in ("text", "icon", "style", "command", "state"):
            if key in kw:
                val = kw.pop(key)
                if key == "command":
                    self._cmd = val
                elif key == "state":
                    self._state = "disabled" if str(val) == "disabled" else "normal"
                    self.configure_cursor()
                else:
                    setattr(self, "_" + key, val)
                    relayout = relayout or key in ("text", "icon")
        if relayout:
            self._layout()
        else:
            self._paint()
        if kw:
            tk.Canvas.configure(self, **kw)

    config = configure

    def configure_cursor(self) -> None:
        tk.Canvas.configure(self, cursor="arrow" if self._state == "disabled" else "hand2")

    def cget(self, key):  # type: ignore[override]
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        return tk.Canvas.cget(self, key)


class NavItem(tk.Canvas):
    """Пункт бокового меню: иконка + подпись, подсветка при наведении и для активного."""

    def __init__(self, master: tk.Misc, text: str, icon: str, command: Callable[[], None]) -> None:
        self._bgrole = _role_of(master)
        super().__init__(master, bg=C(self._bgrole), highlightthickness=0, bd=0, cursor="hand2", height=S(38))
        self._text, self._icon, self._cmd = text, icon, command
        self.active = False
        self._hover = False
        self.bind("<Configure>", lambda _e: self._paint())
        self.bind("<Enter>", lambda _e: self._hv(True))
        self.bind("<Leave>", lambda _e: self._hv(False))
        self.bind("<Button-1>", lambda _e: self._cmd())

    def _hv(self, v: bool) -> None:
        self._hover = v
        self._paint()

    def set_active(self, v: bool) -> None:
        self.active = v
        self._paint()

    def _paint(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        if self.active or self._hover:
            draw_round(self, S(8), S(2), w - S(8), h - S(2), S(9), C("nav_active") if self.active else C("nav_hover"))
        if self.active:
            draw_round(self, S(8), h / 2 - S(9), S(11), h / 2 + S(9), S(2), C("accent"))
        col = C("accent") if self.active else C("muted")
        self.create_image(S(26), h / 2, anchor="w", image=icon_image(self, self._icon, 20, col, stroke=1.9))
        self.create_text(
            S(58),
            h / 2,
            anchor="w",
            text=self._text,
            font=F("strong" if self.active else "body"),
            fill=C("text") if self.active else C("muted"),
        )

    def _retheme(self) -> None:
        tk.Canvas.configure(self, bg=C(self._bgrole))
        self._paint()


class Segmented(tk.Canvas):
    """Переключатель-сегменты (вместо радиокнопок)."""

    def __init__(
        self,
        master: tk.Misc,
        values: list[tuple[str, str]],
        variable: tk.StringVar,
        command: Callable[[], None] | None = None,
        pad: float = 16,
    ) -> None:
        self._bgrole = _role_of(master)
        super().__init__(master, bg=C(self._bgrole), highlightthickness=0, bd=0, cursor="hand2")
        self.values, self.var, self._cmd = values, variable, command
        self._pad, self._h = S(pad), S(38)
        self._widths = [F("strong").measure(label) + 2 * self._pad for _k, label in values]
        tk.Canvas.configure(self, width=sum(self._widths) + S(8), height=self._h)
        self.bind("<Button-1>", self._click)
        self.var.trace_add("write", lambda *_a: self._paint())
        self._paint()

    def set_values(self, values: list[tuple[str, str]]) -> None:
        """Сменить подписи (например, счётчики «Устаревшие (3)»)."""
        self.values = values
        self._widths = [F("strong").measure(label) + 2 * self._pad for _k, label in values]
        tk.Canvas.configure(self, width=sum(self._widths) + S(8))
        self._paint()

    def _click(self, e: tk.Event) -> None:
        x = S(4)
        for (key, _label), w in zip(self.values, self._widths, strict=True):
            if x <= e.x < x + w:
                if self.var.get() != key:
                    self.var.set(key)
                    if self._cmd:
                        self._cmd()
                return
            x += w

    def _paint(self) -> None:
        self.delete("all")
        total = sum(self._widths) + S(8)
        draw_round(self, 0, 0, total, self._h, S(11), C("btn"))
        x = S(4)
        for (key, label), w in zip(self.values, self._widths, strict=True):
            on = self.var.get() == key
            if on:
                draw_round(self, x, S(4), x + w, self._h - S(4), S(8), C("accent"))
            self.create_text(
                x + w / 2, self._h / 2, text=label, font=F("strong"), fill=C("on_accent") if on else C("muted")
            )
            x += w

    def _retheme(self) -> None:
        tk.Canvas.configure(self, bg=C(self._bgrole))
        self._paint()


class Switch(tk.Canvas):
    def __init__(self, master: tk.Misc, variable: tk.BooleanVar, command: Callable[[], None] | None = None) -> None:
        self._bgrole = _role_of(master)
        self._cw, self._h = S(44), S(24)
        super().__init__(
            master, bg=C(self._bgrole), width=self._cw, height=self._h, highlightthickness=0, bd=0, cursor="hand2"
        )
        self.var, self._cmd = variable, command
        self.bind("<Button-1>", self._toggle)
        self.var.trace_add("write", lambda *_a: self._paint())
        self._paint()

    def _toggle(self, _e: tk.Event) -> None:
        self.var.set(not self.var.get())
        if self._cmd:
            self._cmd()

    def _paint(self) -> None:
        self.delete("all")
        on = bool(self.var.get())
        draw_round(
            self, 0, 0, self._cw, self._h, self._h // 2, C("accent") if on else C("track"), None if on else C("border")
        )
        d = self._h - S(8)
        x = self._cw - S(4) - d if on else S(4)
        knob = _photo(self, ("disc", d, "#ffffff"), lambda: raster.disc_b64(d, (255, 255, 255)))
        self.create_image(x, S(4), anchor="nw", image=knob)

    def _retheme(self) -> None:
        tk.Canvas.configure(self, bg=C(self._bgrole))
        self._paint()


class Check(Frame):
    """Флажок со скруглённым квадратом и подписью."""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        variable: tk.BooleanVar,
        command: Callable[[], None] | None = None,
        font: str = "body",
    ) -> None:
        super().__init__(master)
        self.var, self._cmd = variable, command
        self.box = tk.Canvas(
            self, width=S(22), height=S(22), bg=C(self._bgrole), highlightthickness=0, bd=0, cursor="hand2"
        )
        self.box.pack(side="left")
        self.lbl = Label(self, text, font=font)
        self.lbl.configure(cursor="hand2")
        self.lbl.pack(side="left", padx=(S(10), 0))
        for w in (self.box, self.lbl):
            w.bind("<Button-1>", self._toggle)
        self.var.trace_add("write", lambda *_a: self._paint())
        self._paint()

    def _toggle(self, _e: tk.Event) -> None:
        self.var.set(not self.var.get())
        if self._cmd:
            self._cmd()

    def _paint(self) -> None:
        cv = self.box
        cv.delete("all")
        on = bool(self.var.get())
        n = S(22)
        if on:
            draw_round(cv, S(1), S(1), n - S(1), n - S(1), S(7), C("accent"))
            cv.create_image(n / 2, n / 2, image=icon_image(cv, "check", 15, "#ffffff", stroke=2.3))
        else:
            draw_round(cv, S(1), S(1), n - S(1), n - S(1), S(7), C(self._bgrole), C("faint"), bw=max(1, S(1.6)))

    def _retheme(self) -> None:
        super()._retheme()
        self.box.configure(bg=C(self._bgrole))
        self._paint()


class Field(Frame):
    """Поле ввода в скруглённой рамке; с ``values`` справа появляется выпадающий список."""

    def __init__(
        self,
        master: tk.Misc,
        textvariable: tk.StringVar,
        width: int = 24,
        values: list[str] | None = None,
        fill: str = "card2",
        readonly: bool = False,
        placeholder: str = "",
    ) -> None:
        super().__init__(master)
        self._fill, self._focus, self._readonly, self._enabled = fill, False, readonly, True
        self.cv = tk.Canvas(self, bg=C(self._bgrole), highlightthickness=0, bd=0)
        self.cv.place(x=0, y=0, relwidth=1, relheight=1)
        self.entry = tk.Entry(
            self,
            textvariable=textvariable,
            relief="flat",
            bd=0,
            highlightthickness=0,
            bg=C(fill),
            fg=C("text"),
            insertbackground=C("text"),
            disabledbackground=C(fill),
            disabledforeground=C("faint"),
            font=F("body"),
            width=width,
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=(S(14), S(10)), pady=S(10))
        self.values: list[str] = list(values or [])
        self.on_pick: Callable[[str], None] | None = None
        self.var = textvariable
        self.chev: tk.Label | None = None
        if values is not None:
            self.chev = tk.Label(self, bg=C(fill), cursor="hand2", bd=0, highlightthickness=0)
            self.chev.configure(image=icon_image(self, "chevron_down", 16, "muted", stroke=2.0))
            self.chev.pack(side="right", padx=(0, S(10)))
            self.chev.bind("<Button-1>", self._popup)
            if readonly:
                self.entry.configure(state="readonly", readonlybackground=C(fill), cursor="hand2")
                self.entry.bind("<Button-1>", self._popup)
        self.cv.bind("<Configure>", lambda _e: self._paint())
        self.entry.bind("<FocusIn>", lambda _e: self._focus_set(True))
        self.entry.bind("<FocusOut>", lambda _e: self._focus_set(False))
        self.hint: tk.Label | None = None
        if placeholder:
            self.hint = tk.Label(
                self, text=placeholder, bg=C(fill), fg=C("faint"), font=F("body"), bd=0, cursor="xterm"
            )
            self.hint.bind("<Button-1>", lambda _e: self.entry.focus_set())
            textvariable.trace_add("write", lambda *_a: self._update_hint())
            self.after_idle(self._update_hint)

    def _update_hint(self) -> None:
        if self.hint is None:
            return
        try:
            if self.var.get() or self._focus:
                self.hint.place_forget()
            else:
                self.hint.place(in_=self.entry, x=0, rely=0.5, anchor="w")
        except tk.TclError:
            pass

    def _focus_set(self, v: bool) -> None:
        self._focus = v
        self._paint()
        self._update_hint()

    def _paint(self) -> None:
        cv = self.cv
        cv.delete("all")
        w, h = cv.winfo_width(), cv.winfo_height()
        draw_round(
            cv,
            0,
            0,
            w,
            h,
            S(10),
            C(self._fill),
            C("accent") if self._focus else C("border"),
            bw=max(1, S(1.5)) if self._focus else 1,
        )

    def set_enabled(self, on: bool) -> None:
        self._enabled = on
        self.entry.configure(state=("readonly" if self._readonly else "normal") if on else "disabled")
        if self.chev is not None:
            self.chev.configure(cursor="hand2" if on else "arrow")

    def _popup(self, _e: tk.Event | None = None) -> str | None:
        if not self.values or not self._enabled:
            return None
        m = tk.Menu(
            self,
            tearoff=0,
            bg=C("card"),
            fg=C("text"),
            activebackground=C("accent"),
            activeforeground="#ffffff",
            bd=0,
            relief="flat",
            font=F("body"),
        )
        for v in self.values:
            m.add_command(label=v, command=lambda v=v: self._pick(v))
        x, y = self.winfo_rootx(), self.winfo_rooty() + self.winfo_height()
        with contextlib.suppress(tk.TclError):
            m.tk_popup(x, y)
        return "break"

    def _pick(self, v: str) -> None:
        self.var.set(v)
        if self.on_pick:
            self.on_pick(v)

    def set_values(self, values: list[str]) -> None:
        self.values = list(values)

    def _retheme(self) -> None:
        super()._retheme()
        self.cv.configure(bg=C(self._bgrole))
        self.entry.configure(
            bg=C(self._fill), fg=C("text"), insertbackground=C("text"), disabledbackground=C(self._fill)
        )
        if self._readonly:
            self.entry.configure(readonlybackground=C(self._fill))
        if self.hint is not None:
            self.hint.configure(bg=C(self._fill), fg=C("faint"))
        if self.chev is not None:
            self.chev.configure(bg=C(self._fill), image=icon_image(self, "chevron_down", 16, "muted", stroke=2.0))
        self._paint()


class Scrollbar(tk.Canvas):
    """Тонкая скруглённая полоса прокрутки; скрывается, если прокручивать нечего."""

    def __init__(self, master: tk.Misc, command: Callable[..., object]) -> None:
        self._bgrole = _role_of(master)
        super().__init__(master, bg=C(self._bgrole), width=S(12), highlightthickness=0, bd=0)
        self._cmd = command
        self._first, self._last = 0.0, 1.0
        self._drag: float | None = None
        self.bind("<Configure>", lambda _e: self._paint())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_drag", None))
        self._wheel = lambda steps: self._cmd("scroll", steps, "units")

    def set(self, first: str | float, last: str | float) -> None:
        self._first, self._last = float(first), float(last)
        full = self._first <= 0.0 and self._last >= 1.0
        # 2.9: полоса всегда занимает своё место (только не рисуется), иначе её появление/скрытие
        # меняет ширину холста на 12 px и вместе с autowrap даёт бесконечный цикл <Configure>.
        self._paint()

    def _thumb(self) -> tuple[int, int]:
        h = max(self.winfo_height(), 1)
        top = int(self._first * h)
        bot = max(int(self._last * h), top + S(28))
        return top, min(bot, h)

    def _paint(self) -> None:
        self.delete("all")
        if self._first <= 0.0 and self._last >= 1.0:
            return
        top, bot = self._thumb()
        w = self.winfo_width()
        draw_round(
            self, w - S(8), top + 1, w - S(2), bot - 1, S(3), C("faint") if self._drag is not None else C("track")
        )

    def _press(self, e: tk.Event) -> None:
        top, bot = self._thumb()
        if top <= e.y <= bot:
            self._drag = e.y - top
        else:
            self._cmd("scroll", -1 if e.y < top else 1, "pages")

    def _motion(self, e: tk.Event) -> None:
        if self._drag is None:
            return
        h = max(self.winfo_height(), 1)
        self._cmd("moveto", max(0.0, min(1.0, (e.y - self._drag) / h)))

    def _retheme(self) -> None:
        tk.Canvas.configure(self, bg=C(self._bgrole))
        self._paint()


class ProgressBar(tk.Canvas):
    def __init__(self, master: tk.Misc, width: int = 220, height: float = 6) -> None:
        self._bgrole = _role_of(master)
        self._cw, self._h = S(width), S(height)
        super().__init__(master, bg=C(self._bgrole), width=self._cw, height=self._h, highlightthickness=0, bd=0)
        self._value = 0.0
        self._indet = False
        self._pos = 0.0
        self._job: str | None = None
        self._paint()

    def set(self, frac: float) -> None:
        self.stop()
        self._value = max(0.0, min(1.0, frac))
        self._paint()

    def start(self) -> None:
        if self._indet:
            return
        self._indet = True
        self._tick()

    def stop(self) -> None:
        self._indet = False
        if self._job:
            with contextlib.suppress(tk.TclError):
                self.after_cancel(self._job)
            self._job = None

    def _tick(self) -> None:
        if not self._indet:
            return
        self._pos = (self._pos + 0.018) % 1.6
        self._paint()
        self._job = self.after(24, self._tick)

    def _paint(self) -> None:
        self.delete("all")
        draw_round(self, 0, 0, self._cw, self._h, self._h // 2, C("track"))
        if self._indet:
            seg = self._cw * 0.32
            x0 = (self._pos - 0.3) * self._cw
            a, b = max(0, x0), min(self._cw, x0 + seg)
            if b - a >= 2:
                draw_round(self, a, 0, b, self._h, self._h // 2, C("accent"))
        elif self._value > 0:
            draw_round(self, 0, 0, max(self._h, self._cw * self._value), self._h, self._h // 2, C("accent"))

    def _retheme(self) -> None:
        tk.Canvas.configure(self, bg=C(self._bgrole))
        self._paint()


class Ring(tk.Canvas):
    """Кольцевой индикатор с подписью по центру."""

    def __init__(self, master: tk.Misc, size: int = 120, width: int = 12) -> None:
        self._bgrole = _role_of(master)
        self._size, self._width = S(size), S(width)
        super().__init__(master, bg=C(self._bgrole), width=self._size, height=self._size, highlightthickness=0, bd=0)
        self._st: tuple = (0.0, "", "", "accent")
        self._paint()

    def set(self, frac: float, text: str = "", sub: str = "", color: str = "accent") -> None:
        self._st = (frac, text, sub, color)
        self._paint()

    def _paint(self) -> None:
        self.delete("all")
        frac, text, sub, color = self._st
        n, wd = self._size, self._width
        track, fg = C("track"), C(color)
        on_hero = self._bgrole == "hero"
        if on_hero:
            track = raster.mix(C("hero"), "#ffffff", 0.22)
        key = ("ring", n, wd, round(frac * 360), track, fg)
        img = _photo(self, key, lambda: raster.ring_b64(n, wd, frac, raster.hex_to_rgb(track), raster.hex_to_rgb(fg)))
        self.create_image(0, 0, anchor="nw", image=img)
        if text:
            self.create_text(
                n / 2,
                n / 2 - (S(8) if sub else 0),
                text=text,
                font=F("h1" if n >= S(110) else "h2"),
                fill=C("on_accent" if on_hero else "text"),
            )
        if sub:
            self.create_text(
                n / 2, n / 2 + S(16), text=sub, font=F("small"), fill=C("on_accent_muted" if on_hero else "muted")
            )

    def _retheme(self) -> None:
        tk.Canvas.configure(self, bg=C(self._bgrole))
        self._paint()


class ScanDial(tk.Canvas):
    """Большая круглая кнопка «Сканировать» с кольцом прогресса (в духе Driver Booster).

    set_idle(text, sub) — кнопка; set_busy(text, sub, frac=None) — вращающаяся дуга (frac=None) или
    заполнение кольца (0..1). Картинки рисуются сглаженными PNG и кэшируются.
    """

    def __init__(self, master: tk.Misc, size: int = 220, command: Callable[[], None] | None = None) -> None:
        self._bgrole = _role_of(master)
        self._n = S(size)
        super().__init__(master, bg=C(self._bgrole), width=self._n, height=self._n, highlightthickness=0, bd=0)
        self._cmd = command
        self._busy, self._hover, self._enabled = False, False, True
        self._text, self._sub, self._frac = "Сканировать", "", None
        self._angle = 0
        self._job: str | None = None
        self.configure(cursor="hand2")
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._click)
        self._paint()

    def _set_hover(self, v: bool) -> None:
        self._hover = v
        self._paint()

    def _click(self, _e=None) -> None:
        if not self._busy and self._enabled and self._cmd:
            self._cmd()

    def invoke(self) -> None:
        self._click()

    def set_enabled(self, v: bool) -> None:
        self._enabled = v
        self.configure(cursor="hand2" if v and not self._busy else "arrow")
        self._paint()

    def set_idle(self, text: str = "Сканировать", sub: str = "") -> None:
        self._busy, self._text, self._sub, self._frac = False, text, sub, None
        self._stop()
        self.configure(cursor="hand2" if self._enabled else "arrow")
        self._paint()

    def set_busy(self, text: str = "", sub: str = "", frac: float | None = None) -> None:
        self._text, self._sub = text, sub
        self._frac = None if frac is None else max(0.0, min(1.0, frac))
        self.configure(cursor="watch")
        if not self._busy:
            self._busy = True
            self._tick()
        else:
            self._paint()

    @property
    def busy(self) -> bool:
        return self._busy

    def _stop(self) -> None:
        if self._job:
            with contextlib.suppress(tk.TclError):
                self.after_cancel(self._job)
            self._job = None

    def destroy(self) -> None:
        self._busy = False
        self._stop()
        super().destroy()

    def _tick(self) -> None:
        if not self._busy:
            return
        self._angle = (self._angle + 30) % 360
        self._paint()
        self._job = self.after(70, self._tick)

    def _paint(self) -> None:
        self.delete("all")
        n = self._n
        ring_w = max(4, S(10))
        track = C("track")
        acc = C("accent_hover" if self._hover and not self._busy and self._enabled else "accent")
        if not self._enabled and not self._busy:
            acc = C("disabled_fg")
        if self._busy:
            if self._frac is None:
                key = ("dial_spin", n, ring_w, self._angle, track, acc)
                img = _photo(
                    self,
                    key,
                    lambda: raster.ring_b64(n, ring_w, 0.24, _rgb(track), _rgb(acc), start_deg=self._angle - 90),
                )
            else:
                q = round(self._frac * 40) / 40
                key = ("dial_fill", n, ring_w, q, track, acc)
                img = _photo(self, key, lambda: raster.ring_b64(n, ring_w, q, _rgb(track), _rgb(acc)))
            self.create_image(0, 0, anchor="nw", image=img)
            inner = n - 2 * ring_w - S(18)
            key = ("dial_disc", inner, C("card2"))
            disc = _photo(self, key, lambda: raster.disc_b64(inner, _rgb(C("card2"))))
            self.create_image(n / 2, n / 2, image=disc)
            self.create_text(n / 2, n / 2 - S(10), text=self._text, font=F("h1"), fill=C("text"))
            if self._sub:
                self.create_text(
                    n / 2, n / 2 + S(24), text=self._sub, font=F("small"), fill=C("muted"), width=inner - S(24),
                    justify="center",
                )  # fmt: skip
            return
        # кнопка: мягкое кольцо-ореол + залитый круг
        halo = raster.mix(C(self._bgrole), acc, 0.18)
        key = ("dial_halo", n, halo)
        img = _photo(self, key, lambda: raster.disc_b64(n, _rgb(halo)))
        self.create_image(n / 2, n / 2, image=img)
        inner = n - S(28)
        key = ("dial_btn", inner, acc)
        disc = _photo(self, key, lambda: raster.disc_b64(inner, _rgb(acc)))
        self.create_image(n / 2, n / 2, image=disc)
        self.create_text(n / 2, n / 2 - (S(10) if self._sub else 0), text=self._text, font=F("h2"), fill=C("on_accent"))
        if self._sub:
            self.create_text(n / 2, n / 2 + S(18), text=self._sub, font=F("small"), fill=C("on_accent_muted"))

    def _retheme(self) -> None:
        tk.Canvas.configure(self, bg=C(self._bgrole))
        self._paint()


class Pill(tk.Canvas):
    """Маленькая «таблетка» со статусом."""

    def __init__(self, master: tk.Misc, text: str, tone: str = "muted") -> None:
        self._bgrole = _role_of(master)
        super().__init__(master, bg=C(self._bgrole), highlightthickness=0, bd=0)
        self._text, self._tone = text, tone
        self._h = S(26)
        self._paint()

    def _paint(self) -> None:
        self.delete("all")
        fnt = F("small_strong")
        w = fnt.measure(self._text) + S(26)
        tk.Canvas.configure(self, width=w, height=self._h)
        base = C(self._tone)
        draw_round(self, 0, 0, w, self._h, self._h // 2, raster.mix(C(self._bgrole), base, 0.2))
        self.create_text(w / 2, self._h / 2, text=self._text, font=fnt, fill=base)

    def _retheme(self) -> None:
        tk.Canvas.configure(self, bg=C(self._bgrole))
        self._paint()


# --------------------------------------------------------------------------- #
# Таблицы
# --------------------------------------------------------------------------- #
def style_tree(tree: ttk.Treeview) -> None:
    tree.tag_configure("odd", background=C("card"))
    tree.tag_configure("even", background=C("card2"))
    tree.tag_configure("group", background=raster.mix(C("card"), C("accent"), 0.1), foreground=C("text"))
    tree.tag_configure("muted", foreground=C("muted"))
    tree.tag_configure("faint", foreground=C("faint"))
    tree.tag_configure("ok", foreground=C("ok"))
    tree.tag_configure("warn", foreground=C("warn"))
    tree.tag_configure("accent", foreground=C("accent"))


def restripe(tree: ttk.Treeview) -> None:
    """Расставить чередующийся фон видимых строк (группы пропускаются)."""
    n = [0]

    def walk(parent: str) -> None:
        for iid in tree.get_children(parent):
            tags = [t for t in tree.item(iid, "tags") if t not in ("odd", "even")]
            if "group" not in tags:
                tags.append("even" if n[0] % 2 else "odd")
                n[0] += 1
            else:
                n[0] = 0
            tree.item(iid, tags=tuple(tags))
            if tree.item(iid, "open"):
                walk(iid)

    walk("")


class Table(Frame):
    """Таблица (ttk.Treeview без рамок и с чередующимися строками) + тонкая полоса прокрутки."""

    def __init__(
        self,
        master: tk.Misc,
        columns: list[tuple[str, str, int, str, bool]],
        tree_col: str | None = None,
        selectmode: str = "browse",
    ) -> None:
        super().__init__(master)
        cols = [c[0] for c in columns]
        self.tree = ttk.Treeview(
            self,
            columns=cols,
            show="tree headings" if tree_col is not None else "headings",
            selectmode=selectmode,
            style="Modern.Treeview",
            height=6,
        )
        if tree_col is not None:
            self.tree.heading("#0", text=tree_col, anchor="w")
            self.tree.column("#0", width=S(360), stretch=True)
        for cid, text, w, anchor, stretch in columns:
            self.tree.heading(cid, text=text, anchor=anchor)
            self.tree.column(cid, width=S(w), anchor=anchor, stretch=stretch)
        self.sb = Scrollbar(self, self.tree.yview)
        self.tree.configure(yscrollcommand=self.sb.set)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.sb.grid(row=0, column=1, sticky="ns")
        self.sb._wheel = lambda steps: self.tree.yview_scroll(steps, "units")  # type: ignore[attr-defined]
        self.tree._wheel = self.sb._wheel  # type: ignore[attr-defined]
        style_tree(self.tree)
        self.tree.bind("<<TreeviewOpen>>", lambda _e: self.after_idle(lambda: restripe(self.tree)))
        self.tree.bind("<<TreeviewClose>>", lambda _e: self.after_idle(lambda: restripe(self.tree)))

    def clear(self) -> None:
        self.tree.delete(*self.tree.get_children())

    def stripe(self) -> None:
        restripe(self.tree)

    def _retheme(self) -> None:
        super()._retheme()
        style_tree(self.tree)
        restripe(self.tree)


class ScrollFrame(Frame):
    """Прокручиваемая область: содержимое — в ``self.inner``."""

    def __init__(self, master: tk.Misc, bg: str | None = None) -> None:
        super().__init__(master, bg=bg)
        self.canvas = tk.Canvas(self, bg=C(self._bgrole), highlightthickness=0, bd=0)
        self.sb = Scrollbar(self, self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.sb.grid(row=0, column=1, sticky="ns")
        self.inner = Frame(self.canvas, bg=self._bgrole)
        self._win = self.canvas.create_window(0, 0, anchor="nw", window=self.inner)
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._resize)
        self._wheel = lambda steps: self._scroll(steps)
        self.canvas._wheel = self._wheel  # type: ignore[attr-defined]
        self.on_resize: Callable[[int], None] | None = None

    def _resize(self, e: tk.Event) -> None:
        self.canvas.itemconfigure(self._win, width=e.width)
        if self.on_resize:
            self.on_resize(e.width)

    def _scroll(self, steps: int) -> None:
        first, last = self.canvas.yview()
        if first <= 0.0 and last >= 1.0:
            return
        self.canvas.yview_scroll(steps, "units")

    def _retheme(self) -> None:
        super()._retheme()
        self.canvas.configure(bg=C(self._bgrole))


class BarList(Frame):
    """Список строк «имя — полоса доли — % — размер — файлов». Рисуются только видимые строки (быстро на тысячах)."""

    ROW = 42
    HEAD = 34

    def __init__(
        self,
        master: tk.Misc,
        first_title: str = "Название",
        on_open: Callable[[int], None] | None = None,
        on_select: Callable[[int | None], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.rows: list[dict] = []
        self.selected: int | None = None
        self._top = 0
        self._on_open, self._on_select = on_open, on_select
        self._first_title = first_title
        self.head = tk.Canvas(self, bg=C(self._bgrole), highlightthickness=0, bd=0, height=S(self.HEAD))
        self.cv = tk.Canvas(self, bg=C(self._bgrole), highlightthickness=0, bd=0)
        self.sb = Scrollbar(self, self._yview)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.head.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.cv.grid(row=1, column=0, sticky="nsew")
        self.sb.grid(row=1, column=1, sticky="ns")
        self.cv.bind("<Configure>", lambda _e: self._paint())
        self.cv.bind("<Button-1>", self._click)
        self.cv.bind("<Double-1>", self._double)
        self.cv._wheel = lambda steps: self._yview("scroll", steps, "units")  # type: ignore[attr-defined]
        self.sb._wheel = self.cv._wheel  # type: ignore[attr-defined]

    # --- геометрия
    def _cols(self, w: int) -> dict[str, int]:
        pad = S(14)
        files_r = w - pad
        size_r = files_r - S(62)
        pct_r = size_r - S(84)
        bar_x1 = pct_r - S(52)
        bar_x0 = bar_x1 - S(96)
        return {"name": pad, "bar0": bar_x0, "bar1": bar_x1, "pct": pct_r, "size": size_r, "files": files_r}

    def _total(self) -> int:
        return len(self.rows) * S(self.ROW)

    def _yview(self, *args: object) -> None:
        total, view = self._total(), max(self.cv.winfo_height(), 1)
        mx = max(0, total - view)
        if args[0] == "moveto":
            self._top = int(float(args[1]) * total)  # type: ignore[arg-type]
        elif args[0] == "scroll":
            n = int(args[1])  # type: ignore[call-overload]
            step = S(self.ROW) if args[2] == "units" else view - S(self.ROW)
            self._top += n * step
        self._top = max(0, min(self._top, mx))
        self._paint()

    def set_rows(self, rows: list[dict]) -> None:
        self.rows, self.selected, self._top = rows, None, 0
        self._paint()

    def select(self, i: int | None) -> None:
        self.selected = i
        self._paint()
        if self._on_select:
            self._on_select(i)

    def _index_at(self, y: int) -> int | None:
        i = (y + self._top) // S(self.ROW)
        return int(i) if 0 <= i < len(self.rows) else None

    def _click(self, e: tk.Event) -> None:
        self.cv.focus_set()
        self.select(self._index_at(e.y))

    def _double(self, e: tk.Event) -> None:
        i = self._index_at(e.y)
        if i is not None and self._on_open:
            self._on_open(i)

    # --- рисование
    def _paint(self) -> None:
        cv, w, h = self.cv, self.cv.winfo_width(), self.cv.winfo_height()
        cv.delete("all")
        total = self._total()
        self.sb.set(self._top / total if total else 0.0, min(1.0, (self._top + h) / total) if total else 1.0)
        cols = self._cols(max(w, S(300)))
        self._paint_head(cols)
        rh = S(self.ROW)
        first = self._top // rh
        last = min(len(self.rows), (self._top + h) // rh + 1)
        sel_bg = raster.mix(C("card"), C("accent"), 0.28)
        for i in range(first, last):
            r = self.rows[i]
            y0 = i * rh - self._top
            if i == self.selected:
                cv.create_rectangle(0, y0, w, y0 + rh, fill=sel_bg, outline="")
            elif i % 2:
                cv.create_rectangle(0, y0, w, y0 + rh, fill=C("card2"), outline="")
            cy = y0 + rh / 2
            icon = icon_image(
                cv, "folder" if r.get("is_dir") else "info", 18, "accent" if r.get("is_dir") else "faint", stroke=1.8
            )
            cv.create_image(cols["name"], cy, anchor="w", image=icon)
            tx = cols["name"] + S(28)
            name = self._fit(r["name"], cols["bar0"] - S(16) - tx, "body")
            cv.create_text(
                tx, cy, anchor="w", text=name, font=F("body"), fill=C("text" if r.get("is_dir") else "muted")
            )
            bw, bh = cols["bar1"] - cols["bar0"], S(8)
            draw_round(cv, cols["bar0"], cy - bh / 2, cols["bar1"], cy + bh / 2, bh // 2, C("track"))
            frac = max(0.0, min(1.0, r.get("pct", 0) / 100))
            if frac > 0:
                draw_round(
                    cv,
                    cols["bar0"],
                    cy - bh / 2,
                    cols["bar0"] + max(bh, bw * frac),
                    cy + bh / 2,
                    bh // 2,
                    C("accent" if r.get("is_dir") else "faint"),
                )
            cv.create_text(cols["pct"], cy, anchor="e", text=r.get("pct_text", ""), font=F("small"), fill=C("muted"))
            cv.create_text(cols["size"], cy, anchor="e", text=r.get("size_text", ""), font=F("strong"), fill=C("text"))
            cv.create_text(
                cols["files"], cy, anchor="e", text=r.get("files_text", ""), font=F("small"), fill=C("muted")
            )

    def _paint_head(self, cols: dict[str, int]) -> None:
        hd = self.head
        hd.delete("all")
        cy = S(self.HEAD) / 2
        f = F("small_strong")
        hd.create_text(cols["name"], cy, anchor="w", text=self._first_title, font=f, fill=C("muted"))
        hd.create_text(cols["bar0"], cy, anchor="w", text="Доля", font=f, fill=C("muted"))
        hd.create_text(cols["size"], cy, anchor="e", text="Размер", font=f, fill=C("muted"))
        hd.create_text(cols["files"], cy, anchor="e", text="Файлов", font=f, fill=C("muted"))

    @staticmethod
    def _fit(text: str, width: int, font: str) -> str:
        f = F(font)
        if width <= 0 or f.measure(text) <= width:
            return text
        while text and f.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def _retheme(self) -> None:
        super()._retheme()
        for c in (self.head, self.cv):
            c.configure(bg=C(self._bgrole))
        self._paint()


def install_wheel(root: tk.Misc) -> None:
    """Колесо мыши прокручивает то, что под курсором (таблицы, списки, области прокрутки)."""

    def handler(e: tk.Event) -> None:
        w = root.winfo_containing(e.x_root, e.y_root)
        if getattr(e, "num", 0) == 4:
            steps = -3
        elif getattr(e, "num", 0) == 5:
            steps = 3
        else:
            steps = -1 if e.delta > 0 else 1
            steps *= 3
        while w is not None:
            fn = getattr(w, "_wheel", None)
            if fn is not None:
                fn(steps)
                return
            w = w.master  # type: ignore[assignment]

    root.bind_all("<MouseWheel>", handler, add="+")
    root.bind_all("<Button-4>", handler, add="+")
    root.bind_all("<Button-5>", handler, add="+")


def retheme_all(widget: tk.Misc) -> None:
    fn = getattr(widget, "_retheme", None)
    if fn is not None:
        fn()
    for ch in widget.winfo_children():
        retheme_all(ch)
