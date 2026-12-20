"""Страница «История»: итог за всё время, график и таблица запусков."""

from __future__ import annotations

import os

import tkinter as tk

import cleaner_core as core
import fullcheck as fc
import history as hist
from cleaner_core import format_size
from ui import dialogs, kit, theme
from ui.base import Page, autowrap, table_card
from ui.theme import S

C = theme.color
F = theme.font


class HistoryPage(Page):
    title = "История"
    subtitle = "Что и когда было очищено: итог за всё время, график по дням или неделям и список запусков."
    icon = "history"
    group = "Журнал"

    def build(self) -> None:
        self.runs: list = []
        self.data: list[tuple[str, int]] = []
        top = kit.Card(self.content, pad=20)
        top.pack(fill="x")
        hdr = kit.Frame(top.body)
        hdr.pack(fill="x")
        left = kit.Frame(hdr)
        left.pack(side="left", fill="x", expand=True)
        kit.Label(left, "Освобождено на диске за всё время", font="small", fg="muted").pack(anchor="w")
        self.total = kit.Label(left, "0 Б", font="huge")
        self.total.pack(anchor="w")
        self.mem_total = kit.Label(left, "", font="small", fg="muted", anchor="w", justify="left")
        self.mem_total.pack(fill="x")
        autowrap(self.mem_total, pad=S(10))
        right = kit.Frame(hdr)
        right.pack(side="right", anchor="n")
        self.mode = tk.StringVar(value="day")
        kit.Segmented(
            right, [("day", "По дням (30)"), ("week", "По неделям (12)")], self.mode, command=self.refresh
        ).pack(side="left")
        kit.Button(right, "", command=self.refresh, style="ghost", icon="refresh", height=36).pack(
            side="left", padx=(S(8), 0)
        )
        self.canvas = tk.Canvas(top.body, height=S(170), bg=C("card"), highlightthickness=0, bd=0)
        self.canvas.pack(fill="x", pady=(S(14), 0))
        self.canvas.bind("<Configure>", lambda _e: self._draw())

        card, self.table = table_card(
            self.content,
            [
                ("when", "Дата", 150, "w", False),
                ("mode", "Режим", 140, "w", False),
                ("freed", "Освобождено", 130, "e", False),
                ("files", "Файлов", 90, "e", False),
                ("skipped", "Пропущено", 100, "e", False),
                ("note", "Заметка", 300, "w", True),
            ],
        )
        card.pack(fill="both", expand=True, pady=(S(14), 0))
        self.tree = self.table.tree
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._details())
        self.tree.bind("<Double-1>", lambda _e: self.open_report())
        self.detail = kit.Label(self.content, "", font="small", fg="muted", anchor="w", justify="left")
        self.detail.pack(fill="x", pady=(S(10), 0))
        autowrap(self.detail)

    def on_show(self) -> None:
        self.refresh()

    def open_report(self) -> None:
        sel = self.tree.selection()
        run = next((r for r in self.runs if sel and r.id == int(sel[0])), None)
        folder = fc.reports_dir(self.app.env.log_dir)
        if run is None or run.mode != "check" or not run.note or not folder:
            return
        try:
            with open(os.path.join(folder, os.path.basename(run.note)), encoding="utf-8-sig") as fh:
                text = fh.read()
        except OSError as exc:
            dialogs.info(self.app, "Снимок не найден", str(exc))
            return
        dialogs.report(self.app, f"Отчёт от {run.when}", text, sub=run.mode_ru, sub_tone="ok")

    def on_data(self, kind: str) -> None:
        if kind == "history" and self.winfo_ismapped():
            self.refresh()

    def on_theme(self) -> None:
        self.canvas.configure(bg=C("card"))
        self._draw()

    def refresh(self) -> None:
        h = self.app.history
        self.total.configure(text=format_size(h.total_freed()))
        n_mem, mem_freed = h.memory_stats()
        self.mem_total.configure(
            text=f"Действий с памятью: {n_mem}, прирост доступной ОЗУ суммарно {format_size(mem_freed)} "
            "(в график диска не входит)."
            if n_mem
            else ""
        )
        self.data = h.by_day(30) if self.mode.get() == "day" else h.by_week(12)
        self.runs = h.runs(300)
        self.table.clear()
        for r in self.runs:
            freed = format_size(r.freed) + (" ОЗУ" if r.mode == "memory" else "")
            self.tree.insert("", "end", iid=str(r.id), values=(r.when, r.mode_ru, freed, r.files, r.skipped, r.note))
        self.table.stripe()
        self._draw()

    def _draw(self) -> None:
        c = self.canvas
        c.delete("all")
        w, h = max(c.winfo_width(), 100), max(c.winfo_height(), 100)
        if not self.data:
            return
        pad_l, pad_b, pad_t = S(64), S(26), S(10)
        mx = max(v for _, v in self.data) or 1
        n = len(self.data)
        bw = (w - pad_l - S(6)) / n
        base = h - pad_b
        for frac in (0.5, 1.0):
            y = base - (base - pad_t) * frac
            c.create_line(pad_l, y, w - 2, y, fill=C("border"))
            c.create_text(pad_l - S(10), y, anchor="e", fill=C("faint"), text=format_size(mx * frac), font=F("small"))
        step = max(1, n // 8)
        for i, (label, v) in enumerate(self.data):
            x0 = pad_l + i * bw + bw * 0.2
            x1 = pad_l + (i + 1) * bw - bw * 0.2
            bh = (base - pad_t) * v / mx
            if v:
                kit.draw_round(c, x0, base - bh, x1, base, min(S(6), (x1 - x0) / 2.5), C("accent"))
            if i % step == 0 or i == n - 1:
                c.create_text((x0 + x1) / 2, base + S(6), anchor="n", fill=C("faint"), text=label, font=F("small"))
        if all(v == 0 for _, v in self.data):
            c.create_text(w / 2, h / 2, fill=C("muted"), text="Пока нет очисток за этот период", font=F("body"))

    def _details(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        items = self.app.history.items(int(sel[0]))
        run = next((r for r in self.runs if r.id == int(sel[0])), None)
        if run is not None and run.mode == "check":
            parts = [f"{fc.BY_ID[i.category].title}: {'замечания' if i.files else 'без замечаний'}"
                     for i in items if i.category in fc.BY_ID]  # fmt: skip
            self.detail.configure(text=" · ".join(parts) + "\nДвойной клик — открыть снимок отчёта.")
            return
        parts = []
        for it in items:
            cat = core.CATEGORY_BY_ID.get(it.category)
            name = (
                cat.title
                if cat
                else hist.MEMORY_CATEGORIES.get(
                    it.category, "Дубликаты" if it.category == "duplicates" else it.category
                )
            )
            parts.append(f"{name}: {format_size(it.freed)}, файлов {it.files}, пропущено {it.skipped}")
        self.detail.configure(text="\n".join(parts) or "Нет данных по категориям.")
