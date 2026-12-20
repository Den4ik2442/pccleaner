"""Страница «Питание и экран» (2.9): схема питания, сон, гибернация, яркость. Перенесена из «Настроек»."""

from __future__ import annotations

import tkinter as tk

import sysopt
import win10_opt
from ui import kit, theme
from ui.base import Page, autowrap
from ui.theme import S

HIGH_PERF = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
C = theme.color


class PowerPage(Page):
    title = "Питание и экран"
    subtitle = "Схема питания, сон, гибернация и яркость экрана. Всё можно вернуть так же."
    icon = "compress"
    group = "Система"

    def build(self) -> None:
        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)
        card = kit.Card(self.sf.inner, pad=20)
        card.pack(fill="x", pady=(0, S(16)), padx=(0, S(8)))
        box = card.body
        kit.Label(box, "Питание и экран", font="h2").pack(anchor="w", pady=(0, S(6)))

        self.power_var = tk.StringVar(value="")
        self._row(
            box,
            "Схема питания",
            "«Высокая производительность» ускоряет слабый процессор, «Экономия» бережёт батарею.",
            lambda p: kit.Segmented(
                p,
                [(sysopt.SAVER, "Экономия"), (sysopt.BALANCED, "Сбалансированная"), (HIGH_PERF, "Производительность")],
                self.power_var,
                command=self.apply_power,
            ),
        )
        self._divider(box)
        self.sleep = tk.StringVar(value="")
        self._row(
            box,
            "Сон",
            "Через сколько простоя компьютер засыпает.",
            lambda p: kit.Segmented(p, list(sysopt.SLEEP_CHOICES), self.sleep, command=self.apply_sleep),
        )
        self._divider(box)
        self.hib_var = tk.BooleanVar(value=False)
        self._row(
            box,
            "Гибернация",
            "Сохраняет состояние на диск при выключении. Выключенная освобождает 2–4 ГБ на диске C:.",
            lambda p: kit.Switch(p, self.hib_var, command=self.toggle_hibernate),
        )
        self._divider(box)
        self.bright = tk.StringVar(value="")
        self.bright_row = self._row(
            box,
            "Яркость экрана",
            "Доступно на ноутбуках со встроенным экраном.",
            lambda p: kit.Segmented(
                p, [(str(v), f"{v}%") for v in (25, 50, 75, 100)], self.bright, command=self.apply_brightness
            ),
        )
        self.bright_seg = self.bright_row.control

    def _row(self, parent, label: str, desc: str, control) -> kit.Frame:
        row = kit.Frame(parent)
        row.pack(fill="x", pady=(S(8), S(8)))
        ctl = control(row)
        ctl.pack(side="right", padx=(S(16), 0))
        left = kit.Frame(row)
        left.pack(side="left", fill="x", expand=True)
        kit.Label(left, label, font="strong", anchor="w").pack(fill="x")
        d = kit.Label(left, desc, font="small", fg="muted", anchor="w", justify="left")
        d.pack(fill="x")
        autowrap(d)
        row.desc, row.control = d, ctl
        return row

    def _divider(self, parent) -> None:
        tk.Frame(parent, bg=C("border"), height=1).pack(fill="x")

    def on_show(self) -> None:
        if self.app.busy:
            return
        runner = self.app.prog_runner

        def work(cancel, progress):
            return (
                sysopt.get_brightness(runner),
                sysopt.power_scheme(runner)[0],
                win10_opt.hibernate_enabled(win10_opt.default_system()),
            )

        self.app.run_task(work, self._loaded, "Читаю настройки питания…")

    def _loaded(self, res) -> None:
        bright, scheme, hib = res
        if scheme:
            self.power_var.set(scheme.lower())
        if hib is not None:
            self.hib_var.set(bool(hib))
        if bright is None:
            self.bright_row.desc.configure(text="Этот экран не даёт управлять яркостью из Windows (обычно монитор ПК).")
            self.bright_seg.pack_forget()
        else:
            nearest = min((25, 50, 75, 100), key=lambda v: abs(v - bright))
            self.bright.set(str(nearest))
        self.app.set_status("Настройки питания прочитаны.")

    def apply_power(self) -> None:
        guid = self.power_var.get()
        ok = sysopt.set_power_scheme(guid, self.app.prog_runner)
        self.app.set_status("Схема питания изменена." if ok else "Не удалось изменить схему питания.")

    def apply_sleep(self) -> None:
        if not self.sleep.get():
            return
        ok = sysopt.set_sleep_minutes(int(self.sleep.get()), self.app.prog_runner)
        self.app.set_status("Таймер сна изменён." if ok else "Не удалось изменить таймер сна.")

    def apply_brightness(self) -> None:
        if not self.bright.get():
            return
        ok = sysopt.set_brightness(int(self.bright.get()), self.app.prog_runner)
        self.app.set_status("Яркость изменена." if ok else "Не удалось изменить яркость.")

    def toggle_hibernate(self) -> None:
        if self.app.busy:
            self.hib_var.set(not self.hib_var.get())
            return
        admin, on = self.app.is_admin, bool(self.hib_var.get())

        def done(err) -> None:
            if err:
                self.hib_var.set(not on)
            self.app.set_status(
                f"Гибернация: {err}" if err else ("Гибернация включена." if on else "Гибернация выключена.")
            )

        self.app.run_task(lambda c, p: sysopt.set_hibernate(on, admin), done, "Меняю гибернацию…")
