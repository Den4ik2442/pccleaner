"""Страница «Дубликаты»: поиск одинаковых файлов, удаление только в Корзину."""

from __future__ import annotations

import os
import time
import tkinter as tk
from tkinter import filedialog

import duplicates as dup
import history as hist
import winapi
from cleaner_core import CleanupLog, format_size
from fsutil import plural
from ui import dialogs, kit, theme
from ui.base import Page, autowrap, table_card
from ui.theme import S

C = theme.color


class DupPage(Page):
    title = "Дубликаты"
    subtitle = (
        "Находит одинаковые файлы по содержимому. "
        "В каждой группе одна копия всегда остаётся, удаление — только в Корзину."
    )
    icon = "dups"
    group = "Очистка"

    def build(self) -> None:
        self.groups: list[dup.DupGroup] = []
        self.selected: set[str] = set()
        self.file_rows: dict[str, tuple[int, str]] = {}

        self.find_btn = kit.Button(self.actions, "Найти дубликаты", command=self.find, style="primary", icon="search")
        self.find_btn.pack(side="left")

        top = kit.Card(self.content, pad=14)
        top.pack(fill="x", pady=(0, S(14)))
        left = kit.Frame(top.body)
        left.pack(side="left", fill="x", expand=True)
        kit.Label(left, "Где искать", font="small_strong", fg="muted").pack(anchor="w")
        self.folders = tk.Listbox(
            left,
            height=3,
            bg=C("card2"),
            fg=C("text"),
            relief="flat",
            bd=0,
            font=theme.font("body"),
            selectbackground=theme.mix(C("card"), C("accent"), 0.4),
            selectforeground=C("text"),
            highlightthickness=0,
            activestyle="none",
        )
        self.folders.pack(fill="x", pady=(S(6), 0), ipady=S(4))
        for p in (self.app.env.downloads, self.app.env.pictures, self.app.env.videos):
            if p and os.path.isdir(p):
                self.folders.insert("end", p)
        right = kit.Frame(top.body)
        right.pack(side="left", padx=(S(18), 0), anchor="n")
        row = kit.Frame(right)
        row.pack(anchor="w")
        self.add_btn = kit.Button(
            row, "Добавить папку", command=self._add, style="secondary", icon="plus", compact=True
        )
        self.add_btn.pack(side="left")
        self.rm_btn = kit.Button(row, "Убрать", command=self._remove, style="ghost", compact=True)
        self.rm_btn.pack(side="left", padx=(S(8), 0))
        size_row = kit.Frame(right)
        size_row.pack(anchor="w", pady=(S(14), 0))
        kit.Label(size_row, "Мин. размер, МБ", font="small", fg="muted").pack(side="left")
        self.min_var = tk.StringVar(value=str(self.app.settings.get("dup_min_size_mb", 1)))
        kit.Field(size_row, self.min_var, width=7).pack(side="left", padx=(S(10), 0))

        bar = kit.Frame(self.content, bg="bg")
        bar.pack(fill="x", pady=(0, S(12)))
        self.auto_btn = kit.Button(bar, "Оставить самый старый", command=self._auto, style="secondary", compact=True)
        self.auto_btn.pack(side="left")
        self.clear_btn = kit.Button(bar, "Снять отметки", command=self._clear, style="ghost", compact=True)
        self.clear_btn.pack(side="left", padx=(S(8), 0))
        self.del_btn = kit.Button(
            bar, "В Корзину отмеченные", command=self.recycle, style="danger", icon="trash", compact=True
        )
        self.del_btn.pack(side="right")
        self.sum_lbl = kit.Label(bar, "", font="strong", fg="accent")
        self.sum_lbl.pack(side="right", padx=S(14))

        card, self.table = table_card(
            self.content,
            [("size", "Размер", 110, "e", False), ("date", "Изменён", 120, "w", False)],
            tree_col="Группа / файл (клик — отметить к удалению)",
        )
        card.pack(fill="both", expand=True)
        self.tree = self.table.tree
        self.tree.tag_configure("keep", foreground=C("muted"))
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<Double-1>", self._reveal)
        self.note = kit.Label(
            self.content,
            "Перед удалением содержимое каждого файла проверяется заново (SHA-256). Восстановить можно из Корзины.",
            font="small",
            fg="muted",
            anchor="w",
            justify="left",
        )
        self.note.pack(fill="x", pady=(S(12), 0))
        autowrap(self.note)

    def busy_widgets(self) -> list:
        return [self.find_btn, self.add_btn, self.rm_btn]

    def refresh_state(self) -> None:
        has = bool(self.groups) and not self.app.busy
        for b in (self.auto_btn, self.clear_btn):
            b.configure(state="normal" if has else "disabled")
        self.del_btn.configure(state="normal" if has and self.selected else "disabled")

    def on_theme(self) -> None:
        self.folders.configure(
            bg=C("card2"),
            fg=C("text"),
            selectbackground=theme.mix(C("card"), C("accent"), 0.4),
            selectforeground=C("text"),
        )
        self.tree.tag_configure("keep", foreground=C("muted"))
        if self.groups:
            self._render()

    def _add(self) -> None:
        p = filedialog.askdirectory(title="Папка для поиска дубликатов")
        if p:
            self.folders.insert("end", os.path.normpath(p))

    def _remove(self) -> None:
        for i in reversed(self.folders.curselection()):
            self.folders.delete(i)

    def _min_bytes(self) -> int:
        try:
            mb = max(0.0, float(self.min_var.get().replace(",", ".")))
        except ValueError:
            mb = 1.0
        self.app.settings["dup_min_size_mb"] = mb
        self.app.save_settings()
        return int(mb * 1024 * 1024)

    def find(self) -> None:
        roots = list(self.folders.get(0, "end"))
        if not roots:
            dialogs.info(self.app, "Добавьте хотя бы одну папку")
            return
        min_size = self._min_bytes()
        self.app.run_task(lambda c, p: dup.find_duplicates(roots, min_size, c, p), self._show, "Ищу дубликаты…")

    def _show(self, res: dup.DupScanResult) -> None:
        self.groups = res.groups
        self.selected = set()
        self._render()
        msg = f"Групп: {len(res.groups)}, лишнего: {format_size(res.wasted)}. Проверено файлов: {res.files_scanned}."
        if not res.groups and not res.cancelled:
            msg = f"Дубликатов не найдено. Проверено файлов: {res.files_scanned}."
        if len(res.groups) > 500:
            msg += " В списке показаны 500 самых «тяжёлых» групп."
        if res.cloud_skipped:
            msg += f" Облачные файлы OneDrive пропущены: {res.cloud_skipped}."
        if res.links_skipped:
            msg += f" Ссылки пропущены: {res.links_skipped}."
        if res.cancelled:
            msg += " Поиск отменён."
        self.note.configure(text=msg)
        self.app.set_status("Поиск дубликатов завершён.")
        self.app._refresh()

    def _render(self) -> None:
        self.table.clear()
        self.file_rows.clear()
        for gi, g in enumerate(self.groups[:500]):
            gid = f"g{gi}"
            self.tree.insert(
                "",
                "end",
                iid=gid,
                open=True,
                tags=("group",),
                text=f"{plural(len(g.files), 'копия', 'копии', 'копий')} по {format_size(g.size)}"
                f" — лишнего {format_size(g.wasted)}",
                values=("", ""),
            )
            for fi, f in enumerate(g.files):
                iid = f"g{gi}f{fi}"
                self.file_rows[iid] = (gi, f.path)
                on = f.path in self.selected
                self.tree.insert(
                    gid,
                    "end",
                    iid=iid,
                    text=self._label(f.path),
                    image=kit.checkbox_image(self.tree, on),
                    values=(format_size(f.size), time.strftime("%d.%m.%Y", time.localtime(f.mtime))),
                    tags=() if on else ("keep",),
                )
        self.table.stripe()
        self._update_sum()

    def _label(self, path: str) -> str:
        return f"  {path}" + ("" if path in self.selected else "   · останется")

    def _refresh_rows(self) -> None:
        for iid, (_gi, path) in self.file_rows.items():
            on = path in self.selected
            self.tree.item(
                iid, text=self._label(path), image=kit.checkbox_image(self.tree, on), tags=() if on else ("keep",)
            )
        self.table.stripe()
        self._update_sum()

    def _update_sum(self) -> None:
        size = sum(g.size for g in self.groups for f in g.files if f.path in self.selected)
        self.sum_lbl.configure(text=f"Отмечено: {len(self.selected)} ({format_size(size)})" if self.selected else "")
        self.refresh_state()

    def _on_click(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if iid not in self.file_rows or self.tree.identify_column(event.x) != "#0":
            return
        if "indicator" in self.tree.identify_element(event.x, event.y):
            return
        _gi, path = self.file_rows[iid]
        if not dup.toggle(self.groups, self.selected, path):
            self.app.set_status("Нельзя отметить все файлы группы — одна копия всегда остаётся.")
            return
        self._refresh_rows()

    def _reveal(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if iid in self.file_rows:
            winapi.reveal_in_explorer(self.file_rows[iid][1])

    def _auto(self) -> None:
        self.selected = dup.auto_select_keep_oldest(self.groups)
        self._refresh_rows()

    def _clear(self) -> None:
        self.selected = set()
        self._refresh_rows()

    def recycle(self) -> None:
        if dup.invalid_groups(self.groups, self.selected):
            dialogs.error(self.app, "В какой-то группе отмечены все файлы", "Так нельзя: одна копия должна остаться.")
            return
        size = sum(g.size for g in self.groups for f in g.files if f.path in self.selected)
        if not dialogs.confirm(
            self.app,
            "Переместить в Корзину?",
            f"Файлов: {len(self.selected)}, {format_size(size)}.\n\n"
            "Перед этим содержимое каждого файла будет проверено заново. "
            "Восстановить можно из Корзины.",
            ok="В Корзину",
            danger=True,
        ):
            return
        groups, selected = self.groups, set(self.selected)

        def work(cancel, progress):
            with CleanupLog(self.app.log_path()) as log:
                log.write(f"SESSION\tduplicates\t{len(selected)} файлов")
                return dup.recycle_duplicates(groups, selected, self.app.platform, log, cancel, progress)

        self.app.run_task(work, self._report, "Перемещаю в Корзину…")

    def _report(self, rep: dup.DupDeleteReport) -> None:
        self.app.history.record("duplicates", [hist.Item("duplicates", rep.freed, rep.moved, len(rep.skipped))])
        self.app.notify_data("history")
        body = "\n".join(f"{p}\n    причина: {why}" for p, why in rep.skipped[:300]) or "Без пропусков."
        dialogs.report(
            self.app,
            "Дубликаты",
            body,
            sub=f"В Корзину: {rep.moved}, освобождено {format_size(rep.freed)} · пропущено: {len(rep.skipped)}",
            sub_tone="warn" if rep.skipped else "ok",
        )
        moved = {p for p in self.selected if not os.path.exists(p)}
        for g in self.groups:
            g.files = [f for f in g.files if f.path not in moved]
        self.groups = [g for g in self.groups if len(g.files) > 1]
        self.selected = set()
        self._render()
