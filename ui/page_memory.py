"""Страница «Память»: монитор ОЗУ, топ процессов, сжатие рабочих наборов и очистка standby."""

from __future__ import annotations

import contextlib
import tkinter as tk

import history as hist
import memory as mem
import winapi
from fsutil import format_size
from ui import dialogs, kit, theme
from ui.base import Page, autowrap, table_card
from ui.theme import S

C = theme.color
POLL_MS = 1500
BAR_H = 16


SYSTEM_NAMES = frozenset({
    "system", "registry", "smss", "csrss", "wininit", "winlogon", "services", "lsass", "svchost", "dwm", "fontdrvhost",
    "explorer", "memory compression", "memcompression", "msmpeng", "searchindexer", "runtimebroker", "sihost",
    "taskhostw", "ctfmon", "audiodg", "spoolsv", "wudfhost", "conhost", "dllhost", "startmenuexperiencehost",
    "searchhost", "shellexperiencehost", "textinputhost", "securityhealthservice", "nissrv", "pccleaner",
})

class MemoryPage(Page):
    title = "Память"
    subtitle = (
        "Windows сама использует свободную память как кэш файлов — это нормально, а не «мусор». "
        "Принудительная очистка даёт лишь короткий эффект."
    )
    icon = "memory"
    group = "Система"

    def build(self) -> None:
        self._gen = 0
        self._result_text = ""
        autowrap(self.subtitle_lbl)
        self.standby_btn = kit.Button(self.actions, "Освободить под игры", command=self.purge, style="primary")
        self.standby_btn.pack(side="left")
        self.refresh_btn = kit.Button(self.actions, "Обновить", command=self.refresh, style="ghost", icon="refresh")
        self.refresh_btn.pack(side="left", padx=(S(6), 0))
        self.kill_process = winapi.terminate_process
        self.more = tk.BooleanVar(value=False)

        card = kit.Card(self.content, pad=18)
        card.pack(fill="x")
        stats = kit.Frame(card.body)
        stats.pack(fill="x")
        self._stat: dict[str, kit.Label] = {}
        for key, title in (
            ("total", "Всего"),
            ("used", "Занято"),
            ("free", "Свободно"),
            ("standby", "Кэш ожидания"),
            ("commit", "Закоммичено"),
        ):
            cell = kit.Frame(stats)
            cell.pack(side="left", expand=True, fill="x", anchor="n")
            kit.Label(cell, title, font="small", fg="muted").pack(anchor="w")
            lbl = kit.Label(cell, "—", font="h2")
            lbl.pack(anchor="w", pady=(S(2), 0))
            self._stat[key] = lbl
        self.bar = tk.Canvas(card.body, height=S(BAR_H), bg=C("card"), highlightthickness=0, bd=0)
        self.bar._bgrole = "card"  # type: ignore[attr-defined]
        self.bar.pack(fill="x", pady=(S(16), S(8)))
        self.bar.bind("<Configure>", lambda _e: self._draw_bar())
        self.load_lbl = kit.Label(card.body, "", font="small", fg="muted", anchor="w", justify="left")
        self.load_lbl.pack(fill="x")
        self.bar_legend = kit.Label(card.body, "", font="small", fg="faint", anchor="w", justify="left")
        self.bar_legend.pack(fill="x", pady=(S(2), 0))
        autowrap(self.bar_legend)

        head = kit.Frame(self.content, bg="bg")
        head.pack(fill="x", pady=(S(18), S(8)))
        kit.Label(head, "Что занимает память", font="h2").pack(side="left")
        kit.Check(head, "Подробнее", self.more, font="small", command=self._columns).pack(side="right")
        tcard, self.table = table_card(
            self.content,
            [
                ("name", "Имя", 360, "w", True),
                ("ws", "Память", 140, "e", False),
                ("pid", "PID", 90, "e", False),
                ("kill", "", 120, "center", False),
            ],
        )
        tcard.pack(fill="both", expand=True)
        self.tree = self.table.tree
        self.tree.bind("<ButtonRelease-1>", self._on_click)
        self.tree.tag_configure("system", foreground=C("faint"))
        self._columns()

        self.admin_row = kit.Frame(self.content, bg="bg")
        self.admin_row.pack(fill="x", pady=(S(12), 0))
        self.admin_hint = kit.Label(self.admin_row, "", font="small", fg="muted", anchor="w", justify="left")
        self.admin_hint.pack(side="left", fill="x", expand=True)
        autowrap(self.admin_hint, pad=S(200))
        self.relaunch_btn = kit.Button(
            self.admin_row, "Запустить от администратора", command=self.app._relaunch, style="secondary", compact=True
        )
        self.result = kit.Label(self.content, "", font="small", fg="ok", anchor="w", justify="left")
        self.result.pack(fill="x", pady=(S(6), 0))
        autowrap(self.result)

    def busy_widgets(self) -> list:
        return [self.refresh_btn]

    def refresh_state(self) -> None:
        admin = bool(self.app.is_admin)
        busy = bool(self.app.busy)
        self.standby_btn.configure(state="normal" if admin and not busy else "disabled")
        if admin:
            self.admin_hint.configure(text="«Освободить под игры» сбрасывает кэш ожидания. Эффект временный.")
            self.relaunch_btn.pack_forget()
        else:
            self.admin_hint.configure(
                text="«Освободить под игры» даёт временный эффект и работает только от администратора."
            )
            if not self.relaunch_btn.winfo_ismapped():
                self.relaunch_btn.pack(side="right")

    def on_theme(self) -> None:
        self.tree.tag_configure("system", foreground=C("faint"))
        self.bar.configure(bg=C("card"))
        self._draw_bar()

    def on_show(self) -> None:
        self._gen += 1
        self.refresh()
        self.after(POLL_MS, lambda g=self._gen: self._poll(g))

    def on_hide(self) -> None:
        self._gen += 1

    def _visible(self) -> bool:
        return getattr(self.app, "current", None) is self

    def _poll(self, gen: int) -> None:
        if gen != self._gen or not self.winfo_exists() or not self._visible():
            return
        if not self.app.busy:
            self.refresh()
        self.after(POLL_MS, lambda: self._poll(gen))

    def refresh(self) -> None:
        snap = self.app.platform.memory_info()
        procs = self.app.platform.list_processes_memory()
        self.app.memory_snapshot = snap
        self.app.memory_processes = procs
        self._fill_stats(snap)
        self._fill_tree(procs)
        self._draw_bar()
        self.app.notify_data("memory")

    def _fill_stats(self, snap) -> None:
        if snap is None:
            for lbl in self._stat.values():
                lbl.configure(text="—")
            self.load_lbl.configure(text="Показатели памяти доступны только в Windows.")
            self.bar_legend.configure(text="")
            return
        self._stat["total"].configure(text=format_size(snap.total))
        self._stat["used"].configure(text=format_size(snap.used))
        free = snap.free if snap.free is not None and snap.standby is not None else snap.avail
        self._stat["free"].configure(text=format_size(free))
        self._stat["standby"].configure(text="н/д" if snap.standby is None else format_size(snap.standby))
        if snap.commit is not None and snap.commit_limit:
            self._stat["commit"].configure(text=f"{format_size(snap.commit)} / {format_size(snap.commit_limit)}")
        else:
            self._stat["commit"].configure(text="н/д")
        self.load_lbl.configure(
            text=f"Загрузка физической памяти: {snap.load_pct}%  ·  доступно программам: {format_size(snap.avail)}"
        )
        if snap.standby is None:
            self.bar_legend.configure(
                text="Кэш ожидания скрыт: система не отдала сведения (NtQuerySystemInformation недоступен)."
            )
        else:
            self.bar_legend.configure(
                text="Синяя часть — занято программами, бирюзовая — кэш ожидания, тёмная — свободно."
            )

    def _columns(self) -> None:
        self.tree.configure(displaycolumns=("name", "ws", "pid", "kill") if self.more.get() else ("name", "ws", "kill"))

    def _is_system(self, p) -> bool:
        return bool(mem.is_protected(p.name, p.pid)) or mem.process_stem(p.name) in SYSTEM_NAMES

    def _fill_tree(self, procs) -> None:
        keep = self.tree.yview()[0]
        self.table.clear()
        top = mem.top_processes(procs, 60)
        groups = (("user", "Ваши программы", [p for p in top if not self._is_system(p)]),
                  ("sys", "Системные", [p for p in top if self._is_system(p)]))  # fmt: skip
        for gid, title, items in groups:
            self.tree.insert("", "end", iid=gid, values=(title, "", "", ""), tags=("group",))
            for p in items:
                kill = "Завершить" if gid == "user" else ""
                self.tree.insert("", "end", iid=f"{gid}:{p.pid}", values=(p.name, mem.format_mb(p.working_set), p.pid, kill),
                                 tags=("system",) if gid == "sys" else ())  # fmt: skip
        self.table.stripe()
        self.tree.yview_moveto(keep)

    def _on_click(self, e: tk.Event) -> None:
        iid = self.tree.identify_row(e.y)
        column = self.tree.identify_column(e.x)
        if iid.startswith("user:") and column == f"#{len(self.tree.cget('displaycolumns'))}":
            self.kill(int(iid.split(":")[1]))

    def kill(self, pid: int) -> None:
        proc = next((p for p in self.app.memory_processes or [] if p.pid == pid), None)
        if proc is None or self._is_system(proc):
            return
        if not dialogs.confirm(self.app, f"Завершить «{proc.name}»?", "Несохранённые данные в этой программе "
                               "пропадут.", ok="Завершить", danger=True):  # fmt: skip
            return
        error = self.kill_process(pid)
        if error:
            dialogs.error(self.app, "Не удалось завершить", error)
        else:
            self.app.set_status(f"{proc.name} завершён.")
        self.refresh()

    def _draw_bar(self) -> None:
        c = self.bar
        c.delete("all")
        snap = getattr(self.app, "memory_snapshot", None)
        w, h = max(c.winfo_width(), 40), max(c.winfo_height(), S(BAR_H))
        kit.draw_round(c, 0, 0, w, h, h // 2, C("track"))
        if snap is None or not snap.total:
            return
        total = snap.total
        gap = S(2)
        used_w = max(h, w * snap.used / total)
        kit.draw_round(c, 0, 0, used_w, h, h // 2, C("accent"))
        if snap.standby is not None and snap.standby > 0:
            st_w = w * snap.standby / total
            if st_w > h // 2:
                kit.draw_round(c, used_w + gap, 0, min(w, used_w + gap + st_w), h, h // 2, C("teal"))

    def purge(self) -> None:
        if not self.app.is_admin:
            return
        if not dialogs.confirm(
            self.app, "Освободить память под игры?",
            "Эффект временный: Windows снова заполнит кэш во время работы.\n\n" + mem.STANDBY_CONFIRM, ok="Освободить",
        ):  # fmt: skip
            return

        def work(cancel, progress):
            return mem.purge_standby(self.app.platform, self.app.log_path(), cancel=cancel, progress=progress)

        self.app.run_task(work, self._on_done, "Освобождаю память…")

    def _on_done(self, report: mem.MemoryActionReport) -> None:
        text = mem.describe_result(report)
        self._result_text = text
        self.result.configure(text=text)
        with contextlib.suppress(Exception):
            self.app.history.record(
                "memory",
                [
                    hist.Item(
                        report.history_category,
                        mem.history_freed(report.before, report.after),
                        report.trimmed if report.action == "trim" else 0,
                        report.skipped_denied + report.skipped_protected + report.skipped_error,
                    )
                ],
                note=report.history_label,
            )
            self.app.notify_data("history")
        self.refresh()
        dialogs.info(self.app, "Память", text, kind="ok")
        self.app.set_status("Готово. Изменения памяти записаны в журнал и историю.")
