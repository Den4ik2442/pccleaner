"""Страница «Здоровье и ПК»: состояние дисков (S.M.A.R.T.) и сведения о компьютере."""

from __future__ import annotations

import tkinter as tk

import hw_info as hw
from ui import kit, theme
from ui.base import Page, autowrap
from ui.theme import S

C = theme.color

HEALTH_TONE = {"Здоров": "ok", "Внимание": "warn", "Проблема": "danger"}


def _num(value, suffix: str = "") -> str:
    return "—" if value is None else f"{value}{suffix}"


class HwInfoPage(Page):
    title = "Здоровье и ПК"
    subtitle = "Состояние дисков по данным Windows (S.M.A.R.T.) и характеристики компьютера. Только чтение — ничего не меняется."  # noqa: E501
    icon = "disk"
    group = "Очистка и диск"

    def build(self) -> None:
        self.data: dict | None = None
        self.loaded = False
        self.refresh_btn = kit.Button(self.actions, "Обновить", command=self.refresh, style="secondary", icon="refresh")
        self.refresh_btn.pack(side="left")
        self.copy_btn = kit.Button(self.actions, "Скопировать конфиг", command=self.copy_config, style="primary")
        self.copy_btn.pack(side="left", padx=(S(8), 0))

        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)
        body = self.sf.inner

        disk_card = kit.Card(body, pad=22)
        disk_card.pack(fill="x", pady=(0, S(16)))
        kit.Label(disk_card.body, "Здоровье дисков (S.M.A.R.T.)", font="h2").pack(anchor="w")
        self.disk_note = kit.Label(disk_card.body, "Нажмите «Обновить», чтобы прочитать данные о дисках.",
                                  font="small", fg="muted", anchor="w", justify="left")  # fmt: skip
        self.disk_note.pack(fill="x", pady=(S(4), S(10)))
        autowrap(self.disk_note)
        self.disk_box = kit.Frame(disk_card.body)
        self.disk_box.pack(fill="x")

        sys_card = kit.Card(body, pad=22)
        sys_card.pack(fill="x", pady=(0, S(8)))
        kit.Label(sys_card.body, "О компьютере", font="h2").pack(anchor="w", pady=(0, S(8)))
        self.sys_box = kit.Frame(sys_card.body)
        self.sys_box.pack(fill="x")
        self.sys_note = kit.Label(self.sys_box, "Данные ещё не прочитаны.", font="small", fg="muted", anchor="w")
        self.sys_note.pack(anchor="w")

    def busy_widgets(self) -> list:
        return [self.refresh_btn, self.copy_btn]

    def on_show(self) -> None:
        if not self.loaded and not self.app.busy:
            self.refresh()

    def refresh(self) -> None:
        self.app.run_task(lambda _c, _p: hw.collect_all(), self._show, "Читаю сведения о дисках и компьютере…")

    def _clear(self, frame) -> None:
        for w in frame.winfo_children():
            w.destroy()

    def _divider(self, parent) -> None:
        line = tk.Frame(parent, bg=C("border"), height=1)
        line.pack(fill="x", pady=(S(10), S(10)))

    def _show(self, data: dict) -> None:
        self.data, self.loaded = data, True
        self._clear(self.disk_box)
        disks = data.get("disks") or []
        self.disk_note.configure(
            text=data.get("disk_error")
            or "«Износ» — сколько ресурса SSD уже израсходовано. Для точных показаний иногда нужны права администратора."  # noqa: E501
        )
        for i, d in enumerate(disks):
            if i:
                self._divider(self.disk_box)
            row = kit.Frame(self.disk_box)
            row.pack(fill="x")
            head = kit.Frame(row)
            head.pack(fill="x")
            kit.Label(head, d["name"], font="strong").pack(side="left")
            kit.Pill(head, d["health"], HEALTH_TONE.get(d["health"], "muted")).pack(side="right")
            kit.Label(row, f"{d['type']} · {hw.format_size(d['size'])}", font="small", fg="muted").pack(anchor="w")
            stats = kit.Frame(row)
            stats.pack(fill="x", pady=(S(8), 0))
            cells = [
                ("Износ SSD", _num(d.get("wear"), " %")),
                ("Наработка", _num(d.get("hours"), " ч")),
                ("Ошибки чтения", _num(d.get("read_errors"))),
                ("Ошибки записи", _num(d.get("write_errors"))),
                ("Температура", _num(d.get("temp"), " °C")),
            ]
            for j, (label, value) in enumerate(cells):
                cell = kit.Frame(stats)
                cell.grid(row=0, column=j, sticky="w", padx=(0, S(28)))
                kit.Label(cell, label, font="small", fg="muted").pack(anchor="w")
                kit.Label(cell, value, font="strong").pack(anchor="w")

        self._clear(self.sys_box)
        rows = hw.system_rows(data.get("system") or {})
        if not rows:
            kit.Label(self.sys_box, data.get("system_error") or "Нет данных.", font="small", fg="muted").pack(
                anchor="w"
            )
        for i, (label, value) in enumerate(rows):
            if i:
                tk.Frame(self.sys_box, bg=C("border"), height=1).pack(fill="x", pady=(S(7), S(7)))
            r = kit.Frame(self.sys_box)
            r.pack(fill="x")
            r.columnconfigure(1, weight=1)
            kit.Label(r, label, font="body", fg="muted", width=22, anchor="w").grid(row=0, column=0, sticky="nw")
            v = kit.Label(r, value, font="strong", anchor="w", justify="left")
            v.grid(row=0, column=1, sticky="ew")
            autowrap(v)
        if rows and data.get("system_error"):
            kit.Label(self.sys_box, data["system_error"], font="small", fg="muted").pack(anchor="w", pady=(S(8), 0))
        self.app.set_status("Сведения о компьютере прочитаны.")

    def copy_config(self) -> None:
        if not self.data:
            self.app.set_status("Сначала нажмите «Обновить».")
            return
        self.app.clipboard_clear()
        self.app.clipboard_append(hw.summary_text(self.data))
        self.app.set_status("Конфигурация компьютера скопирована в буфер обмена.")

    def on_theme(self) -> None:
        if self.data:
            self._show(self.data)
