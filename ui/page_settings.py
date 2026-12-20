"""Страница «Настройки»: вид, корзина, автозагрузка, журналы, энергосбережение, оптимизация диска."""

from __future__ import annotations

import contextlib
import os
import tkinter as tk

import sysopt
import updater
import winapi
from cleaner_core import format_size
from ui import dialogs, kit, theme
from ui.base import Page, autowrap
from ui.theme import S


class SettingsPage(Page):
    title = "Настройки"
    subtitle = "Всё, что меняется здесь, применяется сразу и возвращается так же."
    icon = "shield"
    group = "Журнал"

    def build(self) -> None:
        self._gen = 0
        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)

        view = self._card("Вид")
        row = kit.Frame(view)
        row.pack(fill="x")
        kit.Label(row, "Тёмная тема").pack(side="left")
        kit.Switch(row, self.app.dark_var, command=self.app._toggle_theme).pack(side="right")

        bin_ = self._card("Корзина")
        self.bin_lbl = self._line(bin_, "—")
        kit.Button(bin_, "Очистить корзину", command=self.empty_bin, style="secondary", compact=True).pack(anchor="w")

        auto = self._card("Автозагрузка")
        self.run_var = tk.BooleanVar(value=False)
        kit.Check(auto, "Запускать PC Cleaner с Windows", self.run_var, command=self.toggle_run).pack(anchor="w")
        kit.Button(auto, "Открыть список автозагрузки", command=self.open_startup, style="ghost", compact=True).pack(
            anchor="w", pady=(S(8), 0)
        )

        power = self._card("Энергосбережение")
        self._line(power, "Засыпать после простоя")
        self.sleep = tk.StringVar(value="")
        kit.Segmented(power, list(sysopt.SLEEP_CHOICES), self.sleep, command=self.apply_sleep).pack(anchor="w")
        self._line(power, "Гибернация (при выключении освобождает место на диске C)", top=12)
        row = kit.Frame(power)
        row.pack(anchor="w")
        for on, text in ((True, "Включить"), (False, "Выключить")):
            kit.Button(row, text, command=lambda v=on: self.hibernate(v), style="secondary", compact=True).pack(
                side="left", padx=(0, S(8))
            )
        self.bright_lbl = self._line(power, "Яркость экрана", top=12)
        self.bright = tk.StringVar(value="")
        self.bright_seg = kit.Segmented(
            power, [(str(v), f"{v}%") for v in (25, 50, 75, 100)], self.bright, command=self.apply_brightness
        )
        self.bright_seg.pack(anchor="w")

        disk = self._card("Оптимизация диска")
        letters = [d[:1] for d in winapi.list_drives()] or ["C"]
        self.letter = tk.StringVar(value=letters[0])
        row = kit.Frame(disk)
        row.pack(fill="x")
        kit.Segmented(row, [(x, f"{x}:") for x in letters[:5]], self.letter).pack(side="left")
        self.opt_btn = kit.Button(row, "Оптимизировать диск", command=self.optimize, style="primary", compact=True)
        self.opt_btn.pack(side="left", padx=(S(12), 0))
        self.opt_bar = kit.ProgressBar(disk, width=320, height=6)
        self.opt_lbl = self._line(disk, "Встроенная утилита Windows: для SSD делает TRIM, для HDD — дефрагментацию.")

        self._build_updates()

        logs = self._card("Журналы и отчёты")
        self._line(logs, self.app.env.log_dir or "путь неизвестен")
        kit.Button(logs, "Открыть папку", command=self.open_logs, style="ghost", compact=True).pack(anchor="w")

    # ------------------------------------------------------------ обновления программы
    def _build_updates(self) -> None:
        from ui.app import APP_VERSION

        self.update_info: dict | None = None
        self.downloaded_setup = ""
        box = self._card("Обновления программы")
        row = kit.Frame(box)
        row.pack(fill="x")
        kit.Label(row, f"Установленная версия: v{APP_VERSION}", font="strong").pack(side="left")
        self.upd_check_btn = kit.Button(
            row, "Проверить обновления", command=self.check_updates, style="secondary", icon="refresh", compact=True
        )
        self.upd_check_btn.pack(side="right")
        self.upd_status = self._line(box, "Обновления берутся со страницы релизов на GitHub.", top=8)

        self.found = kit.Frame(box)
        self.found_title = kit.Label(self.found, "", font="strong", anchor="w")
        self.found_title.pack(fill="x")
        self.notes_lbl = kit.Label(self.found, "", font="small", fg="muted", anchor="w", justify="left")
        self.notes_lbl.pack(fill="x", pady=(S(4), S(8)))
        autowrap(self.notes_lbl)
        frow = kit.Frame(self.found)
        frow.pack(fill="x")
        self.upd_install_btn = kit.Button(
            frow, "Скачать и установить обновление", command=self.install_update, style="primary", compact=True
        )
        self.upd_install_btn.pack(side="left")
        self.upd_bar = kit.ProgressBar(self.found, width=320, height=6)
        self.upd_progress = kit.Label(self.found, "", font="small", fg="muted", anchor="w")

        self.auto_upd_var = tk.BooleanVar(value=bool(self.app.settings.get("auto_check_updates", True)))
        kit.Check(box, "Проверять обновления при запуске", self.auto_upd_var, command=self.toggle_auto_updates).pack(
            anchor="w", pady=(S(12), S(8))
        )
        kit.Label(box, "Репозиторий GitHub (owner/repo)", font="small", fg="muted").pack(anchor="w")
        rrow = kit.Frame(box)
        rrow.pack(fill="x", pady=(S(4), 0))
        self.repo_var = tk.StringVar(value=self.app.settings.get("update_repo") or updater.DEFAULT_REPO)
        kit.Field(rrow, self.repo_var, width=32, placeholder="owner/repo").pack(side="left", fill="x", expand=True)
        kit.Button(rrow, "Сохранить", command=self.save_repo, style="secondary", compact=True).pack(
            side="left", padx=(S(8), 0)
        )

    def show_update(self, info: dict) -> None:
        """Показать найденное обновление (и после ручной, и после фоновой проверки)."""
        self.update_info = info
        self.found_title.configure(text=f"Доступна версия {info.get('version', '')}")
        notes = (info.get("notes") or "").strip()
        if len(notes) > 600:
            notes = notes[:600].rstrip() + "…"
        self.notes_lbl.configure(text=notes or "Описание изменений не указано.")
        self.found.pack(fill="x", pady=(S(4), S(4)))

    def check_updates(self) -> None:
        if self.app.busy:
            return
        from ui.app import APP_VERSION

        repo = self.app.settings.get("update_repo") or updater.DEFAULT_REPO
        self.upd_status.configure(text="Проверяю обновления…")

        def work(cancel, progress):
            try:
                return updater.check_latest(repo, APP_VERSION), ""
            except updater.UpdateError as exc:
                return None, str(exc)

        self.app.run_task(work, self._checked_updates, "Проверяю обновления…")

    def _checked_updates(self, res) -> None:
        from ui.app import APP_VERSION

        info, err = res
        if err:
            self.upd_status.configure(text=err)
            self.app.set_status(err)
            return
        self.app.settings["last_update_check"] = updater.now_iso()
        self.app.save_settings()
        if info.get("available"):
            self.upd_status.configure(text=f"Найдена новая версия {info['version']}.")
            self.show_update(info)
            self.app.update_info = info
        elif info.get("newer"):
            self.upd_status.configure(text=f"Вышла версия {info['version']}, но в релизе нет установщика Setup.exe.")
            self.found.pack_forget()
        else:
            self.upd_status.configure(text=f"Установлена последняя версия (v{APP_VERSION}).")
            self.found.pack_forget()
        self.app.set_status(self.upd_status.cget("text"))

    def install_update(self) -> None:
        info = self.update_info
        if self.app.busy or not info:
            return
        if not dialogs.confirm(
            self.app,
            f"Установить версию {info.get('version', '')}?",
            "Программа скачает установщик с GitHub, проверит его контрольную сумму и запустит установку. "
            "Windows спросит разрешение (UAC). PC Cleaner закроется и после обновления откроется снова.",
            ok="Обновить",
            kind="info",
        ):
            return
        from ui.app import APP_VERSION

        def work(cancel, progress):
            def cb(done, total):
                if total:
                    with contextlib.suppress(Exception):
                        self.app.after(0, lambda: self.upd_bar.set(done / total))
                text = (
                    f"Скачано {done / 1048576:.1f} из {total / 1048576:.1f} МБ"
                    if total
                    else f"Скачано {done / 1048576:.1f} МБ"
                )
                progress(done, total, text)

            try:
                return updater.download_update(info, APP_VERSION, cb, cancel), ""
            except updater.UpdateError as exc:
                return "", str(exc)

        self.upd_bar.pack(anchor="w", pady=(S(10), S(4)))
        self.upd_bar.set(0)
        self.upd_progress.pack(anchor="w")
        self.upd_progress.configure(text="Скачиваю…")
        if not self.app.run_task(work, self._downloaded, "Скачиваю обновление…"):
            self.upd_bar.pack_forget()

    def _downloaded(self, res) -> None:
        path, err = res
        self.upd_bar.pack_forget()
        if err or not path:
            self.upd_progress.configure(text=err or "Не удалось скачать обновление.")
            self.app.set_status(err or "Не удалось скачать обновление.")
            dialogs.error(self.app, "Обновление не установлено", err or "Не удалось скачать обновление.")
            return
        self.downloaded_setup = path
        self.upd_progress.configure(text="Контрольная сумма совпала. Запускаю установщик…")
        ok, why = updater.launch_setup(path)
        if not ok:
            self.upd_progress.configure(text=why)
            self.app.set_status(why)
            return
        self.app.set_status("Установщик обновления запущен. PC Cleaner сейчас закроется.")
        self.app.after(800, self.app.destroy)

    def toggle_auto_updates(self) -> None:
        self.app.settings["auto_check_updates"] = bool(self.auto_upd_var.get())
        self.app.save_settings()
        self.app.set_status(
            "Обновления будут проверяться при запуске."
            if self.auto_upd_var.get()
            else "Проверка обновлений при запуске выключена."
        )

    def save_repo(self) -> None:
        norm = updater.normalize_repo(self.repo_var.get())
        if not norm:
            dialogs.error(
                self.app, "Непонятный репозиторий", "Укажите в виде owner/repo, например Den4ik2442/pccleaner."
            )
            return
        self.repo_var.set(norm)
        self.app.settings["update_repo"] = norm
        self.app.settings["last_update_check"] = ""
        self.app.save_settings()
        self.found.pack_forget()
        self.upd_status.configure(text=f"Репозиторий сохранён: {norm}.")
        self.app.set_status(f"Репозиторий обновлений: {norm}.")

    def _card(self, title: str) -> kit.Frame:
        card = kit.Card(self.sf.inner, pad=16)
        card.pack(fill="x", pady=(0, S(12)), padx=(0, S(8)))
        kit.Label(card.body, title, font="h2").pack(anchor="w", pady=(0, S(8)))
        return card.body

    def _line(self, parent, text: str, top: int = 0) -> kit.Label:
        lbl = kit.Label(parent, text, font="small", fg="muted", anchor="w", justify="left")
        lbl.pack(fill="x", pady=(S(top), S(6)))
        autowrap(lbl)
        return lbl

    def busy_widgets(self) -> list:
        return [self.opt_btn, self.upd_check_btn, self.upd_install_btn]

    def on_show(self) -> None:
        if self.app.update_info and not self.update_info:
            self.show_update(self.app.update_info)
        query = self.app.platform.recycle_query()
        self.bin_lbl.configure(
            text=f"В корзине: {format_size(query[0])}, объектов: {query[1]}" if query else "Размер корзины неизвестен"
        )
        if not self.app.busy:
            runner = self.app.prog_runner

            def work(cancel, progress):
                return sysopt.runs_at_startup(runner), sysopt.get_brightness(runner)

            self.app.run_task(work, self._loaded, "Читаю настройки Windows…")

    def _loaded(self, res) -> None:
        runs, bright = res
        self.run_var.set(runs)
        if bright is None:
            self.bright_lbl.configure(text="Яркость: этот экран не даёт управлять ею из Windows (обычно монитор ПК).")
            self.bright_seg.pack_forget()
        self.app.set_status("Настройки прочитаны.")

    def empty_bin(self) -> None:
        if dialogs.confirm(self.app, "Очистить корзину?", "Файлы из корзины удалятся навсегда.", ok="Очистить",
                           danger=True):  # fmt: skip
            ok = self.app.platform.recycle_empty()
            self.app.set_status("Корзина очищена." if ok else "Не удалось очистить корзину.")
            self.on_show()

    def toggle_run(self) -> None:
        exe, args = winapi.self_command(gui=True)
        on = bool(self.run_var.get())
        if not sysopt.set_run_at_startup(on, [exe, *args], self.app.prog_runner):
            self.run_var.set(not on)
            self.app.set_status("Не удалось изменить запуск с Windows.")

    def open_startup(self) -> None:
        from ui.page_startup import StartupPage

        self.app.select_tab(StartupPage)

    def apply_sleep(self) -> None:
        ok = sysopt.set_sleep_minutes(int(self.sleep.get()), self.app.prog_runner)
        self.app.set_status("Таймер сна изменён." if ok else "Не удалось изменить таймер сна.")

    def apply_brightness(self) -> None:
        ok = sysopt.set_brightness(int(self.bright.get()), self.app.prog_runner)
        self.app.set_status("Яркость изменена." if ok else "Не удалось изменить яркость.")

    def hibernate(self, on: bool) -> None:
        if self.app.busy:
            return
        admin = self.app.is_admin
        self.app.run_task(
            lambda c, p: sysopt.set_hibernate(on, admin),
            lambda err: self.app.set_status(f"Гибернация: {err}" if err else "Настройка гибернации изменена."),
            "Меняю гибернацию…",
        )

    def optimize(self) -> None:
        letter = self.letter.get()
        if self.app.busy or not dialogs.confirm(self.app, f"Оптимизировать диск {letter}:?", "Может занять от минуты "
                                                "до часа. Windows может спросить разрешение.", ok="Начать"):  # fmt: skip
            return
        admin, runner = self.app.is_admin, self.app.prog_runner

        def work(cancel, progress):
            kind = sysopt.disk_type(letter, runner)
            progress(0, 0, f"Оптимизирую {letter}: ({kind or 'тип не определён'})…")
            return kind, sysopt.optimize_disk(letter, admin, cancel=cancel)

        def done(res) -> None:
            kind, err = res
            self.opt_bar.stop()
            self.opt_bar.pack_forget()
            text = f"Не удалось: {err}" if err else f"Диск {letter}: ({kind or 'тип не определён'}) оптимизирован."
            self.opt_lbl.configure(text=text)
            self.app.set_status(text)

        if self.app.run_task(work, done, "Определяю тип диска…"):
            self.opt_bar.pack(anchor="w", pady=(S(10), S(6)), before=self.opt_lbl)
            self.opt_bar.start()

    def open_logs(self) -> None:
        folder = self.app.env.log_dir
        if folder:
            os.makedirs(folder, exist_ok=True)
            if not winapi.reveal_in_explorer(folder):
                dialogs.info(self.app, "Папка журналов", folder)

    def on_theme(self) -> None:
        self.app.dark_var.set(theme.mode() == "dark")
