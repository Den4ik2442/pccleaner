"""Страница «Драйверы»: проверка в один клик, как в Driver Booster, но только из официальных источников."""

from __future__ import annotations

import contextlib
import os
import re
import time
import tkinter as tk
from tkinter import filedialog

import drivers as dr
import history as hist
from cleaner_core import CleanupLog
from fsutil import format_size
from ui import dialogs, kit, theme
from ui.base import Page, autowrap, table_card
from ui.theme import S

C = theme.color
TONE = {3: "warn", 2: "accent", 1: "muted", 0: "muted"}


def _d(date) -> str:
    return date.strftime("%d.%m.%Y") if date else "дата неизвестна"


def _ver(v: str, date) -> str:
    return f"{v or 'версия неизвестна'} · {_d(date)}"


class UpdateCard(kit.Card):
    """Карточка обновления: флажок, устройство, версии «сейчас → доступно», источник, прогресс."""

    def __init__(self, master, page: DriversPage, up: dr.Update) -> None:
        super().__init__(master, pad=12, radius=14)
        self.page, self.up = page, up
        self.var = tk.BooleanVar(value=True)
        row = self.body
        left = kit.Frame(row, bg="card")
        left.pack(side="left", anchor="n", padx=(0, S(10)))
        self.chk = kit.Check(left, "", self.var, command=page._sel_changed)
        self.chk.pack(side="left", anchor="n", pady=(S(2), 0))
        tk.Label(
            left, bg=C("card"), bd=0, image=kit.icon_image(left, "driver", 26, TONE.get(up.importance, "muted"))
        ).pack(side="left", anchor="n", padx=(S(6), 0))
        right = kit.Frame(row, bg="card")
        right.pack(side="right", anchor="n", padx=(S(10), 0))
        self.btn = kit.Button(right, "Обновить", command=lambda: page.install([up.key]), style="primary", compact=True)
        self.btn.pack(side="top", anchor="e")
        mid = kit.Frame(row, bg="card")
        mid.pack(side="left", fill="x", expand=True)
        head = kit.Frame(mid, bg="card")
        head.pack(fill="x")
        kit.Label(head, up.device or up.title, font="strong", anchor="w").pack(side="left")
        kit.Pill(head, dr.IMPORTANCE_RU[up.importance], TONE.get(up.importance, "muted")).pack(
            side="left", padx=(S(10), 0)
        )
        cls = dr.CLASS_RU.get(up.driver_class.upper(), "")
        if cls:
            kit.Pill(head, cls, "muted").pack(side="left", padx=(S(6), 0))
        vers = kit.Frame(mid, bg="card")
        vers.pack(fill="x", pady=(S(6), 0))
        kit.Label(vers, "Сейчас: " + _ver(up.cur_version, up.cur_date), font="small", fg="muted").pack(side="left")
        kit.Label(vers, "  →  ", font="small_strong", fg="accent").pack(side="left")
        kit.Label(vers, "Доступно: " + _ver(up.new_version, up.new_date), font="small_strong", fg="ok").pack(
            side="left"
        )
        src = f"Источник: {up.source_ru}" + (f" · {format_size(up.size)}" if up.size else "")
        if up.source == "wu":
            src += f" · {up.title}"
        self.src = kit.Label(mid, src, font="small", fg="faint", anchor="w", justify="left")
        self.src.pack(fill="x", pady=(S(3), 0))
        autowrap(self.src)
        if up.note:
            nl = kit.Label(mid, "ℹ " + up.note, font="small", fg="warn", anchor="w", justify="left")
            nl.pack(fill="x", pady=(S(3), 0))
            autowrap(nl)
        self.pline = kit.Frame(mid, bg="card")
        self.bar = kit.ProgressBar(self.pline, width=260, height=6)
        self.bar.pack(side="left", pady=(S(2), 0))
        self.state_lbl = kit.Label(self.pline, "", font="small", fg="muted", anchor="w")
        self.state_lbl.pack(side="left", padx=(S(10), 0))

    def show_state(self, stage: str, text: str, frac: float | None = None, tone: str = "muted") -> None:
        self.page.card_states[self.up.key] = (stage, text, frac, tone)
        if not self.pline.winfo_manager():
            self.pline.pack(fill="x", pady=(S(8), 0))
        if stage in ("ok", "fail", "skip"):
            self.bar.set(1.0 if stage == "ok" else 0.0)
        elif frac is None:
            self.bar.start()
        else:
            self.bar.set(frac)
        self.state_lbl.configure(text=text, fg=C(tone))
        done = stage in ("ok",)
        self.btn.configure(state="disabled" if done or self.page.app.busy else "normal")
        if done:
            self.var.set(False)

    def refresh(self, busy: bool, done: bool) -> None:
        self.btn.configure(state="disabled" if busy or done else "normal")


