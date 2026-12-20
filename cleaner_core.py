"""Ядро PC Cleaner: категории, сканирование, удаление. Без GUI и без сети.

Принципы безопасности (всё проверено тестами в tests/):

* Удаляется только то, что лежит внутри корней из белого списка (``CATEGORIES``).
  Корень не может быть домашней папкой, Windows, System32, корнем диска или
  папкой, внутри которой лежит что-то из этого.
* Символические ссылки и junction не открываются и не удаляются. Перед
  удалением каждого файла заново проверяется ``realpath`` родительской папки.
* Сканирование ничего не удаляет. ``clean_category`` по умолчанию работает в
  режиме ``dry_run=True``.
* Занятые/защищённые файлы пропускаются и попадают в отчёт, программа не падает.
* Удалённое пишется в журнал ``%LOCALAPPDATA%\\PCCleaner\\cleanup.log``.
"""

from __future__ import annotations

import contextlib
import glob
import heapq
import os
import stat
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from app_caches import APP_CATEGORIES
from categories import DAY, HOUR, SYSTEM_CATEGORIES, Category, RootSpec
from fsutil import (
    Cancelled,
    ProgressCb,
    format_size,
    is_cloud_only,
    is_link_like,
    is_within,
    plural_files,
)
from fsutil import check_cancel as _check
from fsutil import match as _match
from fsutil import norm as _norm
from fsutil import path_is_link_like as _path_is_link_like
from winapi import NullPlatform

__all__ = [
    "CATEGORIES",
    "CATEGORY_BY_ID",
    "DAY",
    "HOUR",
    "Cancelled",
    "Category",
    "Env",
    "RootSpec",
    "format_size",
    "is_within",
    "plural_files",
]


# --------------------------------------------------------------------------- #
# Окружение
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Env:
    """Базовые папки системы. В тестах подменяется на временные каталоги."""

    home: str | None = None
    temp: str | None = None
    windir: str | None = None
    localappdata: str | None = None
    appdata: str | None = None
    programdata: str | None = None
    log_dir: str | None = None
    downloads: str | None = None
    pictures: str | None = None
    videos: str | None = None
    steam: str | None = None
    program_files: tuple[str, ...] = ()

    @classmethod
    def from_system(cls) -> Env:
        import winapi

        g = os.environ.get
        local = g("LOCALAPPDATA")
        home = g("USERPROFILE") or os.path.expanduser("~")
        steam = winapi.reg_read_str("HKCU", r"Software\Valve\Steam", "SteamPath")
        return cls(
            home=home,
            temp=g("TEMP") or g("TMP"),
            windir=g("SystemRoot") or g("windir"),
            localappdata=local,
            appdata=g("APPDATA"),
            programdata=g("ProgramData"),
            log_dir=os.path.join(local, "PCCleaner") if local else None,
            downloads=winapi.known_folder("downloads") or os.path.join(home, "Downloads"),
            pictures=winapi.known_folder("pictures") or os.path.join(home, "Pictures"),
            videos=winapi.known_folder("videos") or os.path.join(home, "Videos"),
            steam=os.path.normpath(steam) if steam else None,
            program_files=tuple(p for p in (g("ProgramFiles"), g("ProgramFiles(x86)"), g("ProgramW6432")) if p),
        )

    def base(self, name: str) -> str | None:
        return getattr(self, name, None)

    def protected_paths(self) -> list[str]:
        """Папки, которые нельзя ни чистить целиком, ни делать корнем очистки."""
        out: list[str] = []
        for p in (self.home, self.appdata, self.localappdata, self.programdata, self.windir, *self.program_files):
            if p:
                out.append(p)
        if self.steam:
            out.append(self.steam)
        if self.windir:
            out.append(os.path.join(self.windir, "System32"))
        for p in list(out):
            out.append(os.path.splitdrive(os.path.realpath(p))[0] + os.sep)
        return out


# --------------------------------------------------------------------------- #
# Белый список
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ResolvedRoot:
    path: str  # realpath
    patterns: tuple[str, ...] | None
    recursive: bool
    min_age: int
    requires_admin: bool


def validate_root(real_root: str, env: Env, required_names: tuple[str, ...] | None = None) -> str | None:
    """Вернуть текст причины, если корень недопустим, иначе None."""
    if not os.path.isabs(real_root):
        return "путь не абсолютный"
    _drive, tail = os.path.splitdrive(real_root)
    parts = [x for x in tail.replace("\\", "/").split("/") if x]
    if len(parts) < 2:
        return "слишком близко к корню диска"
    r = _norm(real_root)
    for prot in env.protected_paths():
        p = _norm(os.path.realpath(prot))
        if r == p:
            return "это защищённая системная/пользовательская папка"
        try:
            if os.path.commonpath([r, p]) == r:  # корень — предок защищённой папки
                return "внутри лежит защищённая папка"
        except ValueError:
            continue
    if required_names and os.path.basename(real_root).lower() not in required_names:
        return f"имя папки не из списка ожидаемых ({', '.join(required_names)})"
    return None


