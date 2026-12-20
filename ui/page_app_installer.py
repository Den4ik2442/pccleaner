"""Страница «Установщик»: установка проверенных программ через winget и PC Monitor с GitHub."""

from __future__ import annotations

import os
import tkinter as tk

import app_installer as ai
from ui import dialogs, kit, theme
from ui.base import Page, autowrap
from ui.theme import S

C = theme.color


class AppInstallerPage(Page):
    title = "Установщик программ"
    subtitle = "Отметьте нужные программы и нажмите «Установить выбранное». Ставится только то, что вы отметили."
    icon = "apps"
    group = "Программы"

    def build(self) -> None:
        self.vars: dict[str, tk.BooleanVar] = {}
        self.status_lbls: dict[str, kit.Label] = {}
        self.installed: dict[str, bool] = {}
        self.checked_once = False
        self.winget_ok: bool | None = None

        self.install_btn = kit.Button(self.actions, "Установить выбранное", command=self.install, style="primary")  # noqa: E501
        self.install_btn.pack(side="left")
        self.refresh_btn = kit.Button(
            self.actions, "Проверить", command=self.refresh, style="secondary", icon="refresh"
        )
        self.refresh_btn.pack(side="left", padx=(S(8), 0))

        top = kit.Card(self.content, pad=16)
        top.pack(fill="x", pady=(0, S(14)))
        row = kit.Frame(top.body)
        row.pack(fill="x")
        kit.Label(row, "Набор:", font="strong").pack(side="left", padx=(0, S(10)))
        self.preset_btn = kit.Button(row, "Базовый набор для нового ПК", command=self.apply_preset, style="secondary",
                                     compact=True)  # fmt: skip
        self.preset_btn.pack(side="left")
        self.clear_btn = kit.Button(row, "Снять все", command=self.clear_all, style="ghost", compact=True)
        self.clear_btn.pack(side="left", padx=(S(6), 0))
        self.winget_lbl = kit.Label(row, "", font="small", fg="muted")
        self.winget_lbl.pack(side="right")
        self.store_row = kit.Frame(top.body)
        note = kit.Label(
            self.store_row,
            "На этом компьютере нет winget (установщика программ Windows). Программы из каталога поставить не получится, "  # noqa: E501
            "пока не установлен «Установщик приложений» из Microsoft Store. PC Monitor ставится с GitHub и без winget.",
            font="small", fg="warn", anchor="w", justify="left",
        )  # fmt: skip
        note.pack(side="left", fill="x", expand=True)
        autowrap(note, S(200))
        self.store_btn = kit.Button(self.store_row, "Открыть Microsoft Store", command=self.open_store, style="secondary",  # noqa: E501
                                    compact=True)  # fmt: skip
        self.store_btn.pack(side="right", padx=(S(10), 0))

        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)
        body = self.sf.inner
        for cat, items in ai.by_category():
            card = kit.Card(body, pad=20)
            card.pack(fill="x", pady=(0, S(14)))
            kit.Label(card.body, cat, font="h2").pack(anchor="w", pady=(0, S(6)))
            for i, item in enumerate(items):
                if i:
                    tk.Frame(card.body, bg=C("border"), height=1).pack(fill="x", pady=(S(8), S(8)))
                r = kit.Frame(card.body)
                r.pack(fill="x")
                var = tk.BooleanVar(value=False)
                self.vars[item.key] = var
                kit.Check(r, item.name, var, font="strong").pack(side="left", anchor="n")
                st = kit.Label(r, "", font="small", fg="muted")
                st.pack(side="right", anchor="n")
                self.status_lbls[item.key] = st
                d = kit.Label(card.body, item.desc, font="small", fg="muted", anchor="w", justify="left")
                d.pack(fill="x", padx=(S(28), 0))
                autowrap(d)

        log_card = kit.Card(body, pad=18)
        log_card.pack(fill="x", pady=(0, S(8)))
        kit.Label(log_card.body, "Ход установки", font="h2").pack(anchor="w")
        self.bar = kit.ProgressBar(log_card.body, height=6)
        self.bar.pack(fill="x", pady=(S(10), S(8)))
        self.log = tk.Text(log_card.body, height=6, relief="flat", bd=0, highlightthickness=0, wrap="word",
                           font=theme.font("small"), state="disabled")  # fmt: skip
        self.log.pack(fill="x")
        self._paint_log()
        self._log("Здесь будет видно, что устанавливается.")

    def _paint_log(self) -> None:
        self.log.configure(bg=C("card"), fg=C("text"), insertbackground=C("text"))

    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def busy_widgets(self) -> list:
        return [self.install_btn, self.refresh_btn, self.preset_btn, self.clear_btn]

    def on_show(self) -> None:
        if not self.checked_once and not self.app.busy:
            self.refresh()

    def refresh(self) -> None:
        def work(_c, _p):
            ok = ai.winget_available() if os.name == "nt" else False
            return ok, ai.detect_installed(use_winget=ok)

        self.app.run_task(work, self._show_status, "Проверяю, какие программы установлены…")

    def _show_status(self, res) -> None:
        ok, installed = res
        self.checked_once = True
        self.winget_ok, self.installed = ok, installed
        self.winget_lbl.configure(text="winget: доступен" if ok else "winget: не найден")
        if ok or os.name != "nt":
            self.store_row.pack_forget()
        else:
            self.store_row.pack(fill="x", pady=(S(10), 0))
        for key, lbl in self.status_lbls.items():
            if os.name != "nt" and not installed.get(key):
                lbl.configure(text="")
                continue
            on = installed.get(key, False)
            lbl.configure(text="Установлено" if on else "Не установлено")
            lbl.set_fg("ok" if on else "muted")
        self.app.set_status("Список программ проверен.")

    def apply_preset(self) -> None:
        for key, var in self.vars.items():
            var.set(key in ai.PRESET_KEYS)

    def clear_all(self) -> None:
        for var in self.vars.values():
            var.set(False)

    def selected(self) -> list[str]:
        return [a.key for a in ai.CATALOG if self.vars[a.key].get()]

    def open_store(self) -> None:
        try:
            os.startfile(ai.STORE_APP_INSTALLER)  # noqa: S606 - ms-windows-store ссылка
        except (OSError, AttributeError):
            dialogs.info(self.app, "Microsoft Store", "Откройте Microsoft Store и найдите «Установщик приложений».")

    def install(self) -> None:
        keys = self.selected()
        if not keys:
            self.app.set_status("Отметьте хотя бы одну программу.")
            return
        names = "\n".join("• " + ai.BY_KEY[k].name for k in keys)
        if not dialogs.confirm(self.app, "Установить выбранные программы?", names + "\n\nWindows может спросить разрешение.",  # noqa: E501
                               ok="Установить"):  # fmt: skip
            return
        self.bar.set(0)
        self._log("Начинаю установку…")

        def work(cancel, progress):
            def say(done, total, text):
                progress(done, total, text)

            return ai.install_selected(keys, progress=say, cancel=cancel)

        self.app.run_task(work, self._done, "Устанавливаю программы…")

    def _progress(self, done: int, total: int, text: str) -> None:
        if total:
            self.bar.set(min(1.0, done / total))
        if text:
            self._log(text)

    def _done(self, results) -> None:
        ok = sum(1 for _k, good, _m in results if good)
        for _k, _good, msg in results:
            self._log(msg)
        self.bar.set(1 if results else 0)
        self._log(f"Готово: успешно {ok} из {len(results)}.")
        self.app.set_status(f"Установка завершена: успешно {ok} из {len(results)}.")
        self.checked_once = False
        if not self.app.busy:
            self.refresh()

    def on_theme(self) -> None:
        self._paint_log()
