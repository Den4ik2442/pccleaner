"""Страница «Автозагрузка»: обратимое включение/выключение, как в Диспетчере задач."""

from __future__ import annotations

import advisor
import startup as su
import winapi
from cleaner_core import CleanupLog
from ui import dialogs, kit, theme
from ui.base import Page, autowrap, table_card
from ui.theme import S

C = theme.color


class StartupPage(Page):
    title = "Автозагрузка"
    subtitle = "Записи не удаляются: меняется только флаг вкл/выкл — как в Диспетчере задач. Всё обратимо."
    icon = "startup"
    group = "Система"

    def build(self) -> None:
        self.entries: list[su.StartupEntry] = []
        self.load_btn = kit.Button(
            self.actions, "Обновить список", command=self.load, style="secondary", icon="refresh"
        )
        self.load_btn.pack(side="left")
        self.reveal_btn = kit.Button(self.actions, "Показать файл", command=self.reveal, style="ghost", icon="folder")
        self.reveal_btn.pack(side="left", padx=(S(6), 0))
        self.toggle_btn = kit.Button(self.actions, "Выключить", command=self.toggle, style="primary")
        self.toggle_btn.pack(side="left", padx=(S(10), 0))

        card, self.table = table_card(
            self.content,
            [
                ("status", "Статус", 135, "w", False),
                ("verdict", "Совет", 150, "w", False),
                ("source", "Источник", 200, "w", False),
                ("command", "Команда", 160, "w", True),
            ],
            tree_col="Программа",
        )
        card.pack(fill="both", expand=True)
        self.tree = t = self.table.tree
        t.column("#0", width=S(190), stretch=False)
        t.tag_configure("off", foreground=C("faint"))
        t.tag_configure("missing", foreground=C("warn"))
        t.bind("<<TreeviewSelect>>", lambda _e: self._on_select())
        t.bind("<Double-1>", lambda _e: self.toggle())
        self.detail = kit.Label(
            self.content,
            "Выберите запись, чтобы увидеть пояснение.",
            font="small",
            fg="muted",
            anchor="w",
            justify="left",
        )
        self.detail.pack(fill="x", pady=(S(12), 0))
        autowrap(self.detail)

    def on_theme(self) -> None:
        self.tree.tag_configure("off", foreground=C("faint"))
        self.tree.tag_configure("missing", foreground=C("warn"))

    def on_show(self) -> None:
        if not self.entries and not self.app.busy:
            self.load()

    def busy_widgets(self) -> list:
        return [self.load_btn]

    def refresh_state(self) -> None:
        e = self._current()
        ok = e is not None and not self.app.busy and (self.app.is_admin or not e.requires_admin)
        self.toggle_btn.configure(
            state="normal" if ok else "disabled", text="Включить" if e is not None and not e.enabled else "Выключить"
        )
        self.reveal_btn.configure(state="normal" if e is not None else "disabled")

    def load(self) -> None:
        env = self.app.env
        self.app.run_task(
            lambda c, p: su.list_entries(env.appdata, env.programdata, self.app.registry, self.app.path_exists),
            self._show,
            "Читаю автозагрузку…",
        )

    def _show(self, entries: list[su.StartupEntry]) -> None:
        self.entries = entries
        self.app.startup_entries = entries
        self.table.clear()
        for i, e in enumerate(entries):
            verdict, _ = advisor.classify_startup(e.display_name, e.command)
            tags = []
            if not e.enabled:
                tags.append("off")
            if not e.target_exists:
                tags.append("missing")
            src = e.source.label + ("  · админ" if e.requires_admin and not self.app.is_admin else "")
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                text=e.display_name,
                tags=tuple(tags),
                values=(
                    ("Включено" if e.enabled else "Выключено") + ("" if e.target_exists else " · нет файла"),
                    advisor.VERDICT_RU[verdict],
                    src,
                    e.command,
                ),
            )
        self.table.stripe()
        on = sum(1 for e in entries if e.enabled)
        self.app.set_status(f"Автозагрузка: {len(entries)} записей, включено {on}.")
        self.app.notify_data("startup")
        self.refresh_state()

    def _current(self) -> su.StartupEntry | None:
        sel = self.tree.selection()
        return self.entries[int(sel[0])] if sel and sel[0].isdigit() and int(sel[0]) < len(self.entries) else None

    def _on_select(self) -> None:
        e = self._current()
        if e is None:
            return
        _verdict, expl = advisor.classify_startup(e.display_name, e.command)
        need = "\nДля изменения нужны права администратора." if e.requires_admin and not self.app.is_admin else ""
        self.detail.configure(text=f"{e.display_name}: {expl}\nФайл: {e.target or '—'}{need}")
        self.refresh_state()

    def toggle(self) -> None:
        e = self._current()
        if e is None:
            return
        if e.requires_admin and not self.app.is_admin:
            dialogs.info(
                self.app,
                "Нужны права администратора",
                "Эта запись для всех пользователей (HKLM). Перезапустите программу от администратора.",
            )
            return
        new = not e.enabled
        if not dialogs.confirm(
            self.app,
            f"{'Включить' if new else 'Выключить'} автозапуск «{e.display_name}»?",
            "Это обратимо: вернуть можно здесь же или в Диспетчере задач.",
            ok="Включить" if new else "Выключить",
            kind="info",
        ):
            return
        try:
            with CleanupLog(self.app.log_path()) as log:
                su.set_enabled(e, new, self.app.registry, self.app.is_admin, log)
        except (OSError, PermissionError) as exc:
            dialogs.error(self.app, "Не удалось изменить", str(exc))
            return
        idx = self.entries.index(e)
        self._show(self.entries)
        self.tree.selection_set(str(idx))

    def reveal(self) -> None:
        e = self._current()
        if e is not None and not winapi.reveal_in_explorer(e.target):
            dialogs.info(self.app, "Файл не найден или Проводник недоступен", e.target)
