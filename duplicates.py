"""Поиск дубликатов: размер → частичный хеш → полный SHA-256. Удаление только в Корзину.

Правила:
* симлинки/junction и облачные файлы OneDrive «только в облаке» пропускаются
  (читать их — значит скачивать из интернета);
* в каждой группе хотя бы один файл всегда остаётся — отметить все нельзя;
* перед перемещением в Корзину хеш удаляемого и оставляемого файла проверяется заново.
"""

from __future__ import annotations

import hashlib
import os
import stat
import threading
from collections import defaultdict
from dataclasses import dataclass, field

from fsutil import Cancelled, ProgressCb, check_cancel, is_cloud_only, is_link_like, norm, path_is_link_like
from winapi import NullPlatform

PARTIAL_BYTES = 64 * 1024
CHUNK = 1024 * 1024


@dataclass
class DupFile:
    path: str
    size: int
    mtime: float


@dataclass
class DupGroup:
    size: int
    digest: str
    files: list[DupFile]

    @property
    def wasted(self) -> int:
        return self.size * (len(self.files) - 1)


@dataclass
class DupScanResult:
    groups: list[DupGroup] = field(default_factory=list)
    files_scanned: int = 0
    cloud_skipped: int = 0
    links_skipped: int = 0
    errors: int = 0
    cancelled: bool = False

    @property
    def wasted(self) -> int:
        return sum(g.wasted for g in self.groups)


@dataclass
class DupDeleteReport:
    moved: int = 0
    freed: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False