def resolve_roots(cat: Category, env: Env, rejected: list[str] | None = None) -> list[ResolvedRoot]:
    """Развернуть RootSpec в реальные существующие папки, прошедшие проверку безопасности."""
    result: list[ResolvedRoot] = []
    seen: set[str] = set()
    for spec in cat.roots:
        base = env.base(spec.base)
        if not base:
            continue
        pattern = os.path.join(glob.escape(base), *spec.parts)
        for cand in glob.glob(pattern):
            if not os.path.isdir(cand):
                continue
            real = os.path.realpath(cand)
            key = _norm(real)
            if key in seen:
                continue
            reason = validate_root(real, env, spec.required_names)
            if reason:
                if rejected is not None:
                    rejected.append(f"{cand}: {reason}")
                continue
            seen.add(key)
            result.append(
                ResolvedRoot(
                    path=real,
                    patterns=spec.patterns,
                    recursive=spec.recursive,
                    min_age=cat.min_age if spec.min_age is None else spec.min_age,
                    requires_admin=spec.requires_admin,
                )
            )
    return result


CATEGORIES: tuple[Category, ...] = SYSTEM_CATEGORIES + APP_CATEGORIES
CATEGORY_BY_ID = {c.id: c for c in CATEGORIES}


# --------------------------------------------------------------------------- #
# Результаты
# --------------------------------------------------------------------------- #
@dataclass
class FileItem:
    path: str
    size: int
    mtime: float
    root: str  # realpath корня, внутри которого найден файл


@dataclass
class Skipped:
    path: str
    reason: str


@dataclass
class CategoryResult:
    category_id: str
    files: list[FileItem] = field(default_factory=list)
    dirs: list[tuple[str, str]] = field(default_factory=list)  # (путь, корень) — для удаления пустых
    total_size: int = 0
    count: int = 0  # для корзины — число элементов
    notes: list[str] = field(default_factory=list)
    blocked_reason: str = ""
    cancelled: bool = False
    young_count: int = 0  # свежие файлы (моложе min_age) — не предлагаются к удалению
    young_size: int = 0


@dataclass
class CleanReport:
    category_id: str
    dry_run: bool
    freed: int = 0
    deleted: int = 0
    skipped: list[Skipped] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cancelled: bool = False
    young_count: int = 0
    young_size: int = 0


