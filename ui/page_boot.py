"""Страница «Загрузка системы»: время старта Windows (Event 100/101–109) и умная автозагрузка."""

from __future__ import annotations

import tkinter as tk

import boot_analyzer as ba
import winapi
from cleaner_core import CleanupLog
from ui import dialogs, kit, theme
from ui.base import Page, autowrap
from ui.theme import S

C = theme.color

REC_TONE = {"keep": "muted", "optional": "warn", "review": "accent"}


class BootPage(Page):
    title = "Загрузка системы"
    subtitle = (
        "Реальное время запуска Windows из журнала Diagnostics-Performance, разбивка по этапам, "
        "история запусков и автозагрузка с рекомендациями — чтобы сразу видеть эффект от отключений."
    )
    icon = "startup"
    group = "Система"

    def build(self) -> None:
        self.data: dict | None = None
        self.loaded = False
        self.rows: list[ba.StartupAdviceRow] = []

        self.refresh_btn = kit.Button(self.actions, "Обновить", command=self.refresh, style="secondary", icon="refresh")
        self.refresh_btn.pack(side="left")

        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)
        body = self.sf.inner

        # --- Карточка 1: Герой-метрика и разбивка этапов ---
        hero = kit.Card(body, pad=22)
        hero.pack(fill="x", pady=(0, S(14)))

        htop = kit.Frame(hero.body)
        htop.pack(fill="x")

        hleft = kit.Frame(htop)
        hleft.pack(side="left", anchor="w")
        kit.Label(hleft, "Последняя загрузка Windows", font="small_strong", fg="muted").pack(anchor="w")
        mrow = kit.Frame(hleft)
        mrow.pack(anchor="w", pady=(S(4), 0))
        self.hero_val = kit.Label(mrow, "—", font="huge")
        self.hero_val.pack(side="left")
        self.hero_pill_box = kit.Frame(mrow)
        self.hero_pill_box.pack(side="left", padx=(S(12), 0), pady=(S(6), 0))

        self.hero_delta = kit.Label(hleft, "Нажмите «Обновить», чтобы прочитать журнал загрузки.", font="small", fg="muted", anchor="w")
        self.hero_delta.pack(anchor="w", pady=(S(6), 0))

        hright = kit.Frame(htop)
        hright.pack(side="right", anchor="ne")
        self.hero_when = kit.Label(hright, "", font="small", fg="muted", anchor="e")
        self.hero_when.pack(anchor="e")

        # Полоса разбивки (BIOS + Ядро + Автозагрузка)
        self.bar_canvas = tk.Canvas(hero.body, height=S(14), bg=C("card"), highlightthickness=0, bd=0)
        self.bar_canvas.pack(fill="x", pady=(S(16), S(8)))
        self.bar_canvas.bind("<Configure>", lambda _e: self._draw_breakdown())

        self.legend_row = kit.Frame(hero.body)
        self.legend_row.pack(fill="x")

        # --- Карточка 2: Автозагрузка с рекомендациями ---
        st_card = kit.Card(body, pad=20)
        st_card.pack(fill="x", pady=(0, S(14)))

        shead = kit.Frame(st_card.body)
        shead.pack(fill="x", pady=(0, S(10)))
        self.st_title = kit.Label(shead, "Автозагрузка и рекомендации", font="h2")
        self.st_title.pack(side="left")
        sbtns = kit.Frame(shead)
        sbtns.pack(side="right")
        self.reveal_btn = kit.Button(sbtns, "Показать файл", command=self.reveal_entry, style="ghost", icon="folder", compact=True)
        self.reveal_btn.pack(side="left")
        self.toggle_btn = kit.Button(sbtns, "Отключить", command=self.toggle_entry, style="primary", compact=True)
        self.toggle_btn.pack(side="left", padx=(S(8), 0))
        self.reveal_btn.configure(state="disabled")
        self.toggle_btn.configure(state="disabled")

        self.st_table = kit.Table(
            st_card.body,
            [
                ("status", "Статус", 110, "w", False),
                ("impact", "Влияние", 95, "w", False),
                ("rec", "Рекомендация", 215, "w", False),
                ("source", "Источник", 190, "w", True),
            ],
            tree_col="Программа",
        )
        self.st_table.tree.configure(height=8)
        self.st_table.tree.column("#0", width=S(180), stretch=False)
        self.st_table.tree.tag_configure("off", foreground=C("faint"))
        self.st_table.tree.bind("<<TreeviewSelect>>", lambda _e: self._on_select_startup())
        self.st_table.tree.bind("<Double-1>", lambda _e: self.toggle_entry())
        self.st_table.pack(fill="x")

        self.st_detail = kit.Label(
            st_card.body,
            "Выберите программу, чтобы увидеть путь и включить/отключить её (синхронно с Диспетчером задач).",
            font="small",
            fg="muted",
            anchor="w",
            justify="left",
        )
        self.st_detail.pack(fill="x", pady=(S(10), 0))
        autowrap(self.st_detail)

        # --- Карточка 3: История загрузок и замедления (Event 100 / 101-109) ---
        hist_card = kit.Card(body, pad=20)
        hist_card.pack(fill="x", pady=(0, S(8)))

        hhead = kit.Frame(hist_card.body)
        hhead.pack(fill="x", pady=(0, S(10)))
        kit.Label(hhead, "Журнал загрузок Windows", font="h2").pack(side="left")
        self.hist_tab = tk.StringVar(value="history")
        self.hist_tab_box = kit.Frame(hhead)
        self.hist_tab_box.pack(side="right")
        self._build_hist_tabs(0, 0)

        self.hist_host = kit.Frame(hist_card.body)
        self.hist_host.pack(fill="x")
        self._render_hist_tab()

    def _build_hist_tabs(self, n_boots: int, n_slow: int) -> None:
        for w in self.hist_tab_box.winfo_children():
            w.destroy()
        kit.Segmented(
            self.hist_tab_box,
            [("history", f"История ({n_boots})"), ("slowdowns", f"Замедления ({n_slow})")],
            self.hist_tab,
            command=self._render_hist_tab,
        ).pack(side="right")

    def busy_widgets(self) -> list:
        return [self.refresh_btn]

    def on_show(self) -> None:
        if not self.loaded and not self.app.busy:
            self.refresh()

    def on_theme(self) -> None:
        self.bar_canvas.configure(bg=C("card"))
        self.st_table.tree.tag_configure("off", foreground=C("faint"))
        self._draw_breakdown()

    def refresh(self) -> None:
        env = self.app.env
        self.app.run_task(
            lambda _c, _p: ba.collect_boot_analysis(
                appdata=env.appdata,
                programdata=env.programdata,
                registry=self.app.registry,
                path_exists=self.app.path_exists,
                runner=getattr(self.app, "ps_runner", None),
            ),
            self._show,
            "Читаю журнал загрузки Windows и автозагрузку…",
        )

    def _show(self, data: dict) -> None:
        self.data = data
        self.loaded = True
        boots: list[ba.BootRecord] = data.get("boots") or []
        slowdowns: list[ba.BootSlowdown] = data.get("slowdowns") or []
        self.rows = data.get("startup_rows") or []

        for w in self.hero_pill_box.winfo_children():
            w.destroy()

        if boots:
            latest = boots[0]
            rating, tone = ba.rate_boot_time(latest.total_sec)
            self.hero_val.configure(text=ba.format_seconds(latest.total_sec))
            kit.Pill(self.hero_pill_box, rating, tone=tone).pack(side="left")
            delta_txt, delta_tone = ba.boot_delta_text(boots)
            if delta_txt:
                self.hero_delta.configure(text=delta_txt, fg=C(delta_tone))
            else:
                self.hero_delta.configure(text="После следующей перезагрузки здесь появится сравнение времени.", fg=C("muted"))
            self.hero_when.configure(text=f"Запуск: {latest.time}" if latest.time else "")
        else:
            bios_ms = data.get("bios_ms")
            if bios_ms:
                self.hero_val.configure(text=ba.format_ms(bios_ms))
                kit.Pill(self.hero_pill_box, "BIOS POST", tone="accent").pack(side="left")
                note = "Журнал Diagnostics-Performance (Event 100) пуст — полное время появится после обычной перезагрузки Windows."
            else:
                self.hero_val.configure(text="—")
                kit.Pill(self.hero_pill_box, "Нет событий 100", tone="muted").pack(side="left")
                note = data.get("error") or "События Event 100 не найдены."
            self.hero_delta.configure(text=note, fg=C("muted"))
            self.hero_when.configure(text=f"Последний запуск ОС: {data['last_boot']}" if data.get("last_boot") else "")

        self._draw_breakdown()
        self._render_startup_table()
        self._build_hist_tabs(len(boots), len(slowdowns))
        self._render_hist_tab()

        on = sum(1 for r in self.rows if r.entry.enabled)
        boot_txt = ba.format_seconds(boots[0].total_sec) if boots else "нет данных"
        self.app.set_status(f"Загрузка системы: {boot_txt}, в автозагрузке включено {on} из {len(self.rows)}.")

    def _draw_breakdown(self) -> None:
        c = self.bar_canvas
        c.delete("all")
        for w in self.legend_row.winfo_children():
            w.destroy()
        data = self.data or {}
        boots: list[ba.BootRecord] = data.get("boots") or []
        bios_ms = data.get("bios_ms") or 0
        main_ms = boots[0].main_ms if boots else 0
        post_ms = boots[0].post_ms if boots else 0
        total = bios_ms + main_ms + post_ms

        w = max(200, c.winfo_width())
        h = max(10, c.winfo_height())
        if total <= 0:
            c.create_rectangle(0, 2, w, h - 2, fill=C("track"), outline="")
            kit.Label(self.legend_row, "Этапы загрузки появятся при наличии данных Event 100.", font="small", fg="muted").pack(side="left")
            return

        segs = [
            ("BIOS POST", bios_ms, "#9b7bff"),
            ("Ядро Windows", main_ms, C("accent")),
            ("Автозагрузка и рабочий стол", post_ms, C("teal")),
        ]
        x = 0.0
        for _lbl, val, col in segs:
            if val <= 0:
                continue
            seg_w = max(4.0, w * (val / total))
            c.create_rectangle(x, 2, min(w, x + seg_w), h - 2, fill=col, outline="")
            x += seg_w + 2

        for lbl, val, col in segs:
            if val <= 0:
                continue
            item = kit.Frame(self.legend_row)
            item.pack(side="left", padx=(0, S(18)))
            dot = tk.Canvas(item, width=S(10), height=S(10), bg=C("card"), highlightthickness=0, bd=0)
            dot.create_oval(1, 1, S(9), S(9), fill=col, outline="")
            dot.pack(side="left", padx=(0, S(6)))
            kit.Label(item, f"{lbl}: {ba.format_ms(val)}", font="small", fg="muted").pack(side="left")

    def _render_startup_table(self) -> None:
        self.st_table.clear()
        on = sum(1 for r in self.rows if r.entry.enabled)
        self.st_title.configure(text=f"Автозагрузка и рекомендации (включено {on} из {len(self.rows)})")
        for i, row in enumerate(self.rows):
            e = row.entry
            tags = []
            if not e.enabled:
                tags.append("off")
            else:
                tags.append(REC_TONE.get(row.recommendation, "muted"))
            impact = f"+{ba.format_ms(row.slowdown_ms)}" if row.slowdown_ms else "—"
            src = e.source.label + (" · админ" if e.requires_admin and not self.app.is_admin else "")
            self.st_table.tree.insert(
                "",
                "end",
                iid=str(i),
                text=e.display_name,
                tags=tuple(tags),
                values=("Включено" if e.enabled else "Выключено", impact, row.recommendation_label, src),
            )
        self.st_table.stripe()
        self._on_select_startup()

    def _current_row(self) -> ba.StartupAdviceRow | None:
        sel = self.st_table.tree.selection()
        if not sel:
            return None
        try:
            return self.rows[int(sel[0])]
        except (ValueError, IndexError):
            return None

    def _on_select_startup(self) -> None:
        row = self._current_row()
        if row is None:
            self.toggle_btn.configure(state="disabled", text="Отключить")
            self.reveal_btn.configure(state="disabled")
            return
        e = row.entry
        can_toggle = not self.app.busy and (self.app.is_admin or not e.requires_admin)
        self.toggle_btn.configure(
            state="normal" if can_toggle else "disabled",
            text="Включить" if not e.enabled else "Отключить",
        )
        self.reveal_btn.configure(state="normal")
        admin_note = " (нужны права администратора)" if e.requires_admin and not self.app.is_admin else ""
        self.st_detail.configure(text=f"{e.display_name}{admin_note}: {e.command}")

    def toggle_entry(self) -> None:
        row = self._current_row()
        if row is None:
            return
        e = row.entry
        if e.requires_admin and not self.app.is_admin:
            dialogs.warn(self, "Нужны права администратора", "Эта запись находится в HKLM — перезапустите PC Cleaner от имени администратора.")
            return
        try:
            new_state = ba.toggle_startup_entry(e, self.app.registry, self.app.is_admin)
        except OSError as exc:
            dialogs.warn(self, "Ошибка", f"Не удалось изменить автозагрузку: {exc}")
            return
        e.enabled = new_state
        CleanupLog(self.app.env.log_dir).event(
            "boot_startup_toggle", f"{e.display_name} -> {'вкл' if new_state else 'выкл'}"
        )
        self._render_startup_table()
        self.app.notify_data("startup")
        self.app.set_status(
            f"Автозагрузка: «{e.display_name}» {'включено' if new_state else 'отключено'} (эффект будет виден после перезагрузки)."
        )

    def reveal_entry(self) -> None:
        row = self._current_row()
        if row and row.entry.target:
            winapi.reveal_in_explorer(row.entry.target)

    def _render_hist_tab(self) -> None:
        for w in self.hist_host.winfo_children():
            w.destroy()
        data = self.data or {}
        tab = self.hist_tab.get()

        if tab == "history":
            boots: list[ba.BootRecord] = data.get("boots") or []
            if not boots:
                kit.Label(
                    self.hist_host,
                    "История запусков (Event 100) пока пуста." if self.loaded else "Данные появятся после загрузки.",
                    font="body",
                    fg="muted",
                    anchor="w",
                ).pack(fill="x", pady=S(8))
                return
            tbl = kit.Table(
                self.hist_host,
                [
                    ("total", "Всего", 100, "w", False),
                    ("main", "Ядро ОС", 110, "w", False),
                    ("post", "Автозагрузка", 120, "w", False),
                    ("rate", "Оценка", 140, "w", True),
                ],
                tree_col="Дата запуска",
            )
            tbl.tree.configure(height=min(8, max(3, len(boots))))
            tbl.tree.column("#0", width=S(170), stretch=False)
            tbl.pack(fill="x")
            for i, b in enumerate(boots):
                rating, tone = ba.rate_boot_time(b.total_sec)
                tbl.tree.insert(
                    "",
                    "end",
                    iid=f"b{i}",
                    text=b.time or "—",
                    tags=(tone,),
                    values=(
                        ba.format_seconds(b.total_sec),
                        ba.format_seconds(b.main_sec),
                        ba.format_seconds(b.post_sec),
                        rating,
                    ),
                )
            tbl.stripe()
        else:
            slowdowns: list[ba.BootSlowdown] = data.get("slowdowns") or []
            if not slowdowns:
                kit.Label(
                    self.hist_host,
                    "Заметных замедлений при старте Windows (Event 101–109) не зафиксировано."
                    if self.loaded
                    else "Данные появятся после загрузки.",
                    font="body",
                    fg="ok" if self.loaded else "muted",
                    anchor="w",
                ).pack(fill="x", pady=S(8))
                return
            tbl = kit.Table(
                self.hist_host,
                [
                    ("kind", "Тип", 130, "w", False),
                    ("delay", "Задержка", 110, "w", False),
                    ("time", "Дата", 150, "w", False),
                    ("file", "Файл", 240, "w", True),
                ],
                tree_col="Компонент",
            )
            tbl.tree.configure(height=min(8, max(3, len(slowdowns))))
            tbl.tree.column("#0", width=S(210), stretch=False)
            tbl.pack(fill="x")
            for i, s in enumerate(slowdowns[:20]):
                tag = "warn" if s.impact_ms >= 1000 else "muted"
                tbl.tree.insert(
                    "",
                    "end",
                    iid=f"s{i}",
                    text=s.name,
                    tags=(tag,),
                    values=(s.kind_label, f"+{ba.format_ms(s.impact_ms)}", s.time or "—", s.file or "—"),
                )
            tbl.stripe()
