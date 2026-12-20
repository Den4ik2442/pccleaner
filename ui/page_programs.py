"""Страница «Программы» (2.5): всё установленное (включая скрытое и системное), Магазин, portable и «сироты»;
пакетное удаление деинсталлятором, принудительное удаление, поиск остатков по всему ПК с уровнями уверенности.
"""

from __future__ import annotations

import base64
import contextlib
import os
import time
import tkinter as tk

import deep
import discovery as dsc
import history as hist
import programs as pr
import removal as rm
import winapi
from cleaner_core import CleanupLog
from fsutil import format_size
from ui import dialogs, kit, theme
from ui.base import Page, autowrap, table_card
from ui.theme import S

C = theme.color

COLS = {"#0": "name", "publisher": "publisher", "version": "version", "size": "size", "date": "date"}
HEAD = {"#0": "Программа", "publisher": "Издатель", "version": "Версия", "size": "Размер", "date": "Установлена"}
FOUND_BIG = 500 * 1024**2
LEVEL_MARK = {pr.SURE: "✔ точно", pr.LIKELY: "≈ вероятно", pr.DOUBT: "? сомнительно"}
NEVER_TOUCH = (
    "Никогда не удаляются: папка Windows (System32, WinSxS, DriverStore), корни дисков и их системные папки, "
    "корни профилей/AppData/Program Files/ProgramData, драйвер загрузочного диска и другие загрузочные драйверы, "
    "ключевые службы Windows, кусты реестра SYSTEM/SAM/SECURITY/BCD и общие разделы, сам PC Cleaner."
)


def _critical_text(items) -> str:
    lines = []
    for x in items:
        why = getattr(x, "risk", "") or getattr(x, "warn", "") or "системный компонент"
        lines.append(f"  • {getattr(x, 'name', '') or getattr(x, 'display_name', '')}: {why}")
    return (
        "⛔ ВНИМАНИЕ: это системные или важные компоненты. После удаления может перестать работать: "
        "звук, сеть, видео, Магазин, браузер Edge, обновления Windows, игры и программы, которым они нужны.\n"
        + "\n".join(lines)
        + "\nПеред удалением будет создана точка восстановления Windows (нужен UAC)."
    )


