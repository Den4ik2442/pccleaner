"""Страница «Оптимизация Win10»: твики для слабого ПК с HDD, пресеты, откат из резервной копии."""

from __future__ import annotations

import contextlib
import os
import threading
import tkinter as tk

import win10_opt as opt
import winapi
from ui import dialogs, kit, theme
from ui.base import Page, autowrap
from ui.theme import S

C = theme.color

TONE = {
    opt.OPTIMIZED: "ok",
    opt.DEFAULT: "muted",
    opt.PARTIAL: "warn",
    opt.UNSUPPORTED: "faint",
    opt.ERROR: "danger",
}
PARTIAL_RU = "Частично"


class Win10OptPage(Page):
    title = "Оптимизация Windows"
    subtitle = (
        "Обратимые настройки Windows 10 и 11: меньше фоновой нагрузки на диск, "
        "процессор и память. Перед применением сохраняется резервная копия, изменения можно откатить."
    )
    icon = "compress"
    group = "Система"

    def build(self) -> None:
        self.statuses: dict[str, str] = {}
        self.loaded = False
        self.system = opt.default_system()
        self.user_touched = False
        self.profile: dict | None = None
        self.profile_started = False
        preset = opt.preset_ids(opt.PRESET_RECOMMENDED)
        self.vars: dict[str, tk.BooleanVar] = {t.id: tk.BooleanVar(value=t.id in preset) for t in opt.TWEAKS}
        self.restore_var = tk.BooleanVar(value=True)
        self.pills: dict[str, kit.Frame] = {}
        self.log_lines: list[str] = []

        self.check_btn = kit.Button(
            self.actions, "Проверить статус", command=self.check, style="secondary", icon="refresh"
        )
        self.check_btn.pack(side="left")

        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)
        inner = self.sf.inner

        # ---- сводка
        card = kit.Card(inner, pad=16)
        card.pack(fill="x", pady=(0, S(12)), padx=(0, S(8)))
        top = kit.Frame(card.body)
        top.pack(fill="x")
        kit.Label(top, "Слабый ПК + HDD", font="h2").pack(side="left")
        self.admin_holder = kit.Frame(top)
        self.admin_holder.pack(side="right")
        self.count_lbl = kit.Label(card.body, "Статус ещё не проверен.", font="strong", anchor="w")
        self.count_lbl.pack(fill="x", pady=(S(6), S(4)))
        self.profile_lbl = kit.Label(card.body, "Определяю версию Windows и тип системного диска C:…",
                                     font="small", fg="accent", anchor="w", justify="left")  # noqa: E501
        self.profile_lbl.pack(fill="x", pady=(0, S(4)))
        autowrap(self.profile_lbl)
        note = kit.Label(
            card.body,
            "Защитник Windows остаётся включённым. Обновления Windows переводятся в ручной режим: система "
            "сообщит о них, но не будет качать и ставить в фоне. Перед применением исходные настройки "
            "сохраняются в файл — кнопка «Откатить изменения» вернёт их.",
            font="small",
            fg="muted",
            anchor="w",
            justify="left",
        )
        note.pack(fill="x")
        autowrap(note)
        self.backup_lbl = kit.Label(card.body, "", font="small", fg="faint", anchor="w", justify="left")
        self.backup_lbl.pack(fill="x", pady=(S(4), 0))
        autowrap(self.backup_lbl)

        # ---- пресеты и действия
        ctl = kit.Card(inner, pad=16)
        ctl.pack(fill="x", pady=(0, S(12)), padx=(0, S(8)))
        row = kit.Frame(ctl.body)
        row.pack(fill="x")
        kit.Label(row, "Набор:", font="small", fg="muted").pack(side="left", padx=(0, S(8)))
        self.preset_btns = []
        for key in (opt.PRESET_RECOMMENDED, opt.PRESET_WIN11_SSD, opt.PRESET_SAFE, opt.PRESET_NONE):
            b = kit.Button(row, opt.PRESETS[key][0], command=lambda k=key: self.use_preset(k), style="secondary",
                           compact=True)  # fmt: skip
            b.pack(side="left", padx=(0, S(8)))
            self.preset_btns.append(b)
        kit.Check(ctl.body, "Создать точку восстановления перед применением", self.restore_var).pack(
            anchor="w", pady=(S(12), S(10))
        )
        row = kit.Frame(ctl.body)
        row.pack(fill="x")
        self.apply_btn = kit.Button(row, "Применить выбранное", command=self.apply, style="primary", icon="check")
        self.apply_btn.pack(side="left", padx=(0, S(8)))
        self.rollback_btn = kit.Button(row, "Откатить изменения", command=self.rollback, style="secondary")
        self.rollback_btn.pack(side="left", padx=(0, S(8)))
        self.selected_lbl = kit.Label(row, "", font="small", fg="muted")
        self.selected_lbl.pack(side="left", padx=(S(6), 0))

        # ---- журнал
        self.log_card = kit.Card(inner, pad=14)
        self.log_card.pack(fill="x", pady=(0, S(12)), padx=(0, S(8)))
        kit.Label(self.log_card.body, "Ход работы", font="h2").pack(anchor="w", pady=(0, S(6)))
        self.log_text = tk.Text(
            self.log_card.body,
            height=7,
            bg=C("card"),
            fg=C("muted"),
            relief="flat",
            bd=0,
            highlightthickness=0,
            wrap="word",
            font=theme.FONTS.get("small"),
            state="disabled",
        )
        self.log_text.pack(fill="x")
        self._set_log(["Здесь будет видно, что сделано. Ничего не меняется без нажатия «Применить выбранное»."])

        # ---- список твиков
        self.rows_host = kit.Frame(inner, bg="bg")
        self.rows_host.pack(fill="x")
        self._build_rows()
        self._update_admin()
        self._update_selected()
        self._update_backup_label()

    # ------------------------------------------------------------------ вид
    def _build_rows(self) -> None:
        for w in self.rows_host.winfo_children():
            w.destroy()
        self.pills = {}
        for group in opt.GROUPS:
            kit.Label(self.rows_host, group, font="h2", anchor="w").pack(fill="x", pady=(S(6), S(6)))
            for t in (x for x in opt.TWEAKS if x.group == group):
                card = kit.Card(self.rows_host, pad=12, radius=12)
                card.pack(fill="x", pady=(0, S(8)), padx=(0, S(8)))
                line = kit.Frame(card.body)
                line.pack(fill="x")
                holder = kit.Frame(line)
                holder.pack(side="right", padx=(S(8), 0))
                self.pills[t.id] = holder
                self._paint_pill(t.id)
                kit.Check(line, t.title, self.vars[t.id], command=self._user_toggled, font="strong").pack(
                    side="left", anchor="w"
                )
                desc = kit.Label(card.body, t.desc, font="small", fg="muted", anchor="w", justify="left")
                desc.pack(fill="x", padx=(S(32), 0), pady=(S(4), 0))
                autowrap(desc)

    def _paint_pill(self, tid: str) -> None:
        holder = self.pills[tid]
        for w in holder.winfo_children():
            w.destroy()
        st = self.statuses.get(tid)
        if st is None:
            return
        text = PARTIAL_RU if st == opt.PARTIAL else opt.STATUS_RU.get(st, st)
        kit.Pill(holder, text, TONE.get(st, "muted")).pack()

    def _update_admin(self) -> None:
        for w in self.admin_holder.winfo_children():
            w.destroy()
        if self.app.is_admin:
            kit.Pill(self.admin_holder, "Права администратора", "ok").pack(side="right")
            return
        kit.Pill(self.admin_holder, "Без прав администратора", "warn").pack(side="left", padx=(0, S(8)))
        if winapi.IS_WINDOWS:
            kit.Button(
                self.admin_holder,
                "Перезапустить от имени администратора",
                command=self.app._relaunch,
                style="secondary",
                icon="shield",
                compact=True,
            ).pack(side="left")

    def _update_selected(self) -> None:
        n = len(self.selected())
        self.selected_lbl.configure(text=f"Выбрано: {n} из {len(opt.TWEAKS)}")

    def _update_backup_label(self) -> None:
        last = opt.latest_backup(self.system)
        n = len(opt.list_backups(self.system))
        if last:
            self.backup_lbl.configure(
                text=f"Резервных копий: {n}. Для отката будет использована: {os.path.basename(last)}"
            )
        else:
            self.backup_lbl.configure(text="Резервных копий пока нет — откат станет доступен после применения.")

    def _set_log(self, lines: list[str]) -> None:
        self.log_lines = list(lines)
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("1.0", "\n".join(lines))
        self.log_text.configure(state="disabled")
        self.log_text.see("end")

    def _user_toggled(self) -> None:
        self.user_touched = True
        self._update_selected()

    def selected(self) -> list[str]:
        return [t.id for t in opt.TWEAKS if self.vars[t.id].get()]

    def use_preset(self, key: str) -> None:
        self.user_touched = True
        ids = set(opt.preset_ids(key))
        for t in opt.TWEAKS:
            self.vars[t.id].set(t.id in ids and self.statuses.get(t.id) != opt.UNSUPPORTED)
        self._update_selected()
        self.app.set_status(f"Набор «{opt.PRESETS[key][0]}»: выбрано {len(self.selected())}.")

    def busy_widgets(self) -> list:
        return [self.check_btn, self.apply_btn, self.rollback_btn, *self.preset_btns]

    def on_show(self) -> None:
        self._update_admin()
        if not self.loaded and not self.app.busy:
            self.check()
        if not self.profile_started:
            self.profile_started = True
            self.detect_profile()

    def on_theme(self) -> None:
        self.log_text.configure(bg=C("card"), fg=C("muted"))
        for tid in self.pills:
            self._paint_pill(tid)

    # ------------------------------------------------------------------ профиль ПК
    def detect_profile(self) -> None:
        """Фоново: версия Windows и тип диска C:. Результат приходит через очередь приложения."""
        system = self.system

        def work() -> None:
            try:
                prof = opt.detect_profile(system)
            except Exception:  # noqa: BLE001
                prof = None
            with contextlib.suppress(Exception):
                self.app.q.put(("profile29", prof))

        threading.Thread(target=work, daemon=True).start()

    def apply_profile(self, prof: dict | None) -> None:
        if not prof:
            self.profile_lbl.configure(text="Не удалось определить версию Windows и тип системного диска.")
            return
        self.profile = prof
        self.profile_lbl.configure(text=prof["text"])
        if not self.user_touched:
            ids = set(opt.preset_ids(prof["preset"]))
            for t in opt.TWEAKS:
                self.vars[t.id].set(t.id in ids and self.statuses.get(t.id) != opt.UNSUPPORTED)
            self._update_selected()

    # ------------------------------------------------------------------ проверка
    def check(self) -> None:
        system = self.system
        self.app.run_task(lambda c, p: opt.check_all_tweaks(system), self._checked, "Проверяю настройки Windows…")

    def _checked(self, statuses: dict) -> None:
        self.loaded = True
        self.statuses = dict(statuses)
        for tid in self.pills:
            self._paint_pill(tid)
        if not getattr(self.system, "windows", True):
            self.count_lbl.configure(text="Проверка состояния доступна только в Windows.")
        else:
            done, total = opt.summary_counts(self.statuses)
            self.count_lbl.configure(text=f"Оптимизировано {done} из {total}")
        self._update_backup_label()
        self.app.set_status(self.count_lbl.cget("text"))

    # ------------------------------------------------------------------ применение
    def apply(self) -> None:
        ids = self.selected()
        if self.app.busy:
            return
        if not ids:
            dialogs.info(self.app, "Ничего не выбрано", "Отметьте хотя бы один пункт или выберите набор.")
            return
        names = "\n".join("• " + opt.TWEAK_BY_ID[i].title for i in ids)
        warn = (
            ""
            if self.app.is_admin
            else (
                "\n\nПрограмма запущена без прав администратора: пункты, которые меняют системные настройки "
                "и службы, будут пропущены. Лучше сначала нажать «Перезапустить от имени администратора»."
            )
        )
        extra = "\n\nУдалённые встроенные приложения откат не вернёт." if "remove_bloatware" in ids else ""
        if not dialogs.confirm(
            self.app,
            f"Применить выбранные настройки ({len(ids)})?",
            names + "\n\nПеред изменением будет сохранена резервная копия." + extra + warn,
            ok="Применить",
            kind="info",
        ):
            return
        system, admin, restore = self.system, self.app.is_admin, bool(self.restore_var.get())
        self._set_log(["Применяю…"])

        def work(cancel, progress):
            lines: list[str] = []

            def cb(done, total, text):
                lines.append(text)
                progress(done, total, text)

            return opt.apply_tweaks(ids, restore, cb, system=system, is_admin=admin, cancel=cancel)

        self.app.run_task(work, self._applied, "Применяю оптимизацию…")

    def _applied(self, res: dict) -> None:
        lines = []
        if res.get("restore_point"):
            lines.append(res["restore_point"])
        lines += res.get("log", [])
        self._set_log(lines or ["Ничего не сделано."])
        n_ok, n_skip, n_err = len(res["applied"]), len(res["skipped"]), len(res["errors"])
        text = f"Применено: {n_ok}. Пропущено: {n_skip}. Ошибок: {n_err}."
        if res.get("reboot_recommended"):
            text += " Рекомендуется перезагрузить компьютер."
        self.app.set_status(text)
        body = text
        if res.get("backup_path"):
            body += f"\n\nРезервная копия: {res['backup_path']}"
        if res.get("restore_point"):
            body += "\n" + res["restore_point"]
        if res["errors"]:
            body += "\n\nОшибки:\n" + "\n".join(
                f"• {opt.TWEAK_BY_ID[i].title if i in opt.TWEAK_BY_ID else ''}: {e}" for i, e in res["errors"]
            )
        if res["skipped"]:
            body += "\n\nПропущено:\n" + "\n".join(
                f"• {opt.TWEAK_BY_ID[i].title if i in opt.TWEAK_BY_ID else ''}: {e}" for i, e in res["skipped"]
            )
        dialogs.report(self.app, "Оптимизация Windows", body)
        self.loaded = False
        if not self.app.busy:
            self.check()

    # ------------------------------------------------------------------ откат
    def rollback(self) -> None:
        if self.app.busy:
            return
        path = opt.latest_backup(self.system)
        if not path:
            dialogs.info(self.app, "Откатывать нечего", "Резервных копий оптимизации пока нет.")
            return
        if not dialogs.confirm(
            self.app,
            "Откатить изменения?",
            f"Настройки, службы и схема питания вернутся в состояние до оптимизации.\n\nКопия: {path}\n\n"
            "Удалённые встроенные приложения откат не возвращает.",
            ok="Откатить",
        ):
            return
        system, admin = self.system, self.app.is_admin
        self.app.run_task(
            lambda c, p: opt.rollback_backup(path, p, system=system, is_admin=admin),
            self._rolled,
            "Возвращаю прежние настройки…",
        )

    def _rolled(self, res: dict) -> None:
        self._set_log(res.get("log", []))
        text = f"Возвращено: {len(res['restored'])}. Пропущено: {len(res['skipped'])}. Ошибок: {len(res['errors'])}."
        if res.get("reboot_recommended"):
            text += " Рекомендуется перезагрузить компьютер."
        self.app.set_status(text)
        body = text
        if res["errors"]:
            body += "\n\n" + "\n".join(f"• {i}: {e}" for i, e in res["errors"])
        skipped = [(i, e) for i, e in res["skipped"] if "уже" not in e]
        if skipped:
            body += "\n\nПропущено:\n" + "\n".join(f"• {i}: {e}" for i, e in skipped)
        dialogs.report(self.app, "Откат изменений", body)
        self.loaded = False
        if not self.app.busy:
            self.check()
