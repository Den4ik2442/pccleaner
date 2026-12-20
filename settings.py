"""Настройки в %LOCALAPPDATA%\\PCCleaner\\settings.json (обычный JSON, можно читать глазами)."""

from __future__ import annotations

import contextlib
import json
import os
import re

from cleaner_core import CATEGORIES, CATEGORY_BY_ID, Category

# Никогда не чистятся автоматически: корзина, удаление в корзину, всё, что требует админа.
AUTO_NEVER = frozenset({"recycle", "old_installers", "prefetch", "wu_download", "win_temp", "old_logs"})


def auto_allowed(cat: Category) -> bool:
    return cat.id not in AUTO_NEVER and cat.kind == "files" and not cat.recycle_only and not cat.requires_admin


AUTO_ALLOWED: tuple[str, ...] = tuple(c.id for c in CATEGORIES if auto_allowed(c))
AUTO_DEFAULT: tuple[str, ...] = (
    "user_temp",
    "wer",
    "shader_cache",
    "browser_chrome",
    "browser_edge",
    "browser_yandex",
    "browser_opera",
    "browser_firefox",
)

DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
DAYS_RU = dict(
    zip(DAYS, ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"), strict=True)
)

DEFAULTS: dict = {
    "auto_categories": list(AUTO_DEFAULT),
    "dup_min_size_mb": 1,
    "schedule": {"freq": "WEEKLY", "day": "SUN", "time": "12:00"},
    "ollama_model": "",
    # автообновление через GitHub Releases (2.6)
    "update_repo": "Den4ik2442/pccleaner",
    "auto_check_updates": True,
    "last_update_check": "",
    # 2.7: режим меню — "simple" (4 пункта) или "expert" (6 разделов со вкладками)
    "ui_mode": "simple",
    # 2.7: крупные файлы удаляются через Корзину (можно выключить в Настройках)
    "recycle_delete": True,
}

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def sanitize(data: object) -> dict:
    out = json.loads(json.dumps(DEFAULTS))
    if not isinstance(data, dict):
        return out
    cats = data.get("auto_categories")
    if isinstance(cats, list):
        out["auto_categories"] = [c for c in dict.fromkeys(cats) if isinstance(c, str) and c in AUTO_ALLOWED]
    mb = data.get("dup_min_size_mb")
    if isinstance(mb, (int, float)) and 0 <= mb <= 100_000:
        out["dup_min_size_mb"] = mb
    sch = data.get("schedule")
    if isinstance(sch, dict):
        if sch.get("freq") in ("DAILY", "WEEKLY"):
            out["schedule"]["freq"] = sch["freq"]
        if sch.get("day") in DAYS:
            out["schedule"]["day"] = sch["day"]
        if isinstance(sch.get("time"), str) and _TIME_RE.match(sch["time"]):
            out["schedule"]["time"] = sch["time"]
    if isinstance(data.get("ollama_model"), str):
        out["ollama_model"] = data["ollama_model"][:100]
    repo = data.get("update_repo")
    if isinstance(repo, str):
        from updater import normalize_repo

        norm = normalize_repo(repo)
        if norm:
            out["update_repo"] = norm
    if isinstance(data.get("auto_check_updates"), bool):
        out["auto_check_updates"] = data["auto_check_updates"]
    if isinstance(data.get("recycle_delete"), bool):
        out["recycle_delete"] = data["recycle_delete"]
    if data.get("ui_mode") in ("simple", "expert"):
        out["ui_mode"] = data["ui_mode"]
    last = data.get("last_update_check")
    if isinstance(last, str) and len(last) <= 40:
        out["last_update_check"] = last
    return out


def settings_path(log_dir: str | None) -> str | None:
    return os.path.join(log_dir, "settings.json") if log_dir else None


def load(path: str | None) -> dict:
    if not path:
        return sanitize(None)
    try:
        with open(path, encoding="utf-8") as fh:
            return sanitize(json.load(fh))
    except (OSError, ValueError):
        return sanitize(None)


def save(path: str | None, data: dict) -> bool:
    if not path:
        return False
    clean = sanitize(data)
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(clean, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        return False


def auto_categories(data: dict) -> list[Category]:
    return [CATEGORY_BY_ID[c] for c in sanitize(data)["auto_categories"]]
