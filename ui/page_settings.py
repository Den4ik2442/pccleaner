"""Страница «Настройки» (2.9): три аккуратные карточки со строками «подпись слева — элемент справа»."""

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

    # ------------------------------------------------------------------ построение
    def build(self) -> None:
        self._gen = 0
        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)

        # 1. Интерфейс и поведение
        ui = self._card("Интерфейс и поведение")
        self.theme_var = tk.StringVar(value=theme.mode())
        self._row(
            ui,
            "Тема оформления",
            "Тёмная тема меньше слепит вечером, светлая лучше читается днём.",
            lambda p: kit.Segmented(
                p, [("dark", "Тёмная"), ("light", "Светлая")], self.theme_var, command=self.apply_theme
            ),
        )
        self._divider(ui)
        self.menu_var = tk.StringVar(value=self.app.ui_mode)
        self._row(
            ui,
            "Режим меню",
            "Простой — 4 основных пункта. Эксперт — все инструменты: диск, дубликаты, память, драйверы и др.",
            lambda p: kit.Segmented(
                p, [("simple", "Простой"), ("expert", "Эксперт")], self.menu_var, command=self.apply_menu_mode
            ),
        )
        self._divider(ui)
        self.run_var = tk.BooleanVar(value=False)
        self._row(
            ui,
            "Запуск вместе с Windows",
            "PC Cleaner будет открываться при включении компьютера.",
            lambda p: kit.Switch(p, self.run_var, command=self.toggle_run),
        )
        self._divider(ui)
        self.recycle_var = tk.BooleanVar(value=bool(self.app.settings.get("recycle_delete", True)))
        self._row(
            ui,
            "Удаление файлов через Корзину",
            "Крупные файлы сначала попадают в Корзину — их можно вернуть. Выключите, чтобы удалять сразу.",
            lambda p: kit.Switch(p, self.recycle_var, command=self.toggle_recycle),
        )
        self._divider(ui)
        self.bin_lbl_row = self._row(
            ui,
            "Корзина Windows",
            "—",
            lambda p: kit.Button(p, "Очистить корзину", command=self.empty_bin, style="secondary", compact=True),
        )

        # 2. Обновления программы
        self._build_updates()

        # 3. Журналы и резервные копии
        logs = self._card("Журналы и резервные копии")
        self._row(
            logs,
            "Папка журналов и резервных копий",
            self.app.env.log_dir or "путь неизвестен",
            lambda p: kit.Button(p, "Открыть папку", command=self.open_logs, style="secondary", compact=True),
        )

    def _card(self, title: str) -> kit.Frame:
        card = kit.Card(self.sf.inner, pad=20)
        card.pack(fill="x", pady=(0, S(16)), padx=(0, S(8)))
        kit.Label(card.body, title, font="h2").pack(anchor="w", pady=(0, S(6)))
        return card.body

    def _row(self, parent, label: str, desc: str, control) -> kit.Frame:
        row = kit.Frame(parent)
        row.pack(fill="x", pady=(S(10), S(10)))
        right = kit.Frame(row)
        right.pack(side="right", padx=(S(16), 0))
        ctl = control(right)
        ctl.pack(anchor="e")
        left = kit.Frame(row)
        left.pack(side="left", fill="x", expand=True)
        kit.Label(left, label, font="strong", anchor="w").pack(fill="x")
        d = kit.Label(left, desc, font="small", fg="muted", anchor="w", justify="left")
        d.pack(fill="x", pady=(S(2), 0))
        autowrap(d)
        row.desc = d  # type: ignore[attr-defined]
        row.control = ctl  # type: ignore[attr-defined]
        return row

    def _divider(self, parent) -> None:
        line = kit.Frame(parent, bg="border", height=1)
        line.pack(fill="x")

    # ------------------------------------------------------------ обновления программы
    def _build_updates(self) -> None:
        from ui.app import APP_VERSION

        self.update_info: dict | None = None
        self.downloaded_setup = ""
        box = self._card("Обновления программы")
        self.upd_check_btn = None

        def ver_ctl(p):
            self.upd_check_btn = kit.Button(
                p, "Проверить обновления", command=self.check_updates, style="secondary", icon="refresh", compact=True
            )
            return self.upd_check_btn

        vrow = self._row(box, f"Текущая версия: v{APP_VERSION}", "Обновления берутся со страницы релизов на GitHub.",
                         ver_ctl)  # fmt: skip
        self.upd_status = vrow.desc

        self.found = kit.Frame(box)
        self.found_title = kit.Label(self.found, "", font="strong", fg="accent", anchor="w")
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

        self._divider(box)
        self.auto_upd_var = tk.BooleanVar(value=bool(self.app.settings.get("auto_check_updates", True)))
        self._row(
            box,
            "Проверять при запуске",
            "Не чаще раза в 12 часов. Если нет интернета, программа просто ничего не покажет.",
            lambda p: kit.Switch(p, self.auto_upd_var, command=self.toggle_auto_updates),
        )
        self._divider(box)
        self.source_open = False
        self.source_btn = None

        def src_ctl(p):
            self.source_btn = kit.Button(p, "Показать", command=self.toggle_source, style="ghost", compact=True)
            return self.source_btn

        repo = self.app.settings.get("update_repo") or updater.DEFAULT_REPO
        self.source_row = self._row(box, "Источник обновлений", f"GitHub: {repo}", src_ctl)
        self.source_box = kit.Frame(box)
        self.repo_var = tk.StringVar(value=repo)
        kit.Field(self.source_box, self.repo_var, width=32, placeholder="owner/repo").pack(
            side="left", fill="x", expand=True
        )
        kit.Button(self.source_box, "Сохранить", command=self.save_repo, style="secondary", compact=True).pack(
            side="left", padx=(S(8), 0)
        )

    def toggle_source(self) -> None:
        self.source_open = not self.source_open
        if self.source_open:
            self.source_box.pack(fill="x", pady=(0, S(10)))
            self.source_btn.configure(text="Скрыть")
        else:
            self.source_box.pack_forget()
            self.source_btn.configure(text="Показать")

    def show_update(self, info: dict) -> None:
        """Показать найденное обновление (и после ручной, и после фоновой проверки)."""
        self.update_info = info
        self.found_title.configure(text=f"Доступна версия {info.get('version', '')}")
        notes = (info.get("notes") or "").strip()
        if len(notes) > 600:
            notes = notes[:600].rstrip() + "…"
        self.notes_lbl.configure(text=notes or "Описание изменений не указано.")
        self.found.pack(fill="x", pady=(S(2), S(10)))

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
        self.source_row.desc.configure(text=f"GitHub: {norm}")
        self.upd_status.configure(text=f"Репозиторий сохранён: {norm}.")
        self.app.set_status(f"Репозиторий обновлений: {norm}.")

    # ------------------------------------------------------------ интерфейс
    def apply_theme(self) -> None:
        self.app.set_theme(self.theme_var.get())

    def apply_menu_mode(self) -> None:
        self.app.set_ui_mode(self.menu_var.get())

    def sync_mode(self) -> None:
        self.menu_var.set(self.app.ui_mode)

    def toggle_run(self) -> None:
        exe, args = winapi.self_command(gui=True)
        on = bool(self.run_var.get())
        if not sysopt.set_run_at_startup(on, [exe, *args], self.app.prog_runner):
            self.run_var.set(not on)
            self.app.set_status("Не удалось изменить запуск с Windows.")

    def toggle_recycle(self) -> None:
        on = bool(self.recycle_var.get())
        if not on and not dialogs.confirm(
            self.app,
            "Удалять крупные файлы сразу, минуя Корзину?",
            "Удалённые файлы нельзя будет вернуть из Корзины.",
            ok="Удалять сразу",
            danger=True,
        ):
            self.recycle_var.set(True)
            return
        self.app.settings["recycle_delete"] = on
        self.app.save_settings()
        with contextlib.suppress(Exception):
            from ui.page_clean import CleanPage

            self.app.tab(CleanPage).permanent.set(not on)
        self.app.set_status("Крупные файлы будут уходить в Корзину." if on else "Крупные файлы будут удаляться сразу.")

    # ------------------------------------------------------------ прочее
    def busy_widgets(self) -> list:
        return [self.upd_check_btn, self.upd_install_btn]

    def on_show(self) -> None:
        self.theme_var.set(theme.mode())
        self.sync_mode()
        self.recycle_var.set(bool(self.app.settings.get("recycle_delete", True)))
        if self.app.update_info and not self.update_info:
            self.show_update(self.app.update_info)
        query = self.app.platform.recycle_query()
        self.bin_lbl_row.desc.configure(
            text=f"Сейчас в корзине: {format_size(query[0])}, объектов: {query[1]}" if query else "Размер неизвестен"
        )
        if not self.app.busy:
            runner = self.app.prog_runner
            self.app.run_task(lambda c, p: sysopt.runs_at_startup(runner), self._loaded, "Читаю настройки…")

    def _loaded(self, runs) -> None:
        self.run_var.set(runs)
        self.app.set_status("Настройки прочитаны.")

    def empty_bin(self) -> None:
        if dialogs.confirm(self.app, "Очистить корзину?", "Файлы из корзины удалятся навсегда.", ok="Очистить",
                           danger=True):  # fmt: skip
            ok = self.app.platform.recycle_empty()
            self.app.set_status("Корзина очищена." if ok else "Не удалось очистить корзину.")
            self.on_show()

    def open_logs(self) -> None:
        folder = self.app.env.log_dir
        if folder:
            os.makedirs(folder, exist_ok=True)
            if not winapi.reveal_in_explorer(folder):
                dialogs.info(self.app, "Папка журналов", folder)

    def on_theme(self) -> None:
        self.app.dark_var.set(theme.mode() == "dark")
        self.theme_var.set(theme.mode())
