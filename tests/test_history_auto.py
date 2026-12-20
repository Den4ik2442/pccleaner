"""История (SQLite) и режим --auto."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from helpers import FakePlatform, mk

import auto_clean
import history as hist
import settings as cfg


def test_history_record_and_totals(tmp_path):
    h = hist.History(str(tmp_path / "PCCleaner" / "history.db"))
    today = date(2026, 12, 5)
    ts_today = datetime(2026, 12, 5, 10, 0).timestamp()
    ts_3d = datetime(2026, 12, 2, 10, 0).timestamp()
    ts_old = datetime(2026, 9, 1, 10, 0).timestamp()
    r1 = h.record("manual", [hist.Item("user_temp", 1000, 10, 1), hist.Item("wer", 500, 2, 0)], ts=ts_today)
    h.record("auto", [hist.Item("user_temp", 300, 3, 0)], ts=ts_3d)
    h.record("duplicates", [hist.Item("duplicates", 7000, 1, 0)], ts=ts_old)
    assert h.total_freed() == 8800
    runs = h.runs()
    assert [r.mode for r in runs] == ["manual", "auto", "duplicates"]
    assert runs[0].freed == 1500 and runs[0].files == 12 and runs[0].skipped == 1
    assert runs[1].mode_ru == "По расписанию"
    assert {i.category for i in h.items(r1)} == {"user_temp", "wer"}
    days = h.by_day(30, today=today)
    assert len(days) == 30 and days[-1] == ("05.12", 1500) and days[-4] == ("02.12", 300)
    weeks = h.by_week(12, today=today)
    assert len(weeks) == 12 and weeks[-1][1] == 1800  # пн 30.11 — вс 06.12
    assert sum(v for _, v in weeks) == 1800  # сентябрь вне 12 недель
    h.set_note(r1, "проверка")
    assert h.runs()[0].note == "проверка"


def test_history_without_path_is_safe():
    h = hist.History(None)
    assert h.record("manual", []) is None and h.runs() == [] and h.total_freed() == 0


def test_by_day_zero_filled(tmp_path):
    h = hist.History(str(tmp_path / "h.db"))
    d = h.by_day(7, today=date(2026, 1, 3))
    assert [x[0] for x in d] == [(date(2026, 1, 3) - timedelta(days=6 - i)).strftime("%d.%m") for i in range(7)]
    assert all(v == 0 for _, v in d)


def _auto_env_files(env):
    t = Path(env.temp)
    return {
        "temp": mk(t / "old.tmp"),
        "chrome": mk(Path(env.localappdata) / "Google" / "Chrome" / "User Data" / "Default" / "Cache" / "a"),
        "wintemp": mk(Path(env.windir) / "Temp" / "w.tmp"),
        "installer": mk(Path(env.downloads) / "setup.exe", mtime=0),
    }


def test_auto_cleans_only_safe_and_records_history(env):
    f = _auto_env_files(env)
    plat = FakePlatform(admin=True, recycle=(10_000, 5))  # даже с админом автоочистка его не использует
    notes = []
    code = auto_clean.run_auto(env, plat, notify=lambda t, x: notes.append((t, x)) or True)
    assert code == 0
    assert not f["temp"].exists() and not f["chrome"].exists()
    assert f["wintemp"].exists(), "Windows\\Temp требует админа — авто не трогает"
    assert f["installer"].exists(), "установщики — никогда в авто"
    assert plat.empty_calls == 0 and plat.recycled == []
    runs = hist.History(str(Path(env.log_dir) / "history.db")).runs()
    assert len(runs) == 1 and runs[0].mode == "auto" and runs[0].freed == 200
    assert notes and "Освобождено" in notes[0][1]
    assert (Path(env.log_dir) / "auto.log").exists()


def test_auto_respects_settings_and_running_browser(env):
    f = _auto_env_files(env)
    cfg.save(cfg.settings_path(env.log_dir), {"auto_categories": ["browser_chrome", "recycle", "old_installers"]})
    code = auto_clean.run_auto(env, FakePlatform(procs={"chrome.exe"}), notify=lambda *a: False)
    assert code == 0
    assert f["temp"].exists()  # не выбрано в настройках
    assert f["chrome"].exists()  # браузер запущен
    assert f["installer"].exists()
    runs = hist.History(str(Path(env.log_dir) / "history.db")).runs()
    assert runs[0].note == "уведомление не показано"


def test_auto_never_raises(env, monkeypatch):
    monkeypatch.setattr(auto_clean, "scan_all", lambda *a, **k: 1 / 0)
    assert auto_clean.run_auto(env, FakePlatform(), notify=lambda *a: True) == 1
    assert "AUTO_ERROR" in (Path(env.log_dir) / "auto.log").read_text(encoding="utf-8")


def test_pc_cleaner_auto_does_not_import_gui(env, monkeypatch):
    import sys

    import pc_cleaner

    called = {}
    monkeypatch.setattr(auto_clean, "run_auto", lambda: called.setdefault("ok", 0))
    sys.modules.pop("ui.app", None)
    assert pc_cleaner.main(["--auto"]) == 0 and "ok" in called
    assert "ui.app" not in sys.modules  # режим --auto не грузит интерфейс


def test_no_print_in_sources():
    """В exe/pythonw нет консоли: ни одного вызова print() в коде программы."""
    import ast

    root = Path(__file__).resolve().parent.parent
    for p in root.rglob("*.py"):
        if "tests" in p.parts or "tools" in p.parts:
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print"]
        assert not calls, p


def test_selftest_imports_modules_and_returns_zero(tmp_path, monkeypatch):
    import pc_cleaner

    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMP", str(tmp_path))
    assert pc_cleaner.main(["--selftest"]) == 0
    text = Path(pc_cleaner.selftest_log_path()).read_text(encoding="utf-8")
    assert text.startswith("PASS")
    assert "OK  ssl" in text and "OK  _ssl" in text and "OK  driver_net" in text and "OK  ui.app" in text


def test_ensure_stdio_allows_write_when_streams_are_none(monkeypatch):
    import pc_cleaner

    monkeypatch.setattr(pc_cleaner.sys, "stdout", None)
    monkeypatch.setattr(pc_cleaner.sys, "stderr", None)
    pc_cleaner.ensure_stdio()
    pc_cleaner.sys.stdout.write("ok\n")
    pc_cleaner.sys.stderr.write("ok\n")
    pc_cleaner.safe_write(None, "nope")
    # ImportError-ветка main не должна падать, если stderr снова None
    assert pc_cleaner.safe_write is not None
