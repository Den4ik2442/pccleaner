"""Страница «Безопасность»: Windows Defender, статусы защиты, проверка файла, сеть и эвристика."""

from __future__ import annotations

import os
import tkinter as tk
import webbrowser
from tkinter import filedialog

import security_scanner as sec
from ui import dialogs, kit, theme
from ui.base import Page, autowrap
from ui.theme import S

C = theme.color

SEV_TONE = {"safe": "ok", "review": "warn", "suspicious": "danger"}


def _fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} Б"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} КБ".replace(".", ",")
    return f"{n / (1024 * 1024):.1f} МБ".replace(".", ",")


class SecurityPage(Page):
    title = "Безопасность"
    subtitle = (
        "Windows Defender, проверка исключений и настроек защиты, анализ активных сетевых соединений, "
        "инспектор файлов (SHA-256 + подпись + VirusTotal) и локальная эвристика."
    )
    icon = "shield"
    group = "Безопасность"

    def build(self) -> None:
        self.data: dict | None = None
        self.loaded = False
        self.file_info: sec.FileInspection | None = None

        self.refresh_btn = kit.Button(self.actions, "Обновить", command=self.refresh, style="secondary", icon="refresh")
        self.refresh_btn.pack(side="left")
        self.update_sig_btn = kit.Button(self.actions, "Обновить базы", command=self.do_update_sigs, style="ghost")
        self.update_sig_btn.pack(side="left", padx=(S(6), 0))
        self.folder_scan_btn = kit.Button(
            self.actions, "Проверить папку", command=self.do_folder_scan, style="secondary", icon="folder"
        )
        self.folder_scan_btn.pack(side="left", padx=(S(6), 0))
        self.quick_scan_btn = kit.Button(
            self.actions, "Быстрая проверка", command=self.do_quick_scan, style="primary", icon="shield"
        )
        self.quick_scan_btn.pack(side="left", padx=(S(8), 0))

        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)
        body = self.sf.inner

        # --- Карточка 1: Windows Defender + Защита системы ---
        def_card = kit.Card(body, pad=20)
        def_card.pack(fill="x", pady=(0, S(14)))

        dhead = kit.Frame(def_card.body)
        dhead.pack(fill="x")
        kit.Label(dhead, "Windows Defender и защита системы", font="h2").pack(side="left")
        self.def_pill_box = kit.Frame(dhead)
        self.def_pill_box.pack(side="right")

        self.def_meta = kit.Label(
            def_card.body,
            "Нажмите «Обновить», чтобы проверить состояние защиты Windows.",
            font="small",
            fg="muted",
            anchor="w",
            justify="left",
        )
        self.def_meta.pack(fill="x", pady=(S(8), S(12)))
        autowrap(self.def_meta)

        self.hardening_row = kit.Frame(def_card.body)
        self.hardening_row.pack(fill="x")

        # --- Карточка 2: Инспектор одного файла ---
        file_card = kit.Card(body, pad=20)
        file_card.pack(fill="x", pady=(0, S(14)))

        fhead = kit.Frame(file_card.body)
        fhead.pack(fill="x")
        kit.Label(fhead, "Проверить файл (SHA-256, подпись, VirusTotal)", font="h2").pack(side="left")
        fbtns = kit.Frame(fhead)
        fbtns.pack(side="right")
        self.pick_file_btn = kit.Button(
            fbtns, "Выбрать файл…", command=self.do_pick_file, style="secondary", icon="search", compact=True
        )
        self.pick_file_btn.pack(side="left")
        self.vt_btn = kit.Button(
            fbtns, "Открыть в VirusTotal", command=self.open_virustotal, style="primary", compact=True
        )
        self.vt_btn.pack(side="left", padx=(S(8), 0))
        self.vt_btn.configure(state="disabled")

        self.file_box = kit.Frame(file_card.body)
        self.file_box.pack(fill="x", pady=(S(8), 0))
        self._render_file_placeholder()

        # --- Карточка 3: Аудит системы (вкладки) ---
        audit_card = kit.Card(body, pad=20)
        audit_card.pack(fill="x", pady=(0, S(8)))

        ahead = kit.Frame(audit_card.body)
        ahead.pack(fill="x", pady=(0, S(10)))
        kit.Label(ahead, "Аудит системы", font="h2").pack(side="left")
        self.audit_tab = tk.StringVar(value="heuristics")
        self.tab_box = kit.Frame(ahead)
        self.tab_box.pack(side="right")
        self._build_audit_tabs(0, 0, 0)

        self.audit_note = kit.Label(
            audit_card.body,
            "Проверяются исключения Defender, автозагрузка, планировщик, процессы из Temp/Downloads, файл hosts и внешние TCP-соединения.",
            font="small",
            fg="muted",
            anchor="w",
            justify="left",
        )
        self.audit_note.pack(fill="x", pady=(0, S(10)))
        autowrap(self.audit_note)

        self.audit_table_host = kit.Frame(audit_card.body)
        self.audit_table_host.pack(fill="x")
        self.audit_table: kit.Table | None = None
        self._render_audit_tab()

    def _build_audit_tabs(self, n_find: int, n_net: int, n_threats: int) -> None:
        for w in self.tab_box.winfo_children():
            w.destroy()
        self.seg = kit.Segmented(
            self.tab_box,
            [
                ("heuristics", f"Эвристика ({n_find})"),
                ("network", f"Сеть ({n_net})"),
                ("threats", f"Угрозы ({n_threats})"),
            ],
            self.audit_tab,
            command=self._render_audit_tab,
        )
        self.seg.pack(side="right")

    def busy_widgets(self) -> list:
        return [self.refresh_btn, self.update_sig_btn, self.folder_scan_btn, self.quick_scan_btn, self.pick_file_btn]

    def on_show(self) -> None:
        if not self.loaded and not self.app.busy:
            self.refresh()

    def on_theme(self) -> None:
        if self.audit_table is not None:
            self.audit_table.tree.tag_configure("danger", foreground=C("danger"))
        if self.data is not None:
            self._render_hardening(self.data.get("hardening") or [])

    def refresh(self) -> None:
        env = self.app.env
        reg = self.app.registry
        self.app.run_task(
            lambda _c, _p: sec.collect_security_overview(
                appdata=env.appdata,
                programdata=env.programdata,
                registry=reg,
                runner=getattr(self.app, "ps_runner", None),
            ),
            self._show,
            "Проверяю защиту Windows, исключения, сеть и эвристику…",
        )

    def _show(self, data: dict) -> None:
        self.data = data
        self.loaded = True
        d: sec.DefenderStatus = data["defender"]

        for w in self.def_pill_box.winfo_children():
            w.destroy()
        kit.Pill(self.def_pill_box, d.summary_label, tone=d.summary_tone).pack(side="right")

        if d.available:
            rt = "Вкл" if d.rt_enabled else "Выкл"
            av = "Вкл" if d.av_enabled else "Выкл"
            sig = d.sig_version or "—"
            if d.sig_updated:
                sig += f" (обновлены {d.sig_updated}" + (f", {d.sig_age} дн." if d.sig_age is not None else "") + ")"
            qscan = d.quick_scan_end or (f"{d.quick_scan_age} дн. назад" if d.quick_scan_age is not None else "нет данных")
            extra = f"  ·  Сторонний АВ: {', '.join(d.third_party_av)}" if d.third_party_av else ""
            self.def_meta.configure(
                text=f"Антивирус: {av}  ·  В реальном времени: {rt}  ·  Последняя проверка: {qscan}{extra}\nБазы сигнатур: {sig}",
                fg=C("muted"),
            )
        else:
            msg = d.error or "Windows Defender недоступен."
            if d.third_party_av:
                msg += f" Обнаружен сторонний антивирус: {', '.join(d.third_party_av)}."
            self.def_meta.configure(text=msg, fg=C("warn"))

        self._render_hardening(data.get("hardening") or [])

        findings = data.get("findings") or []
        net = data.get("network") or []
        threats = data.get("threats") or []
        self._build_audit_tabs(len(findings), len(net), len(threats))
        self._render_audit_tab()

        susp = sum(1 for f in findings if f.severity == "suspicious") + sum(1 for n in net if n.severity == "suspicious")
        self.app.set_status(
            f"Безопасность: замечаний {len(findings)}, внеш. соединений {len(net)}, подозрительных {susp}."
        )

    def _render_hardening(self, items: list[sec.HardeningItem]) -> None:
        for w in self.hardening_row.winfo_children():
            w.destroy()
        if not items:
            return
        for i, item in enumerate(items):
            tile = kit.Frame(self.hardening_row, bg="card2")
            tile.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else S(8), 0))
            self.hardening_row.columnconfigure(i, weight=1)
            inner = kit.Frame(tile, bg="card2")
            inner.pack(fill="both", expand=True, padx=S(12), pady=S(10))
            top = kit.Frame(inner, bg="card2")
            top.pack(fill="x")
            kit.Label(top, item.title, font="small_strong", bg="card2").pack(side="left")
            tone = item.status if item.status in ("ok", "warn", "danger") else "muted"
            kit.Label(top, item.value, font="small_strong", fg=tone, bg="card2").pack(side="right")
            det = kit.Label(inner, item.detail, font="small", fg="muted", bg="card2", anchor="w", justify="left")
            det.pack(fill="x", pady=(S(4), 0))
            autowrap(det)

    def _render_audit_tab(self) -> None:
        for w in self.audit_table_host.winfo_children():
            w.destroy()
        self.audit_table = None
        tab = self.audit_tab.get()
        data = self.data or {}

        if tab == "heuristics":
            findings: list[sec.SecurityFinding] = data.get("findings") or []
            if not findings:
                msg = (
                    "Подозрительных исключений Defender, автозапуска из Temp/Downloads, скриптов в планировщике "
                    "и подмен в hosts не обнаружено."
                    if self.loaded
                    else "Данные появятся после проверки."
                )
                kit.Label(
                    self.audit_table_host,
                    msg,
                    font="body",
                    fg="ok" if self.loaded else "muted",
                    anchor="w",
                    justify="left",
                ).pack(fill="x", pady=S(8))
                return
            tbl = kit.Table(
                self.audit_table_host,
                [
                    ("sev", "Оценка", 125, "w", False),
                    ("cat", "Категория", 155, "w", False),
                    ("target", "Путь / объект", 260, "w", True),
                    ("reason", "Причина", 280, "w", True),
                ],
                tree_col="Запись",
            )
            tbl.tree.configure(height=min(10, max(4, len(findings))))
            tbl.tree.column("#0", width=S(170), stretch=False)
            tbl.tree.tag_configure("danger", foreground=C("danger"))
            tbl.pack(fill="x")
            for i, f in enumerate(findings):
                tag = SEV_TONE.get(f.severity, "muted")
                tbl.tree.insert(
                    "",
                    "end",
                    iid=f"f{i}",
                    text=f.title,
                    tags=(tag,),
                    values=(f.severity_label, f.category, f.target, f.reason),
                )
            tbl.stripe()
            self.audit_table = tbl

        elif tab == "network":
            conns: list[sec.NetworkConnection] = data.get("network") or []
            if not conns:
                kit.Label(
                    self.audit_table_host,
                    "Активных внешних TCP-соединений не обнаружено." if self.loaded else "Данные появятся после проверки.",
                    font="body",
                    fg="muted",
                    anchor="w",
                ).pack(fill="x", pady=S(8))
                return
            tbl = kit.Table(
                self.audit_table_host,
                [
                    ("sev", "Оценка", 120, "w", False),
                    ("remote", "Удалённый адрес", 165, "w", False),
                    ("sig", "Подпись", 145, "w", False),
                    ("reason", "Путь / комментарий", 320, "w", True),
                ],
                tree_col="Процесс",
            )
            tbl.tree.configure(height=min(10, max(4, len(conns))))
            tbl.tree.column("#0", width=S(165), stretch=False)
            tbl.tree.tag_configure("danger", foreground=C("danger"))
            tbl.pack(fill="x")
            for i, c in enumerate(conns):
                tag = SEV_TONE.get(c.severity, "muted")
                sig_txt = c.signer if c.sig_status == "Valid" and c.signer else c.sig_status
                detail = f"{c.reason}  ({c.path})" if c.path else c.reason
                tbl.tree.insert(
                    "",
                    "end",
                    iid=f"n{i}",
                    text=f"{c.process} ({c.pid})",
                    tags=(tag,),
                    values=(c.severity_label, f"{c.remote_ip}:{c.remote_port}", sig_txt, detail),
                )
            tbl.stripe()
            self.audit_table = tbl

        else:  # threats
            threats: list[sec.ThreatRecord] = data.get("threats") or []
            if not threats:
                kit.Label(
                    self.audit_table_host,
                    "Записей об обнаруженных угрозах в журнале Windows Defender нет."
                    if self.loaded
                    else "Данные появятся после проверки.",
                    font="body",
                    fg="ok" if self.loaded else "muted",
                    anchor="w",
                ).pack(fill="x", pady=S(8))
                return
            tbl = kit.Table(
                self.audit_table_host,
                [
                    ("time", "Дата", 145, "w", False),
                    ("status", "Действие", 130, "w", False),
                    ("res", "Файл / ресурс", 380, "w", True),
                ],
                tree_col="Угроза",
            )
            tbl.tree.configure(height=min(8, max(3, len(threats))))
            tbl.tree.column("#0", width=S(210), stretch=False)
            tbl.tree.tag_configure("danger", foreground=C("danger"))
            tbl.pack(fill="x")
            for i, t in enumerate(threats):
                st = "Обезврежена" if t.action_success else ("Требует внимания" if t.action_success is False else "—")
                tag = "ok" if t.action_success else "danger"
                tbl.tree.insert(
                    "",
                    "end",
                    iid=f"t{i}",
                    text=t.name,
                    tags=(tag,),
                    values=(t.time or "—", st, "; ".join(t.resources) or "—"),
                )
            tbl.stripe()
            self.audit_table = tbl

    # --- Действия Defender ---
    def do_quick_scan(self) -> None:
        self.app.run_task(
            lambda _c, _p: sec.run_quick_scan(),
            self._after_defender_action,
            "Выполняется быстрая проверка Windows Defender…",
        )

    def do_folder_scan(self) -> None:
        folder = filedialog.askdirectory(parent=self, title="Выберите папку для проверки Windows Defender")
        if not folder:
            return
        self.app.run_task(
            lambda _c, _p: sec.run_custom_scan(folder),
            self._after_defender_action,
            f"Проверяю папку: {os.path.basename(folder) or folder}…",
        )

    def do_update_sigs(self) -> None:
        self.app.run_task(
            lambda _c, _p: sec.update_signatures(),
            self._after_defender_action,
            "Обновляю антивирусные базы Windows Defender…",
        )

    def _after_defender_action(self, result: tuple[bool, str]) -> None:
        ok, msg = result
        self.app.set_status(msg)
        if ok:
            dialogs.info(self, "Windows Defender", msg)
            self.refresh()
        else:
            dialogs.warn(self, "Windows Defender", msg)

    # --- Инспектор одного файла ---
    def _render_file_placeholder(self) -> None:
        for w in self.file_box.winfo_children():
            w.destroy()
        lbl = kit.Label(
            self.file_box,
            "Выберите любой подозрительный .exe, .dll или архив: программа посчитает SHA-256, проверит цифровую подпись "
            "и откроет готовый отчёт на VirusTotal (70+ антивирусов) в один клик.",
            font="small",
            fg="muted",
            anchor="w",
            justify="left",
        )
        lbl.pack(fill="x")
        autowrap(lbl)

    def do_pick_file(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="Выберите файл для проверки")
        if not path:
            return
        self.app.run_task(
            lambda _c, _p: sec.inspect_file(path),
            self._show_file_result,
            "Вычисляю SHA-256 и проверяю цифровую подпись…",
        )

    def _show_file_result(self, info: sec.FileInspection) -> None:
        self.file_info = info
        for w in self.file_box.winfo_children():
            w.destroy()
        if not info.exists or info.error:
            self.vt_btn.configure(state="disabled")
            kit.Label(self.file_box, info.error or "Файл не найден.", font="small", fg="warn", anchor="w").pack(anchor="w")
            return

        self.vt_btn.configure(state="normal")
        top = kit.Frame(self.file_box)
        top.pack(fill="x")
        kit.Label(top, f"{os.path.basename(info.path)}  ({_fmt_size(info.size)})", font="strong").pack(side="left")
        kit.Pill(top, info.severity_label, tone=SEV_TONE.get(info.severity, "muted")).pack(side="right")

        sig_txt = f"{info.sig_status}" + (f" · {info.signer}" if info.signer else "")
        kit.Label(self.file_box, f"Путь: {info.path}", font="small", fg="muted", anchor="w").pack(fill="x", pady=(S(4), 0))
        kit.Label(self.file_box, f"SHA-256: {info.sha256}", font="mono", fg="text", anchor="w").pack(fill="x", pady=(S(2), 0))
        kit.Label(self.file_box, f"Подпись: {sig_txt}", font="small", fg="muted", anchor="w").pack(fill="x", pady=(S(2), 0))
        reason_lbl = kit.Label(
            self.file_box, " ".join(info.reasons), font="small", fg=SEV_TONE.get(info.severity, "muted"), anchor="w", justify="left"
        )
        reason_lbl.pack(fill="x", pady=(S(4), 0))
        autowrap(reason_lbl)
        self.app.set_status(f"Файл проверен: {os.path.basename(info.path)} ({info.severity_label}).")

    def open_virustotal(self) -> None:
        if self.file_info and self.file_info.virustotal_url:
            webbrowser.open(self.file_info.virustotal_url)