class ProgramsPage(Page):
    title = "Программы"
    subtitle = (
        "Установленные программы, приложения Магазина и portable. Системные компоненты защищены от удаления. "
        "Остатки: файлы в Корзину, реестр сначала в .reg."
    )
    icon = "apps"
    group = "Система"

    def build(self) -> None:
        self.programs: list[pr.Program] = []
        self.stats: dict[str, int] = {}
        self.appx: list[pr.AppxPackage] | None = None
        self.appx_error = ""
        self.found: list[dsc.FoundApp] | None = None
        self.found_stats: dict[str, int] = {}
        self.winget_note = ""
        self.shown: list = []
        self.pending: list = []  # удалённые деинсталлятором — для поиска остатков
        self.sort_by, self.sort_rev = "name", False
        self._icons: dict[str, tk.PhotoImage] = {}
        self._icon_png: dict[str, bytes] = {}
        self.loaded = False

        self.refresh_btn = kit.Button(self.actions, "Обновить", command=self.refresh, style="secondary", icon="refresh")
        self.refresh_btn.pack(side="left")
        self.reveal_btn = kit.Button(self.actions, "Папка", command=self.reveal, style="ghost", icon="folder")
        self.reveal_btn.pack(side="left", padx=(S(6), 0))
        self.quiet = tk.BooleanVar(value=False)
        self.quiet_chk = kit.Check(self.actions, "Тихо", self.quiet, font="small")
        self.quiet_chk.pack(side="left", padx=(S(14), 0))
        self.force_btn = kit.Button(self.actions, "Принудительно", command=self.force, style="secondary", icon="trash")
        self.force_btn.pack(side="left", padx=(S(12), 0))
        self.remove_btn = kit.Button(self.actions, "Удалить", command=self.uninstall, style="danger", icon="trash")
        self.remove_btn.pack(side="left", padx=(S(6), 0))

        bar = kit.Card(self.content, pad=10, radius=14)
        bar.pack(fill="x", pady=(0, S(14)))
        row = kit.Frame(bar.body, bg="card")
        row.pack(fill="x")
        self.kind = tk.StringVar(value="win32")
        kit.Segmented(
            row, [("win32", "Программы"), ("store", "Магазин"), ("found", "Без установки")], self.kind,
            command=self._kind_changed,
        ).pack(side="left")  # fmt: skip
        self.cat = tk.StringVar(value="normal")
        self.cat_seg = kit.Segmented(row, [("normal", "Обычные"), ("all", "Все")], self.cat,
                                     command=self._view_changed, pad=10)  # fmt: skip
        self.cat_seg.pack(side="left", padx=(S(10), 0))
        self.flt = tk.StringVar(value="all")
        self.more_btn = kit.Button(row, "Ещё ▾", command=self._more_popup, style="ghost", compact=True)
        self.more_btn.pack(side="left", padx=(S(6), 0))
        self.more_menu = tk.Menu(self, tearoff=False)
        for label, var, value in (("Системные", self.cat, "system"), ("Большие", self.flt, "big"),
                                  ("Давние", self.flt, "old")):  # fmt: skip
            self.more_menu.add_command(label=label, command=lambda v=var, x=value: self.pick_more(v, x))
        self.by_pub = tk.BooleanVar(value=False)
        row2 = kit.Frame(bar.body, bg="card")
        row2.pack(fill="x", pady=(S(8), 0))
        self.restore_btn = kit.Button(
            row2,
            "Восстановить реестр из копии",
            command=self.restore_registry,
            style="ghost",
            icon="history",
            compact=True,
        )
        self.restore_btn.pack(side="right")
        self.pub_chk = kit.Check(row2, "По издателю", self.by_pub, font="small", command=self.fill)
        sbox = kit.Frame(row2, bg="card")
        sbox.pack(side="left", fill="x", expand=True)
        self.sbox = sbox
        tk.Label(sbox, bg=C("card"), bd=0, image=kit.icon_image(sbox, "search", 18, "muted")).pack(
            side="left", padx=(0, S(8))
        )
        self.query = tk.StringVar()
        self.search = kit.Field(sbox, self.query, width=10, placeholder="Поиск: имя, издатель, папка")
        self.search.pack(side="left", fill="x", expand=True)
        self.query.trace_add("write", lambda *_a: self._schedule_fill())

        card, self.table = table_card(
            self.content,
            [
                ("publisher", "Издатель", 190, "w", True),
                ("version", "Версия", 120, "w", False),
                ("size", "Размер", 95, "e", False),
                ("date", "Установлена", 110, "center", False),
            ],
            tree_col="Программа",
        )
        card.pack(fill="both", expand=True)
        t = self.tree = self.table.tree
        t.configure(selectmode="extended")
        t.column("#0", width=S(330), stretch=True)
        for col in COLS:
            t.heading(col, command=lambda c=col: self._sort(COLS[c]))
        self._tags()
        t.bind("<<TreeviewSelect>>", lambda _e: self._on_select())
        t.bind("<Double-1>", lambda _e: self.uninstall())
        t.bind("<Delete>", lambda _e: self.uninstall())

        self.pending_bar = kit.Card(self.content, role="card2", pad=10, radius=12, border=False)
        prow = self.pending_bar.body
        self.pending_lbl = kit.Label(prow, "", font="small", fg="text", anchor="w", justify="left")
        self.pending_lbl.pack(side="left", fill="x", expand=True)
        self.leftover_btn = kit.Button(
            prow, "Найти остатки по всему ПК", command=self.find_leftovers, style="primary", icon="search", compact=True
        )
        self.leftover_btn.pack(side="right")
        self.bottom = kit.Frame(self.content, bg="bg")
        self.bottom.pack(fill="x", pady=(S(12), 0))
        self.count = kit.Label(self.bottom, "", font="small_strong", fg="muted", anchor="ne", justify="right")
        self.count.pack(side="right", anchor="n", padx=(S(16), 0))
        self.detail = kit.Label(
            self.bottom,
            "Выберите программу (Ctrl/Shift — несколько): здесь появятся путь, команда удаления и предупреждения.",
            font="small", fg="muted", anchor="w", justify="left",
        )  # fmt: skip
        self.detail.pack(side="left", fill="x", expand=True)
        autowrap(self.detail)
        self._fill_job: str | None = None
        self._update_heads()

    # ------------------------------------------------------------ состояние
    def _tags(self) -> None:
        t = self.tree
        t.tag_configure("blocked", foreground=C("faint"))
        t.tag_configure("runtime", foreground=C("warn"))
        t.tag_configure("risk", foreground=C("danger"))
        t.tag_configure("sys", foreground=C("muted"))
        t.tag_configure("group", foreground=C("accent"))

    def on_theme(self) -> None:
        self._tags()
        self.fill()

    def on_show(self) -> None:
        if not self.loaded and not self.app.busy:
            self.load()

    def busy_widgets(self) -> list:
        return [self.refresh_btn]

    def refresh_state(self) -> None:
        items = self._selected()
        busy = self.app.busy
        kind = self.kind.get()
        removable = [x for x in items if not getattr(x, "block", "")]
        self.remove_btn.configure(state="disabled" if busy or not removable else "normal")
        self.force_btn.configure(state="normal" if not busy and kind != "store" and removable else "disabled")
        loc = getattr(items[0], "install_location", "") if len(items) == 1 else ""
        self.reveal_btn.configure(state="normal" if loc and not busy else "disabled")
        self.leftover_btn.configure(state="disabled" if busy else "normal")
        self.restore_btn.configure(state="disabled" if busy else "normal")
        want_quiet = kind == "win32"
        if not want_quiet and self.quiet_chk.winfo_manager():
            self.quiet_chk.pack_forget()
        elif want_quiet and not self.quiet_chk.winfo_manager():
            self.quiet_chk.pack(side="left", padx=(S(14), 0), before=self.force_btn)
        if kind == "found" and not self.pub_chk.winfo_manager():
            self.pub_chk.pack(side="right", padx=(S(10), S(10)), before=self.restore_btn)
        elif kind != "found" and self.pub_chk.winfo_manager():
            self.pub_chk.pack_forget()

    def _kind_changed(self) -> None:
        k = self.kind.get()
        if k == "store" and self.appx is None and not self.app.busy:
            self.load_appx()
        elif k == "found" and self.found is None and not self.app.busy:
            self.scan_found()
        self.fill()

    def refresh(self) -> None:
        k = self.kind.get()
        if k == "store":
            self.load_appx()
        elif k == "found":
            self.scan_found()
        else:
            self.load()

    # ------------------------------------------------------------ загрузка
    def load(self) -> None:
        reg = self.app.prog_registry
        home = self.app.env.home
        isz = S(20)

        def work(cancel, progress):
            progress(0, 0, "Читаю все записи об установленных программах (все пользователи)…")
            progs, stats = pr.list_all_programs(reg, cancel, home)
            progress(0, 0, "Считаю размеры папок без данных о размере…")
            pr.fill_folder_sizes(progs, cancel, budget=15)
            icons: dict[str, bytes] = {}
            if winapi.IS_WINDOWS:
                progress(0, 0, "Загружаю значки…")
                deadline = time.monotonic() + 8
                for p in progs:
                    if time.monotonic() > deadline or cancel.is_set():
                        break
                    if p.display_icon:
                        path, idx = pr.parse_icon_spec(p.display_icon)
                        png = winapi.extract_icon_png(path, idx, isz)
                        if png:
                            icons[p.uid] = png
            return progs, stats, icons

        self.app.run_task(work, self._loaded, "Читаю установленные программы…")

    def _loaded(self, res) -> None:
        self.programs, self.stats, self._icon_png = res
        self._icons.clear()
        self.loaded = True
        self.fill()
        sysn = sum(1 for p in self.programs if p.is_system)
        self.app.set_status(f"Записей о программах: {len(self.programs)} (обычных {len(self.programs) - sysn}, "
                            f"системных и скрытых {sysn}).")  # fmt: skip

    def load_appx(self) -> None:
        runner = self.app.prog_runner

        def work(cancel, progress):
            progress(0, 0, "Спрашиваю у Windows все приложения Магазина, включая системные…")
            apps, err = pr.list_appx(runner)
            if not err:
                prov, perr = pr.list_appx(runner, provisioned=True)
                if not perr:
                    have = {a.name.lower() for a in apps}
                    apps += [a for a in prov if a.name.lower() not in have]
            return apps, err

        self.app.run_task(work, self._appx_loaded, "Читаю приложения Магазина…")

    def _appx_loaded(self, res) -> None:
        self.appx, self.appx_error = res
        self.fill()

    def scan_found(self) -> None:
        env, reg, runner = self.app.env, self.app.prog_registry, self.app.prog_runner
        programs, appx = list(self.programs), list(self.appx or [])
        drives = self.app.scan_drives()
        vinfo = self.app.version_info

        def work(cancel, progress):
            progs = programs or pr.list_all_programs(reg, cancel, env.home)[0]
            progress(0, 0, "Ищу программы без установщика на всех локальных дисках…")
            found, stats = dsc.scan_found(env, progs, appx, drives, deep.list_profiles(env), cancel, progress, vinfo)
            progress(0, 0, "Сверяю со списком winget…")
            rows, werr = dsc.winget_list(runner)
            note = werr
            if rows:
                matched, unmatched = dsc.winget_compare(rows, progs, appx)
                note = f"winget знает {len(rows)} программ, из них {matched} есть в списках"
                if unmatched:
                    note += "; только у winget: " + ", ".join(r["name"] for r in unmatched[:8])
                    note += " …" if len(unmatched) > 8 else ""
            return found, stats, note

        self.app.run_task(work, self._found_loaded, "Ищу portable-программы и «сирот»…")

    def _found_loaded(self, res) -> None:
        self.found, self.found_stats, self.winget_note = res
        self.fill()
        st = self.found_stats
        self.app.set_status(
            f"Найдено без записи об установке: portable {st.get('portable', 0)}, сирот {st.get('сирота', 0)}, "
            f"отдельных exe {st.get('файл', 0)}, компонентов Windows {st.get('компонент Windows', 0)}."
        )

    # ------------------------------------------------------------ таблица
    def _schedule_fill(self) -> None:
        if self._fill_job:
            with contextlib.suppress(tk.TclError):
                self.after_cancel(self._fill_job)
        self._fill_job = self.after(150, self.fill)

    def _sort(self, by: str) -> None:
        if self.sort_by == by:
            self.sort_rev = not self.sort_rev
        else:
            self.sort_by, self.sort_rev = by, False
        self._update_heads()
        self.fill()

    def _update_heads(self) -> None:
        for col, key in COLS.items():
            arrow = (" ▼" if self.sort_rev else " ▲") if key == self.sort_by else ""
            self.tree.heading(col, text=HEAD[col] + arrow)

    def _icon(self, uid: str) -> tk.PhotoImage:
        img = self._icons.get(uid)
        if img is None and uid in self._icon_png:
            with contextlib.suppress(tk.TclError):
                img = tk.PhotoImage(master=self, data=base64.b64encode(self._icon_png[uid]).decode("ascii"))
                self._icons[uid] = img
        return img or kit.icon_image(self.tree, "apps", 20, "faint", stroke=1.6)

    def fill(self) -> None:
        self._fill_job = None
        t = self.tree
        sel = [s for s in t.selection()]
        self.table.clear()
        q = self.query.get().strip().lower()
        k = self.kind.get()
        if k == "store":
            self._fill_store(q)
        elif k == "found":
            self._fill_found(q)
        else:
            self._fill_win32(q)
        keep = [s for s in sel if t.exists(s)]
        if keep:
            t.selection_set(keep)
            t.see(keep[0])
        self.table.stripe()
        self.refresh_state()

    # ------------------------------------------------------------ фильтры «Ещё»
    def _more_popup(self) -> None:
        b = self.more_btn
        try:
            self.more_menu.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
        finally:
            self.more_menu.grab_release()

    def pick_more(self, var: tk.StringVar, value: str) -> None:
        self.cat.set("normal" if var is self.flt else value)
        self.flt.set(value if var is self.flt else "all")
        names = {"system": "Системные", "big": "Большие", "old": "Давние"}
        self.more_btn.configure(text=f"{names[value]} ▾")
        self.fill()

    def _view_changed(self) -> None:
        """«Обычные» или «Все» сбрасывают выбранное в «Ещё»."""
        self.flt.set("all")
        self.more_btn.configure(text="Ещё ▾")
        self.fill()

    def _cat_ok(self, is_system: bool) -> bool:
        c = self.cat.get()
        return c == "all" or (c == "system") == is_system

    def _fill_win32(self, q: str) -> None:
        base = [p for p in self.programs if self._cat_ok(p.is_system)]
        items = pr.sort_programs(pr.filter_programs(base, q, self.flt.get()), self.sort_by, self.sort_rev)
        self.shown = items
        for i, p in enumerate(items):
            tags = (
                ("blocked",)
                if p.block
                else ("risk",)
                if p.risk
                else ("runtime",)
                if p.warn
                else ("sys",)
                if p.hidden
                else ()
            )
            size = format_size(p.size) if p.size else "—"
            if p.size_source == "folder":
                size = "≈ " + size
            name = p.name + (f"  · {p.user}" if p.user else "") + (f"  · {p.hidden}" if p.hidden else "")
            self.tree.insert("", "end", iid=str(i), text="  " + name, image=self._icon(p.uid), tags=tags,
                             values=(p.publisher or "—", p.version or "—", size, _date(p.install_date)))  # fmt: skip
        total = sum(p.size or 0 for p in items)
        if not self.loaded:
            self.count.configure(text="Список ещё не загружен")
        elif not self.programs:
            self.count.configure(text="Программы не найдены")
        else:
            sysn = sum(1 for p in self.programs if p.is_system)
            self.count.configure(text=f"{len(items)} из {len(self.programs)} · {format_size(total)}\n"
                                 f"обычных {len(self.programs) - sysn} · системных/скрытых {sysn}")  # fmt: skip
        if self.loaded and not items:
            self.detail.configure(
                text="Ничего не найдено по фильтру."
                if self.programs
                else "Список программ пуст или нет доступа к реестру."
            )

    def _fill_store(self, q: str) -> None:
        if self.appx is None:
            self.shown = []
            self.count.configure(text="Загрузка…" if self.app.busy else "Нажмите «Обновить»")
            return
        flt = self.flt.get()
        items = [a for a in self.appx if (not q or q in a.display_name.lower() or q in a.name.lower() or q in a.publisher.lower())
                 and (self.cat.get() == "all" or (not a.provisioned and self._cat_ok(a.is_system)))]  # fmt: skip
        if flt == "old":
            items = [a for a in items if a.install_date and (time.time() - _ts(a.install_date)) > pr.OLD_DAYS * 86400]
        elif flt == "big":
            items = []
        key = {
            "publisher": lambda a: a.publisher.lower(),
            "version": lambda a: a.version,
            "date": lambda a: a.install_date or 0,
        }
        items.sort(key=key.get(self.sort_by, lambda a: a.display_name.lower()), reverse=self.sort_rev)  # type: ignore[arg-type]
        self.shown = items
        for i, a in enumerate(items):
            tags = ("blocked",) if a.block else ("risk",) if a.risk else ()
            name = (
                a.display_name
                + ("  · для новых пользователей" if a.provisioned else "")
                + ("  · фреймворк" if a.framework else "")
            )
            self.tree.insert("", "end", iid=str(i), text="  " + name,
                             image=kit.icon_image(self.tree, "apps", 20, "accent", stroke=1.6), tags=tags,
                             values=(a.publisher or "—", a.version or "—", "—", _date(a.install_date)))  # fmt: skip
        if self.appx_error:
            self.count.configure(text="Ошибка чтения списка")
            self.detail.configure(text=f"Не удалось получить приложения Магазина: {self.appx_error}")
        else:
            sysn = sum(1 for a in self.appx if a.is_system)
            self.count.configure(text=f"{len(items)} из {len(self.appx)}\nсистемных и фреймворков {sysn}")
            if flt == "big":
                self.detail.configure(
                    text="Размер приложений Магазина Windows не сообщает — фильтр «Большие» здесь пуст."
                )

    def _fill_found(self, q: str) -> None:
        if self.found is None:
            self.shown = []
            self.count.configure(text="Сканирую…" if self.app.busy else "Нажмите «Обновить»")
            return
        flt = self.flt.get()
        items = [f for f in self.found if self._cat_ok(f.kind == "system")
                 and (not q or q in f.name.lower() or q in f.publisher.lower() or q in f.root.lower())]  # fmt: skip
        if flt == "big":
            items = [f for f in items if f.size >= FOUND_BIG]
        elif flt == "old":
            items = [f for f in items if f.modified and (time.time() - _ts(f.modified)) > pr.OLD_DAYS * 86400]
        key = {"publisher": lambda f: f.publisher.lower(), "version": lambda f: f.version, "size": lambda f: f.size,
               "date": lambda f: _ts(f.modified) if f.modified else 0}  # fmt: skip
        items.sort(key=key.get(self.sort_by, lambda f: f.name.lower()), reverse=self.sort_rev)  # type: ignore[arg-type]
        self.shown = items
        icon = kit.icon_image(self.tree, "folder", 20, "accent", stroke=1.6)

        def add(parent: str, i: int, f: dsc.FoundApp) -> None:
            self.tree.insert(parent, "end", iid=str(i), text=f"  {f.name}  · {f.kind_ru}", image=icon,
                             tags=("sys",) if f.kind == "system" else (),
                             values=(f.publisher or "—", f.version or "—", format_size(f.size) if f.size else "—",
                                     _date(f.modified)))  # fmt: skip

        idx = {id(f): i for i, f in enumerate(items)}
        if self.by_pub.get():
            for g, (pub, group) in enumerate(dsc.group_by_publisher(items).items()):
                gid = f"g{g}"
                size = sum(f.size for f in group)
                self.tree.insert("", "end", iid=gid, text=f"  {pub}  ({len(group)})", open=True, tags=("group",),
                                 values=("", "", format_size(size) if size else "—", ""))  # fmt: skip
                for f in group:
                    add(gid, idx[id(f)], f)
        else:
            for i, f in enumerate(items):
                add("", i, f)
        st = self.found_stats
        self.count.configure(text=f"{len(items)} из {len(self.found)} · {format_size(sum(f.size for f in items))}\n"
                             f"просмотрено папок: {st.get('папок просмотрено', 0)}")  # fmt: skip
        if self.winget_note:
            self.detail.configure(text=self.winget_note)

    def _selected(self) -> list:
        out = []
        for s in self.tree.selection():
            if s.isdigit() and int(s) < len(self.shown):
                out.append(self.shown[int(s)])
            elif s.startswith("g"):
                out += [
                    self.shown[int(c)] for c in self.tree.get_children(s) if c.isdigit() and int(c) < len(self.shown)
                ]
        return list({id(x): x for x in out}.values())

    def _current(self):
        sel = self._selected()
        return sel[0] if len(sel) == 1 else None

    def _on_select(self) -> None:
        items = self._selected()
        if not items:
            return
        if len(items) > 1:
            crit = sum(1 for x in items if getattr(x, "critical", False) or getattr(x, "risk", ""))
            self.detail.configure(text=f"Выбрано: {len(items)}" + (f" · системных/важных: {crit}" if crit else "")
                                  + ". «Удалить» запустит их деинсталляторы по очереди.")  # fmt: skip
            self.refresh_state()
            return
        item = items[0]
        if isinstance(item, pr.AppxPackage):
            lines = [f"{item.display_name} — пакет {item.name}, {item.signature or 'Store'}"]
            if item.block:
                lines.append(f"⛔ Удаление недоступно: {item.block}.")
            elif item.risk:
                lines.append(f"⚠ {item.risk.rstrip('.')}.")
            else:
                lines.append(
                    "Удаляется командой Remove-AppxPackage для вашей учётной записи; вернуть можно из Магазина."
                )
        elif isinstance(item, dsc.FoundApp):
            f = item
            lines = [f"{f.name} — {f.kind_ru}, {f.where}" + (f" · {f.publisher}" if f.publisher else ""),
                     f"Папка: {f.root}", f"Главный файл: {f.main_exe or '—'}",
                     "Записи об установке нет: «Удалить» найдёт и уберёт её вместе с остатками "
                     "(процессы будут завершены, файлы — в Корзину)."]  # fmt: skip
        else:
            p = item
            lines = [f"{p.name}" + (f" — {p.publisher}" if p.publisher else "") + f" · {p.view}"
                     + (f" · пользователь {p.user}" if p.user else "") + (f" · {p.hidden}" if p.hidden else "")]  # fmt: skip
            if p.install_location:
                lines.append(f"Папка: {p.install_location}")
            lines.append(f"Удаление: {p.uninstall or '— нет команды (используйте «Принудительно»)'}"
                         + ("  · есть тихий режим" if p.has_quiet else ""))  # fmt: skip
            if p.block:
                lines.append(f"⛔ Удаление запрещено: {p.block}.")
            elif p.risk:
                lines.append(f"⚠ {p.risk.rstrip('.')}.")
            elif p.warn:
                lines.append("⚠ Системная библиотека: нужна играм и программам.")
        self.detail.configure(text="\n".join(lines))
        self.refresh_state()

    def reveal(self) -> None:
        item = self._current()
        loc = getattr(item, "install_location", "") if item is not None else ""
        if loc and not winapi.reveal_in_explorer(loc):
            dialogs.info(self.app, "Папка не найдена", loc)

    # ------------------------------------------------------------ удаление деинсталлятором
    def uninstall(self) -> None:
        items = self._selected()
        if not items or self.app.busy:
            return
        if self.kind.get() == "found" or all(isinstance(x, dsc.FoundApp) for x in items):
            self.force()
            return
        appx = [x for x in items if isinstance(x, pr.AppxPackage)]
        if appx:
            self._remove_appx(appx)
            return
        self._uninstall_batch([x for x in items if isinstance(x, pr.Program)])

    def _uninstall_batch(self, progs: list[pr.Program]) -> None:
        blocked = [p for p in progs if p.block]
        progs = [p for p in progs if not p.block]
        if blocked and not progs:
            dialogs.error(self.app, "Это удалять нельзя", "\n".join(f"{p.name}: {p.block}." for p in blocked))
            return
        quiet = bool(self.quiet.get())
        plan, broken = [], []
        for p in progs:
            try:
                plan.append((p, pr.build_uninstall_command(p, quiet and p.has_quiet)))
            except pr.UninstallError as exc:
                broken.append((p, str(exc)))
        if broken and not plan:
            body = "\n".join(f"• {p.name}: {why}" for p, why in broken) + (
                "\n\nМожно удалить принудительно: PC Cleaner завершит процессы из папки программы, удалит её службы, "
                "отправит папку в Корзину и уберёт запись (сначала сохранив её в .reg)."
            )
            if dialogs.confirm(self.app, "Деинсталлятор не работает", body, ok="Принудительно…", danger=True):
                self.force([p for p, _w in broken])
            return
        critical = [p for p, _c in plan if p.critical]
        lines = [
            f"• {p.name}\n    {c.exe} {c.params}".rstrip() + ("   ← команда cmd/PowerShell" if c.script else "")
            for p, c in plan
        ]
        body = "Будут по очереди запущены деинсталляторы:\n" + "\n".join(lines)
        if any(c.script for _p, c in plan):
            body += "\n\nКоманды cmd/PowerShell взяты из реестра и будут выполнены как есть — проверьте их выше."
        if broken:
            body += "\n\nБез рабочего деинсталлятора (пропущены, используйте «Принудительно»): " + ", ".join(
                p.name for p, _w in broken
            )
        if blocked:
            body += "\n\nНельзя удалить: " + ", ".join(p.name for p in blocked)
        if critical:
            body = _critical_text(critical) + "\n\n" + body
        body += "\n\nЕсли Windows спросит разрешение (UAC) — это нормально. Потом можно найти остатки по всему ПК."
        title = f"Удалить «{plan[0][0].name}»?" if len(plan) == 1 else f"Удалить программы ({len(plan)})?"
        if not dialogs.confirm(self.app, title, body, ok="Удалить" if critical else "Запустить удаление", danger=True,
                               kind="error" if critical else "warn"):  # fmt: skip
            return
        go = lambda: self._run_uninstalls(plan, quiet)  # noqa: E731
        if critical:
            self._restore_then(", ".join(p.name for p in critical), go)
        else:
            go()

    def _run_uninstalls(self, plan, quiet: bool) -> None:
        reg, executor = self.app.prog_registry, self.app.uninstall_executor
        for p, cmd in plan:
            self._log(f"UNINSTALL\tstart\t0\t{p.name}\t{cmd.exe} {cmd.params}")

        def work(cancel, progress):
            out = []
            for i, (p, cmd) in enumerate(plan):
                if cancel.is_set():
                    break
                progress(
                    i,
                    len(plan),
                    f"Жду деинсталлятор «{p.name}» ({i + 1} из {len(plan)})… окно может быть за PC Cleaner",
                )
                out.append(pr.run_uninstall(p, reg, quiet and p.has_quiet, cancel, executor, allow_script=cmd.script))
            return out

        self.app.run_task(work, self._uninstalled, f"Удаляю: {', '.join(p.name for p, _c in plan)[:80]}…")

    def _uninstalled(self, results: list) -> None:
        gone, still, failed = [], [], []
        for res in results:
            p = res.program
            self._log(
                f"UNINSTALL\t{'ok' if res.ok else 'fail'}\t{p.size or 0}\t{p.name}\tcode={res.exit_code} err={res.error} still={res.still_installed}"
            )
            if res.error and res.still_installed:
                failed.append((p, res.error + (f" {res.note}" if res.note else "")))
            elif res.still_installed:
                still.append((p, res.note))
            else:
                gone.append(p)
        if gone:
            self.app.history.record("programs", [hist.Item(f"Удалена: {p.name}", p.size or 0, 1, 0) for p in gone],
                                    note=", ".join(p.name for p in gone) + " (деинсталлятор)")  # fmt: skip
            self.app.notify_data("history")
        self.pending = [x for x in self.pending if all(x.uid != p.uid for p in gone)] + gone
        self._show_pending()
        lines = [f"✔ {p.name}" for p in gone] + [f"… {p.name}: {n or 'ещё в списке'}" for p, n in still]
        lines += [f"✖ {p.name}: {e}" for p, e in failed]
        if len(results) == 1 and failed:
            dialogs.error(
                self.app, f"«{failed[0][0].name}» не удалена", failed[0][1] + "\n\nМожно попробовать «Принудительно»."
            )
            self.load()
            return
        if not gone:
            dialogs.info(self.app, "Деинсталлятор завершился", "\n".join(lines) + "\n\nЕсли удаление не закончено — завершите его "
                         "или используйте «Принудительно».")  # fmt: skip
            self.load()
            return
        if dialogs.confirm(self.app, "Удалено. Поискать остатки по всему ПК?", "\n".join(lines)
                           + "\n\nPC Cleaner поищет файлы, папки, реестр, службы, задачи, ярлыки и правила брандмауэра. "
                           "Ничего не удалится без вашего выбора.", ok="Найти остатки", cancel="Позже", kind="ok"):  # fmt: skip
            self.find_leftovers()
        else:
            self.load()

    def _show_pending(self) -> None:
        if not self.pending:
            self.pending_bar.pack_forget()
            return
        names = ", ".join(p.name for p in self.pending[:4]) + (" …" if len(self.pending) > 4 else "")
        self.pending_lbl.configure(text=f"Удалено: {names} — можно поискать остатки по всему компьютеру.")
        self.pending_bar.pack(fill="x", pady=(S(12), 0), before=self.bottom)

    # ------------------------------------------------------------ точка восстановления и задания
    def _restore_then(self, name: str, go) -> None:
        job = rm.Job(
            [], restore=True, restore_name=f"PC Cleaner: перед удалением {name}"[:200], title="Точка восстановления"
        )

        def after(rep: rm.Report) -> None:
            if rep.restore in ("ok", "recent"):
                go()
                return
            if dialogs.confirm(self.app, "Точку восстановления создать не удалось",
                               f"{rep.restore or rep.error}\n\nОбычно это значит, что защита системы выключена. "
                               "Продолжить удаление без точки восстановления?", ok="Продолжить без неё", danger=True,
                               kind="error"):  # fmt: skip
                go()

        self._apply_job(job, after, "Создаю точку восстановления Windows…")

    def _apply_job(self, job: rm.Job, on_done, status: str) -> None:
        env, plat, reg = self.app.env, self.app.platform, self.app.prog_registry
        runner = self.app.prog_runner or winapi.run_hidden
        elevate = not self.app.is_admin and (job.restore or any(rm.needs_admin(a, env) for a in job.actions))
        backup = os.path.join(env.log_dir, "backups") if env.log_dir else None
        log_path, base = self.app.log_path(), env.log_dir or env.temp
        elevator = self.app.removal_elevator

        def work(cancel, progress):
            progress(0, 0, status + (" (подтвердите UAC)" if elevate else ""))
            if elevate:
                return elevator(job, base, cancel)
            with CleanupLog(log_path) as log:
                return rm.apply_job(job, env, plat, reg, runner, backup, log, cancel, procs=winapi.list_process_paths,
                                    terminate=winapi.terminate_process)  # fmt: skip

        self.app.run_task(work, on_done, status)

    # ------------------------------------------------------------ принудительное удаление и остатки
    def force(self, items: list | None = None) -> None:
        items = [x for x in (items if items is not None else self._selected()) if not isinstance(x, pr.AppxPackage)]
        blocked = [x for x in items if getattr(x, "block", "")]
        items = [x for x in items if not getattr(x, "block", "")]
        if blocked:
            dialogs.error(self.app, "Это удалять нельзя", "\n".join(f"{x.name}: {x.block}." for x in blocked))
        if not items or self.app.busy:
            return
        self._search(items, force=True)

    def find_leftovers(self) -> None:
        if self.pending and not self.app.busy:
            self._search(list(self.pending), force=False)

    def _search(self, items: list, force: bool) -> None:
        env, reg, runner = self.app.env, self.app.prog_registry, self.app.prog_runner
        extra = {n for a in (self.appx or []) for n in (a.display_name, a.name.split(".")[-1])}
        drives = self.app.scan_drives()

        def work(cancel, progress):
            installed, _s = pr.list_all_programs(reg, cancel, env.home)
            profiles = deep.list_profiles(env)
            out, still = [], []
            for i, x in enumerate(items):
                if isinstance(x, dsc.FoundApp):
                    t = deep.target_from_folder(
                        x.root, x.name, x.publisher, {os.path.basename(e).lower() for e in x.exes}
                    )
                    others = installed
                else:
                    if not force and any(o.uid == x.uid for o in installed):
                        still.append(x)
                        continue
                    others = [o for o in installed if o.uid != x.uid]
                    t = deep.target_from_program(x, env, others)
                ctx = deep.DeepContext(env, reg, others, extra, drives, profiles, runner)
                progress(i, len(items), f"Ищу остатки «{t.name}» по всему ПК…")
                los = deep.deep_leftovers(t, ctx, cancel, progress)
                if isinstance(x, dsc.FoundApp) and x.kind == "single":
                    los.insert(0, pr.Leftover("file", x.root, True, "сам файл программы", os.path.getsize(x.root)))
                out.append((x, t, los))
            return out, still

        self.app.run_task(work, lambda res: self._leftovers_found(res, force), "Ищу остатки по всему ПК…")

    def _leftovers_found(self, res, force: bool) -> None:
        found, still = res
        if still:
            dialogs.info(self.app, "Программа ещё установлена", "Ещё в списке установленных: " + ", ".join(p.name for p in still)
                         + ". Завершите удаление или используйте «Принудительно».")  # fmt: skip
            self.pending = [p for p in self.pending if p not in still]
        # системные задачи, службы и правила в список удаления не попадают вовсе
        rows = [(x, t, lo) for x, t, los in found for lo in los if not lo.critical]
        if not rows:
            if found:
                dialogs.info(self.app, "Остатков не найдено", "Не осталось файлов, папок и записей.", kind="ok")
            self.pending = [p for p in self.pending if all(p is not x for x, _t, _l in found)]
            self._show_pending()
            self.load()
            return
        multi = len(found) > 1
        no_admin = not self.app.is_admin
        items = []
        for _x, t, lo in rows:
            label = f"{LEVEL_MARK.get(lo.level, lo.level_ru)} · {rm.KIND_RU.get(lo.kind, lo.kind)}: {lo.path}"
            label += f" → {lo.value}" if lo.value else ""
            why = (f"{t.name}: " if multi else "") + lo.why
            why += " · данные/сеансы — проверьте" if lo.data else ""
            why += " · большая папка" if lo.size >= pr.BIG_DATA else ""
            why += " · ⚠ системное" if lo.critical else ""
            why += " · UAC" if lo.needs_admin and no_admin else ""
            items.append((label, why, format_size(lo.size) if lo.size else "—", lo.checked_default))
        crit_progs = [x for x, _t, _l in found if getattr(x, "critical", False)]
        crit = bool(crit_progs) or any(lo.critical for _x, _t, lo in rows)
        names = ", ".join(t.name for _x, t, _l in found)
        body = (
            "Принудительное удаление: процессы из папок программы будут завершены, службы удалены.\n" if force else ""
        )
        body += ("Уровни: ✔ точно — отмечено; ≈ вероятно и ? сомнительно — проверьте сами. Данные (профили, сеансы, "
                 "tdata) и папки больше 500 МБ не отмечены. Файлы уйдут в Корзину, разделы реестра, задачи и правила "
                 "брандмауэра сначала сохраняются (кнопка «Восстановить реестр»).")  # fmt: skip
        if no_admin and any(lo.needs_admin for _x, _t, lo in rows):
            body += "\nДля системных мест Windows спросит разрешение (UAC)."
        if crit:
            body = _critical_text(crit_progs or [t.program or t for _x, t, _l in found]) + "\n\n" + body
        picked = dialogs.checklist(self.app, f"Остатки: {names}"[:90], body, items, ok="Удалить отмеченное")
        if not picked:
            return
        chosen = [r for r, on in zip(rows, picked, strict=True) if on]
        if not chosen:
            return
        actions = []
        if force:
            for _x, t, _l in found:
                actions += [rm.Action("kill", f, label=f"процессы из {f}") for f in t.folders]
        actions += rm.actions_from_leftovers([lo for _x, _t, lo in chosen])
        job = rm.Job(actions, restore=crit, restore_name=f"PC Cleaner: перед удалением {names}"[:200], title=names)
        self._run_job(job, found, chosen)

    def _run_job(self, job: rm.Job, found, chosen) -> None:
        def done(rep: rm.Report) -> None:
            if rep.aborted and rep.restore.startswith("fail"):
                if dialogs.confirm(self.app, "Точку восстановления создать не удалось",
                                   f"{rep.restore}\n\nУдалить без точки восстановления?", ok="Удалить без неё",
                                   danger=True, kind="error"):  # fmt: skip
                    job.force_without_restore = True
                    self._run_job(job, found, chosen)
                return
            self._job_done(rep, found, chosen)

        self._apply_job(job, done, "Удаляю выбранное…")

    def _job_done(self, rep: rm.Report, found, chosen) -> None:
        freed = sum(lo.size for _x, _t, lo in chosen if any(a.path == lo.path for a, _m in rep.done))
        names = ", ".join(t.name for _x, t, _l in found)
        for a, m in rep.done + rep.failed:
            self._log(f"REMOVE\t{'fail' if (a, m) in rep.failed else 'ok'}\t0\t{a.kind}\t{a.path}\t{a.value}\t{m}")
        self.app.history.record("programs", [hist.Item(f"Удалено: {names}"[:120], freed, len(rep.done), len(rep.failed))],
                                note=f"{names}: сделано {len(rep.done)}, не удалось {len(rep.failed)}")  # fmt: skip
        self.app.notify_data("history")
        dialogs.report(self.app, f"Удаление: {names}"[:90], rm.report_text(rep),
                       sub=f"Сделано: {len(rep.done)}" + (f" · не удалось: {len(rep.failed)}" if rep.failed else "")
                       + (f" · освобождено ≈ {format_size(freed)}" if freed else ""),
                       sub_tone="warn" if rep.failed or rep.error else "ok",
                       kind="warn" if (rep.failed or rep.error) and not rep.done else "ok")  # fmt: skip
        self.pending = [p for p in self.pending if all(p is not x for x, _t, _l in found)]
        self._show_pending()
        self.found = None if self.kind.get() == "found" else self.found
        self.load()

    def restore_registry(self) -> None:
        env = self.app.env
        start = os.path.join(env.log_dir, "backups") if env.log_dir else ""
        path = self.app.ask_open_file("Резервная копия реестра (.reg)", start, [("Файлы реестра", "*.reg")])
        if not path:
            return
        if not dialogs.confirm(self.app, "Восстановить из копии?", f"Файл {path} будет импортирован в реестр (reg import). "
                               "Разделы из копии вернутся на место.", ok="Восстановить"):  # fmt: skip
            return
        runner, admin, executor = (
            self.app.prog_runner or winapi.run_hidden,
            self.app.is_admin,
            self.app.uninstall_executor,
        )

        def done(err) -> None:
            self._log(f"REGIMPORT\t{'fail' if err else 'ok'}\t0\t{path}\t{err or ''}")
            if err:
                dialogs.error(self.app, "Не удалось восстановить", err)
            else:
                dialogs.info(self.app, "Восстановлено", f"Реестр восстановлен из {os.path.basename(path)}.", kind="ok")

        self.app.run_task(lambda c, p: rm.import_reg(path, runner, admin, executor), done, "Восстанавливаю реестр…")

    # ------------------------------------------------------------ Магазин
    def _remove_appx(self, pkgs: list[pr.AppxPackage]) -> None:
        blocked = [a for a in pkgs if a.block]
        pkgs = [a for a in pkgs if not a.block]
        if not pkgs:
            dialogs.error(
                self.app, "Это приложение удалить нельзя", "\n".join(f"{a.display_name}: {a.block}." for a in blocked)
            )
            return
        risky = [a for a in pkgs if a.risk]
        body = "\n".join(
            f"• {a.display_name} ({a.full_name})" + ("  — для новых пользователей" if a.provisioned else "")
            for a in pkgs
        )
        body = "Будут удалены пакеты (Remove-AppxPackage, для образа — Remove-AppxProvisionedPackage):\n" + body
        body += "\nВернуть обычные приложения можно из Microsoft Store."
        if blocked:
            body += "\n\nWindows не даёт удалить: " + ", ".join(a.display_name for a in blocked)
        if risky:
            body = _critical_text(risky) + "\n\n" + body
        title = f"Удалить «{pkgs[0].display_name}»?" if len(pkgs) == 1 else f"Удалить приложения ({len(pkgs)})?"
        if not dialogs.confirm(self.app, title, body, ok="Удалить", danger=True, kind="error" if risky else "warn"):
            return
        go = lambda: self._run_appx(pkgs)  # noqa: E731
        if risky:
            self._restore_then(", ".join(a.display_name for a in risky)[:120], go)
        else:
            go()

    def _run_appx(self, pkgs: list[pr.AppxPackage]) -> None:
        runner = self.app.prog_runner
        for a in pkgs:
            self._log(f"APPX\tstart\t0\t{a.full_name}")

        def work(cancel, progress):
            errs = []
            for i, a in enumerate(pkgs):
                if cancel.is_set():
                    break
                progress(i, len(pkgs), f"Удаляю «{a.display_name}»…")
                errs.append((a, pr.remove_appx(a, runner)))
            apps, lerr = pr.list_appx(runner)
            return errs, apps, lerr

        def done(res) -> None:
            errs, apps, lerr = res
            for a, err in errs:
                self._log(f"APPX\t{'ok' if not err else 'fail'}\t0\t{a.full_name}\t{err or ''}")
            if not lerr:
                self.appx = apps
            self.fill()
            ok = [a for a, e in errs if not e]
            bad = [(a, e) for a, e in errs if e]
            if ok:
                self.app.history.record("programs", [hist.Item(f"Удалено (Магазин): {a.display_name}", 0, 1, 0) for a in ok],
                                        note=", ".join(a.name for a in ok))  # fmt: skip
                self.app.notify_data("history")
            if bad and not ok and len(bad) == 1:
                dialogs.error(self.app, f"«{bad[0][0].display_name}» не удалено", bad[0][1])
            elif bad:
                dialogs.report(self.app, "Магазин: результат", "\n".join([f"✔ {a.display_name}" for a in ok]
                               + [f"✖ {a.display_name}: {e}" for a, e in bad]), kind="warn")  # fmt: skip
            else:
                msg = (
                    f"Приложение «{ok[0].display_name}» удалено." if len(ok) == 1 else f"Удалено приложений: {len(ok)}."
                )
                dialogs.info(self.app, "Удалено", msg, kind="ok")

        self.app.run_task(work, done, "Удаляю приложения Магазина…")

    def _log(self, line: str) -> None:
        with CleanupLog(self.app.log_path()) as log:
            log.write(line)


def _date(d) -> str:
    return d.strftime("%d.%m.%Y") if d else "—"


def _ts(d) -> float:
    return time.mktime(d.timetuple())
