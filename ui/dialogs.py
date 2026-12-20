"""Диалоги в стиле приложения (вместо системных messagebox): подтверждения, сообщения, отчёты.

Для автотестов и скриншотов: ``dialogs.responder`` — функция, которая вместо показа окна возвращает ответ;
все показанные окна пишутся в ``dialogs.LOG``.
"""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from typing import Any

import winapi
from ui import kit, raster, theme
from ui.theme import S

C = theme.color
F = theme.font

LOG: list[tuple[str, str, str]] = []
responder: Callable[[str, str, str], Any] | None = None

TONES = {"info": ("info", "accent"), "warn": ("warn", "warn"), "error": ("warn", "danger"), "ok": ("check", "ok")}


def style_window(win: tk.Misc) -> None:
    """Тёмный/светлый заголовок окна и цвет заголовка под тему (только Windows, иначе ничего)."""
    with contextlib.suppress(Exception):
        win.update_idletasks()
        hwnd = winapi.toplevel_hwnd(win.winfo_id())
        winapi.apply_window_style(hwnd, theme.mode() == "dark", raster.hex_to_rgb(C("card")))


def style_window_main(win: tk.Tk) -> None:
    """То же для главного окна: заголовок под цвет фона, скруглённые углы; Mica не включаем (нужен прозрачный фон)."""
    with contextlib.suppress(Exception):
        win.update_idletasks()
        hwnd = winapi.toplevel_hwnd(win.winfo_id())
        winapi.apply_window_style(hwnd, theme.mode() == "dark", raster.hex_to_rgb(C("bg")))


class Dialog(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        heading: str,
        body: str,
        buttons: list[tuple[str, Any, str]],
        kind: str = "info",
        sub: str = "",
        sub_tone: str = "muted",
        mono: bool = False,
        scroll: bool = False,
        width: int = 560,
    ) -> None:
        super().__init__(master)
        self._bgrole = "card"
        self.configure(bg=C("card"))
        self.title("PC Cleaner")
        self.result: Any = None
        self._buttons = buttons
        self.withdraw()
        icon, tone = TONES.get(kind, TONES["info"])
        outer = kit.Frame(self, bg="card")
        outer.pack(fill="both", expand=True, padx=S(28), pady=S(24))
        head = kit.Frame(outer, bg="card")
        head.pack(fill="x")
        lbl = tk.Label(head, bg=C("card"), bd=0, image=kit.icon_image(self, icon, 28, tone, stroke=1.9))
        lbl.pack(side="left", anchor="n", padx=(0, S(14)))
        txt = kit.Frame(head, bg="card")
        txt.pack(side="left", fill="x", expand=True)
        wrap = S(width) - S(110)
        kit.Label(txt, heading, font="h2", justify="left", wraplength=wrap, anchor="w").pack(anchor="w", fill="x")
        if sub:
            kit.Label(txt, sub, font="small", fg=sub_tone, justify="left", wraplength=wrap, anchor="w").pack(
                anchor="w", pady=(S(2), 0)
            )
        if body:
            if scroll or body.count("\n") > 12 or len(body) > 900:
                box = kit.Frame(outer, bg="card2")
                box.pack(fill="both", expand=True, pady=(S(16), 0))
                self.text = tk.Text(
                    box,
                    bg=C("card2"),
                    fg=C("text"),
                    relief="flat",
                    bd=0,
                    highlightthickness=0,
                    wrap="word",
                    padx=S(14),
                    pady=S(12),
                    font=F("mono" if mono else "body"),
                    height=16,
                )
                sb = kit.Scrollbar(box, self.text.yview)
                self.text.configure(yscrollcommand=sb.set)
                self.text.insert("1.0", body)
                self.text.configure(state="disabled")
                self.text.pack(side="left", fill="both", expand=True)
                sb.pack(side="right", fill="y")
                self.text._wheel = lambda steps: self.text.yview_scroll(steps, "units")  # type: ignore[attr-defined]
                sb._wheel = self.text._wheel  # type: ignore[attr-defined]
            else:
                kit.Label(
                    outer, body, font="body", fg="muted", justify="left", wraplength=S(width) - S(56), anchor="w"
                ).pack(anchor="w", fill="x", pady=(S(14), 0))
        row = kit.Frame(outer, bg="card")
        row.pack(fill="x", pady=(S(22), 0))
        default = None
        for label, value, style in reversed(buttons):
            b = kit.Button(row, label, command=lambda v=value: self._close(v), style=style)
            b.pack(side="right", padx=(S(10), 0))
            if default is None and style in ("primary", "danger"):
                default = b
        self.bind("<Escape>", lambda _e: self._close(buttons[0][1] if len(buttons) == 1 else None))
        self.bind("<Return>", lambda _e: default.invoke() if default else self._close(buttons[-1][1]))
        self.protocol("WM_DELETE_WINDOW", lambda: self._close(buttons[0][1] if len(buttons) == 1 else None))
        self.resizable(bool(scroll), bool(scroll))
        self.update_idletasks()
        w = max(self.winfo_reqwidth(), S(width))
        h = self.winfo_reqheight()
        self.minsize(w, min(h, S(300)))
        with contextlib.suppress(tk.TclError):
            mx = master.winfo_rootx() + (master.winfo_width() - w) // 2
            my = master.winfo_rooty() + (master.winfo_height() - h) // 3
            self.geometry(f"{w}x{h}+{max(0, mx)}+{max(0, my)}")
        style_window(self)
        self.transient(master.winfo_toplevel())
        self.deiconify()

    def _close(self, value: Any) -> None:
        self.result = value
        with contextlib.suppress(tk.TclError):
            self.grab_release()
        self.destroy()

    def run(self) -> Any:
        with contextlib.suppress(tk.TclError):
            self.wait_visibility()
            self.grab_set()
            self.focus_force()
        self.wait_window()
        return self.result