def skip_summary(skipped: list[Skipped]) -> list[tuple[str, int]]:
    """Причины пропуска, сгруппированные и отсортированные по числу файлов."""
    counts: dict[str, int] = {}
    for s in skipped:
        counts[s.reason] = counts.get(s.reason, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


# --------------------------------------------------------------------------- #
# Сканирование
# --------------------------------------------------------------------------- #
class CachedPlatform:
    """Обёртка: список процессов запрашивается один раз за операцию (tasklist небыстрый)."""

    def __init__(self, inner: NullPlatform):
        self._inner = inner
        self._procs: set[str] | None = None
        self._procs_done = False

    def running_processes(self) -> set[str] | None:
        if not self._procs_done:
            self._procs = self._inner.running_processes()
            self._procs_done = True
        return self._procs

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def blocked_reason(cat: Category, platform: NullPlatform, is_admin: bool) -> str:
    if cat.report_only:
        return cat.report_only
    if cat.kind == "recycle":
        return ""
    if cat.requires_admin and not is_admin:
        return "Нужны права администратора"
    if cat.processes:
        running = platform.running_processes()
        if running is None:
            return "Не удалось проверить, запущен ли браузер"
        active = [p for p in cat.processes if p in running]
        if active:
            return f"Закройте программу ({', '.join(active)}) и просканируйте снова"
    return ""


def scan_category(
    cat: Category,
    env: Env,
    platform: NullPlatform | None = None,
    cancel: threading.Event | None = None,
    now: float | None = None,
    is_admin: bool | None = None,
) -> CategoryResult:
    """Только читает диск. Ничего не удаляет."""
    platform = platform or NullPlatform()
    now = time.time() if now is None else now
    admin = platform.is_admin() if is_admin is None else is_admin
    res = CategoryResult(cat.id)
    res.blocked_reason = blocked_reason(cat, platform, admin)

    if cat.kind == "recycle":
        q = platform.recycle_query()
        if q is None:
            res.notes.append("Размер корзины определить не удалось (или система не Windows)")
        else:
            res.total_size, res.count = q
        return res

    rejected: list[str] = []
    roots = resolve_roots(cat, env, rejected)
    for r in rejected:
        res.notes.append(f"Путь отклонён проверкой безопасности — {r}")
    admin_skipped = 0
    try:
        for root in roots:
            if root.requires_admin and not admin:
                admin_skipped += 1
                continue
            _scan_root(root, res, now, cancel)
    except Cancelled:
        res.cancelled = True
    if admin_skipped and not cat.requires_admin:
        res.notes.append(f"Пропущено путей, требующих прав администратора: {admin_skipped}")
    res.total_size = sum(f.size for f in res.files)
    res.count = len(res.files)
    return res


def _scan_root(root: ResolvedRoot, res: CategoryResult, now: float, cancel: threading.Event | None) -> None:
    stack = [root.path]
    links = 0
    while stack:
        _check(cancel)
        d = stack.pop()
        try:
            real_d = os.path.realpath(d)
            if _norm(real_d) != _norm(root.path) and not is_within(real_d, root.path):
                res.notes.append(f"Папка вышла за пределы белого списка и пропущена: {d}")
                continue
            it = os.scandir(d)
        except OSError:
            res.notes.append(f"Нет доступа к папке: {d}")
            continue
        with it:
            for entry in it:
                try:
                    if is_link_like(entry):
                        links += 1
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if root.recursive:
                            stack.append(entry.path)
                            # пустой каталог потом удаляется только если он был «старым» уже при скане
                            if not root.min_age or now - entry.stat(follow_symlinks=False).st_mtime >= root.min_age:
                                res.dirs.append((entry.path, root.path))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if not _match(entry.name, root.patterns):
                        continue
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if root.min_age and now - st.st_mtime < root.min_age:
                    res.young_count += 1
                    res.young_size += st.st_size
                    continue
                res.files.append(FileItem(entry.path, st.st_size, st.st_mtime, root.path))
    if links:
        res.notes.append(f"Ссылки/junction внутри папки не трогаются: {links}")


def scan_all(
    categories: list[Category] | tuple[Category, ...],
    env: Env,
    platform: NullPlatform | None = None,
    cancel: threading.Event | None = None,
    progress: ProgressCb | None = None,
) -> dict[str, CategoryResult]:
    platform = CachedPlatform(platform or NullPlatform())
    admin = platform.is_admin()
    out: dict[str, CategoryResult] = {}
    total = len(categories)
    for i, cat in enumerate(categories):
        if cancel is not None and cancel.is_set():
            break
        if progress:
            progress(i, total, f"Сканирую: {cat.title}")
        out[cat.id] = scan_category(cat, env, platform, cancel, is_admin=admin)
    if progress:
        progress(total, total, "Сканирование завершено")
    return out


# --------------------------------------------------------------------------- #
# Журнал
# --------------------------------------------------------------------------- #
class CleanupLog:
    """Простой текстовый журнал. Ошибки записи никогда не прерывают очистку."""

    MAX_BYTES = 5 * 1024 * 1024

    def __init__(self, path: str | None):
        self.path = path
        self._fh = None
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) > self.MAX_BYTES:
                os.replace(path, path + ".1")
            self._fh = open(path, "a", encoding="utf-8")  # noqa: SIM115
        except OSError:
            self._fh = None

    def write(self, line: str) -> None:
        if self._fh is None:
            return
        with contextlib.suppress(OSError):
            self._fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{line}\n")

    def deleted(self, category_id: str, size: int, path: str) -> None:
        self.write(f"DEL\t{category_id}\t{size}\t{path}")

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.flush()
                self._fh.close()
            except OSError:
                pass
            self._fh = None

    def __enter__(self) -> CleanupLog:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# --------------------------------------------------------------------------- #
# Удаление
# --------------------------------------------------------------------------- #
def _unlink(path: str) -> None:
    os.remove(path)


def _rmdir(path: str) -> None:
    os.rmdir(path)


def _reason(exc: OSError) -> str:
    winerr = getattr(exc, "winerror", None)
    if winerr in (32, 33):
        return "файл занят другой программой"
    if isinstance(exc, PermissionError):
        return "нет доступа (файл занят или защищён)"
    return f"ошибка: {exc.strerror or exc}"


