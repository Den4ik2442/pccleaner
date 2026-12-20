"""Логика работы с оперативной памятью: фильтры, измерения, отчёт.

Windows API вызываются только через переданный ``platform`` (см. winapi.py).
На Linux и в тестах используется заглушка: никаких ctypes/windll здесь нет.
Этот модуль ничего не делает без явного вызова из интерфейса; в ``--auto`` не подключается.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event

from cleaner_core import CleanupLog
from fsutil import format_size
from winapi import MemorySnapshot, ProcessMem

# Системные и критичные процессы: рабочие наборы не трогаем никогда.
# Имена сравниваются без учёта регистра, с суффиксом .exe и без него.
CRITICAL_PROCESS_STEMS: frozenset[str] = frozenset(
    {
        "system",
        "system idle process",
        "idle",
        "secure system",
        "registry",
        "memory compression",
        "smss",
        "csrss",
        "wininit",
        "services",
        "lsass",
        "lsaiso",
        "winlogon",
        "dwm",
        "msmpeng",
        "nissrv",
        "mssense",
        "securityhealthservice",
        "securityhealthsystray",
        "audiodg",
        "fontdrvhost",
        "svchost",  # узлы критичных служб Windows
        "conhost",  # не жмём консольные хосты служб
        "wudfhost",
        "wudfcompanionhost",
        "lsm",
        "sgrmbroker",
        "dashost",
        "sppsvc",
        "searchindexer",
    }
)

PROTECTED_PIDS: frozenset[int] = frozenset({0, 4})

TRIM_CONFIRM = (
    "Сжать рабочие наборы процессов?\n\n"
    "Windows держит в памяти данные недавно открытых программ, чтобы они открывались быстрее. "
    "«Сжатие» выгружает эти данные в кэш ожидания. Программы не закрываются, файлы не удаляются.\n\n"
    "Эффект обычно короткий: через минуту память снова заполнится. Иногда система на короткое "
    "время станет чуть медленнее (данные придётся подгружать заново).\n\n"
    "Имеет смысл, только если свободной памяти мало и вы собираетесь запустить тяжёлую игру "
    "или программу.\n\n"
    "После действия будет показано, сколько мегабайт реально стало доступно."
)

STANDBY_CONFIRM = (
    "Очистить кэш ожидания (standby list)?\n\n"
    "Свободную память Windows сама использует как кэш файлов — так диск меньше читается повторно. "
    "«Очистка кэша» выбрасывает эти данные. Сама доступная память обычно почти не растёт: "
    "кэш уже считался свободным.\n\n"
    "Сразу после очистки повторный запуск программ и открытие файлов могут стать медленнее "
    "(данные придётся снова читать с диска). Эффект временный.\n\n"
    "Имеет смысл разве что прямо перед тяжёлой игрой или программой, когда памяти реально мало.\n\n"
    "Нужны права администратора. После действия будет показано, что именно изменилось."
)


def process_stem(name: str) -> str:
    n = (name or "").strip().lower()
    if n.endswith(".exe"):
        n = n[:-4]
    return n


def is_protected(name: str, pid: int, foreground_pid: int | None = None) -> str | None:
    """Причина, по которой процесс нельзя сжимать, или None."""
    if pid in PROTECTED_PIDS:
        return "системный процесс"
    if foreground_pid is not None and pid == foreground_pid:
        return "окно на переднем плане"
    stem = process_stem(name)
    if stem in CRITICAL_PROCESS_STEMS or stem.startswith("csrss"):
        return "критичный системный процесс"
    return None


def select_trim_targets(
    processes: list[ProcessMem],
    foreground_pid: int | None = None,
) -> tuple[list[ProcessMem], list[tuple[ProcessMem, str]]]:
    """Разделить процессы на цели сжатия и пропущенные (с причиной)."""
    targets: list[ProcessMem] = []
    skipped: list[tuple[ProcessMem, str]] = []
    for p in processes:
        reason = is_protected(p.name, p.pid, foreground_pid)
        if reason:
            skipped.append((p, reason))
        else:
            targets.append(p)
    return targets, skipped


def freed_available(before: MemorySnapshot, after: MemorySnapshot) -> int:
    """На сколько байт выросла доступная память (может быть отрицательным)."""
    return after.avail - before.avail


def history_freed(before: MemorySnapshot, after: MemorySnapshot) -> int:
    """Для журнала истории: только неотрицательный прирост доступной памяти."""
    return max(0, freed_available(before, after))


@dataclass
class MemoryActionReport:
    action: str  # "trim" | "standby"
    before: MemorySnapshot
    after: MemorySnapshot
    trimmed: int = 0
    skipped_denied: int = 0
    skipped_protected: int = 0
    skipped_error: int = 0
    error: str | None = None
    details: list[str] = field(default_factory=list)

    @property
    def avail_delta(self) -> int:
        return freed_available(self.before, self.after)

    @property
    def history_category(self) -> str:
        return "working_sets" if self.action == "trim" else "standby_list"

    @property
    def history_label(self) -> str:
        return "Сжатие рабочих наборов" if self.action == "trim" else "Кэш ожидания (standby)"


def describe_result(report: MemoryActionReport) -> str:
    """Честный текст «до/после» простыми словами."""
    b, a = report.before, report.after
    lines: list[str] = []
    d_avail = report.avail_delta
    if d_avail > 0:
        lines.append(f"Доступной памяти стало больше на {format_size(d_avail)}.")
    elif d_avail < 0:
        lines.append(
            f"Доступной памяти стало меньше на {format_size(-d_avail)} "
            "(другие программы могли занять память за это время)."
        )
    else:
        lines.append("Доступная память не изменилась.")

    if b.standby is not None and a.standby is not None:
        d_st = a.standby - b.standby
        if d_st < 0:
            lines.append(f"Кэш ожидания уменьшился на {format_size(-d_st)}.")
            if report.action == "standby" and d_avail <= 0:
                lines.append("Это ожидаемо: кэш ожидания уже считался свободным, поэтому «доступно» почти не растёт.")
        elif d_st > 0:
            lines.append(f"Кэш ожидания вырос на {format_size(d_st)}.")

    if report.action == "trim":
        lines.append(
            f"Сжато процессов: {report.trimmed}. "
            f"Пропущено системных/переднего плана: {report.skipped_protected}, "
            f"без доступа: {report.skipped_denied}"
            + (f", с ошибкой: {report.skipped_error}" if report.skipped_error else "")
            + "."
        )

    def _snap(s: MemorySnapshot) -> str:
        parts = [f"занято {format_size(s.used)}", f"доступно {format_size(s.avail)}"]
        if s.standby is not None:
            parts.append(f"кэш {format_size(s.standby)}")
        if s.free is not None:
            parts.append(f"свободно {format_size(s.free)}")
        return ", ".join(parts)

    lines.append(f"До: {_snap(b)}.")
    lines.append(f"После: {_snap(a)}.")
    if report.error:
        lines.append(f"Ошибка: {report.error}")
    return "\n".join(lines)


def _log_report(log_path: str | None, report: MemoryActionReport) -> None:
    b, a = report.before, report.after
    parts = [
        "MEMORY",
        report.action,
        f"avail_before={b.avail}",
        f"avail_after={a.avail}",
        f"used_before={b.used}",
        f"used_after={a.used}",
        f"standby_before={b.standby if b.standby is not None else '-'}",
        f"standby_after={a.standby if a.standby is not None else '-'}",
        f"freed={report.avail_delta}",
    ]
    if report.action == "trim":
        parts += [
            f"trimmed={report.trimmed}",
            f"denied={report.skipped_denied}",
            f"protected={report.skipped_protected}",
        ]
    if report.error:
        parts.append(f"error={report.error}")
    with CleanupLog(log_path) as log:
        log.write("\t".join(parts))


def _require_snapshot(platform) -> MemorySnapshot:
    snap = platform.memory_info()
    if snap is None:
        raise RuntimeError("не удалось получить сведения о памяти")
    return snap


def trim_working_sets(
    platform,
    log_path: str | None = None,
    current_pid: int | None = None,
    cancel: Event | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    after_delay: float = 0.4,
) -> MemoryActionReport:
    """Сжать рабочие наборы доступных процессов (кроме защищённых и окна переднего плана)."""
    del current_pid  # свой процесс можно сжимать; параметр оставлен для совместимости вызова
    before = _require_snapshot(platform)
    procs = list(platform.list_processes_memory())
    fg = platform.foreground_pid()
    targets, skipped = select_trim_targets(procs, fg)
    if progress:
        progress(0, max(len(targets), 1), f"К сжатию: {len(targets)} процессов…")
    pids = [p.pid for p in targets]
    if cancel is not None and cancel.is_set():
        after = platform.memory_info() or before
        return MemoryActionReport(
            action="trim",
            before=before,
            after=after,
            skipped_protected=len(skipped),
            error="отменено",
        )
    results = platform.empty_working_sets(pids) if pids else {}
    trimmed = denied = errors = 0
    for _pid, err in results.items():
        if cancel is not None and cancel.is_set():
            break
        if err is None:
            trimmed += 1
        elif err == "denied":
            denied += 1
        else:
            errors += 1
        if progress:
            done = trimmed + denied + errors
            progress(done, max(len(pids), 1), f"Сжимаю рабочие наборы… {done}/{len(pids)}")
    if after_delay:
        time.sleep(after_delay)
    after = platform.memory_info() or before
    report = MemoryActionReport(
        action="trim",
        before=before,
        after=after,
        trimmed=trimmed,
        skipped_denied=denied,
        skipped_protected=len(skipped),
        skipped_error=errors,
        error="отменено" if cancel is not None and cancel.is_set() else None,
    )
    _log_report(log_path, report)
    return report


def purge_standby(
    platform,
    log_path: str | None = None,
    after_delay: float = 0.4,
    cancel: Event | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> MemoryActionReport:
    """Очистить кэш ожидания. Требует, чтобы platform.purge_standby_list умел это сделать (админ)."""
    del cancel  # операция короткая и неделимая на стороне ядра
    if progress:
        progress(0, 1, "Очищаю кэш ожидания…")
    before = _require_snapshot(platform)
    err = platform.purge_standby_list()
    if after_delay:
        time.sleep(after_delay)
    after = platform.memory_info() or before
    if progress:
        progress(1, 1, "Готово.")
    report = MemoryActionReport(action="standby", before=before, after=after, error=err)
    _log_report(log_path, report)
    return report


def top_processes(processes: list[ProcessMem], limit: int = 40) -> list[ProcessMem]:
    return sorted(processes, key=lambda p: p.working_set, reverse=True)[:limit]


def format_mb(n: int) -> str:
    return f"{n / (1024 * 1024):.1f} МБ"
