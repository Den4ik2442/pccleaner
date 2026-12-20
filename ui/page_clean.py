"""Страница «Очистка»: скан → галочки → подтверждение → отчёт."""

from __future__ import annotations

import os
import tkinter as tk

import cleaner_core as core
import fullcheck as fc
import history as hist
from cleaner_core import Category, CategoryResult, CleanReport, format_size, plural_files
from ui import dialogs, kit
from ui.base import Page, autowrap, table_card
from ui.theme import S

MAX_CHILDREN = 200
BIG_GROUP = "grp:big"
BIG_TITLE = "Большие файлы (больше 500 МБ) — отмечайте сами"


class CleanPage(Page):
    title = "Очистка"
    subtitle = "Сканирование только читает диск. Удаляется лишь отмеченное — и только после вашего подтверждения."
    icon = "clean"
    group = "Очистка"

    def build(self) -> None:
        self.checked: dict[str, bool] = {}
        self.scan_btn = kit.Button(self.actions, "Сканировать", command=self.scan, style="primary", icon="search")
        self.scan_btn.pack(side="left")
        self.clean_btn = kit.Button(
            self.actions, "Очистить выбранное", command=self.clean, style="danger", icon="trash"
        )
        self.clean_btn.pack(side="left", padx=(S(10), 0))

        bar = kit.Frame(self.content, bg="bg")
        bar.pack(fill="x", pady=(0, S(12)))
        self.dry_var = tk.BooleanVar(value=False)
        kit.Check(bar, "Пробный режим — ничего не удалять", self.dry_var).pack(side="left")
        self.permanent = tk.BooleanVar(value=not self.app.settings.get("recycle_delete", True))
        kit.Check(bar, "Удалять сразу, минуя корзину", self.permanent, command=self._permanent_changed).pack(
            side="left", padx=(S(18), 0)
        )
        self.big_checked: set[int] = set()
        self.total_lbl = kit.Label(bar, "", font="strong", fg="accent")
        self.total_lbl.pack(side="right")

        card, self.table = table_card(
            self.content,
            [
                ("size", "Размер", 110, "e", False),
                ("count", "Файлов", 90, "e", False),
                ("note", "Примечание", 300, "w", True),
            ],
            tree_col="Категория (клик — отметить)",
        )
        card.pack(fill="both", expand=True)
        self.tree = t = self.table.tree
        t.tag_configure("blocked", foreground=kit.C("faint"))
        t.bind("<Button-1>", self._on_click)
        t.bind("<space>", self._on_space)
        t.bind("<<TreeviewSelect>>", self._on_select)
        self.detail = kit.Label(
            self.content,
            "Нажмите «Сканировать»: скан только читает диск.",
            font="small",
            fg="muted",
            justify="left",
            anchor="w",
        )
        self.detail.pack(fill="x", pady=(S(12), 0))
        autowrap(self.detail)
        self._placeholder()

    def busy_widgets(self) -> list:
        return [self.scan_btn]

    def refresh_state(self) -> None:
        ready = self.app.scan_results or self.big_checked
        self.clean_btn.configure(state="normal" if (not self.app.busy and ready) else "disabled")

    def on_theme(self) -> None:
        for cid in list(self.checked):
            if self.tree.exists(cid):
                self.tree.item(cid, image=kit.checkbox_image(self.tree, self.checked[cid]))
        if not self.app.scan_results:
            self._placeholder()

    def _groups(self) -> list[str]:
        return list(dict.fromkeys(c.group for c in core.CATEGORIES))

    def _placeholder(self) -> None:
        self.table.clear()
        for g in self._groups():
            self.tree.insert("", "end", iid=f"grp:{g}", text=g, open=True, tags=("group",), values=("", "", ""))
            for cat in core.CATEGORIES:
                if cat.group == g:
                    note = "нужен администратор" if cat.requires_admin else ""
                    self.tree.insert(
                        f"grp:{g}",
                        "end",
                        iid=cat.id,
                        text=f"  {cat.title}",
                        values=("—", "—", note),
                        image=kit.checkbox_image(self.tree, False),
                        tags=("muted",),
                    )
        self.table.stripe()

    # ------------------------------------------------------------ скан
    def scan(self) -> None:
        def work(cancel, progress):
            res = core.scan_all(core.CATEGORIES, self.app.env, self.app.platform, cancel, progress)
            home = self.app.env.home
            large = core.find_large_files(home, cancel=cancel, progress=progress).files if home else []
            return res, large

        def done(out) -> None:
            res, self.app.large_files = out
            self.app.notify_data("large")
            self._show(res)

        self.app.run_task(work, done, "Сканирую…")

    def _label(self, cat: Category) -> str:
        extra = "   · админ" if cat.requires_admin else ""
        extra += "   · в Корзину" if cat.recycle_only else ""
        return f"  {cat.title}{extra}"

    def _note(self, cat: Category, r: CategoryResult) -> str:
        if r.blocked_reason:
            return r.blocked_reason
        parts = []
        if r.cancelled:
            parts.append("скан прерван — показано не всё")
        if cat.partly_admin and not self.app.is_admin:
            parts.append("часть путей требует администратора")
        if r.young_count:
            parts.append(f"свежие ({r.young_count}) не тронем")
        if cat.warning:
            parts.append("⚠ см. подробности ниже")
        if not parts and not r.total_size and cat.kind == "files":
            parts.append("пусто — чистить нечего")
        return " · ".join(parts)

    def _show(self, res: dict[str, CategoryResult]) -> None:
        self.app.scan_results = res
        self.table.clear()
        self.checked.clear()
        for g in self._groups():
            gid = f"grp:{g}"
            cats = [c for c in core.CATEGORIES if c.group == g and c.id in res]
            if not cats:
                continue
            gsize = sum(res[c.id].total_size for c in cats)
            self.tree.insert(
                "", "end", iid=gid, text=g, open=True, tags=("group",), values=(format_size(gsize), "", "")
            )
            for cat in cats:
                r = res[cat.id]
                blocked = bool(r.blocked_reason)
                on = cat.default_checked and not blocked and r.total_size > 0
                self.checked[cat.id] = on
                count = "—" if cat.kind == "recycle" and not r.count else str(r.count)
                self.tree.insert(
                    gid,
                    "end",
                    iid=cat.id,
                    text=self._label(cat),
                    values=(format_size(r.total_size), count, self._note(cat, r)),
                    image=kit.checkbox_image(self.tree, on),
                    tags=("blocked",) if blocked else (),
                )
                for f in sorted(r.files, key=lambda x: -x.size)[:MAX_CHILDREN]:
                    self.tree.insert(
                        cat.id, "end", text="    " + f.path, values=(format_size(f.size), "", ""), tags=("muted",)
                    )
                if len(r.files) > MAX_CHILDREN:
                    self.tree.insert(
                        cat.id,
                        "end",
                        text=f"    … и ещё {plural_files(len(r.files) - MAX_CHILDREN)}",
                        values=("", "", ""),
                        tags=("faint",),
                    )
        self._show_large()
        self.table.stripe()
        done = "Сканирование отменено." if self.app.cancel.is_set() else "Сканирование завершено."
        self.app.set_status(f"{done} Отметьте нужное и нажмите «Очистить выбранное».")
        self._update_total()
        self.app.notify_data("scan")
        self.app._refresh()

    # ------------------------------------------------------------ галочки
    def _toggle(self, cat_id: str) -> None:
        r = self.app.scan_results.get(cat_id)
        cat = core.CATEGORY_BY_ID[cat_id]
        if r is None:
            return
        if r.blocked_reason:
            self.app.set_status(f"«{cat.title}»: {r.blocked_reason}.")
            return
        self.checked[cat_id] = not self.checked.get(cat_id, False)
        self.tree.item(cat_id, image=kit.checkbox_image(self.tree, self.checked[cat_id]))
        self._update_total()

    def _show_large(self) -> None:
        self.big_checked = set()
        files = self.app.large_files or []
        if not files:
            return
        self.tree.insert("", "end", iid=BIG_GROUP, text=BIG_TITLE, open=True, tags=("group",),
                         values=(format_size(sum(f.size for f in files)), "", ""))  # fmt: skip
        for i, f in enumerate(files):
            why = fc.large_forbidden(f.path, self.app.env)
            self.tree.insert(BIG_GROUP, "end", iid=f"big:{i}", text="  " + f.path,
                             values=(format_size(f.size), "", f"не удаляем: {why}" if why else ""),
                             image=kit.checkbox_image(self.tree, False), tags=("blocked",) if why else ())  # fmt: skip

    def _toggle_big(self, iid: str) -> None:
        i = int(iid.split(":")[1])
        if fc.large_forbidden(self.app.large_files[i].path, self.app.env):
            return
        self.big_checked ^= {i}
        self.tree.item(iid, image=kit.checkbox_image(self.tree, i in self.big_checked))
        self._update_total()
        self.refresh_state()

    def _permanent_changed(self) -> None:
        if self.permanent.get() and not dialogs.confirm(
            self.app, "Удалять мимо корзины?", "Отмеченные крупные файлы будут удаляться навсегда: вернуть их "
            "будет нельзя.", ok="Да, навсегда", danger=True,
        ):  # fmt: skip
            self.permanent.set(False)

    def _on_click(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if iid.startswith("big:"):
            self._toggle_big(iid)
            return
        if not iid or iid not in core.CATEGORY_BY_ID:
            return
        if "indicator" in self.tree.identify_element(event.x, event.y):
            return
        if self.tree.identify_column(event.x) == "#0":
            self._toggle(iid)

    def _on_space(self, _e: tk.Event) -> str:
        sel = self.tree.selection()
        if sel and sel[0] in core.CATEGORY_BY_ID:
            self._toggle(sel[0])
        elif sel and sel[0].startswith("big:"):
            self._toggle_big(sel[0])
        return "break"

    def _on_select(self, _e: tk.Event) -> None:
        sel = self.tree.selection()
        cat = core.CATEGORY_BY_ID.get(sel[0]) if sel else None
        if cat is None:
            return
        text = cat.description
        if cat.warning:
            text += "\n⚠ " + cat.warning
        r = self.app.scan_results.get(cat.id)
        if r and r.young_count:
            text += (
                f"\nФайлы моложе часа ({r.young_count}, {format_size(r.young_size)}) не удаляются: "
                "они могут быть нужны программам, которые работают прямо сейчас."
            )
        if r and r.notes:
            text += "\n" + "\n".join(r.notes[:3])
        self.detail.configure(text=text)

    def selected(self) -> list[Category]:
        return [c for c in core.CATEGORIES if self.checked.get(c.id)]

    def _update_total(self) -> None:
        res = self.app.scan_results
        sel = [c for c in self.selected() if c.id in res]
        size = sum(res[c.id].total_size for c in sel)
        cnt = sum(res[c.id].count for c in sel if c.kind == "files")
        big = [self.app.large_files[i] for i in self.big_checked]
        size += sum(f.size for f in big)
        cnt += len(big)
        self.total_lbl.configure(text=f"Выбрано: {format_size(size)} ({plural_files(cnt)})" if sel or big else "")

    # ------------------------------------------------------------ очистка
    def clean(self) -> None:
        res = self.app.scan_results
        sel = [c for c in self.selected() if c.id in res]
        big = [self.app.large_files[i].path for i in sorted(self.big_checked)]
        if big and not self._delete_big(big, bool(sel)):
            return
        if not sel:
            if big:
                return
            dialogs.info(self.app, "Ничего не отмечено", "Отметьте категории галочками и повторите.")
            return
        dry = self.dry_var.get()
        size = sum(res[c.id].total_size for c in sel)
        lines = [
            f"• {c.title} — {format_size(res[c.id].total_size)}" + (" (в Корзину)" if c.recycle_only else "")
            for c in sel
        ]
        warns = [f"⚠ {c.title}: {c.warning}" for c in sel if c.warning]
        text = (
            (
                "Пробный режим: ничего не будет удалено.\n\n"
                if dry
                else f"Будет удалено примерно {format_size(size)}:\n\n"
            )
            + "\n".join(lines)
            + ("\n\n" + "\n".join(warns) if warns else "")
            + "\n\nЛичные файлы (документы, фото, загрузки, рабочий стол) не затрагиваются."
        )
        if not dialogs.confirm(
            self.app,
            "Пробный запуск?" if dry else "Очистить выбранное?",
            text,
            ok="Запустить пробный режим" if dry else "Очистить",
            danger=not dry,
        ):
            return

        def work(cancel, progress):
            return core.clean_selected(
                sel,
                res,
                self.app.env,
                self.app.platform,
                dry_run=dry,
                cancel=cancel,
                progress=progress,
                log_path=self.app.log_path(),
            )

        self.app.run_task(work, lambda reps: self._report(reps, dry), "Очищаю…")

    def _delete_big(self, paths: list[str], more: bool) -> bool:
        """Крупные файлы — отдельное подтверждение. False — пользователь передумал."""
        if self.dry_var.get():
            self.app.set_status("Пробный режим: крупные файлы не трогаем.")
            return True
        forever = bool(self.permanent.get())
        body = "\n".join(paths[:20]) + ("\n…" if len(paths) > 20 else "")
        body += "\n\nФайлы удалятся НАВСЕГДА, мимо корзины." if forever else "\n\nФайлы уйдут в Корзину."
        if not dialogs.confirm(self.app, f"Удалить крупные файлы ({len(paths)})?", body, ok="Удалить", danger=True):
            return False
        done, failed = fc.delete_large(paths, self.app.env, self.app.platform, forever)
        if done:
            freed = sum(s for _p, s in done)
            self.app.history.record("manual", [hist.Item("large", freed, len(done), len(failed))])
            self.app.notify_data("history")
        gone = {p for p, _s in done}
        self.app.large_files = [f for f in self.app.large_files if f.path not in gone]
        if self.tree.exists(BIG_GROUP):
            self.tree.delete(BIG_GROUP)
        self._show_large()
        self._update_total()
        text = f"Крупных файлов удалено: {len(done)}" + (f", не удалось: {len(failed)}" if failed else "")
        self.app.set_status(text)
        if failed or not more:
            dialogs.info(self.app, "Крупные файлы", text + "".join(f"\n{p}: {w}" for p, w in list(failed.items())[:10]))
        return True

    def _report(self, reps: list[CleanReport], dry: bool) -> None:
        freed = sum(r.freed for r in reps)
        skipped = [s for r in reps for s in r.skipped]
        young = sum(r.young_count for r in reps)
        if not dry:
            self.app.history.record("manual", hist.items_from_reports(reps))
            self.app.notify_data("history")
        out = []
        for r in reps:
            out.append(f"{core.CATEGORY_BY_ID[r.category_id].title}: {format_size(r.freed)}, элементов: {r.deleted}")
            out += [f"    ℹ {n}" for n in r.notes]
            if r.young_count:
                out.append(
                    f"    ℹ не тронуты свежие файлы (моложе часа — могут быть нужны работающим программам): "
                    f"{r.young_count}, {format_size(r.young_size)}"
                )
        if skipped:
            out.append("\nПочему пропущены файлы:")
            out += [f"    • {reason} — {n}" for reason, n in core.skip_summary(skipped)]
            out.append("    Занятые файлы обычно освобождаются после закрытия программы или перезагрузки.")
            out.append("\nПропущено (подробно):")
            out += [f"    {s.path}\n        причина: {s.reason}" for s in skipped[:300]]
            if len(skipped) > 300:
                out.append(f"    … и ещё {len(skipped) - 300}")
        if any(r.cancelled for r in reps):
            out.append("\nОперация была отменена до завершения.")
        if not dry and self.app.env.log_dir:
            out.append(f"\nЖурнал удалённого: {os.path.join(self.app.env.log_dir, 'cleanup.log')}")
        dialogs.report(
            self.app,
            "Отчёт об очистке",
            "\n".join(out),
            sub=("Пробный запуск: можно освободить " if dry else "Освобождено: ")
            + format_size(freed)
            + (f" · пропущено: {len(skipped)}" if skipped else " · без пропусков")
            + (f" · свежих не тронуто: {young}" if young else ""),
            sub_tone="warn" if skipped else "ok",
        )
        if not dry:
            self.after(300, self.scan)
