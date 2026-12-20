"""«Проверить ПК»: все проверки по порядку и отчёт. Проверка только читает — ничего не меняет."""

from __future__ import annotations

import contextlib
import os
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import cleaner_core as core
import services as svc
import startup as su
import sysopt
from fsutil import format_size

QUICK, FULL = "quick", "full"
OK, WARN, SKIP = "ok", "warn", "skip"
STATUS_RU = {OK: "чисто", WARN: "есть замечания", SKIP: "не проверено"}
QUICK_LARGE_SECONDS = 10
QUICK_JUNK_SECONDS = 15
UNUSED_DAYS = 180
UNUSED_MIN = 100 * 1024 * 1024
JUNK_WARN = 500 * 1024 * 1024
STARTUP_MANY = 8


@dataclass
class Fix:
    label: str  # что предлагаем
    button: str  # надпись на кнопке
    action: str  # open:<page> | disable_startup | recycle | power | reveal
    data: list = field(default_factory=list)


@dataclass
class Result:
    id: str
    status: str
    summary: str
    details: list[str] = field(default_factory=list)
    fixes: list[Fix] = field(default_factory=list)
    data: object = None


@dataclass
class Context:
    env: core.Env
    platform: object
    registry: object  # автозагрузка
    prog_registry: object
    driver_backend: object
    runner: Callable | None = None
    path_exists: Callable[[str], bool] = os.path.exists
    drives: Callable | None = None


def _deadline(cancel: threading.Event, seconds: float | None):
    """Событие, которое сработает по отмене или по истечении лимита времени."""
    stop = threading.Event()
    end = None if seconds is None else time.monotonic() + seconds

    class Limit:
        def is_set(self) -> bool:
            return cancel.is_set() or stop.is_set() or (end is not None and time.monotonic() > end)

        def set(self) -> None:
            stop.set()

        def wait(self, timeout=None) -> bool:
            return stop.wait(timeout)

    return Limit()


def check_disks(ctx: Context, mode: str, cancel) -> Result:
    drives = ctx.drives() if ctx.drives else []
    if not drives:
        return Result("disk", SKIP, "диски не найдены")
    lines, low = [], []
    for name, total, free in drives:
        lines.append(f"{name} свободно {format_size(free)} из {format_size(total)}")
        if total and free / total < 0.10:
            low.append(name)
    if not low:
        return Result("disk", OK, "места достаточно", lines)
    fix = Fix(f"Мало места на {', '.join(low)} — посмотрите, чем занят диск", "Исправить", "open:disk")
    return Result("disk", WARN, f"мало места: {', '.join(low)}", lines, [fix])


def check_junk(ctx: Context, mode: str, cancel) -> Result:
    limit = _deadline(cancel, QUICK_JUNK_SECONDS if mode == QUICK else None)
    res = core.scan_all(core.CATEGORIES, ctx.env, ctx.platform, limit, None)
    cats = {c.id: c for c in core.CATEGORIES}
    cleanable = {k: r for k, r in res.items() if not r.blocked_reason and cats[k].default_checked}
    size = sum(r.total_size for r in cleanable.values())
    lines = [
        f"{cats[k].title}: {format_size(r.total_size)}"
        for k, r in sorted(cleanable.items(), key=lambda kv: -kv[1].total_size)
        if r.total_size
    ]
    partial = any(r.cancelled for r in res.values())
    note = " (посчитано не всё)" if partial else ""
    if size < JUNK_WARN:
        return Result("junk", OK, f"мусора мало: {format_size(size)}{note}", lines, data=res)
    fix = Fix(f"Можно освободить {format_size(size)}", "Исправить", "open:clean")
    return Result("junk", WARN, f"{format_size(size)} мусора{note}", lines, [fix], data=res)


def _entries(ctx: Context) -> list[su.StartupEntry]:
    return su.list_entries(ctx.env.appdata, ctx.env.programdata, ctx.registry, ctx.path_exists)


def check_startup(ctx: Context, mode: str, cancel) -> Result:
    entries = _entries(ctx)
    on = [e for e in entries if e.enabled]
    lines = [e.display_name for e in on]
    if len(on) <= STARTUP_MANY:
        return Result("startup", OK, f"вместе с Windows запускается: {len(on)}", lines, data=entries)
    fix = Fix(f"В автозагрузке {len(on)} программ — выключите лишние", "Исправить", "open:startup")
    return Result("startup", WARN, f"много программ: {len(on)}", lines, [fix], data=entries)


