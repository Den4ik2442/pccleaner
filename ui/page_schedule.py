"""Страница «Расписание»: автоочистка через Планировщик Windows."""

from __future__ import annotations

import tkinter as tk

import cleaner_core as core
import scheduler as sch
import settings as cfg
import winapi
from ui import dialogs, kit
from ui.base import Page, autowrap
from ui.theme import S


class SchedulePage(Page):
    title = "Расписание"
    subtitle = "Автоочистка по расписанию через Планировщик Windows. Только безопасное, без прав администратора."
    icon = "schedule"
    group = "Система"

    def build(self) -> None:
        s = self.app.settings
        cols = kit.Frame(self.content, bg="bg")
        cols.pack(fill="both", expand=True)
        cols.columnconfigure(0, weight=1, uniform="s")
        cols.columnconfigure(1, weight=1, uniform="s")
        cols.rowconfigure(0, weight=1)

        left = kit.Card(cols, pad=20)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, S(12)))
        kit.Label(left.body, "Что чистить автоматически", font="h2").pack(anchor="w")
        hint = kit.Label(
            left.body,
            "Только безопасные категории без прав администратора. Корзина, дубликаты, установщики и память — никогда.",
            font="small",
            fg="muted",
            justify="left",
            anchor="w",
        )
        hint.pack(fill="x", pady=(S(4), S(14)))
        autowrap(hint)
        self.vars: dict[str, tk.BooleanVar] = {}
        for cid in cfg.AUTO_ALLOWED:
            v = tk.BooleanVar(value=cid in s["auto_categories"])
            self.vars[cid] = v
            kit.Check(left.body, core.CATEGORY_BY_ID[cid].title, v, command=self._save).pack(anchor="w", pady=S(5))

        right = kit.Card(cols, pad=20)
        right.grid(row=0, column=1, sticky="nsew")
        kit.Label(right.body, "Когда", font="h2").pack(anchor="w")
        self.freq = tk.StringVar(value=s["schedule"]["freq"])
        kit.Segmented(
            right.body, [("WEEKLY", "Каждую неделю"), ("DAILY", "Каждый день")], self.freq, command=self._save
        ).pack(anchor="w", pady=(S(12), S(14)))
        row = kit.Frame(right.body)
        row.pack(anchor="w", fill="x")
        kit.Label(row, "День", font="small", fg="muted").grid(row=0, column=0, sticky="w")
        kit.Label(row, "Время (ЧЧ:ММ)", font="small", fg="muted").grid(row=0, column=1, sticky="w", padx=(S(14), 0))
        self.day = tk.StringVar(value=cfg.DAYS_RU[s["schedule"]["day"]])
        self.day_field = kit.Field(row, self.day, width=13, values=list(cfg.DAYS_RU.values()), readonly=True)
        self.day_field.on_pick = lambda _v: self._save()
        self.day_field.grid(row=1, column=0, sticky="w", pady=(S(4), 0))
        self.time = tk.StringVar(value=s["schedule"]["time"])
        self.time_field = kit.Field(row, self.time, width=7)
        self.time_field.grid(row=1, column=1, sticky="w", padx=(S(14), 0), pady=(S(4), 0))
        self.time_field.entry.bind("<FocusOut>", lambda _e: self._save())

        btns = kit.Frame(right.body)
        btns.pack(anchor="w", pady=(S(18), S(8)))
        self.create_btn = kit.Button(btns, "Создать / обновить задачу", command=self.create, style="primary")
        self.create_btn.pack(side="left")
        self.delete_btn = kit.Button(btns, "Удалить", command=self.delete, style="secondary")
        self.delete_btn.pack(side="left", padx=(S(8), 0))
        btns2 = kit.Frame(right.body)
        btns2.pack(anchor="w")
        self.status_btn = kit.Button(
            btns2, "Проверить статус", command=self.query, style="ghost", compact=True, icon="refresh"
        )
        self.status_btn.pack(side="left")
        self.run_btn = kit.Button(
            btns2, "Запустить сейчас", command=self.run_now, style="ghost", compact=True, icon="play"
        )
        self.run_btn.pack(side="left", padx=(S(6), 0))
        self.status = kit.Label(right.body, "Статус: не проверялся", font="strong", justify="left", anchor="w")
        self.status.pack(fill="x", pady=(S(18), S(4)))
        autowrap(self.status)
        self.repair_row = kit.Frame(right.body)
        self.repair_lbl = kit.Label(
            self.repair_row,
            "Задача запускает программу по старому пути, которого больше нет. Автоочистка не сработает.",
            font="small", fg="warn", justify="left", anchor="w",
        )  # fmt: skip
        self.repair_lbl.pack(fill="x")
        autowrap(self.repair_lbl)
        self.repair_btn = kit.Button(
            self.repair_row, "Исправить путь", command=self.create, style="secondary", compact=True
        )
        self.repair_btn.pack(anchor="w", pady=(S(6), 0))
        exe, args = winapi.self_command(gui=True)
        try:
            cmd = sch.build_task_run(exe, args)
        except ValueError as e:
            cmd = str(e)
        cmd_lbl = kit.Label(right.body, f"Команда задачи:\n{cmd}", font="small", fg="faint", justify="left", anchor="w")
        cmd_lbl.pack(fill="x", pady=(S(8), 0))
        autowrap(cmd_lbl)
        note = kit.Label(
            right.body,
            "Задача запускается от вашего имени без повышения прав, только когда вы вошли в систему. "
            "После очистки появится уведомление Windows, результат — на странице «История».",
            font="small",
            fg="muted",
            justify="left",
            anchor="w",
        )
        note.pack(fill="x", pady=(S(12), 0))
        autowrap(note)
        self._sync_day()

    def busy_widgets(self) -> list:
        return [self.create_btn, self.delete_btn, self.status_btn, self.run_btn, self.repair_btn]

    def on_show(self) -> None:
        if not self.app.busy and self.status.cget("text") == "Статус: не проверялся":
            self.query()

    def _day_code(self) -> str:
        rev = {v: k for k, v in cfg.DAYS_RU.items()}
        return rev.get(self.day.get(), "SUN")

    def _sync_day(self) -> None:
        self.day_field.set_enabled(self.freq.get() == "WEEKLY")

    def _save(self) -> None:
        s = self.app.settings
        s["auto_categories"] = [cid for cid, v in self.vars.items() if v.get()]
        s["schedule"] = {"freq": self.freq.get(), "day": self._day_code(), "time": self.time.get().strip()}
        self.app.save_settings()
        self._sync_day()

    def create(self) -> None:
        self._save()
        sc = self.app.settings["schedule"]
        if sc["time"] != self.time.get().strip():
            dialogs.error(self.app, "Неверное время", "Укажите время в формате ЧЧ:ММ, например 12:00.")
            return
        exe, args = winapi.self_command(gui=True)

        def work(_c, _p):
            return sch.create_task(exe, args, sc["freq"], sc["day"], sc["time"], runner=self.app.schtasks_runner)

        self.app.run_task(work, self._after_change, "Создаю задачу планировщика…")

    def delete(self) -> None:
        if not dialogs.confirm(
            self.app,
            "Удалить задачу автоочистки?",
            "Задача будет убрана из Планировщика Windows.",
            ok="Удалить",
            danger=True,
        ):
            return
        self.app.run_task(
            lambda _c, _p: sch.delete_task(runner=self.app.schtasks_runner), self._after_change, "Удаляю задачу…"
        )

    def _after_change(self, res: tuple[bool, str]) -> None:
        ok, out = res
        if not ok:
            dialogs.error(self.app, "schtasks сообщил об ошибке", out)
        self.query()

    def query(self) -> None:
        self.app.run_task(
            lambda _c, _p: sch.query_task(runner=self.app.schtasks_runner), self._show_status, "Проверяю задачу…"
        )

    def _show_status(self, st: sch.TaskStatus) -> None:
        self.status.configure(text="Статус: " + st.describe())
        if sch.task_target_missing(st):
            self.repair_row.pack(fill="x", pady=(S(4), 0))
        else:
            self.repair_row.pack_forget()
        self.app.set_status("Готово.")

    def run_now(self) -> None:
        self._save()
        from auto_clean import run_auto

        if not dialogs.confirm(
            self.app,
            "Запустить автоочистку сейчас?",
            "Выполнится с текущими настройками этой страницы.",
            ok="Запустить",
            kind="info",
        ):
            return
        self.app.run_task(
            lambda _c, _p: run_auto(self.app.env, self.app.platform, notify=lambda *_a: False),
            lambda code: self.app.set_status(
                "Автоочистка выполнена — см. «История»."
                if code == 0
                else "Автоочистка завершилась с ошибкой — см. auto.log"
            ),
            "Автоочистка…",
        )