class DriversPage(Page):
    title = "Драйверы"
    subtitle = (
        "Проверка драйверов в один клик. Обновления — только из официальных источников: Windows Update "
        "и сайт NVIDIA. Перед установкой создаётся точка восстановления, ничего не ставится без вашего согласия."
    )
    icon = "driver"
    group = "Система"

    def build(self) -> None:
        self.result: dr.ScanResult | None = None
        self.cards: dict[str, UpdateCard] = {}
        self.card_states: dict[str, tuple] = {}
        self.done_keys: set[str] = set()
        self.shown_drivers: list[dr.Driver] = []
        self.shown_problems: list[dr.ProblemDevice] = []
        self._scan_state: tuple[float | None, str, str] = (None, "", "")
        self._status_path = ""
        self._status_off = 0
        self._job_title = ""
        self._tick_job: str | None = None
        self.ask_folder = lambda: filedialog.askdirectory(parent=self, title="Куда сохранить копию драйверов")

        self.backup_btn = kit.Button(self.actions, "Резервная копия", command=self.backup, style="ghost", icon="folder")
        self.backup_btn.pack(side="left")
        self.rescan_btn = kit.Button(
            self.actions, "Сканировать снова", command=self.scan, style="secondary", icon="refresh"
        )  # noqa: E501

        # --- экран до проверки: большая круглая кнопка
        self.hero = kit.Frame(self.content, bg="bg")
        self.hero.pack(fill="both", expand=True)
        holder = kit.Frame(self.hero, bg="bg")
        holder.place(relx=0.5, rely=0.42, anchor="center")
        self.dial = kit.ScanDial(holder, size=220, command=self.scan)
        self.dial.set_idle("Сканировать", "драйверы и устройства")
        self.dial.pack()
        self.hero_lbl = kit.Label(
            holder,
            "Проверим установленные драйверы, найдём устройства с ошибками и поищем обновления.",
            font="body",
            fg="text",
            justify="center",
        )
        self.hero_lbl.pack(pady=(S(18), 0))
        self.hero_sub = kit.Label(
            holder,
            "Источники: Windows Update · NVIDIA (официальный сайт) · для Intel и AMD — их официальные утилиты.\n"
            "Сканирование ничего не скачивает и не меняет.",
            font="small",
            fg="muted",
            justify="center",
        )
        self.hero_sub.pack(pady=(S(6), 0))
        kit.Label(holder, "Den4ik2442", font="small_strong", fg="faint").pack(pady=(S(10), 0))

        # --- результаты
        self.results = kit.Frame(self.content, bg="bg")
        sc = kit.Card(self.results, pad=14, radius=16)
        sc.pack(fill="x", pady=(0, S(12)))
        srow = sc.body
        self.sum_icon = tk.Label(srow, bg=C("card"), bd=0)
        self.sum_icon.pack(side="left", padx=(0, S(14)))
        self.update_all_btn = kit.Button(srow, "Обновить всё", command=self.install_all, style="primary", icon="check")  # noqa: E501
        self.update_all_btn.pack(side="right")
        stext = kit.Frame(srow, bg="card")
        stext.pack(side="left", fill="x", expand=True)
        self.sum_title = kit.Label(stext, "", font="h2", anchor="w")
        self.sum_title.pack(fill="x")
        self.sum_sub = kit.Label(stext, "", font="small", fg="muted", anchor="w", justify="left")
        self.sum_sub.pack(fill="x", pady=(S(4), 0))
        autowrap(self.sum_sub)

        tabs = kit.Frame(self.results, bg="bg")
        tabs.pack(fill="x", pady=(0, S(12)))
        self.view = tk.StringVar(value="outdated")
        self.tabs = kit.Segmented(tabs, self._tab_values(), self.view, command=self._show_view, pad=14)
        self.tabs.pack(side="left")

        self.body = kit.Frame(self.results, bg="bg")
        self.body.pack(fill="both", expand=True)
        # устаревшие — карточки
        self.out_view = kit.ScrollFrame(self.body, bg="bg")
        # актуальные — таблица
        self.cur_view = kit.Frame(self.body, bg="bg")
        cbar = kit.Frame(self.cur_view, bg="bg")
        cbar.pack(fill="x", pady=(0, S(10)))
        self.flt = tk.StringVar(value="all")
        self.flt_seg = kit.Segmented(
            cbar, [("all", "Все"), ("old", "Старые (>3 лет)"), ("unsigned", "Без подписи")], self.flt,
            command=self.fill_current, pad=10,
        )  # fmt: skip
        self.query = tk.StringVar()
        self.search = kit.Field(cbar, self.query, width=16, placeholder="Поиск устройства")
        self.query.trace_add("write", lambda *_a: self.fill_current())
        self.flt_seg.pack(side="left")
        sic = tk.Label(cbar, bg=C("bg"), bd=0, image=kit.icon_image(cbar, "search", 18, "muted"))
        sic.pack(side="left", padx=(S(14), S(8)))
        self.search.pack(side="left", fill="x", expand=True)
        card, self.cur_table = table_card(
            self.cur_view,
            [
                ("cls", "Класс", 150, "w", False),
                ("prov", "Поставщик", 130, "w", True),
                ("ver", "Версия", 125, "w", False),
                ("date", "Дата", 90, "center", False),
                ("sig", "Подпись", 75, "center", False),
            ],
            tree_col="Устройство",
        )
        card.pack(fill="both", expand=True)
        self.cur_tree = self.cur_table.tree
        self.cur_tree.column("#0", width=S(280), stretch=True)
        self.cur_tree.tag_configure("old", foreground=C("warn"))
        self.cur_tree.tag_configure("unsigned", foreground=C("danger"))
        self.cur_tree.bind("<<TreeviewSelect>>", lambda _e: self._cur_selected())
        self.cur_tree.bind("<Double-1>", lambda _e: self.open_device())
        # проблемы — таблица
        self.prob_view = kit.Frame(self.body, bg="bg")
        card, self.prob_table = table_card(
            self.prob_view,
            [("code", "Код", 60, "center", False), ("desc", "Что случилось", 380, "w", True)],
            tree_col="Устройство",
        )
        card.pack(fill="both", expand=True)
        self.prob_tree = self.prob_table.tree
        self.prob_tree.column("#0", width=S(300), stretch=True)
        self.prob_tree.tag_configure("info", foreground=C("muted"))
        self.prob_tree.tag_configure("bad", foreground=C("danger"))
        self.prob_tree.bind("<<TreeviewSelect>>", lambda _e: self._prob_selected())
        self.prob_tree.bind("<Double-1>", lambda _e: self.open_device())
        # резервные копии и восстановление
        self.bak_view = kit.ScrollFrame(self.body, bg="bg")

        self.bottom = kit.Frame(self.results, bg="bg")
        self.bottom.pack(fill="x", pady=(S(10), 0))
        self.hw_btn = kit.Button(
            self.bottom, "Найти по Hardware ID", command=self.search_hwid, style="ghost", icon="search", compact=True
        )  # noqa: E501
        self.hw_btn.pack(side="right")
        self.dev_btn = kit.Button(
            self.bottom, "Свойства устройства", command=self.open_device, style="secondary", compact=True
        )  # noqa: E501
        self.dev_btn.pack(side="right", padx=(0, S(8)))
        self.detail = kit.Label(self.bottom, "", font="small", fg="muted", anchor="w", justify="left")
        self.detail.pack(side="left", fill="x", expand=True)
        autowrap(self.detail)

    # ------------------------------------------------------------ общее
    def _tab_values(self) -> list[tuple[str, str]]:
        r = self.result
        n_out = len(self._updates()) if r else 0
        n_cur = len(r.up_to_date()) if r else 0
        n_prob = len([p for p in r.inventory.problems if not p.is_info]) if r else 0
        return [
            ("outdated", f"Устаревшие ({n_out})"),
            ("current", f"Актуальные ({n_cur})"),
            ("problems", f"Проблемы ({n_prob})"),
            ("backup", "Резервные копии и восстановление"),
        ]

    def _updates(self) -> list[dr.Update]:
        return self.result.updates if self.result else []

    def busy_widgets(self) -> list:
        return [self.backup_btn, self.rescan_btn]

    def refresh_state(self) -> None:
        busy = self.app.busy
        self.dial.set_enabled(not busy)
        pending = [u for u in self._updates() if u.key not in self.done_keys]
        sel = self._selected_keys()
        self.update_all_btn.configure(state="disabled" if busy or not sel else "normal")
        label = f"Обновить выбранные ({len(sel)})" if 0 < len(sel) < len(pending) else f"Обновить всё ({len(sel)})"
        if self.update_all_btn._text != label:
            self.update_all_btn.configure(text=label)
        for k, card in self.cards.items():
            card.refresh(busy, k in self.done_keys)
        v = self.view.get()
        has_dev = (v == "current" and self._cur_item() is not None) or (
            v == "problems" and self._prob_item() is not None
        )
        self.dev_btn.configure(state="normal" if has_dev and not busy else "disabled")
        self.hw_btn.configure(state="normal" if has_dev and self._hwid() else "disabled")

    def on_theme(self) -> None:
        self.cur_tree.tag_configure("old", foreground=C("warn"))
        self.cur_tree.tag_configure("unsigned", foreground=C("danger"))
        self.prob_tree.tag_configure("info", foreground=C("muted"))
        self.prob_tree.tag_configure("bad", foreground=C("danger"))
        if self.result:
            self._render_result()

    def _log(self, line: str) -> None:
        with CleanupLog(self.app.log_path()) as log:
            log.write(line)

    # ------------------------------------------------------------ сканирование
    def scan(self) -> None:
        if self.app.busy:
            return
        be = self.app.driver_backend
        self._show_hero()
        self.dial.set_busy("0%", "Читаю установленные драйверы…", 0.0)

        def step(frac, text, progress):
            self._scan_state = (frac, f"{round(frac * 100)}%", text)
            progress(int(frac * 100), 100, text)

        def work(cancel, progress):
            t0 = time.monotonic()
            step(0.05, "Читаю установленные драйверы…", progress)
            inv = be.inventory()
            if cancel.is_set():
                return None
            step(0.35, "Ищу обновления в Windows Update… (до пары минут)", progress)
            self._scan_state = (None, "35%", "Ищу обновления в Windows Update…")
            wu, wu_err = be.wu_search(inv.drivers) if not inv.error else ([], "")
            if cancel.is_set():
                return None
            step(0.8, "Сверяюсь с официальным сайтом NVIDIA…", progress)
            nv, nv_note, nv_err = be.nvidia(inv.drivers) if not inv.error else ([], "", "")
            step(1.0, "Готово", progress)
            return dr.ScanResult(
                inventory=inv,
                updates=dr.merge_updates(wu, nv),
                vendor_tools=dr.vendor_tools(inv.drivers),
                wu_error=wu_err,
                nvidia_note=nv_note,
                nvidia_error=nv_err,
                seconds=time.monotonic() - t0,
            )

        if self.app.run_task(work, self._scanned, "Проверяю драйверы…"):
            self._dial_tick()

    def _dial_tick(self) -> None:
        if not self.winfo_exists() or not self.app.busy or not self.dial.busy:
            return
        frac, text, sub = self._scan_state
        if text:
            self.dial.set_busy(text, sub, frac)
        self.after(120, self._dial_tick)

    def _scanned(self, res: dr.ScanResult | None) -> None:
        self._scan_state = (None, "", "")
        if res is None:
            self.dial.set_idle("Сканировать", "проверка прервана")
            return
        if res.inventory.error:
            self.dial.set_idle("Сканировать", "не удалось")
            dialogs.error(self.app, "Не удалось прочитать драйверы", res.inventory.error)
            return
        self.result = res
        self.done_keys.clear()
        self.card_states.clear()
        self._log(
            f"DRIVERS\tscan\t0\tдрайверов {len(res.inventory.drivers)}, проблем {len(res.inventory.problems)}, "
            f"обновлений {len(res.updates)}\t{res.wu_error or ''}"
        )
        self.app.set_status(
            f"Проверено драйверов: {len(res.inventory.drivers)} за {res.seconds:.0f} с. Найдено обновлений: {len(res.updates)}."  # noqa: E501
        )
        self._render_result()
        self.view.set(
            "outdated" if res.updates or res.vendor_tools else "problems" if self._real_problems() else "current"
        )  # noqa: E501
        self._show_view()

    def _real_problems(self) -> list[dr.ProblemDevice]:
        return [p for p in self.result.inventory.problems if not p.is_info] if self.result else []

    def _show_hero(self) -> None:
        if self.results.winfo_manager():
            self.results.pack_forget()
        if not self.hero.winfo_manager():
            self.hero.pack(fill="both", expand=True)

    def _show_results(self) -> None:
        if self.hero.winfo_manager():
            self.hero.pack_forget()
        if not self.results.winfo_manager():
            self.results.pack(fill="both", expand=True)
        if not self.rescan_btn.winfo_manager():
            self.rescan_btn.pack(side="left", padx=(S(8), 0))

    # ------------------------------------------------------------ отрисовка
    def _render_result(self) -> None:
        r = self.result
        if r is None:
            return
        self._show_results()
        ups = self._updates()
        pending = [u for u in ups if u.key not in self.done_keys]
        probs = self._real_problems()
        if pending:
            n = len(pending)
            self.sum_title.configure(
                text=f"Найдено {n} {_plural(n, 'устаревший драйвер', 'устаревших драйвера', 'устаревших драйверов')}"
            )  # noqa: E501
            self.sum_icon.configure(image=kit.icon_image(self.sum_icon, "warn", 40, "warn"))
        elif ups:
            self.sum_title.configure(text="Все найденные обновления установлены")
            self.sum_icon.configure(image=kit.icon_image(self.sum_icon, "check", 40, "ok"))
        else:
            self.sum_title.configure(text="Обновлений драйверов не найдено")
            self.sum_icon.configure(image=kit.icon_image(self.sum_icon, "shield", 40, "ok"))
        prot = {
            "on": "защита системы включена",
            "off": "⚠ защита системы выключена",
            "unknown": "защита системы: нет данных",
        }  # noqa: E501
        parts = [
            f"Проверено драйверов: {len(r.inventory.drivers)}",
            f"проблемных устройств: {len(probs)}",
            prot[r.inventory.protection],
        ]
        if r.wu_error:
            parts.append(f"Windows Update: {r.wu_error}")
        if r.nvidia_error:
            parts.append(f"NVIDIA: {r.nvidia_error}")
        self.sum_sub.configure(text=" · ".join(parts))
        self.tabs.set_values(self._tab_values())
        self._fill_outdated()
        self.fill_current()
        self._fill_problems()
        self._fill_backup()
        self.refresh_state()

    def _show_view(self) -> None:
        v = self.view.get()
        for w in (self.out_view, self.cur_view, self.prob_view, self.bak_view):
            if w.winfo_manager():
                w.pack_forget()
        {"outdated": self.out_view, "current": self.cur_view, "problems": self.prob_view, "backup": self.bak_view}[
            v
        ].pack(fill="both", expand=True)
        show_bottom = v in ("current", "problems")
        for w in (self.dev_btn, self.hw_btn):
            if show_bottom and not w.winfo_manager():
                w.pack(side="right", padx=(0, S(8)) if w is self.dev_btn else 0, before=self.detail)
            elif not show_bottom and w.winfo_manager():
                w.pack_forget()
        texts = {
            "outdated": "Отметьте нужные драйверы и нажмите «Обновить всё» — или «Обновить» на карточке. "
            "Перед установкой будет создана точка восстановления, Windows спросит разрешение (UAC).",
            "current": "Для этих драйверов официальные источники обновлений не предложили. Двойной клик — свойства "
            "устройства (там же «Откатить драйвер»).",
            "problems": "Устройства, о которых Windows сообщает ошибку. Выберите строку, чтобы увидеть совет.",
            "backup": "Копия драйверов делается системной утилитой pnputil, восстановление — тоже ею или через точку "
            "восстановления Windows.",
        }
        self.detail.configure(text=texts[v])
        self.refresh_state()

    def _fill_outdated(self) -> None:
        inner = self.out_view.inner
        for w in inner.winfo_children():
            w.destroy()
        self.cards.clear()
        r = self.result
        ups = self._updates()
        for u in ups:
            card = UpdateCard(inner, self, u)
            card.pack(fill="x", pady=(0, S(10)))
            self.cards[u.key] = card
            st = self.card_states.get(u.key)
            if st is not None:
                stage, text, frac, tone = st
                card.show_state(stage, text, 1.0 if stage == "ok" else frac if stage in ("wait",) else 0.0, tone)
            elif u.key in self.done_keys:
                card.show_state("ok", "Установлено", tone="ok")
        if not ups:
            c = kit.Card(inner, pad=16, radius=14)
            c.pack(fill="x", pady=(0, S(10)))
            kit.Label(c.body, "Официальные источники не нашли обновлений драйверов", font="strong", anchor="w").pack(
                fill="x"
            )  # noqa: E501
            txt = (
                "Windows Update не предлагает новых драйверов для этого компьютера"
                + (f" ({r.wu_error})" if r and r.wu_error else "")
                + ". Это нормально: Windows ставит только проверенные версии. Если какое-то устройство работает "
                "плохо, откройте его на вкладке «Актуальные» или «Проблемы» и нажмите «Найти по Hardware ID» — "
                "откроется официальный каталог Microsoft; или скачайте драйвер с сайта производителя."
            )
            lbl = kit.Label(c.body, txt, font="small", fg="muted", anchor="w", justify="left")
            lbl.pack(fill="x", pady=(S(6), 0))
            autowrap(lbl)
        if r and r.nvidia_note:
            self._info_card(inner, "NVIDIA", r.nvidia_note, None)
        for vt in r.vendor_tools if r else []:
            self._info_card(
                inner,
                f"{vt.vendor.upper()}: {vt.title}",
                vt.note + "\nУстройства: " + ", ".join(vt.devices),
                ("Открыть официальную страницу", vt.url),
            )

    def _info_card(self, parent, title: str, text: str, link) -> None:
        c = kit.Card(parent, role="card2", pad=12, radius=14, border=False)
        c.pack(fill="x", pady=(0, S(10)))
        row = c.body
        tk.Label(row, bg=C("card2"), bd=0, image=kit.icon_image(row, "info", 24, "accent")).pack(
            side="left", anchor="n", padx=(0, S(10))
        )
        if link:
            kit.Button(row, link[0], command=lambda u=link[1]: self.open_url(u), style="secondary", compact=True).pack(
                side="right", anchor="n"
            )
        col = kit.Frame(row, bg="card2")
        col.pack(side="left", fill="x", expand=True)
        kit.Label(col, title, font="strong", anchor="w").pack(fill="x")
        lbl = kit.Label(col, text, font="small", fg="muted", anchor="w", justify="left")
        lbl.pack(fill="x", pady=(S(3), 0))
        autowrap(lbl)

    def fill_current(self) -> None:
        if not self.result:
            return
        t = self.cur_tree
        self.cur_table.clear()
        items = dr.filter_drivers(self.result.up_to_date(), self.query.get(), self.flt.get())
        self.shown_drivers = items
        for i, d in enumerate(items):
            tags = ("unsigned",) if d.signed is False else ("old",) if d.is_old() else ()
            t.insert(
                "",
                "end",
                iid=str(i),
                text="  " + d.device,
                image=kit.icon_image(t, "driver", 18, TONE.get(d.importance, "faint") if d.importance else "faint"),
                tags=tags,
                values=(
                    d.class_ru,
                    d.provider or d.manufacturer or "—",
                    d.version or "—",
                    _d(d.date) if d.date else "—",
                    "да" if d.signed else "нет" if d.signed is False else "—",
                ),
            )
        self.cur_table.stripe()
        if self.view.get() == "current" and not items:
            self.detail.configure(text="По этому фильтру ничего нет.")
        self.refresh_state()

    def _fill_problems(self) -> None:
        t = self.prob_tree
        self.prob_table.clear()
        items = self.result.inventory.problems if self.result else []
        self.shown_problems = items
        for i, p in enumerate(items):
            t.insert(
                "",
                "end",
                iid=str(i),
                text="  " + p.name,
                image=kit.icon_image(t, "info" if p.is_info else "warn", 18, "muted" if p.is_info else "danger"),
                tags=("info",) if p.is_info else ("bad",),
                values=(p.code, p.description),
            )
        if not items:
            t.insert("", "end", iid="none", text="  Устройств с ошибками нет — всё работает", values=("", ""))
        self.prob_table.stripe()

    def _fill_backup(self) -> None:
        inner = self.bak_view.inner
        for w in inner.winfo_children():
            w.destroy()
        prot = self.result.inventory.protection if self.result else "unknown"

        def block(title, text, buttons):
            c = kit.Card(inner, pad=14, radius=14)
            c.pack(fill="x", pady=(0, S(10)))
            kit.Label(c.body, title, font="strong", anchor="w").pack(fill="x")
            lbl = kit.Label(c.body, text, font="small", fg="muted", anchor="w", justify="left")
            lbl.pack(fill="x", pady=(S(4), S(8)))
            autowrap(lbl)
            row = kit.Frame(c.body, bg="card")
            row.pack(fill="x")
            for i, (label, cmd, style) in enumerate(buttons):
                kit.Button(row, label, command=cmd, style=style, compact=True).pack(
                    side="left", padx=(0 if i == 0 else S(8), 0)
                )  # noqa: E501
            return c

        block(
            "Резервная копия драйверов",
            "Сохраняет все сторонние драйверы (oem*.inf) в выбранную папку системной утилитой pnputil "
            "(/export-driver). Нужны права администратора. Из копии драйверы можно вернуть "
            "после переустановки Windows.",
            [("Создать копию…", self.backup, "primary")],
        )
        baks = dr.load_backups(self.app.env.log_dir)
        if baks:
            c = kit.Card(inner, pad=14, radius=14)
            c.pack(fill="x", pady=(0, S(10)))
            kit.Label(c.body, "Сделанные копии", font="strong", anchor="w").pack(fill="x", pady=(0, S(6)))
            for b in baks[:8]:
                row = kit.Frame(c.body, bg="card")
                row.pack(fill="x", pady=(S(3), 0))
                when = time.strftime("%d.%m.%Y %H:%M", time.localtime(b.get("ts") or 0))
                kit.Button(
                    row, "Восстановить", command=lambda p=b["path"]: self.restore_backup(p), style="ghost", compact=True
                ).pack(side="right")  # noqa: E501
                kit.Label(
                    row, f"{when} · драйверов: {b.get('count', 0)} · {b['path']}", font="small", fg="muted", anchor="w"
                ).pack(side="left", fill="x", expand=True)  # noqa: E501
        ptxt = {
            "on": "Защита системы включена: перед каждой установкой PC Cleaner создаёт точку восстановления "
            "(Windows делает не больше одной точки в сутки — тогда используется последняя).",
            "off": "⚠ Защита системы выключена — точку восстановления создать нельзя. Включите её в настройках "
            "(диск C: → «Настроить» → «Включить защиту системы»), иначе перед установкой будет предупреждение.",
            "unknown": "Не удалось узнать, включена ли защита системы. Перед установкой PC Cleaner попробует "
            "создать точку и предупредит, если не получится.",
        }[prot]
        block(
            "Точка восстановления",
            ptxt,
            [
                ("Создать точку сейчас", self.create_restore_point, "secondary"),
                ("Восстановление системы", lambda: self._tool("rstrui"), "ghost"),
                ("Настройки защиты", lambda: self._tool("protection"), "ghost"),
            ],
        )
        block(
            "Откат драйвера",
            "Если после обновления устройство стало работать хуже: откройте его свойства → вкладка «Драйвер» → "
            "«Откатить». PC Cleaner сам ничего не удаляет. Выберите устройство на вкладке «Актуальные» и нажмите "
            "«Свойства устройства».",
            [],
        )

    # ------------------------------------------------------------ выбор
    def _selected_keys(self) -> list[str]:
        return [k for k, c in self.cards.items() if c.var.get() and k not in self.done_keys]

    def _sel_changed(self) -> None:
        self.refresh_state()

    def _cur_item(self) -> dr.Driver | None:
        sel = self.cur_tree.selection()
        if sel and sel[0].isdigit() and int(sel[0]) < len(self.shown_drivers):
            return self.shown_drivers[int(sel[0])]
        return None

    def _prob_item(self) -> dr.ProblemDevice | None:
        sel = self.prob_tree.selection()
        if sel and sel[0].isdigit() and int(sel[0]) < len(self.shown_problems):
            return self.shown_problems[int(sel[0])]
        return None

    def _current_device(self):
        return self._cur_item() if self.view.get() == "current" else self._prob_item()

    def _hwid(self) -> str:
        d = self._current_device()
        return d.hardware_ids[0] if d is not None and d.hardware_ids else ""

    def _cur_selected(self) -> None:
        d = self._cur_item()
        if d is None:
            return
        lines = [f"{d.device} — {d.class_ru}; поставщик: {d.provider or '—'}; INF: {d.inf or '—'}"]
        if d.is_inbox:
            lines.append("Встроенный драйвер Windows: обновляется вместе с Windows.")
        elif d.is_old():
            lines.append(f"Драйверу больше {dr.OLD_YEARS} лет. Если устройство работает нормально — можно не трогать.")
        if d.signed is False:
            lines.append("⚠ Драйвер без цифровой подписи.")
        if d.hardware_ids:
            lines.append(f"Hardware ID: {d.hardware_ids[0]}")
        self.detail.configure(text="\n".join(lines))
        self.refresh_state()

    def _prob_selected(self) -> None:
        p = self._prob_item()
        if p is None:
            return
        lines = [f"{p.name}: код {p.code} — {p.description}.", p.advice]
        if p.hardware_ids:
            lines.append(f"Hardware ID: {p.hardware_ids[0]}")
        self.detail.configure(text="\n".join(lines))
        self.refresh_state()

    # ------------------------------------------------------------ действия без прав
    def open_device(self) -> None:
        d = self._current_device()
        if d is not None and not self.app.driver_backend.open_device(d.device_id):
            dialogs.info(
                self.app, "Не удалось открыть", "Откройте диспетчер устройств вручную (Win+X → «Диспетчер устройств»)."
            )  # noqa: E501

    def search_hwid(self) -> None:
        hw = self._hwid()
        if hw:
            self.open_url(dr.catalog_url(hw))

    def open_url(self, url: str) -> None:
        if not self.app.driver_backend.open_url(url):
            dialogs.info(self.app, "Ссылка не открылась", url)

    def _tool(self, name: str) -> None:
        if not self.app.driver_backend.open_tool(name):
            dialogs.info(self.app, "Не удалось открыть", "Это окно Windows доступно только в Windows.")

    # ------------------------------------------------------------ установка
    def install_all(self) -> None:
        self.install(self._selected_keys())

    def install(self, keys: list[str], skip_restore: bool | None = None) -> None:
        if self.app.busy or not self.result:
            return
        ups = [u for u in self._updates() if u.key in keys and u.key not in self.done_keys]
        if not ups:
            return
        prot = self.result.inventory.protection
        if skip_restore is None:
            names = "\n".join(f"• {u.device} → {u.new_version or u.title} ({u.source_ru})" for u in ups[:10])
            if len(ups) > 10:
                names += f"\n…и ещё {len(ups) - 10}"
            body = (
                f"{names}\n\nСначала будет создана точка восстановления. Windows спросит разрешение (UAC). "
                "Во время установки видеодрайвера экран может мигнуть. Может понадобиться перезагрузка."
            )
            if any(u.source == "nvidia" for u in ups):
                body += (
                    "\nДрайвер NVIDIA скачивается только с nvidia.com; перед запуском проверяется цифровая подпись "
                    "NVIDIA Corporation."
                )
            if not dialogs.confirm(self.app, f"Обновить драйверы ({len(ups)})?", body, ok="Обновить"):
                return
            skip_restore = False
            if prot == "off":
                if not dialogs.confirm(
                    self.app,
                    "Защита системы выключена",
                    "Точку восстановления создать не получится, поэтому откатить систему целиком будет нельзя "
                    "(откат отдельного драйвера в свойствах устройства останется).\n\nУстановить без точки "
                    "восстановления?",
                    ok="Установить без точки",
                    danger=True,
                ):
                    return
                skip_restore = True
        self._run_install(ups, bool(skip_restore))

    def _run_install(self, ups: list[dr.Update], skip_restore: bool) -> None:
        be = self.app.driver_backend
        log_dir = self.app.env.log_dir
        for u in ups:
            self.cards[u.key].show_state("wait", "В очереди…", 0.0)
        self._log("DRIVERS\tinstall-start\t0\t" + "; ".join(u.key for u in ups))
        self._card_q: list[tuple[str, str, str, float | None, str]] = []

        def card(key, stage, text, frac=None, tone="muted"):
            self._card_q.append((key, stage, text, frac, tone))

        def work(cancel, progress):
            vendor: list[dr.VendorItem] = []
            failed: dict[str, str] = {}
            for u in [x for x in ups if x.source == "nvidia"]:
                fname = os.path.basename(u.url.split("?")[0]) or "nvidia-driver.exe"
                if not re.fullmatch(r"[\w.\-]+\.exe", fname):
                    failed[u.key] = "неожиданное имя файла"
                    continue
                dest = os.path.join(dr.downloads_dir(log_dir), fname)
                try:
                    card(u.key, "download", "Скачиваю с nvidia.com…", 0.0)

                    def prog(done, total, key=u.key):
                        frac = done / total if total else None
                        txt = f"Скачиваю с nvidia.com… {format_size(done)}" + (
                            f" из {format_size(total)}" if total else ""
                        )  # noqa: E501
                        card(key, "download", txt, frac)

                    be.download(u, dest, prog, cancel)
                    card(u.key, "verify", "Проверяю цифровую подпись…")
                    ok, who = be.verify(dest, u.publisher_re)
                    if not ok:
                        failed[u.key] = f"подпись не прошла проверку: {who}"
                        with contextlib.suppress(OSError):
                            os.remove(dest)
                        continue
                    vendor.append(dr.VendorItem(u.key, dest, dr.sha256_file(dest), u.publisher_re))
                    card(u.key, "wait", "Подпись NVIDIA подтверждена, жду установки…", 1.0, "ok")
                except Exception as exc:
                    failed[u.key] = str(exc)
            for k, why in failed.items():
                card(k, "fail", "Не установлено: " + why, tone="danger")
            job = dr.Job(wu=[u.update_id for u in ups if u.source == "wu"], vendor=vendor, skip_restore=skip_restore)
            if not job.wu and not job.vendor:
                return {"failed": failed, "events": [], "code": None, "err": "нечего устанавливать"}
            progress(0, 0, "Жду разрешения Windows (UAC) и установку…")

            def started(st):
                self._status_path, self._status_off = st, 0

            st, code, err = be.run_job(job, log_dir, cancel, started)
            events, _off = dr.read_status(st, 0)
            return {"failed": failed, "events": events, "code": code, "err": err}

        self._status_path = ""
        if self.app.run_task(work, lambda res: self._installed(ups, res, skip_restore), "Обновляю драйверы…"):
            self._job_tick()

    def _job_tick(self) -> None:
        if not self.winfo_exists():
            return
        q = getattr(self, "_card_q", [])
        while q:
            key, stage, text, frac, tone = q.pop(0)
            if key in self.cards:
                self.cards[key].show_state(stage, text, frac, tone)
        if self._status_path:
            events, self._status_off = dr.read_status(self._status_path, self._status_off)
            for e in events:
                self._apply_event(e)
        if self.app.busy:
            self._tick_job = self.after(150, self._job_tick)

    def _apply_event(self, e: dr.JobEvent) -> None:
        if e.stage == "restore":
            msg = {
                "start": "Создаю точку восстановления…",
                "ok": "Точка восстановления создана.",
                "recent": "Точка восстановления уже создавалась за последние сутки — Windows использует её.",
                "fail": "Не удалось создать точку восстановления.",
            }.get(e.state, "")
            if msg:
                self.app.set_status(msg)
            return
        card = self.cards.get(e.key)
        if card is None:
            return
        if e.stage == "download":
            card.show_state("download", "Скачивается через Windows Update…")
        elif e.stage == "verify":
            card.show_state("verify", "Повторно проверяю файл и подпись…")
        elif e.stage == "install":
            card.show_state("install", "Устанавливается…")
        elif e.stage == "done":
            if e.ok:
                card.show_state("ok", "Установлено" + (" · нужна перезагрузка" if e.reboot else ""), tone="ok")
            else:
                why = e.msg or dr.WU_RESULT.get(e.code or 0, f"код {e.code}")
                card.show_state("fail", "Не установлено: " + why, tone="danger")

    def _installed(self, ups: list[dr.Update], res: dict, skip_restore: bool) -> None:
        for e in res["events"]:
            self._apply_event(e)
        q = getattr(self, "_card_q", [])
        while q:
            key, stage, text, frac, tone = q.pop(0)
            if key in self.cards:
                self.cards[key].show_state(stage, text, frac, tone)
        events = res["events"]
        restore_fail = next((e for e in events if e.stage == "restore" and e.state == "fail"), None)
        if restore_fail is not None and not skip_restore:
            self._log(f"DRIVERS\trestore-fail\t0\t{restore_fail.msg}")
            for u in ups:
                if u.key not in res["failed"]:
                    self.cards[u.key].show_state("skip", "Не начато: нет точки восстановления", tone="warn")
            if dialogs.confirm(
                self.app,
                "Точку восстановления создать не удалось",
                f"{restore_fail.msg or 'Windows не создала точку.'}\n\nСкорее всего, выключена защита системы. "
                "Установить драйверы без точки восстановления?",
                ok="Установить без точки",
                danger=True,
            ):
                self.install([u.key for u in ups if u.key not in res["failed"]], skip_restore=True)
            return
        ok_keys = {e.key for e in events if e.stage == "done" and e.ok}
        reboot = any(e.reboot for e in events if e.stage == "done")
        nv_ok = {e.key for e in events if e.stage == "done" and e.ok and e.key.startswith("nvidia:")}
        self.done_keys |= ok_keys
        items = []
        for u in ups:
            ok = u.key in ok_keys
            why = res["failed"].get(u.key, "")
            if not ok and not why:
                ev = next((e for e in events if e.key == u.key and e.stage == "done"), None)
                why = (ev.msg or dr.WU_RESULT.get(ev.code or 0, "")) if ev else (res["err"] or "не запущено")
                if not ev:
                    self.cards[u.key].show_state("fail", "Не установлено: " + why, tone="danger")
            self._log(f"DRIVERS\t{'ok' if ok else 'fail'}\t{u.size}\t{u.device}\t{u.source}:{u.new_version}\t{why}")
            items.append(
                hist.Item(
                    f"{'Обновлён' if ok else 'Не обновлён'}: {u.device} → {u.new_version or u.title}",
                    0,
                    1 if ok else 0,
                    0 if ok else 1,
                )
            )  # noqa: E501
        self.app.history.record("drivers", items, note="точка восстановления: " + ("нет" if skip_restore else "да"))
        self.app.notify_data("history")
        self._render_result()
        n_ok = len([u for u in ups if u.key in ok_keys])
        if res["err"] and not events:
            dialogs.error(self.app, "Установка не запустилась", res["err"])
            return
        lines = [f"Установлено: {n_ok} из {len(ups)}."]
        if nv_ok:
            lines.append("Установщик NVIDIA завершился без ошибок.")
        if n_ok < len(ups):
            lines.append("Причины — на карточках драйверов.")
        if reboot:
            lines.append("Чтобы драйверы заработали, перезагрузите компьютер.")
        dialogs.info(self.app, "Обновление драйверов", "\n".join(lines), kind="ok" if n_ok == len(ups) else "warn")

    # ------------------------------------------------------------ задания: копия, восстановление, точка
    def _job(self, job: dr.Job, title: str, done) -> None:
        be = self.app.driver_backend
        log_dir = self.app.env.log_dir

        def work(cancel, progress):
            progress(0, 0, title)

            def started(st):
                self._status_path, self._status_off = st, 0

            st, code, err = be.run_job(job, log_dir, cancel, started)
            return dr.read_status(st, 0)[0], code, err

        self._status_path = ""
        self._card_q = []
        if self.app.run_task(work, done, title):
            self._job_tick()

    def backup(self) -> None:
        if self.app.busy:
            return
        base = self.ask_folder()
        if not base:
            return
        target = dr.export_folder_name(base)
        try:
            os.makedirs(target, exist_ok=True)
        except OSError as exc:
            dialogs.error(self.app, "Папка недоступна", f"{target}\n{exc}")
            return
        job = dr.Job(skip_restore=True, export_to=target)
        if job.validate():
            dialogs.error(self.app, "Папка не подходит", job.validate() or "")
            return

        def done(res) -> None:
            events, code, err = res
            ev = next((e for e in events if e.stage == "export" and e.state in ("ok", "fail")), None)
            if ev is None or ev.state != "ok":
                why = (ev.msg[-400:] if ev else "") or err or "pnputil не запустился"
                self._log(f"DRIVERS\tbackup-fail\t0\t{target}\t{why}")
                dialogs.error(self.app, "Копия не создана", why)
                return
            n = dr.count_infs(target)
            dr.add_backup(self.app.env.log_dir, target, n)
            self._log(f"DRIVERS\tbackup\t0\t{target}\t{n}")
            self.app.history.record("drivers", [hist.Item(f"Резервная копия драйверов ({n})", 0, n, 0)], note=target)
            self.app.notify_data("history")
            self._fill_backup()
            dialogs.info(self.app, "Копия драйверов готова", f"Сохранено драйверов: {n}\n{target}", kind="ok")

        self._job(job, "Сохраняю копию драйверов (pnputil)…", done)

    def restore_backup(self, path: str) -> None:
        if self.app.busy:
            return
        if not os.path.isdir(path):
            dialogs.error(self.app, "Папка не найдена", path)
            return
        if not dialogs.confirm(
            self.app,
            "Восстановить драйверы из копии?",
            f"{path}\n\nСначала будет создана точка восстановления, затем pnputil добавит драйверы из копии "
            "(/add-driver /subdirs /install). Windows сама выберет, какие подходят устройствам. Нужны права "
            "администратора.",
            ok="Восстановить",
        ):
            return
        job = dr.Job(add_from=path, skip_restore=False)

        def done(res) -> None:
            events, code, err = res
            rp = next((e for e in events if e.stage == "restore" and e.state == "fail"), None)
            if rp is not None:
                dialogs.error(
                    self.app,
                    "Точку восстановления создать не удалось",
                    (rp.msg or "") + "\nВосстановление не запускалось.",
                )  # noqa: E501
                return
            ev = next((e for e in events if e.stage == "add" and e.state in ("ok", "fail")), None)
            ok = ev is not None and ev.state == "ok"
            self._log(f"DRIVERS\trestore-backup\t0\t{path}\t{'ok' if ok else 'fail'}")
            self.app.history.record(
                "drivers",
                [hist.Item("Восстановление драйверов из копии", 0, 1 if ok else 0, 0 if ok else 1)],
                note=path,
            )  # noqa: E501
            self.app.notify_data("history")
            if ok:
                dialogs.info(self.app, "Готово", "Драйверы из копии добавлены. Перезагрузите компьютер.", kind="ok")
            else:
                dialogs.error(self.app, "Не удалось", (ev.msg[-400:] if ev else "") or err or "pnputil не запустился")

        self._job(job, "Восстанавливаю драйверы из копии…", done)

    def create_restore_point(self) -> None:
        if self.app.busy:
            return

        def done(res) -> None:
            events, code, err = res
            ev = next((e for e in events if e.stage == "restore" and e.state in ("ok", "recent", "fail")), None)
            if ev is None:
                dialogs.error(self.app, "Точка не создана", err or "задание не запустилось")
            elif ev.state == "fail":
                dialogs.error(self.app, "Точка не создана", ev.msg or "Windows отказала (защита системы выключена?)")
            else:
                self._log(f"DRIVERS\trestore-point\t0\t{ev.state}")
                dialogs.info(
                    self.app,
                    "Точка восстановления",
                    "Точка создана."
                    if ev.state == "ok"
                    else "Windows уже создавала точку за последние сутки — новая не нужна.",  # noqa: E501
                    kind="ok",
                )

        self._job(dr.Job(), "Создаю точку восстановления…", done)


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many