def check_power(ctx: Context, mode: str, cancel) -> Result:
    guid, name = sysopt.power_scheme(ctx.runner)
    if not guid:
        return Result("power", SKIP, "не удалось узнать схему питания")
    if guid != sysopt.SAVER:
        return Result("power", OK, f"схема «{name or 'обычная'}»")
    fix = Fix("Включена экономия энергии: компьютер работает медленнее", "Исправить", "power")
    return Result("power", WARN, "режим экономии энергии", fixes=[fix])


def check_services(ctx: Context, mode: str, cancel) -> Result:
    items, error = svc.list_services(ctx.runner)
    if error:
        return Result("services", SKIP, error)
    extra = [s for s in items if svc.verdict(s, ctx.env.windir or "")[0] == svc.EXTRA and s.start == "auto"]
    lines = [f"{s.title}: {s.status_ru}" for s in extra]
    if not extra:
        return Result("services", OK, f"служб: {len(items)}, лишних в автозапуске нет", data=items)
    fix = Fix(f"Лишних служб в автозапуске: {len(extra)}", "Исправить", "open:services")
    return Result("services", WARN, f"лишних служб: {len(extra)}", lines, [fix], data=items)


def check_drivers(ctx: Context, mode: str, cancel) -> Result:
    inv = ctx.driver_backend.inventory()
    if inv.error:
        return Result("drivers", SKIP, "не удалось прочитать драйверы", [inv.error])
    bad = [p for p in inv.problems if not p.is_info]
    lines = [str(getattr(p, "name", p)) for p in bad]
    if not bad:
        return Result("drivers", OK, f"устройств с ошибками нет (драйверов: {len(inv.drivers)})")
    fix = Fix(f"Устройства с ошибками: {len(bad)}", "Исправить", "open:drivers")
    return Result("drivers", WARN, f"устройств с ошибками: {len(bad)}", lines, [fix])


def check_registry(ctx: Context, mode: str, cancel) -> Result:
    dead = [e for e in _entries(ctx) if e.enabled and not e.target_exists]
    if not dead:
        return Result("registry", OK, "мёртвых записей автозагрузки нет")
    lines = [f"{e.display_name}: {e.command}" for e in dead]
    fix = Fix(f"Записи ведут на удалённые файлы: {len(dead)}", "Исправить", "disable_startup", dead)
    return Result("registry", WARN, f"мёртвых записей: {len(dead)}", lines, [fix])


def check_large(ctx: Context, mode: str, cancel) -> Result:
    if not ctx.env.home:
        return Result("large", SKIP, "не найдена папка пользователя")
    limit = _deadline(cancel, QUICK_LARGE_SECONDS if mode == QUICK else None)
    res = core.find_large_files(ctx.env.home, cancel=limit)
    note = " (посмотрели не всё)" if res.cancelled else ""
    if not res.files:
        return Result("large", OK, f"файлов больше 500 МБ нет{note}", data=res.files)
    lines = [f"{format_size(f.size)}  {f.path}" for f in res.files[:15]]
    total = sum(f.size for f in res.files)
    fix = Fix(f"Крупные файлы занимают {format_size(total)} — проверьте, нужны ли", "Исправить", "open:clean")
    return Result("large", WARN, f"крупных файлов: {len(res.files)}{note}", lines, [fix], data=res.files)


def _shortcut_dirs(env: core.Env) -> list[str]:
    menu = ("Microsoft", "Windows", "Start Menu", "Programs")
    out = []
    if env.home:
        out.append(os.path.join(env.home, "Desktop"))
    out += [os.path.join(base, *menu) for base in (env.appdata, env.programdata) if base]
    return out


def dead_shortcuts(ctx: Context, cancel) -> list[tuple[str, str]]:
    """Ярлыки на локальные файлы, которых больше нет. Сетевые и съёмные диски не судим."""
    out = []
    for top in _shortcut_dirs(ctx.env):
        for root, _dirs, files in os.walk(top):
            if cancel.is_set():
                return out
            for name in files:
                if not name.lower().endswith(".lnk"):
                    continue
                path = os.path.join(root, name)
                try:
                    with open(path, "rb") as fh:
                        target, _args = su.parse_lnk(fh.read(65536))
                except Exception:
                    continue
                target = su.expand_win_vars(target or "")
                drive = os.path.splitdrive(target)[0]
                local = len(drive) == 2 and ctx.path_exists(drive + "\\") if drive else os.path.isabs(target)
                if target and local and not ctx.path_exists(target):
                    out.append((path, target))
    return out


