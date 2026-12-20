"""Память: фильтры исключений, расчёты, история отдельно от диска, заглушки без Windows API."""

from __future__ import annotations

import inspect
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

import advisor
import auto_clean
import history as hist
import memory as mem
import winapi
from winapi import MemorySnapshot, NullPlatform, ProcessMem, WindowsPlatform

MB = 1024 * 1024
GB = 1024**3


def snap(**kw) -> MemorySnapshot:
    total = kw.get("total", 16 * GB)
    avail = kw.get("avail", 4 * GB)
    used = kw.get("used", total - avail)
    return MemorySnapshot(
        total=total,
        avail=avail,
        used=used,
        load_pct=kw.get("load_pct", int(100 * used / total)),
        free=kw.get("free", 1 * GB),
        standby=kw.get("standby", 3 * GB),
        commit=kw.get("commit", 12 * GB),
        commit_limit=kw.get("commit_limit", 24 * GB),
        page_size=kw.get("page_size", 4096),
    )


class MemPlatform(NullPlatform):
    def __init__(self, snaps=None, procs=None, fg=None, admin=False, deny=(), fail=(), purge_err=None):
        second = snap(avail=5 * GB, used=11 * GB, load_pct=69, standby=2 * GB, free=3 * GB)
        self._snaps = list(snaps or [snap(), second])
        self._procs = list(procs or [])
        self._fg = fg
        self.admin = admin
        self.deny = set(deny)
        self.fail = set(fail)
        self.purge_err = purge_err
        self.trim_calls: list[list[int]] = []
        self.purge_calls = 0

    def is_admin(self):
        return self.admin

    def memory_info(self):
        if not self._snaps:
            return snap()
        if len(self._snaps) == 1:
            return self._snaps[0]
        return self._snaps.pop(0)

    def list_processes_memory(self):
        return list(self._procs)

    def foreground_pid(self):
        return self._fg

    def empty_working_sets(self, pids):
        self.trim_calls.append(list(pids))
        out = {}
        for p in pids:
            if p in self.deny:
                out[p] = "denied"
            elif p in self.fail:
                out[p] = "не удалось сжать (код 87)"
            else:
                out[p] = None
        return out

    def purge_standby_list(self):
        self.purge_calls += 1
        return self.purge_err


PROCS = [
    ProcessMem(4, "System", 8 * MB),
    ProcessMem(0, "System Idle Process", 0),
    ProcessMem(412, "csrss.exe", 40 * MB),
    ProcessMem(500, "smss.exe", 5 * MB),
    ProcessMem(512, "wininit.exe", 10 * MB),
    ProcessMem(600, "services.exe", 30 * MB),
    ProcessMem(620, "lsass.exe", 50 * MB),
    ProcessMem(700, "winlogon.exe", 20 * MB),
    ProcessMem(880, "dwm.exe", 80 * MB),
    ProcessMem(900, "MsMpEng.exe", 200 * MB),
    ProcessMem(920, "audiodg.exe", 15 * MB),
    ProcessMem(1000, "svchost.exe", 120 * MB),
    ProcessMem(1100, "Registry", 40 * MB),
    ProcessMem(1200, "Memory Compression", 300 * MB),
    ProcessMem(2000, "chrome.exe", 2200 * MB),
    ProcessMem(2100, "Telegram.exe", 650 * MB),
    ProcessMem(2200, "explorer.exe", 180 * MB),
    ProcessMem(3000, "PCCleaner.exe", 40 * MB),
]


def test_protected_filter_and_case():
    assert mem.is_protected("System", 4) == "системный процесс"
    assert mem.is_protected("idle", 0) == "системный процесс"
    assert mem.is_protected("CSRSS.EXE", 412) == "критичный системный процесс"
    assert mem.is_protected("csrss", 1) == "критичный системный процесс"
    assert mem.is_protected("MsMpEng.exe", 9) == "критичный системный процесс"
    assert mem.is_protected("svchost.EXE", 10) == "критичный системный процесс"
    assert mem.is_protected("chrome.exe", 2000) is None
    assert mem.is_protected("Telegram.exe", 2100, foreground_pid=2100) == "окно на переднем плане"
    assert mem.is_protected("Telegram.exe", 2100, foreground_pid=1) is None
    assert mem.is_protected("explorer.exe", 2200) is None


def test_select_trim_targets_excludes_critical_and_foreground():
    targets, skipped = mem.select_trim_targets(PROCS, foreground_pid=2100)
    ids = {p.pid for p in targets}
    reasons = {p.pid: r for p, r in skipped}
    assert 2000 in ids and 2200 in ids and 3000 in ids
    assert 2100 not in ids and reasons[2100] == "окно на переднем плане"
    for pid in (0, 4, 412, 500, 512, 600, 620, 700, 880, 900, 920, 1000, 1100, 1200):
        assert pid not in ids, pid
        assert pid in reasons
    assert all(p.pid not in (0, 4) for p in targets)


