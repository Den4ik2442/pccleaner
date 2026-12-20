"""Страница «Советы»: офлайн-помощник на правилах + необязательная локальная нейросеть (Ollama)."""

from __future__ import annotations

import os
import shutil
import tkinter as tk

import advisor
import cleaner_core as core
import ollama_client
from ui import dialogs, kit
from ui.base import Page, autowrap
from ui.theme import S

LEVEL = {"good": ("check", "ok"), "info": ("info", "accent"), "warn": ("warn", "warn")}
SECTIONS = {"disk": "Диск", "memory": "Память", "scan": "Мусор", "large": "Большие файлы", "startup": "Автозагрузка"}


class AdvicePage(Page):
    title = "Советы"
    subtitle = "Подсказки на основе того, что вы уже проверили в программе. Работает офлайн на встроенной базе знаний."
    icon = "advice"
    group = "Журнал"

    def build(self) -> None:
        self.refresh_btn = kit.Button(
            self.actions, "Обновить советы", command=self.refresh, style="primary", icon="refresh"
        )
        self.refresh_btn.pack(side="left")
        self.answers: list[tuple[str, str]] = []

        ai = kit.Card(self.content, pad=14)
        ai.pack(side="bottom", fill="x", pady=(S(12), 0))
        row = kit.Frame(ai.body)
        row.pack(fill="x")
        txt = kit.Frame(row)
        txt.pack(side="left", fill="x", expand=True)
        kit.Label(txt, "Локальная нейросеть (необязательно)", font="strong").pack(anchor="w")
        note = kit.Label(
            txt,
            "Запрос идёт только на 127.0.0.1:11434 (этот компьютер), без путей к личным файлам.",
            font="small",
            fg="muted",
            anchor="w",
            justify="left",
        )
        note.pack(fill="x")
        autowrap(note, pad=S(20))
        self.ask_btn = kit.Button(row, "Спросить", command=self.ask, style="secondary", icon="advice")
        self.ask_btn.pack(side="right")
        self.model = tk.StringVar(value=self.app.settings.get("ollama_model") or "")
        self.model_field = kit.Field(row, self.model, width=16, values=[])
        self.model_field.pack(side="right", padx=(0, S(10)))
        kit.Label(row, "Модель", font="small", fg="muted").pack(side="right", padx=(0, S(10)))

        self.sf = kit.ScrollFrame(self.content, bg="bg")
        self.sf.pack(fill="both", expand=True)
        self.inner = self.sf.inner

    def busy_widgets(self) -> list:
        return [self.refresh_btn, self.ask_btn]

    def on_show(self) -> None:
        self.refresh()

    def on_theme(self) -> None:
        self.refresh()

    def _disk_usage(self) -> tuple[int, int] | None:
        if self.app.disk_usage:
            return self.app.disk_usage
        base = self.app.env.windir or self.app.env.home or os.sep
        try:
            du = shutil.disk_usage(os.path.splitdrive(base)[0] + os.sep if os.name == "nt" else base)
            return du.total, du.free
        except OSError:
            return None

    def tips(self) -> list[advisor.Tip]:
        titles = {c.id: c.title for c in core.CATEGORIES}
        tips: list[advisor.Tip] = []
        du = self._disk_usage()
        disk_node = self.app.disk_result.root if self.app.disk_result else None
        tips += advisor.tips_for_disk(disk_node, *(du or (None, None)))
        tips += advisor.tips_for_scan(self.app.scan_results, titles)
        tips += advisor.tips_for_large(self.app.large_files)
        tips += advisor.tips_for_startup(self.app.startup_entries)
        tips += advisor.tips_for_memory(self.app.memory_snapshot, self.app.memory_processes)
        return tips

    def _card(self, title: str) -> kit.Frame:
        card = kit.Card(self.inner, pad=18)
        card.pack(fill="x", pady=(0, S(12)), padx=(0, S(8)))
        kit.Label(card.body, title, font="h2").pack(anchor="w", pady=(0, S(6)))
        return card.body

    def _row(self, parent: kit.Frame, icon: str, tone: str, title: str, text: str, text_fg: str = "muted") -> None:
        row = kit.Frame(parent)
        row.pack(fill="x", pady=S(6))
        tk.Label(row, image=kit.icon_image(row, icon, 20, tone, stroke=2.0), bg=kit.C(row._bgrole), bd=0).pack(
            side="left", anchor="n", padx=(0, S(12)), pady=(S(1), 0)
        )  # type: ignore[attr-defined]
        col = kit.Frame(row)
        col.pack(side="left", fill="x", expand=True)
        if title:
            t = kit.Label(col, title, font="strong", justify="left", anchor="w")
            t.pack(fill="x")
            autowrap(t)
        if text:
            b = kit.Label(col, text, font="body", fg=text_fg, justify="left", anchor="w")
            b.pack(fill="x", pady=(S(2), 0))
            autowrap(b)

    def refresh(self) -> None:
        for w in self.inner.winfo_children():
            w.destroy()
        tips = self.tips()
        shown = False
        for src, name in SECTIONS.items():
            group = [x for x in tips if x.source == src]
            if not group:
                continue
            shown = True
            body = self._card(name)
            for tip in group:
                icon, tone = LEVEL.get(tip.level, LEVEL["info"])
                self._row(body, icon, tone, tip.title, tip.text)
        missing = []
        if not self.app.scan_results:
            missing.append("«Очистка → Сканировать»")
        if not self.app.startup_entries:
            missing.append("«Автозагрузка»")
        if not self.app.disk_result:
            missing.append("«Анализ диска»")
        if not self.app.memory_snapshot:
            missing.append("«Память»")
        if missing:
            body = self._card("Чтобы советы были точнее" if shown else "Пока нечего советовать")
            self._row(body, "info", "accent", "", "Откройте и выполните: " + ", ".join(missing) + ".")
        for model, answer in self.answers:
            body = self._card(f"Ответ локальной нейросети · {model}")
            self._row(body, "advice", "accent", "", answer, text_fg="text")

    def summary(self) -> str:
        titles = {c.id: c.title for c in core.CATEGORIES}
        du = self._disk_usage() or (None, None)
        return advisor.build_llm_summary(
            self.app.scan_results,
            titles,
            self.app.large_files,
            self.app.startup_entries,
            du[0],
            du[1],
            self.app.disk_result.root if self.app.disk_result else None,
            self.app.memory_snapshot,
            self.app.memory_processes,
        )

    def ask(self) -> None:
        summary = self.summary()
        if not dialogs.confirm(
            self.app,
            "Отправить сводку локальной нейросети?",
            f"Будет отправлено на 127.0.0.1 (этот компьютер):\n\n{summary[:1500]}",
            ok="Отправить",
            kind="info",
        ):
            return
        preferred = self.model.get().strip()

        def work(_c, _p):
            try:
                models = ollama_client.list_models()
            except ollama_client.OllamaError as e:
                return ("noollama", str(e), [])
            model = ollama_client.pick_model(models, preferred)
            if not model:
                return ("nomodel", "", models)
            try:
                return ("ok", ollama_client.ask(summary, model), models, model)
            except ollama_client.OllamaError as e:
                return ("err", str(e), models)

        self.app.run_task(work, self._show_answer, "Спрашиваю локальную нейросеть…")

    def _show_answer(self, res: tuple) -> None:
        kind = res[0]
        if res[2] if len(res) > 2 else None:
            self.model_field.set_values(res[2])
        if kind == "noollama":
            dialogs.info(
                self.app,
                "Ollama не запущена на этом компьютере",
                "Установите её с ollama.com и выполните: ollama pull qwen2.5:1.5b\n"
                "Без неё советы работают на правилах.",
            )
            return
        if kind == "nomodel":
            dialogs.info(self.app, "В Ollama нет моделей", "Выполните: ollama pull qwen2.5:1.5b")
            return
        if kind == "err":
            dialogs.error(self.app, "Нейросеть не ответила", str(res[1]))
            return
        _k, answer, _models, model = res
        self.model.set(model)
        self.app.settings["ollama_model"] = model
        self.app.save_settings()
        self.answers.append((model, answer.strip()))
        self.refresh()
        self.app.set_status("Ответ получен.")
