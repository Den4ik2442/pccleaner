"""Главная страница «Проверить ПК»: все проверки одной кнопкой, решения и отчёт."""

from __future__ import annotations

import contextlib
import math
import os
import tkinter as tk
from tkinter import filedialog

import fullcheck as fc
import history as hist
import startup as su
import sysopt
import winapi
from ui import dialogs, kit, theme
from ui.base import Page, autowrap
from ui.theme import S

C = theme.color
TICK_MS = 60
TONE = {fc.OK: "ok", fc.WARN: "warn", fc.SKIP: "faint"}


class OverviewPage(Page):
    title = "Проверить ПК"
    subtitle = "Одна кнопка запускает все проверки по порядку. Проверка только читает — ничего не меняет."
    icon = "overview"
    group = ""

    def build(self) -> None:
        self.mode = tk.StringVar(value=fc.QUICK)
        self.results: dict[str, fc.Result] = {}
        self.run_mode = fc.QUICK
        self.running = ""  # id проверки, которая идёт сейчас
        self.checking = False
        self.opened: set[str] = set()
        self.report = ""
        self._phase = 0.0
        self._tick_id: str | None = None

        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)
        root = self.sf.inner

        top = kit.Card(root, pad=18)
        top.pack(fill="x", padx=(0, S(8)))
        self.dial = tk.Canvas(top.body, width=S(190), height=S(190), bg=C("card"), highlightthickness=0, bd=0)
        self.dial._bgrole = "card"  # type: ignore[attr-defined]
        self.dial.pack(side="left")
        self.dial.configure(cursor="hand2")
        self.dial.bind("<Button-1>", lambda _e: self.start())
        side = kit.Frame(top.body)
        side.pack(side="left", fill="x", expand=True, padx=(S(22), 0))
        self.head = kit.Label(side, "Нажмите на круг, чтобы проверить компьютер", font="h2", anchor="w")
        self.head.pack(fill="x")
        autowrap(self.head)
        kit.Segmented(
            side, [(fc.QUICK, "Быстрая · ~30 секунд"), (fc.FULL, "Полная · несколько минут")], self.mode
        ).pack(anchor="w", pady=(S(12), S(14)))
        rings = kit.Frame(side)
        rings.pack(anchor="w")
        self.rings: dict[str, kit.Ring] = {}
        for key, name in (("disk", "Диск занят"), ("mem", "Память занята")):
            box = kit.Frame(rings)
            box.pack(side="left", padx=(0, S(26)))
            ring = kit.Ring(box, 76, 8)
            ring.pack()
            kit.Label(box, name, font="small", fg="muted").pack(pady=(S(4), 0))
            self.rings[key] = ring

        self.summary = kit.Frame(root, bg="bg")
        self.summary.pack(fill="x", pady=(S(14), 0), padx=(0, S(8)))
        self.rows_box = kit.Frame(root, bg="bg")
        self.rows_box.pack(fill="x", pady=(S(14), 0), padx=(0, S(8)))
        self.rows: dict[str, tuple] = {}
        self._build_rows()
        self._draw_dial()

    # ------------------------------------------------------------ строки категорий
    def _build_rows(self) -> None:
        for w in self.rows_box.winfo_children():
            w.destroy()
        self.rows = {}
        for check in fc.checks_for(self.run_mode if self.results or self.checking else self.mode.get()):
            card = kit.Card(self.rows_box, pad=10, radius=12)
            card.pack(fill="x", pady=(0, S(8)))
            line = kit.Frame(card.body)
            line.pack(fill="x")
            icon = tk.Label(line, bg=C("card"), bd=0, image=kit.icon_image(line, check.icon, 20, "accent", stroke=1.9))
            icon.pack(side="left", padx=(0, S(12)))
            name = kit.Label(line, check.title, font="strong", anchor="w", width=22)
            name.pack(side="left")
            state = tk.Canvas(line, width=S(22), height=S(22), bg=C("card"), highlightthickness=0, bd=0)
            state._bgrole = "card"  # type: ignore[attr-defined]
            state.pack(side="right")
            bar = tk.Canvas(line, width=S(120), height=S(6), bg=C("card"), highlightthickness=0, bd=0)
            bar._bgrole = "card"  # type: ignore[attr-defined]
            bar.pack(side="right", padx=S(12))
            text = kit.Label(line, "", font="small", fg="muted", anchor="w")
            text.pack(side="left", fill="x", expand=True)
            details = kit.Label(card.body, "", font="small", fg="muted", anchor="w", justify="left")
            autowrap(details)
            for w in (card.canvas, line, icon, name, text, bar, state):
                w.bind("<Button-1>", lambda _e, i=check.id: self.toggle_details(i))
            self.rows[check.id] = (state, text, bar, details)
            self._paint_row(check.id)

    def toggle_details(self, check_id: str) -> None:
        self.opened ^= {check_id}
        self._paint_row(check_id)

    def _paint_row(self, check_id: str) -> None:
        state, text, bar, details = self.rows[check_id]
        res = self.results.get(check_id)
        busy = self.checking and self.running == check_id and res is None
        self._draw_state(state, res.status if res else "run" if busy else "")
        text.configure(text=res.summary if res else "проверяю…" if busy else "ожидает")
        bar.delete("all")
        w, h = S(120), S(6)
        kit.draw_round(bar, 0, 0, w, h, h // 2, C("track"))
        if res:
            kit.draw_round(bar, 0, 0, w, h, h // 2, C(TONE[res.status]))
        if res and check_id in self.opened:
            details.configure(text="\n".join(res.details[:20]) or "Подробностей нет.")
            details.pack(fill="x", pady=(S(8), 0))
        else:
            details.pack_forget()

    def _draw_state(self, c: tk.Canvas, status: str) -> None:
        c.delete("all")
        s = S(22)
        if status == "run":
            c.create_arc(S(3), S(3), s - S(3), s - S(3), start=-self._phase * 140, extent=100, style="arc",
                         outline=C("accent"), width=S(3))  # fmt: skip
        elif status == fc.OK:
            c.create_line(S(4), S(12), S(9), S(17), S(18), S(6), fill=C("ok"), width=S(3), capstyle="round")
        elif status == fc.WARN:
            c.create_polygon(s // 2, S(2), s - S(1), s - S(3), S(1), s - S(3), fill=C("warn"), outline="")
            c.create_text(s // 2, S(13), text="!", fill="#1a1d23", font=theme.font("small_strong"))
        elif status == fc.SKIP:
            c.create_line(S(5), s // 2, s - S(5), s // 2, fill=C("faint"), width=S(3))
        else:
            c.create_oval(S(8), S(8), s - S(8), s - S(8), fill=C("track"), outline="")

    # ------------------------------------------------------------ круг-кнопка («дыхание»)
    def _draw_dial(self) -> None:
        c = self.dial
        c.delete("all")
        mid = S(95)
        wave = (math.sin(self._phase) + 1) / 2 if self._tick_id else 0.35
        r = S(78) + wave * S(12)
        c.create_oval(mid - r, mid - r, mid + r, mid + r, outline=C("accent"), width=S(2))
        r = S(70)
        c.create_oval(mid - r, mid - r, mid + r, mid + r, fill=C("hero"), outline="")
        if self.checking:
            total = len(fc.checks_for(self.run_mode))
            frac = len(self.results) / total if total else 0
            c.create_arc(mid - r, mid - r, mid + r, mid + r, start=90, extent=-359.9 * max(frac, 0.01), style="arc",
                         outline="#ffffff", width=S(7))  # fmt: skip
            text, sub = f"{round(frac * 100)}%", "проверяю"
        else:
            text, sub = "Проверить\nПК", ""
        c.create_text(mid, mid - (S(8) if sub else 0), text=text, fill="#ffffff", font=theme.font("h1"), justify="center")
        if sub:
            c.create_text(mid, mid + S(22), text=sub, fill=C("on_accent_muted"), font=theme.font("small"))

    def _animate(self, on: bool) -> None:
        if on and self._tick_id is None:
            self._tick_id = self.after(TICK_MS, self._tick)
        elif not on and self._tick_id is not None:
            with contextlib.suppress(tk.TclError):
                self.after_cancel(self._tick_id)
            self._tick_id = None

    def _tick(self) -> None:
        if not self.winfo_exists():
            return
        self._phase += 0.12
        if self.checking:
            for check_id in self.rows:
                if check_id == self.running or check_id in self.results:
                    self._paint_row(check_id)
            if not self.app.busy:  # отменили или поток упал
                self.checking = False
                self._show_summary()
        self._tick_id = self.after(TICK_MS, self._tick)
        self._draw_dial()

    # ------------------------------------------------------------ запуск
    def busy_widgets(self) -> list:
        return []

    def context(self) -> fc.Context:
        a = self.app
        return fc.Context(a.env, a.platform, a.registry, a.prog_registry, a.driver_backend, a.prog_runner,
                          a.path_exists or os.path.exists, a.drives)  # fmt: skip

    def start(self) -> None:
        if self.app.busy:
            return
        mode, ctx = self.mode.get(), self.context()
        self.run_mode, self.checking, self.running = mode, True, ""
        self.results, self.opened, self.report = {}, set(), ""
        for w in self.summary.winfo_children():
            w.destroy()
        self._build_rows()
        self.head.configure(text="Идёт проверка… это можно отменить внизу окна")

        def work(cancel, progress):
            def begin(check_id):
                self.running = check_id
                progress(len(self.results), len(fc.checks_for(mode)), f"Проверяю: {fc.BY_ID[check_id].title}")

            return fc.run_all(ctx, mode, cancel, begin, lambda r: self.results.__setitem__(r.id, r))

        if self.app.run_task(work, self._finished, "Проверяю компьютер…"):
            self._animate(True)
        else:
            self.checking = False

    def _finished(self, results: list[fc.Result]) -> None:
        self.checking = False
        self.results = {r.id: r for r in results}
        self.report = fc.report_text(results, self.run_mode)
        for r in results:  # передать найденное другим страницам
            if r.id == "junk" and r.data:
                self.app.scan_results = r.data
            elif r.id == "large" and r.data is not None:
                self.app.large_files = r.data
            elif r.id == "startup" and r.data is not None:
                self.app.startup_entries = r.data
        name = fc.save_report(self.app.env.log_dir, self.report)
        self.app.history.record(
            "check", [hist.Item(r.id, 0, 1 if r.status == fc.WARN else 0, 0) for r in results], note=name
        )
        self.app.notify_data("history")
        self._animate(False)
        for check_id in self.rows:
            self._paint_row(check_id)
        self._draw_dial()
        self._show_summary()
        self.app.set_status("Проверка завершена. Ничего не менялось.")

    def _show_summary(self) -> None:
        for w in self.summary.winfo_children():
            w.destroy()
        results = list(self.results.values())
        if not results:
            self.head.configure(text="Проверка прервана")
            return
        done, warn, skipped = fc.totals(results)
        self.head.configure(text="Всё в порядке" if not warn else f"Найдено замечаний: {warn}")
        card = kit.Card(self.summary, pad=16)
        card.pack(fill="x")
        kit.Label(
            card.body,
            f"Пройдено категорий: {done} из {len(fc.checks_for(self.run_mode))} · замечаний: {warn}"
            + (f" · не проверено: {skipped}" if skipped else ""),
            font="h2",
        ).pack(anchor="w")
        for r in results:
            for fix in r.fixes:
                row = kit.Frame(card.body)
                row.pack(fill="x", pady=(S(8), 0))
                kit.Button(row, fix.button, command=lambda f=fix: self.apply(f), style="primary", compact=True).pack(
                    side="right"
                )
                lbl = kit.Label(row, f"{fc.BY_ID[r.id].title}: {fix.label}", anchor="w", justify="left")
                lbl.pack(side="left", fill="x", expand=True)
                autowrap(lbl)
        row = kit.Frame(card.body)
        row.pack(fill="x", pady=(S(12), 0))
        kit.Button(row, "Полный отчёт", command=self.show_report, style="secondary", compact=True).pack(side="left")
        kit.Button(row, "Экспорт в текст", command=self.export, style="ghost", compact=True).pack(
            side="left", padx=(S(8), 0)
        )
        kit.Label(row, "Нажмите на строку ниже, чтобы увидеть подробности.", font="small", fg="faint").pack(
            side="right"
        )

    # ------------------------------------------------------------ решения
    def apply(self, fix: fc.Fix) -> None:
        if self.app.busy:
            return
        kind, _, arg = fix.action.partition(":")
        if kind == "open":
            self._open(arg)
        elif kind == "reveal":
            if not winapi.reveal_in_explorer(fix.data[0]):
                dialogs.info(self.app, "Не удалось открыть Проводник", fix.data[0])
        elif kind == "power":
            if dialogs.confirm(self.app, "Включить «Сбалансированную» схему?", "Вернуть экономию можно в настройках "
                               "Windows → Питание.", ok="Включить"):  # fmt: skip
                ok = sysopt.set_power_scheme(sysopt.BALANCED, self.app.prog_runner)
                self.app.set_status("Схема питания изменена." if ok else "Не удалось изменить схему питания.")
        elif kind == "recycle":
            if dialogs.confirm(self.app, "Убрать мёртвые ярлыки?", "\n".join(fix.data[:20]) + "\n\nОни уйдут в Корзину.",
                               ok="В Корзину"):  # fmt: skip
                errors = self.app.platform.recycle_files(list(fix.data))
                bad = sum(1 for p in fix.data if errors.get(p, "нет ответа") is not None)
                self.app.set_status(f"В Корзину: {len(fix.data) - bad}" + (f", не удалось: {bad}" if bad else ""))
        elif kind == "disable_startup":
            self._disable(fix.data)

    def _disable(self, entries: list[su.StartupEntry]) -> None:
        names = "\n".join(e.display_name for e in entries[:20])
        if not dialogs.confirm(self.app, "Выключить мёртвые записи?", names + "\n\nЗаписи не удаляются, их можно "
                               "включить обратно на странице «Автозагрузка».", ok="Выключить"):  # fmt: skip
            return
        done = failed = 0
        for e in entries:
            try:
                su.set_enabled(e, False, self.app.registry, self.app.is_admin)
                done += 1
            except OSError:
                failed += 1
        self.app.set_status(f"Выключено: {done}" + (f", нужны права администратора: {failed}" if failed else ""))

    def _open(self, name: str) -> None:
        from ui.page_clean import CleanPage
        from ui.page_disk import DiskPage
        from ui.page_drivers import DriversPage
        from ui.page_programs import ProgramsPage
        from ui.page_services import ServicesPage
        from ui.page_startup import StartupPage

        cls = {"clean": CleanPage, "disk": DiskPage, "drivers": DriversPage, "programs": ProgramsPage,
               "services": ServicesPage, "startup": StartupPage}[name]  # fmt: skip
        res = self.results.get("services")
        if name == "services" and res and res.data:
            self.app.tab(cls).show(res.data)
        self.app.select_tab(cls)
        if name == "clean" and self.app.scan_results:
            self.app.tab(cls)._show(self.app.scan_results)

    def show_report(self) -> None:
        if self.report:
            done, warn, _s = fc.totals(list(self.results.values()))
            dialogs.report(self.app, "Отчёт о проверке", self.report, sub=f"Проверено: {done} · замечаний: {warn}",
                           sub_tone="warn" if warn else "ok")  # fmt: skip

    def export(self) -> None:
        if not self.report:
            return
        path = filedialog.asksaveasfilename(
            title="Сохранить отчёт", defaultextension=".txt", initialfile="PCCleaner-отчёт.txt",
            filetypes=[("Текст", "*.txt")],
        )  # fmt: skip
        if not path:
            return
        error = fc.export(path, self.report)
        self.app.set_status(f"Не удалось сохранить: {error}" if error else f"Отчёт сохранён: {path}")

    # ------------------------------------------------------------ данные
    def _fill_rings(self) -> None:
        drives = []
        with contextlib.suppress(Exception):
            drives = self.app.drives()
        if drives:
            _n, total, free = drives[0]
            frac = (total - free) / total if total else 0
            tone = "danger" if frac >= 0.95 else "warn" if frac >= 0.85 else "accent"
            self.rings["disk"].set(frac, f"{round(frac * 100)}%", "", tone)
        snap = self.app.platform.memory_info()
        if snap is not None and snap.total:
            self.rings["mem"].set(snap.load_pct / 100, f"{snap.load_pct}%", "", "accent")

    def on_show(self) -> None:
        self._fill_rings()
        if self.checking or not self.results:
            self._animate(True)
        self._draw_dial()

    def on_hide(self) -> None:
        if not self.checking:
            self._animate(False)

    def on_theme(self) -> None:
        self.dial.configure(bg=C("card"))
        self._fill_rings()
        self._build_rows()
        self._draw_dial()
        if self.results and not self.checking:
            self._show_summary()