def test_freed_and_history_non_negative():
    a, b = snap(avail=3 * GB), snap(avail=5 * GB)
    assert mem.freed_available(a, b) == 2 * GB
    assert mem.history_freed(a, b) == 2 * GB
    assert mem.history_freed(b, a) == 0
    assert mem.freed_available(b, a) == -2 * GB


def test_honest_standby_description():
    before = snap(avail=4 * GB, used=12 * GB, standby=3 * GB, free=1 * GB)
    after = snap(avail=4 * GB, used=12 * GB, standby=100 * MB, free=4 * GB - 100 * MB)
    report = mem.MemoryActionReport(action="standby", before=before, after=after)
    text = mem.describe_result(report)
    assert "не изменилась" in text
    assert "Кэш ожидания уменьшился" in text
    assert "уже считался свободным" in text
    before2 = snap(avail=3 * GB, used=13 * GB)
    after2 = snap(avail=5 * GB, used=11 * GB, standby=2 * GB)
    t2 = mem.describe_result(
        mem.MemoryActionReport(
            action="trim", before=before2, after=after2, trimmed=5, skipped_denied=2, skipped_protected=8
        )
    )
    assert "больше на 2.0 ГБ" in t2
    assert "Сжато процессов: 5" in t2


def test_trim_calls_only_filtered_pids(tmp_path):
    plat = MemPlatform(procs=PROCS, fg=2100, deny={2200})
    log = str(tmp_path / "cleanup.log")
    report = mem.trim_working_sets(plat, log, after_delay=0)
    assert plat.trim_calls and plat.purge_calls == 0
    called = plat.trim_calls[0]
    assert 2000 in called and 3000 in called
    assert 2100 not in called  # foreground
    assert 4 not in called and 412 not in called and 900 not in called and 1000 not in called
    assert report.trimmed == 2  # chrome + PCCleaner (explorer denied)
    assert report.skipped_denied == 1
    assert report.skipped_protected >= 12
    assert report.avail_delta == 1 * GB
    text = Path(log).read_text(encoding="utf-8")
    assert "MEMORY" in text and "trim" in text and "denied=1" in text


def test_purge_records_error_and_delta(tmp_path):
    plat = MemPlatform(
        snaps=[
            snap(standby=3 * GB, avail=4 * GB),
            snap(standby=50 * MB, avail=4 * GB, used=12 * GB, free=4 * GB - 50 * MB),
        ],
        purge_err="нет привилегии SeProfileSingleProcessPrivilege (нужны права администратора)",
    )
    report = mem.purge_standby(plat, str(tmp_path / "cleanup.log"), after_delay=0)
    assert plat.purge_calls == 1 and not plat.trim_calls
    assert report.error and "администратора" in report.error
    assert "уже считался свободным" in mem.describe_result(report)


@pytest.mark.skipif(sys.platform == "win32", reason="проверка для Linux")
def test_null_platform_does_not_call_windows_apis():
    p = NullPlatform()
    assert p.memory_info() is None
    assert p.list_processes_memory() == []
    assert p.foreground_pid() is None
    assert p.empty_working_sets([1, 2]) == {1: "недоступно на этой системе", 2: "недоступно на этой системе"}
    assert "Windows" in (p.purge_standby_list() or "")
    # даже WindowsPlatform на не-Windows ничего не вызывает
    w = WindowsPlatform()
    assert not winapi.IS_WINDOWS
    assert w.memory_info() is None
    assert w.list_processes_memory() == []
    assert w.foreground_pid() is None
    assert w.empty_working_sets([7])[7]
    assert w.purge_standby_list()


def test_winapi_memory_helpers_guarded_and_no_windll_at_import():
    src = Path(winapi.__file__).read_text(encoding="utf-8")
    in_doc = False
    for i, line in enumerate(src.splitlines(), 1):
        stripped = line.strip()
        triples = stripped.count('"""') + stripped.count("'''")
        if in_doc:
            if triples % 2:
                in_doc = False
            continue
        if triples % 2:
            in_doc = True
            continue
        if not stripped or stripped.startswith("#") or line.startswith((" ", "\t")):
            continue
        assert "windll" not in line and "WinDLL" not in line, (i, line)

    assert "GlobalMemoryStatusEx" in src
    assert "GetPerformanceInfo" in src
    assert "NtQuerySystemInformation" in src
    assert "NtSetSystemInformation" in src
    assert "EmptyWorkingSet" in src
    assert "SeProfileSingleProcessPrivilege" in src
    assert "MemoryPurgeStandbyList" in src
    assert winapi.SystemMemoryListInformation == 80
    assert winapi.MemoryPurgeStandbyList == 4
    # структуры можно создавать на Linux
    assert winapi._MEMORYSTATUSEX().dwLength == 0
    assert winapi._SYSTEM_MEMORY_LIST_INFORMATION()