def _auto(kind: str, heading: str, body: str) -> tuple[bool, Any]:
    LOG.append((kind, heading, body))
    if responder is not None:
        return True, responder(kind, heading, body)
    return False, None


def confirm(
    master: tk.Misc,
    heading: str,
    body: str = "",
    ok: str = "Продолжить",
    cancel: str = "Отмена",
    danger: bool = False,
    kind: str = "warn",
) -> bool:
    done, val = _auto("confirm", heading, body)
    if done:
        return bool(val)
    d = Dialog(
        master,
        heading,
        body,
        [(cancel, False, "secondary"), (ok, True, "danger" if danger else "primary")],
        kind=kind,
        scroll=len(body) > 700,
    )
    return bool(d.run())


def info(master: tk.Misc, heading: str, body: str = "", kind: str = "info") -> None:
    done, _ = _auto("info", heading, body)
    if not done:
        Dialog(master, heading, body, [("Понятно", True, "primary")], kind=kind).run()


def error(master: tk.Misc, heading: str, body: str = "") -> None:
    done, _ = _auto("error", heading, body)
    if not done:
        Dialog(master, heading, body, [("Закрыть", True, "primary")], kind="error").run()


def report(master: tk.Misc, heading: str, body: str, sub: str = "", sub_tone: str = "muted", kind: str = "ok") -> None:
    done, _ = _auto("report", heading, body)
    if not done:
        Dialog(
            master,
            heading,
            body,
            [("Закрыть", True, "primary")],
            kind=kind,
            sub=sub,
            sub_tone=sub_tone,
            mono=True,
            scroll=True,
            width=720,
        ).run()