def _safe_to_delete_file(item: FileItem, root: ResolvedRoot, now: float) -> str | None:
    """Причина отказа или None. Повторяет проверки уже перед самым удалением."""
    path = item.path
    parent = os.path.dirname(path)
    real_parent = os.path.realpath(parent)
    if not (_norm(real_parent) == _norm(root.path) or is_within(real_parent, root.path)):
        return "вне белого списка"
    if not root.recursive and _norm(real_parent) != _norm(root.path):
        return "вне белого списка"
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "уже удалён"
    except OSError as e:
        return _reason(e)
    if _path_is_link_like(path) or not stat.S_ISREG(st.st_mode):
        return "это ссылка или не обычный файл"
    if not _match(os.path.basename(path), root.patterns):
        return "имя не подходит под маску категории"
    if root.min_age and now - st.st_mtime < root.min_age:
        return "файл слишком свежий"
    return None


def clean_category(
    cat: Category,
    result: CategoryResult,
    env: Env,
    platform: NullPlatform | None = None,
    *,
    dry_run: bool = True,
    cancel: threading.Event | None = None,
    progress: ProgressCb | None = None,
    log: CleanupLog | None = None,
    now: float | None = None,
) -> CleanReport:
    """Удалить файлы категории. По умолчанию dry_run=True — ничего не удаляется."""
    platform = platform or NullPlatform()
    now = time.time() if now is None else now
    rep = CleanReport(cat.id, dry_run, young_count=result.young_count, young_size=result.young_size)

    reason = blocked_reason(cat, platform, platform.is_admin())
    if reason:
        rep.notes.append(f"Категория пропущена: {reason}")
        return rep

    if cat.kind == "recycle":
        return _clean_recycle(cat, rep, platform, dry_run, log)

    roots = {_norm(r.path): r for r in resolve_roots(cat, env)}
    admin = platform.is_admin()
    total = len(result.files)
    deleted_dirs = 0
    try:
        for i, item in enumerate(result.files):
            _check(cancel)
            if progress and (i % 25 == 0 or i == total - 1):
                progress(i, total, f"{cat.title}: {os.path.basename(item.path)}")
            root = roots.get(_norm(item.root))
            if root is None or (root.requires_admin and not admin):
                rep.skipped.append(Skipped(item.path, "корень не в белом списке или нужен администратор"))
                continue
            why = _safe_to_delete_file(item, root, now)
            if why == "уже удалён":
                continue
            if why:
                rep.skipped.append(Skipped(item.path, why))
                continue
            if dry_run:
                rep.deleted += 1
                rep.freed += item.size
                continue
            if cat.recycle_only:
                err = platform.recycle_files([item.path]).get(item.path, "нет ответа от корзины")
            else:
                err = _delete_file(item.path)
            if err is None:
                rep.deleted += 1
                rep.freed += item.size
                if log:
                    if cat.recycle_only:
                        log.write(f"RECYCLE\t{cat.id}\t{item.size}\t{item.path}")
                    else:
                        log.deleted(cat.id, item.size, item.path)
            elif err != "уже удалён":
                rep.skipped.append(Skipped(item.path, err))
        # пустые подпапки (только rmdir; не пустые не удаляются самой ОС)
        if not dry_run and not cat.recycle_only:
            for dpath, droot in sorted(result.dirs, key=lambda x: len(x[0]), reverse=True):
                _check(cancel)
                root = roots.get(_norm(droot))
                if root is None or not root.recursive or (root.requires_admin and not admin):
                    continue
                if _remove_empty_dir(dpath, root):
                    deleted_dirs += 1
                    if log:
                        log.write(f"RMDIR\t{cat.id}\t0\t{dpath}")
    except Cancelled:
        rep.cancelled = True
    if deleted_dirs:
        rep.notes.append(f"Удалено пустых подпапок: {deleted_dirs}")
    return rep


def _delete_file(path: str) -> str | None:
    """None — удалён; иначе строка с причиной."""
    try:
        _unlink(path)
        return None
    except FileNotFoundError:
        return "уже удалён"
    except PermissionError as e:
        if getattr(e, "winerror", None) in (32, 33):
            return _reason(e)
        try:  # возможно, файл только для чтения
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            _unlink(path)
            return None
        except FileNotFoundError:
            return "уже удалён"
        except OSError as e2:
            return _reason(e2)
    except OSError as e:
        return _reason(e)


def _remove_empty_dir(path: str, root: ResolvedRoot) -> bool:
    try:
        real = os.path.realpath(path)
        if not is_within(real, root.path) or _path_is_link_like(path):
            return False
        _rmdir(path)  # непустая папка просто не удалится
        return True
    except OSError:
        return False