def test_memory_module_has_no_ctypes():
    src = Path(mem.__file__).read_text(encoding="utf-8")
    for line in src.splitlines():
        s = line.lstrip()
        if s.startswith(("import ctypes", "from ctypes", "ctypes.windll", "ctypes.WinDLL", "WinDLL(")):
            raise AssertionError(line)
    assert "NtSetSystemInformation" not in src
    assert "import ctypes" not in src


def test_history_excludes_memory_from_disk_totals(tmp_path):
    h = hist.History(str(tmp_path / "history.db"))
    today = date(2026, 12, 5)
    ts = datetime(2026, 12, 5, 11, 0).timestamp()
    h.record("manual", [hist.Item("user_temp", 1000, 2, 0)], ts=ts)
    h.record("memory", [hist.Item("working_sets", 5 * GB, 20, 3)], ts=ts + 10, note="Сжатие рабочих наборов")
    assert h.total_freed() == 1000
    assert h.total_freed(disk_only=False) == 1000 + 5 * GB
    n, freed = h.memory_stats()
    assert n == 1 and freed == 5 * GB
    days = h.by_day(3, today=today)
    assert days[-1] == ("05.12", 1000)
    weeks = h.by_week(2, today=today)
    assert weeks[-1][1] == 1000
    runs = h.runs()
    assert [r.mode for r in runs] == ["memory", "manual"]
    assert runs[0].mode_ru == "Память"
    assert hist.MEMORY_CATEGORIES["working_sets"]


def test_tips_for_memory_warns_above_85_and_does_not_suggest_cleaning():
    high = snap(load_pct=91, used=int(0.91 * 16 * GB), avail=int(0.09 * 16 * GB), total=16 * GB)
    tips = advisor.tips_for_memory(high, [ProcessMem(1, "chrome.exe", 2 * GB), ProcessMem(2, "Telegram.exe", 1 * GB)])
    assert tips and tips[0].level == "warn" and tips[0].source == "memory"
    text = tips[0].title + tips[0].text
    assert "91%" in text and "chrome.exe" in text
    assert "автозагруз" in text.lower()
    assert "почти не помогает" in text or "не помогает" in text
    low = advisor.tips_for_memory(snap(load_pct=40, used=6 * GB, avail=10 * GB, total=16 * GB))
    assert low[0].level == "good"
    assert advisor.tips_for_memory(None) == []


def test_llm_summary_includes_memory_without_paths():
    s = advisor.build_llm_summary(
        None,
        {},
        memory_snapshot=snap(load_pct=90, total=16 * GB, used=14 * GB, avail=2 * GB),
        memory_top=[ProcessMem(1, "chrome.exe", 2 * GB)],
    )
    assert "90%" in s and "chrome.exe" in s
    assert "не «чистить» ОЗУ" in s or "не «чистить»" in s
    assert "C:\\" not in s and "/home" not in s


def test_auto_clean_never_touches_memory():
    src = Path(auto_clean.__file__).read_text(encoding="utf-8")
    for needle in ("trim_working", "purge_standby", "empty_working", "MemoryPurge", "standby_list"):
        assert needle not in src, needle
    # модуль памяти не импортируется
    assert "import memory" not in src and "from memory" not in src
    # подпись run_auto без параметров памяти
    assert "memory" not in inspect.signature(auto_clean.run_auto).parameters


def test_confirm_texts_are_honest():
    for text in (mem.TRIM_CONFIRM, mem.STANDBY_CONFIRM):
        assert "времен" in text.lower() or "коротк" in text.lower()
        assert "игр" in text.lower()
        assert "не удаля" in text.lower() or "кэш уже считался" in text.lower() or "файлы не удаляются" in text.lower()


def test_format_mb_and_top():
    assert mem.format_mb(1536 * 1024) == "1.5 МБ"
    procs = [ProcessMem(1, "a", 10), ProcessMem(2, "b", 50), ProcessMem(3, "c", 20)]
    assert [p.name for p in mem.top_processes(procs, 2)] == ["b", "c"]


def test_trim_handles_missing_snapshot():
    class Empty(NullPlatform):
        def memory_info(self):
            return None

    with pytest.raises(RuntimeError):
        mem.trim_working_sets(Empty(), after_delay=0)
