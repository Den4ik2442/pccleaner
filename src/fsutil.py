"""Общие утилиты файловой системы: ссылки/junction, облачные файлы, размеры. Без сети."""

from __future__ import annotations

import fnmatch
import os
import stat
import threading
from collections.abc import Callable

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
CLOUD_MASK = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS

ProgressCb = Callable[[int, int, str], None]


class Cancelled(Exception):
    pass


def check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled


def norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def is_within(child: str, parent: str) -> bool:
    """True, если child лежит строго внутри parent (оба пути уже должны быть realpath)."""
    c, p = norm(child), norm(parent)
    if c == p:
        return False
    try:
        return os.path.commonpath([c, p]) == p
    except ValueError:  # разные диски
        return False


def attrs(st: os.stat_result) -> int:
    return getattr(st, "st_file_attributes", 0)


def is_cloud_tag(tag: int) -> bool:
    """IO_REPARSE_TAG_CLOUD и его варианты 0x9000x01A (OneDrive Files On-Demand)."""
    return (tag & 0xFFFF0FFF) == 0x9000001A


def _reparse_is_link(st: os.stat_result) -> bool:
    a = attrs(st)
    if not a & FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    tag = getattr(st, "st_reparse_tag", 0)
    if tag:
        return not is_cloud_tag(tag)
    return not (a & CLOUD_MASK)


def is_link_like(entry: os.DirEntry[str]) -> bool:
    """Симлинк, junction или другая точка повторного анализа. Облачные заглушки OneDrive — не ссылки."""
    try:
        if entry.is_symlink():
            return True
        is_junction = getattr(entry, "is_junction", None)
        if is_junction is not None and is_junction():
            return True
        return _reparse_is_link(entry.stat(follow_symlinks=False))
    except OSError:
        return True  # не смогли понять — считаем опасным


def path_is_link_like(path: str) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    return _reparse_is_link(st)


def is_cloud_only(st: os.stat_result) -> bool:
    """Файл OneDrive «только в облаке»: на диске его нет, читать — значит скачивать."""
    return bool(attrs(st) & CLOUD_MASK)


def match(name: str, patterns: tuple[str, ...] | None) -> bool:
    if not patterns:
        return True
    n = name.lower()
    return any(fnmatch.fnmatchcase(n, p.lower()) for p in patterns)


def format_size(n: int | float) -> str:
    n = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024 or unit == "ТБ":
            return f"{int(n)} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ТБ"


def plural(n: int, one: str, few: str, many: str) -> str:
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return f"{n} {one}"
    if 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        return f"{n} {few}"
    return f"{n} {many}"


def plural_files(n: int) -> str:
    return plural(n, "файл", "файла", "файлов")