def _hash_file(path: str, cancel: threading.Event | None = None, limit: int | None = None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        if limit is not None:
            h.update(fh.read(limit))
            try:
                size = os.fstat(fh.fileno()).st_size
                if size > 2 * limit:
                    fh.seek(-limit, os.SEEK_END)
                    h.update(fh.read(limit))
            except OSError:
                pass
            return h.hexdigest()
        while True:
            check_cancel(cancel)
            block = fh.read(CHUNK)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def partial_hash(path: str) -> str:
    return _hash_file(path, limit=PARTIAL_BYTES)


def full_hash(path: str, cancel: threading.Event | None = None) -> str:
    return _hash_file(path, cancel)


def _collect(roots: list[str], min_size: int, res: DupScanResult, cancel, progress) -> dict[int, list[DupFile]]:
    by_size: dict[int, list[DupFile]] = defaultdict(list)
    seen: set[str] = set()
    stack = [r for r in roots if os.path.isdir(r)]
    dirs = 0
    while stack:
        check_cancel(cancel)
        d = stack.pop()
        dirs += 1
        if progress and dirs % 50 == 0:
            progress(0, 0, f"Собираю список файлов… папок: {dirs}, файлов: {res.files_scanned}")
        try:
            it = os.scandir(d)
        except OSError:
            res.errors += 1
            continue
        with it:
            for e in it:
                try:
                    if is_link_like(e):
                        res.links_skipped += 1
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                        continue
                    if not e.is_file(follow_symlinks=False):
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    res.errors += 1
                    continue
                if is_cloud_only(st):
                    res.cloud_skipped += 1
                    continue
                if st.st_size < min_size or st.st_size == 0:
                    continue
                key = norm(os.path.realpath(e.path))
                if key in seen:  # папки пересекаются
                    continue
                seen.add(key)
                res.files_scanned += 1
                by_size[st.st_size].append(DupFile(e.path, st.st_size, st.st_mtime))
    return by_size


def find_duplicates(
    roots: list[str],
    min_size: int = 1024 * 1024,
    cancel: threading.Event | None = None,
    progress: ProgressCb | None = None,
) -> DupScanResult:
    res = DupScanResult()
    try:
        by_size = _collect(roots, max(1, min_size), res, cancel, progress)
        candidates = [fs for fs in by_size.values() if len(fs) > 1]
        total = sum(len(fs) for fs in candidates)
        done = 0
        for files in candidates:
            by_partial: dict[str, list[DupFile]] = defaultdict(list)
            for f in files:
                check_cancel(cancel)
                done += 1
                if progress and done % 10 == 0:
                    progress(done, total * 2, f"Сравниваю начало файлов: {done}/{total}")
                try:
                    by_partial[partial_hash(f.path)].append(f)
                except OSError:
                    res.errors += 1
            for same in by_partial.values():
                if len(same) < 2:
                    continue
                by_full: dict[str, list[DupFile]] = defaultdict(list)
                for f in same:
                    check_cancel(cancel)
                    if progress:
                        progress(total + done, total * 2, f"Полный SHA-256: {os.path.basename(f.path)}")
                    try:
                        by_full[full_hash(f.path, cancel)].append(f)
                    except OSError:
                        res.errors += 1
                for digest, group in by_full.items():
                    if len(group) > 1:
                        group.sort(key=lambda x: (x.mtime, len(x.path), x.path))
                        res.groups.append(DupGroup(group[0].size, digest, group))
    except Cancelled:
        res.cancelled = True
    res.groups.sort(key=lambda g: g.wasted, reverse=True)
    return res


# --------------------------------------------------------------------------- #
# Выбор
# --------------------------------------------------------------------------- #
def auto_select_keep_oldest(groups: list[DupGroup]) -> set[str]:
    """Отметить к удалению всё, кроме самого старого файла в каждой группе."""
    selected: set[str] = set()
    for g in groups:
        keep = min(g.files, key=lambda f: (f.mtime, len(f.path), f.path))
        selected.update(f.path for f in g.files if f.path != keep.path)
    return selected


def can_select(group: DupGroup, selected: set[str], path: str) -> bool:
    """Можно ли отметить ещё и этот файл: в группе должен остаться хотя бы один неотмеченный."""
    remaining = [f for f in group.files if f.path not in selected and f.path != path]
    return bool(remaining)


def toggle(groups: list[DupGroup], selected: set[str], path: str) -> bool:
    """Переключить отметку. False — нельзя (это был бы последний файл группы)."""
    if path in selected:
        selected.discard(path)
        return True
    for g in groups:
        if any(f.path == path for f in g.files):
            if not can_select(g, selected, path):
                return False
            selected.add(path)
            return True
    return False


def invalid_groups(groups: list[DupGroup], selected: set[str]) -> list[DupGroup]:
    return [g for g in groups if all(f.path in selected for f in g.files)]


# --------------------------------------------------------------------------- #
# Удаление (только Корзина)
# --------------------------------------------------------------------------- #
def _still_same(f: DupFile, group: DupGroup, cancel) -> str | None:
    if path_is_link_like(f.path):
        return "это ссылка или файл недоступен"
    try:
        st = os.lstat(f.path)
    except FileNotFoundError:
        return "файл уже удалён"
    except OSError as e:
        return f"нет доступа: {e.strerror}"
    if not stat.S_ISREG(st.st_mode) or st.st_size != group.size:
        return "файл изменился после поиска"
    try:
        if full_hash(f.path, cancel) != group.digest:
            return "содержимое изменилось после поиска"
    except OSError as e:
        return f"не удалось прочитать: {e.strerror}"
    return None


def recycle_duplicates(
    groups: list[DupGroup],
    selected: set[str],
    platform: NullPlatform,
    log=None,
    cancel: threading.Event | None = None,
    progress: ProgressCb | None = None,
) -> DupDeleteReport:
    rep = DupDeleteReport()
    total = sum(1 for g in groups for f in g.files if f.path in selected)
    done = 0
    try:
        for g in groups:
            doomed = [f for f in g.files if f.path in selected]
            keepers = [f for f in g.files if f.path not in selected]
            if not doomed:
                continue
            if not keepers:
                rep.skipped += [(f.path, "в группе должен остаться хотя бы один файл") for f in doomed]
                continue
            if not any(_still_same(k, g, cancel) is None for k in keepers):
                rep.skipped += [(f.path, "оставляемая копия изменилась или пропала — группа пропущена") for f in doomed]
                continue
            for f in doomed:
                check_cancel(cancel)
                done += 1
                if progress:
                    progress(done, total, f"В корзину: {os.path.basename(f.path)}")
                why = _still_same(f, g, cancel)
                if why:
                    rep.skipped.append((f.path, why))
                    continue
                err = platform.recycle_files([f.path]).get(f.path, "нет ответа от корзины")
                if err:
                    rep.skipped.append((f.path, err))
                    continue
                rep.moved += 1
                rep.freed += g.size
                if log is not None:
                    log.write(f"DUP_RECYCLE\tduplicates\t{g.size}\t{f.path}\tsha256={g.digest}")
    except Cancelled:
        rep.cancelled = True
    return rep
