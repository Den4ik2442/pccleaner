"""Страница «Сервисы»: каждая служба отдельной строкой — имя, статус, вердикт и кнопка под ней."""

from __future__ import annotations

import tkinter as tk

import services as svc
import winapi
from ui import dialogs, kit
from ui.base import Page, autowrap
from ui.theme import S

LIMIT = 60
TONE = {svc.NEEDED: "ok", svc.EXTRA: "warn", svc.UNKNOWN: "muted"}


class ServicesPage(Page):
    title = "Сервисы"
    subtitle = (
        "Службы Windows. Отключить можно только заведомо лишние сторонние: служба не удаляется, "
        "а переводится на запуск «вручную», и это можно вернуть."
    )
    icon = "apps"
    group = "Система"

    def build(self) -> None:
        self.items: list[svc.Service] = []
        self.changed: dict[str, str] = {}  # имя службы → прежний тип запуска
        self.error = ""
        self.load_btn = kit.Button(self.actions, "Обновить", command=self.load, style="secondary", icon="refresh")
        self.load_btn.pack(side="left")
        row = kit.Frame(self.content, bg="bg")
        row.pack(fill="x", pady=(0, S(12)))
        self.filter = tk.StringVar(value=svc.EXTRA)
        kit.Segmented(
            row,
            [(svc.EXTRA, "Лишние"), (svc.UNKNOWN, "Неизвестные"), (svc.NEEDED, "Нужные")],
            self.filter,
            command=self.fill,
        ).pack(side="left")
        self.count = kit.Label(row, "", font="small", fg="muted")
        self.count.pack(side="right")
        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)

    def busy_widgets(self) -> list:
        return [self.load_btn]

    def on_show(self) -> None:
        if not self.items and not self.app.busy:
            self.load()
        else:
            self.fill()

    def on_theme(self) -> None:
        self.fill()

    def load(self) -> None:
        runner = self.app.prog_runner
        self.app.run_task(lambda c, p: svc.list_services(runner), self._loaded, "Читаю службы Windows…")

    def _loaded(self, res) -> None:
        items, self.error = res
        self.show(items)
        self.app.set_status(self.error or f"Служб: {len(items)}.")

    def show(self, items: list[svc.Service]) -> None:
        self.items = list(items)
        self.fill()

    def _verdict(self, s: svc.Service) -> tuple[str, str]:
        return svc.verdict(s, self.app.env.windir or "")

    def fill(self) -> None:
        box = self.sf.inner
        for w in box.winfo_children():
            w.destroy()
        want = self.filter.get()
        shown = sorted(
            (s for s in self.items if self._verdict(s)[0] == want), key=lambda s: (not s.running, s.title.lower())
        )
        self.count.configure(text=f"{min(len(shown), LIMIT)} из {len(shown)}" if shown else "")
        if not shown:
            kit.Label(box, self.error or "Здесь пусто.", fg="muted").pack(anchor="w")
        for s in shown[:LIMIT]:
            verdict, why = self._verdict(s)
            card = kit.Card(box, pad=12, radius=12)
            card.pack(fill="x", pady=(0, S(8)), padx=(0, S(8)))
            line = kit.Frame(card.body)
            line.pack(fill="x")
            kit.Pill(line, svc.VERDICT_RU[verdict], TONE[verdict] if verdict != svc.UNKNOWN else "accent").pack(
                side="right"
            )
            kit.Label(line, s.title, font="strong", anchor="w").pack(side="left")
            kit.Label(line, "   " + s.status_ru, font="small", fg="muted", anchor="w").pack(side="left")
            note = kit.Label(card.body, why, font="small", fg="muted", anchor="w", justify="left")
            note.pack(fill="x", pady=(S(4), S(6)))
            autowrap(note)
            if verdict == svc.EXTRA and s.name in self.changed:
                text, cmd = "Вернуть как было", lambda x=s: self.restore(x)
            elif verdict == svc.EXTRA and s.start == "auto":
                text, cmd = "Не запускать с Windows", lambda x=s: self.disable(x)
            elif verdict == svc.EXTRA:
                text, cmd = "Вернуть автозапуск", lambda x=s: self.change(x, "auto")
            else:
                text, cmd = "Где лежит файл", lambda x=s: self.reveal(x)
            kit.Button(card.body, text, command=cmd, style="secondary", compact=True).pack(anchor="w")

    def disable(self, s: svc.Service) -> None:
        if not dialogs.confirm(self.app, "Не запускать службу вместе с Windows?", f"{s.title}\n\nОна не удаляется: "
                               "запуск станет «вручную». Windows может спросить разрешение.", ok="Перевести"):  # fmt: skip
            return
        self.changed[s.name] = s.start
        self.change(s, "manual")

    def restore(self, s: svc.Service) -> None:
        self.change(s, self.changed.pop(s.name, "auto"))

    def change(self, s: svc.Service, mode: str) -> None:
        admin = self.app.is_admin

        def done(error) -> None:
            if error:
                self.changed.pop(s.name, None)
                dialogs.error(self.app, "Не удалось изменить службу", error)
            else:
                s.start = mode
                self.app.set_status(f"{s.title}: запуск — {svc.START_RU[mode]}.")
            self.fill()

        self.app.run_task(lambda c, p: svc.set_start(s, mode, admin), done, "Меняю тип запуска…")

    def reveal(self, s: svc.Service) -> None:
        path = svc.exe_path(s)
        if not path or not winapi.reveal_in_explorer(path):
            dialogs.info(self.app, s.title, f"Имя службы: {s.name}\nФайл: {s.path or 'не указан'}")
