"""Страница «Анализ диска»: список папок по размеру + карта занятого места (treemap). Только чтение."""

from __future__ import annotations

import os
import shutil
import tkinter as tk
from tkinter import filedialog

import disk_analyzer as da
import winapi
from cleaner_core import format_size
from treemap import squarify
from ui import dialogs, kit, theme
from ui.base import Page, autowrap
from ui.theme import S

C = theme.color
F = theme.font


class DiskPage(Page):
    title = "Анализ диска"
    subtitle = (
        "Показывает, куда ушло место: папки по размеру и карта занятого места. Только просмотр — ничего не удаляется."
    )
    icon = "disk"
    group = "Диск"

    def build(self) -> None:
        self.result: da.AnalyzeResult | None = None
        self.current: da.Node | None = None
        self.nodes: list[da.Node | None] = []
        self.rects: list[tuple[float, float, float, float, da.Node]] = []
        self.sel_node: da.Node | None = None

        self.go_btn = kit.Button(self.actions, "Анализировать", command=self.analyze, style="primary", icon="search")
        self.go_btn.pack(side="left")

        top = kit.Card(self.content, pad=12)
        top.pack(fill="x", pady=(0, S(12)))
        row = kit.Frame(top.body)
        row.pack(fill="x")
        drives = winapi.list_drives()
        self.target = tk.StringVar(value=drives[0] if drives else os.sep)
        kit.Label(row, "Диск или папка", font="small_strong", fg="muted").pack(side="left", padx=(0, S(12)))
        self.field = kit.Field(row, self.target, width=22, values=drives)
        self.field.pack(side="left")
        self.pick_btn = kit.Button(row, "Выбрать папку", command=self._pick, style="secondary", compact=True)
        self.pick_btn.pack(side="left", padx=(S(10), 0))

        self.crumb = kit.Label(
            self.content, "Выберите диск или папку и нажмите «Анализировать».", font="h2", fg="muted", anchor="w"
        )
        self.crumb.pack(fill="x", pady=(0, S(10)))

        bottom = kit.Card(self.content, pad=6)
        bottom.pack(side="bottom", fill="x", pady=(S(12), 0))
        self.list = kit.BarList(bottom.body, "Самое крупное", on_open=self._open, on_select=self._selected)
        self.list.pack(fill="both", expand=True)
        self.list.configure(height=S(190))
        self.list.pack_propagate(False)
        top_card = kit.Card(self.content, pad=10)
        top_card.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(top_card.body, bg=C("card"), highlightthickness=0, bd=0, height=S(120))
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._draw_treemap())
        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.canvas.bind("<Motion>", self._on_canvas_motion)
        self._bgrole_canvas = "card"
        self.menu = tk.Menu(self, tearoff=False)
        self.menu.add_command(label="Наверх", command=self.up)
        self.menu.add_command(label="Показать в Проводнике", command=self.reveal)
        self.canvas.bind("<Button-3>", self._popup)
        self.info = kit.Label(self.content, "", font="small", fg="muted", anchor="w", justify="left")
        self.info.pack(fill="x", pady=(S(12), 0))
        autowrap(self.info)

    def busy_widgets(self) -> list:
        return [self.go_btn, self.pick_btn]

    def on_theme(self) -> None:
        self.canvas.configure(bg=C("card"))
        self._draw_treemap()

    def _pick(self) -> None:
        p = filedialog.askdirectory(title="Папка для анализа")
        if p:
            self.target.set(os.path.normpath(p))

    def analyze(self) -> None:
        root = self.target.get().strip()
        if not root or not os.path.isdir(root):
            dialogs.error(self.app, "Такой папки нет", root)
            return
        self.app.run_task(lambda c, p: da.analyze(root, c, p), self._show, f"Анализирую {root}…")

    def _show(self, res: da.AnalyzeResult) -> None:
        self.result = res
        self.app.disk_result = res
        self.current = res.root
        try:
            du = shutil.disk_usage(res.root.path)
            self.app.disk_usage = (du.total, du.free)
            usage = f" Диск: всего {format_size(du.total)}, свободно {format_size(du.free)}."
        except OSError:
            usage = ""
        msg = f"Папок: {res.dirs}. Пропущено ссылок/junction: {res.links_skipped}."
        if res.cloud_skipped:
            msg += f" Облачных файлов OneDrive (не на диске): {res.cloud_skipped}."
        if res.errors:
            msg += f" Нет доступа: {res.errors}."
        if res.cancelled:
            msg += " Анализ отменён — размеры неполные."
        self.info.configure(text=msg + usage)
        self.app.set_status("Анализ завершён.")
        self.render()
        self.app.notify_data("disk")

    def render(self) -> None:
        node = self.current
        self.nodes = []
        self.sel_node = None
        if node is None:
            self.list.set_rows([])
            return
        disk = self.app.disk_usage[0] if self.app.disk_usage else 0
        share = f"   ·   {100 * node.size / disk:.0f}% диска" if disk else ""
        self.crumb.configure(text=f"{node.name}{share}   ·   {format_size(node.size)}", fg=C("text"))
        self.crumb._fgrole = "text"  # type: ignore[attr-defined]
        total = node.size or 1
        rows = []
        for ch in node.sorted_children()[:3]:
            pct = 100 * ch.size / total
            self.nodes.append(ch)
            rows.append(
                {
                    "name": ch.name + ("" if ch.is_dir else "  (файл)"),
                    "is_dir": ch.is_dir,
                    "size_text": format_size(ch.size),
                    "pct": pct,
                    "pct_text": f"{pct:.1f}%",
                    "files_text": str(ch.files) if ch.is_dir else "",
                }
            )
        self.list.set_rows(rows)
        self._bind_menu(self.list)
        self._draw_treemap()
        self.app._refresh()

    def _bind_menu(self, widget) -> None:
        widget.bind("<Button-3>", self._popup)
        for child in widget.winfo_children():
            self._bind_menu(child)

    def _popup(self, e: tk.Event) -> None:
        if self.current is None:
            return
        self.menu.entryconfigure(0, state="normal" if self.current.parent is not None else "disabled")
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    # --------------------------------------------------------------- treemap
    def _draw_treemap(self) -> None:
        c = self.canvas
        c.delete("all")
        self.rects = []
        node = self.current
        if node is None:
            c.create_text(
                S(6), S(6), anchor="nw", fill=C("muted"), text="Здесь появится карта занятого места.", font=F("body")
            )
            return
        w, h = max(c.winfo_width(), 10), max(c.winfo_height(), 10)
        kids = [k for k in node.sorted_children() if k.size > 0][:60]
        rects = squarify([k.size for k in kids], 0, 0, w, h)
        pal = theme.treemap_colors()
        gap = S(2)
        for i, (k, (x, y, rw, rh)) in enumerate(zip(kids, rects, strict=True)):
            if rw < 3 or rh < 3:
                continue
            color = pal[i % len(pal)] if k.is_dir else C("faint")
            sel = k is self.sel_node
            x0, y0, x1, y1 = x + gap, y + gap, x + rw - gap, y + rh - gap
            if x1 - x0 < 2 or y1 - y0 < 2:
                continue
            kit.draw_round(
                c, x0, y0, x1, y1, min(S(8), (x1 - x0) // 3, (y1 - y0) // 3), color, "#ffffff" if sel else None, bw=S(2)
            )
            if rw > S(78) and rh > S(40):
                c.create_text(
                    x0 + S(9),
                    y0 + S(8),
                    anchor="nw",
                    fill="#ffffff",
                    width=rw - S(26),
                    text=f"{k.name}\n{format_size(k.size)}",
                    font=F("small_strong"),
                )
            self.rects.append((x, y, rw, rh, k))

    def _node_at(self, x: float, y: float) -> da.Node | None:
        for rx, ry, rw, rh, k in self.rects:
            if rx <= x < rx + rw and ry <= y < ry + rh:
                return k
        return None

    def _on_canvas_click(self, e: tk.Event) -> None:
        k = self._node_at(e.x, e.y)
        if k is not None and k.is_dir:
            self.current = k
            self.render()

    def _on_canvas_motion(self, e: tk.Event) -> None:
        k = self._node_at(e.x, e.y)
        if k is not None:
            self.app.set_status(f"{k.path} — {format_size(k.size)} ({k.percent_of_parent():.1f}%)")

    # --------------------------------------------------------------- список
    def _open(self, i: int) -> None:
        k = self.nodes[i] if 0 <= i < len(self.nodes) else None
        if k is not None and k.is_dir:
            self.current = k
            self.render()

    def _selected(self, i: int | None) -> None:
        self.sel_node = self.nodes[i] if i is not None and 0 <= i < len(self.nodes) else None
        self._draw_treemap()

    def up(self) -> None:
        if self.current is not None and self.current.parent is not None:
            self.current = self.current.parent
            self.render()

    def reveal(self) -> None:
        k = self.sel_node or self.current
        if k is not None and not winapi.reveal_in_explorer(k.path):
            dialogs.info(self.app, "Не удалось открыть Проводник", f"Путь: {k.path}")