def check_shortcuts(ctx: Context, mode: str, cancel) -> Result:
    dead = dead_shortcuts(ctx, cancel)
    if not dead:
        return Result("shortcuts", OK, "мёртвых ярлыков нет")
    lines = [f"{p} → {t}" for p, t in dead]
    fix = Fix(f"Ярлыки в никуда: {len(dead)} (уйдут в Корзину)", "Исправить", "recycle", [p for p, _t in dead])
    return Result("shortcuts", WARN, f"мёртвых ярлыков: {len(dead)}", lines, [fix])


def check_dead_programs(ctx: Context, mode: str, cancel) -> Result:
    import programs as pr

    progs, _stats = pr.list_all_programs(ctx.prog_registry, cancel, ctx.env.home)
    dead = [
        p
        for p in progs
        if not p.block and not p.hidden and p.install_location and not ctx.path_exists(p.install_location)
    ]
    if not dead:
        return Result("dead", OK, "записей об удалённых программах нет")
    lines = [f"{p.name}: нет папки {p.install_location}" for p in dead]
    fix = Fix(f"Программ без файлов: {len(dead)}", "Исправить", "open:programs")
    return Result("dead", WARN, f"программ без файлов: {len(dead)}", lines, [fix])


def unused_files(home: str, cancel, now: float | None = None) -> list[tuple[str, int]]:
    now = time.time() if now is None else now
    border = now - UNUSED_DAYS * 86400
    out = []
    for sub in ("Downloads", "Documents", "Desktop", "Videos"):
        for root, dirs, files in os.walk(os.path.join(home, sub)):
            if cancel.is_set():
                return out
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                path = os.path.join(root, name)
                with contextlib.suppress(OSError):
                    st = os.lstat(path)
                    if st.st_size >= UNUSED_MIN and max(st.st_atime, st.st_mtime) < border:
                        out.append((path, st.st_size))
    return sorted(out, key=lambda x: -x[1])[:50]


def check_unused(ctx: Context, mode: str, cancel) -> Result:
    if not ctx.env.home:
        return Result("unused", SKIP, "не найдена папка пользователя")
    found = unused_files(ctx.env.home, cancel)
    if not found:
        return Result("unused", OK, "давно не открывавшихся крупных файлов нет")
    lines = [f"{format_size(s)}  {p}" for p, s in found]
    lines.append("Дата последнего открытия в Windows бывает неточной — проверьте файлы сами.")
    fix = Fix(f"Давно не открывались: {len(found)} файлов, {format_size(sum(s for _p, s in found))}",
              "Показать", "reveal", [found[0][0]])  # fmt: skip
    return Result("unused", WARN, f"давно не открывались: {len(found)}", lines, [fix])


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    icon: str
    run: Callable
    full_only: bool = False


CHECKS: tuple[Check, ...] = (
    Check("disk", "Место на дисках", "disk", check_disks),
    Check("junk", "Мусор на диске", "clean", check_junk),
    Check("startup", "Автозагрузка", "startup", check_startup),
    Check("power", "Энергопрофиль", "shield", check_power),
    Check("services", "Сервисы", "apps", check_services),
    Check("drivers", "Драйверы", "info", check_drivers),
    Check("registry", "Реестр", "history", check_registry),
    Check("large", "Большие файлы", "large", check_large),
    Check("shortcuts", "Мёртвые ярлыки", "search", check_shortcuts, True),
    Check("dead", "Мёртвые программы", "apps", check_dead_programs, True),
    Check("unused", "Неиспользуемые файлы", "folder", check_unused, True),
)
BY_ID = {c.id: c for c in CHECKS}


def checks_for(mode: str) -> list[Check]:
    return [c for c in CHECKS if mode == FULL or not c.full_only]