class Checklist(tk.Toplevel):
    """Список с флажками (например, найденные остатки программы). Результат — list[bool] или None."""

    def __init__(
        self,
        master: tk.Misc,
        heading: str,
        body: str,
        items: list[tuple[str, str, str, bool]],  # (текст, деталь, размер, отмечено)
        ok: str,
        danger: bool = True,
        width: int = 940,
    ) -> None:
        super().__init__(master)
        self._bgrole = "card"
        self.configure(bg=C("card"))
        self.title("PC Cleaner")
        self.withdraw()
        self.result: list[bool] | None = None
        self.checked = [it[3] for it in items]
        outer = kit.Frame(self, bg="card")
        outer.pack(fill="both", expand=True, padx=S(28), pady=S(24))
        head = kit.Frame(outer, bg="card")
        head.pack(fill="x")
        tk.Label(head, bg=C("card"), bd=0, image=kit.icon_image(self, "trash", 28, "accent", stroke=1.9)).pack(
            side="left", anchor="n", padx=(0, S(14))
        )
        txt = kit.Frame(head, bg="card")
        txt.pack(side="left", fill="x", expand=True)
        wrap = S(width) - S(110)
        kit.Label(txt, heading, font="h2", justify="left", wraplength=wrap, anchor="w").pack(anchor="w", fill="x")
        if body:
            kit.Label(txt, body, font="small", fg="muted", justify="left", wraplength=wrap, anchor="w").pack(
                anchor="w", fill="x", pady=(S(4), 0)
            )
        box = kit.Frame(outer, bg="card")
        box.pack(fill="both", expand=True, pady=(S(16), 0))
        self.table = kit.Table(
            box, [("why", "Почему найдено", 340, "w", True), ("size", "Размер", 90, "e", False)], tree_col="Что"
        )
        self.table.pack(fill="both", expand=True)
        t = self.tree = self.table.tree
        t.configure(height=min(12, max(4, len(items))))
        t.column("#0", width=S(400), stretch=False)
        for i, (text, why, size, on) in enumerate(items):
            t.insert("", "end", iid=str(i), text="  " + text, values=(why, size), image=kit.checkbox_image(t, on))
        self.table.stripe()
        t.bind("<Button-1>", self._click)
        t.bind("<space>", lambda _e: self._toggle_sel())
        self.count = kit.Label(outer, "", font="small", fg="muted", anchor="w")
        self.count.pack(fill="x", pady=(S(10), 0))
        row = kit.Frame(outer, bg="card")
        row.pack(fill="x", pady=(S(16), 0))
        self.ok_btn = kit.Button(row, ok, command=self._ok, style="danger" if danger else "primary", icon="trash")
        self.ok_btn.pack(side="right", padx=(S(10), 0))
        kit.Button(row, "Отмена", command=lambda: self._close(None), style="secondary").pack(side="right")
        kit.Button(row, "Снять все", command=lambda: self._set_all(False), style="ghost", compact=True).pack(
            side="left"
        )
        kit.Button(row, "Отметить все", command=lambda: self._set_all(True), style="ghost", compact=True).pack(
            side="left", padx=(S(6), 0)
        )
        self._update_count()
        self.bind("<Escape>", lambda _e: self._close(None))
        self.protocol("WM_DELETE_WINDOW", lambda: self._close(None))
        self.update_idletasks()
        w = max(self.winfo_reqwidth(), S(width))
        h = self.winfo_reqheight()
        self.minsize(S(600), S(360))
        with contextlib.suppress(tk.TclError):
            mx = master.winfo_rootx() + (master.winfo_width() - w) // 2
            my = master.winfo_rooty() + (master.winfo_height() - h) // 3
            self.geometry(f"{w}x{h}+{max(0, mx)}+{max(0, my)}")
        style_window(self)
        self.transient(master.winfo_toplevel())
        self.deiconify()

    def _click(self, e: tk.Event) -> str | None:
        iid = self.tree.identify_row(e.y)
        if iid and self.tree.identify_column(e.x) == "#0":
            self._toggle(int(iid))
            return "break"
        return None

    def _toggle_sel(self) -> None:
        for iid in self.tree.selection():
            self._toggle(int(iid))

    def _toggle(self, i: int) -> None:
        self.checked[i] = not self.checked[i]
        self.tree.item(str(i), image=kit.checkbox_image(self.tree, self.checked[i]))
        self._update_count()

    def _set_all(self, on: bool) -> None:
        for i in range(len(self.checked)):
            self.checked[i] = on
            self.tree.item(str(i), image=kit.checkbox_image(self.tree, on))
        self._update_count()

    def _update_count(self) -> None:
        n = sum(self.checked)
        self.count.configure(text=f"Отмечено: {n} из {len(self.checked)}. Клик по флажку — отметить/снять.")
        self.ok_btn.configure(state="normal" if n else "disabled")

    def _ok(self) -> None:
        self._close(list(self.checked))

    def _close(self, value: list[bool] | None) -> None:
        self.result = value
        with contextlib.suppress(tk.TclError):
            self.grab_release()
        self.destroy()

    def run(self) -> list[bool] | None:
        with contextlib.suppress(tk.TclError):
            self.wait_visibility()
            self.grab_set()
            self.focus_force()
        self.wait_window()
        return self.result


def checklist(
    master: tk.Misc,
    heading: str,
    body: str,
    items: list[tuple[str, str, str, bool]],
    ok: str = "Удалить отмеченное",
    danger: bool = True,
) -> list[bool] | None:
    done, val = _auto("checklist", heading, body + "\n" + "\n".join(f"[{'x' if i[3] else ' '}] {i[0]}" for i in items))
    if done:
        return [i[3] for i in items] if val is True else (val or None)
    return Checklist(master, heading, body, items, ok, danger).run()
