"""Режим ``--auto``: тихая очистка по расписанию без окна и без консоли.

* Только категории из settings.json, и только разрешённые для автоочистки
  (без админа; корзина, дубликаты, удаление в корзину и очистка памяти — никогда).
* Права администратора принудительно не используются, даже если они есть.
* Никаких print(): у pythonw/exe без консоли нет stdout. Всё пишется в журнал.
"""

from __future__ import annotations

import os
import traceback
from collections.abc import Callable
from datetime import datetime

import history as hist
import settings as cfg
from cleaner_core import CATEGORY_BY_ID, Env, clean_selected, format_size, scan_all
from winapi import NullPlatform


class AutoPlatform:
    """Обёртка: без админа, корзину не трогает ни при каких условиях."""

    def __init__(self, inner: NullPlatform):
        self._inner = inner

    def is_admin(self) -> bool:
        return False

    def running_processes(self) -> set[str] | None:
        return self._inner.running_processes()

    def recycle_query(self) -> tuple[int, int] | None:
        return None

    def recycle_empty(self) -> bool:
        raise PermissionError("автоочистка не трогает корзину")

    def recycle_files(self, paths: list[str]) -> dict[str, str | None]:
        return {p: "автоочистка не перемещает файлы в корзину" for p in paths}


def _log(env: Env, text: str) -> None:
    if not env.log_dir:
        return
    try:
        os.makedirs(env.log_dir, exist_ok=True)
        with open(os.path.join(env.log_dir, "auto.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{text}\n")
    except OSError:
        pass


def run_auto(
    env: Env | None = None,
    platform: NullPlatform | None = None,
    notify: Callable[[str, str], bool] | None = None,
) -> int:
    env = env or Env.from_system()
    if platform is None:
        import winapi

        platform = winapi.default_platform()
    if notify is None:
        import winapi

        notify = winapi.notify
    try:
        data = cfg.load(cfg.settings_path(env.log_dir))
        cats = [CATEGORY_BY_ID[c] for c in data["auto_categories"] if c in cfg.AUTO_ALLOWED]
        if not cats:
            _log(env, "AUTO\tнет выбранных категорий")
            return 0
        plat = AutoPlatform(platform)
        results = scan_all(cats, env, plat)  # type: ignore[arg-type]
        reports = clean_selected(
            cats,
            results,
            env,
            plat,
            dry_run=False,  # type: ignore[arg-type]
            log_path=os.path.join(env.log_dir, "cleanup.log") if env.log_dir else None,
        )
        freed = sum(r.freed for r in reports)
        skipped = sum(len(r.skipped) for r in reports)
        blocked = [
            CATEGORY_BY_ID[r.category_id].title
            for r in reports
            if r.notes and r.deleted == 0 and r.freed == 0 and any("пропущена" in n for n in r.notes)
        ]
        h = hist.History(hist.history_path(env.log_dir))
        run_id = h.record("auto", hist.items_from_reports(reports))
        text = f"Освобождено {format_size(freed)}."
        if skipped:
            text += f" Пропущено занятых файлов: {skipped}."
        if blocked:
            text += f" Пропущено (программа запущена): {len(blocked)}."
        _log(env, f"AUTO\t{freed}\t{skipped}\t{text}")
        shown = False
        try:
            shown = bool(notify("PC Cleaner — автоочистка", text))
        except Exception:
            shown = False
        if not shown and run_id is not None:
            h.set_note(run_id, "уведомление не показано")
        return 0
    except Exception:
        _log(env, "AUTO_ERROR\t" + traceback.format_exc().replace("\n", " | "))
        return 1