def run_all(ctx: Context, mode: str, cancel: threading.Event, on_start=None, on_result=None) -> list[Result]:
    out = []
    for check in checks_for(mode):
        if cancel.is_set():
            break
        if on_start:
            on_start(check.id)
        try:
            result = check.run(ctx, mode, cancel)
        except Exception as exc:  # одна сломанная проверка не должна ронять остальные
            result = Result(check.id, SKIP, "проверка не удалась", [repr(exc)])
        out.append(result)
        if on_result:
            on_result(result)
    return out


def totals(results: list[Result]) -> tuple[int, int, int]:
    """(проверено, с замечаниями, не удалось)"""
    done = sum(1 for r in results if r.status != SKIP)
    warn = sum(1 for r in results if r.status == WARN)
    return done, warn, len(results) - done


def report_text(results: list[Result], mode: str, when: float | None = None) -> str:
    done, warn, skipped = totals(results)
    stamp = time.strftime("%d.%m.%Y %H:%M", time.localtime(when))
    lines = [
        f"PC Cleaner — {'полная' if mode == FULL else 'быстрая'} проверка, {stamp}",
        f"Проверено категорий: {done} · с замечаниями: {warn}" + (f" · не проверено: {skipped}" if skipped else ""),
        "",
    ]
    mark = {OK: "[OK]", WARN: "[!]", SKIP: "[-]"}
    for r in results:
        lines.append(f"{mark[r.status]} {BY_ID[r.id].title}: {r.summary}")
        lines += [f"      {d}" for d in r.details[:40]]
        lines += [f"    → {f.label}" for f in r.fixes]
    return "\n".join(lines) + "\n"


def reports_dir(log_dir: str | None) -> str | None:
    return os.path.join(log_dir, "reports") if log_dir else None


def save_report(log_dir: str | None, text: str, when: float | None = None) -> str:
    """Сохранить снимок отчёта; вернуть имя файла или ""."""
    folder = reports_dir(log_dir)
    if not folder:
        return ""
    name = time.strftime("check-%Y%m%d-%H%M%S.txt", time.localtime(when))
    try:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "w", encoding="utf-8-sig") as fh:
            fh.write(text)
    except OSError:
        return ""
    return name


def export(path: str, text: str) -> str | None:
    try:
        with open(path, "w", encoding="utf-8-sig") as fh:
            fh.write(text)
    except OSError as exc:
        return str(exc)
    return None


def disk_percent(path: str) -> float | None:
    try:
        du = shutil.disk_usage(path)
    except OSError:
        return None
    return (du.total - du.free) / du.total if du.total else None


# --------------------------------------------------------------------------- #
# Удаление крупных файлов (вызывается только со страницы «Очистка», по отметке пользователя)
# --------------------------------------------------------------------------- #
def large_forbidden(path: str, env: core.Env) -> str:
    """Почему этот крупный файл нельзя удалить ("" — можно)."""
    if not env.home:
        return "не найдена папка пользователя"
    real, home = os.path.realpath(path), os.path.realpath(env.home)
    rel = os.path.relpath(real, home) if os.path.splitdrive(real)[0] == os.path.splitdrive(home)[0] else ".."
    parts = rel.replace("\\", "/").split("/")
    if parts[0] == "..":
        return "вне вашей папки пользователя"
    if parts[0].lower() == "appdata":
        return "данные программ"
    if len(parts) == 1 and parts[0].lower().startswith("ntuser"):
        return "системный файл профиля"
    if os.path.islink(path) or not os.path.isfile(real):
        return "это не обычный файл"
    return ""


def delete_large(paths: list[str], env: core.Env, platform, permanent: bool) -> tuple[list[tuple[str, int]], dict]:
    """(удалённые [(путь, размер)], {путь: причина отказа})."""
    done, failed, todo = [], {}, {}
    for path in paths:
        why = large_forbidden(path, env)
        if why:
            failed[path] = why
            continue
        with contextlib.suppress(OSError):
            todo[path] = os.path.getsize(path)
    if permanent:
        for path, size in todo.items():
            try:
                os.remove(path)
                done.append((path, size))
            except OSError as exc:
                failed[path] = str(exc)
    elif todo:
        errors = platform.recycle_files(list(todo))
        for path, size in todo.items():
            why = errors.get(path, "нет ответа от Корзины")
            if why is None:
                done.append((path, size))
            else:
                failed[path] = why
    return done, failed