def _clean_recycle(
    cat: Category, rep: CleanReport, platform: NullPlatform, dry_run: bool, log: CleanupLog | None
) -> CleanReport:
    before = platform.recycle_query()
    if before is None:
        rep.notes.append("Корзина недоступна (или система не Windows)")
        return rep
    if dry_run:
        rep.freed, rep.deleted = before
        return rep
    ok = platform.recycle_empty()
    after = platform.recycle_query() or (0, 0)
    rep.freed = max(0, before[0] - after[0])
    rep.deleted = max(0, before[1] - after[1])
    if not ok and after[1] >= before[1] and before[1] > 0:
        rep.notes.append("Windows не смогла очистить корзину")
    if log:
        log.write(f"RECYCLE_EMPTY\t{cat.id}\t{rep.freed}\t<корзина>")
    return rep


def clean_selected(
    selected: list[Category],
    results: dict[str, CategoryResult],
    env: Env,
    platform: NullPlatform | None = None,
    *,
    dry_run: bool = True,
    cancel: threading.Event | None = None,
    progress: ProgressCb | None = None,
    log_path: str | None = None,
) -> list[CleanReport]:
    platform = CachedPlatform(platform or NullPlatform())
    reports: list[CleanReport] = []
    with CleanupLog(log_path if log_path is not None else _default_log(env)) as log:
        log.write(f"SESSION\t{'dry-run' if dry_run else 'clean'}\t{len(selected)} категорий")
        for i, cat in enumerate(selected):
            if cancel is not None and cancel.is_set():
                break
            if progress:
                progress(i * 1000, len(selected) * 1000, f"Очищаю: {cat.title}")
            rep = clean_category(
                cat,
                results.get(cat.id) or CategoryResult(cat.id),
                env,
                platform,
                dry_run=dry_run,
                cancel=cancel,
                progress=_sub_progress(progress, i, len(selected)),
                log=log,
            )
            reports.append(rep)
            if rep.cancelled:
                break
        log.write(f"END\t{sum(r.freed for r in reports)} байт\t{sum(r.deleted for r in reports)} файлов")
    if progress:
        progress(len(selected) * 1000, len(selected) * 1000, "Готово")
    return reports


def _sub_progress(progress: ProgressCb | None, i: int, n: int) -> ProgressCb | None:
    """Общий прогресс по категориям с точностью до файлов внутри категории."""
    if progress is None:
        return None

    def inner(done: int, total: int, text: str) -> None:
        frac = (1000 * done // total) if total else 0
        progress(i * 1000 + frac, n * 1000, text)

    return inner


def _default_log(env: Env) -> str | None:
    return os.path.join(env.log_dir, "cleanup.log") if env.log_dir else None


# --------------------------------------------------------------------------- #
# Большие файлы (только показать)
# --------------------------------------------------------------------------- #
@dataclass
class LargeFile:
    path: str
    size: int
    mtime: float


@dataclass
class LargeScanResult:
    files: list[LargeFile] = field(default_factory=list)
    cloud_only_skipped: int = 0
    dirs_scanned: int = 0
    cancelled: bool = False


def find_large_files(
    root: str,
    min_size: int = 500 * 1024 * 1024,
    limit: int = 50,
    cancel: threading.Event | None = None,
    progress: ProgressCb | None = None,
) -> LargeScanResult:
    """Топ самых больших файлов в папке. Только чтение; ссылки и облачные заглушки не учитываются."""
    out = LargeScanResult()
    heap: list[tuple[int, str, float]] = []
    stack = [root]
    try:
        while stack:
            _check(cancel)
            d = stack.pop()
            out.dirs_scanned += 1
            if progress and out.dirs_scanned % 50 == 0:
                progress(out.dirs_scanned, 0, f"Просмотрено папок: {out.dirs_scanned}")
            try:
                it = os.scandir(d)
            except OSError:
                continue
            with it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if not is_link_like(entry):
                                stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if st.st_size < min_size:
                        continue
                    if is_cloud_only(st):
                        out.cloud_only_skipped += 1
                        continue
                    item = (st.st_size, entry.path, st.st_mtime)
                    if len(heap) < limit:
                        heapq.heappush(heap, item)
                    elif item > heap[0]:
                        heapq.heapreplace(heap, item)
    except Cancelled:
        out.cancelled = True
    out.files = [LargeFile(p, s, m) for s, p, m in sorted(heap, reverse=True)]
    if progress:
        progress(out.dirs_scanned, out.dirs_scanned, "Поиск завершён")
    return out
