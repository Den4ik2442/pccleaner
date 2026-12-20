"""Команда schtasks, разбор статуса, настройки автоочистки."""

from __future__ import annotations

import json
import subprocess

import pytest

import scheduler as sch
import settings as cfg
from winapi import build_self_command


def test_self_command_frozen_and_script():
    assert build_self_command(True, r"C:\Apps\PC Cleaner\PCCleaner.exe", "x.py") == (
        r"C:\Apps\PC Cleaner\PCCleaner.exe",
        [],
    )
    exe, args = build_self_command(False, r"C:\Py315\python.exe", r"C:\src\pc_cleaner.py", exists=lambda p: True)
    assert exe == r"C:\Py315\pythonw.exe" and args == [r"C:\src\pc_cleaner.py"]
    exe, _ = build_self_command(False, r"C:\Py315\pythonw.exe", "s.py", exists=lambda p: True)
    assert exe == r"C:\Py315\pythonw.exe"
    exe, _ = build_self_command(False, r"C:\Py315\python.exe", "s.py", exists=lambda p: False)
    assert exe == r"C:\Py315\python.exe"


def test_task_run_quoting():
    tr = sch.build_task_run(r"C:\Apps\PC Cleaner\PCCleaner.exe", [])
    assert tr == r'"C:\Apps\PC Cleaner\PCCleaner.exe" --auto'
    tr = sch.build_task_run(r"C:\Py315\pythonw.exe", [r"C:\Users\danil\OneDrive\Рабочий стол\pc-cleaner\pc_cleaner.py"])
    assert tr == r'"C:\Py315\pythonw.exe" "C:\Users\danil\OneDrive\Рабочий стол\pc-cleaner\pc_cleaner.py" --auto'
    with pytest.raises(ValueError):
        sch.build_task_run("C:\\" + "x" * 300 + ".exe", [])


def test_create_args_weekly_daily():
    tr = r'"C:\A B\PCCleaner.exe" --auto'
    a = sch.build_create_args(tr, "WEEKLY", "SUN", "12:00")
    assert a == [
        "schtasks",
        "/Create",
        "/TN",
        r"PCCleaner\AutoClean",
        "/TR",
        tr,
        "/SC",
        "WEEKLY",
        "/D",
        "SUN",
        "/ST",
        "12:00",
        "/RL",
        "LIMITED",
        "/F",
    ]
    d = sch.build_create_args(tr, "DAILY", "SUN", "03:30")
    assert "/D" not in d and "/RU" not in d and "HIGHEST" not in d
    line = sch.command_line(a)
    assert r'/TR "\"C:\A B\PCCleaner.exe\" --auto"' in line  # так schtasks получает кавычки внутри /TR
    for bad in (
        ("HOURLY", "SUN", "12:00"),
        ("WEEKLY", "XXX", "12:00"),
        ("DAILY", "SUN", "25:00"),
        ("DAILY", "SUN", "12:00 & calc"),
    ):
        with pytest.raises(ValueError):
            sch.build_create_args(tr, *bad)


def test_runner_called_with_expected_args():
    calls = []

    def runner(args):
        calls.append(args)
        return 0, "УСПЕХ"

    ok, _ = sch.create_task(r"C:\P\PCCleaner.exe", [], "WEEKLY", "MON", "09:15", runner=runner)
    assert ok and calls[0][:4] == ["schtasks", "/Create", "/TN", sch.TASK_NAME]
    sch.delete_task(runner=runner)
    assert calls[1] == ["schtasks", "/Delete", "/TN", sch.TASK_NAME, "/F"]


XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><CalendarTrigger><StartBoundary>2026-12-06T12:00:00</StartBoundary><Enabled>true</Enabled>
    <ScheduleByWeek><DaysOfWeek><Sunday /></DaysOfWeek><WeeksInterval>1</WeeksInterval></ScheduleByWeek>
  </CalendarTrigger></Triggers>
  <Settings><Enabled>true</Enabled></Settings>
  <Actions Context="Author"><Exec><Command>"C:\\P\\PCCleaner.exe"</Command>
    <Arguments>--auto</Arguments></Exec></Actions>
</Task>"""


def test_parse_task_xml():
    st = sch.parse_task_xml(XML)
    assert st.exists and st.enabled and st.freq == "WEEKLY" and st.day == "SUN" and st.time == "12:00"
    assert "--auto" in st.command
    assert "воскресенье" in st.describe()
    daily = XML.replace(
        "<ScheduleByWeek><DaysOfWeek><Sunday /></DaysOfWeek><WeeksInterval>1</WeeksInterval></ScheduleByWeek>",
        "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>",
    )
    assert sch.parse_task_xml(daily).freq == "DAILY"
    assert sch.query_task(runner=lambda a: (1, "ОШИБКА: не найдено")).exists is False
    assert "не создана" in sch.query_task(runner=lambda a: (1, "")).describe()


def test_auto_allowed_never_dangerous():
    allowed = set(cfg.AUTO_ALLOWED)
    for bad in ("recycle", "old_installers", "prefetch", "wu_download", "win_temp", "old_logs"):
        assert bad not in allowed
    assert {"user_temp", "wer", "shader_cache", "browser_chrome", "app_telegram"} <= allowed
    assert set(cfg.AUTO_DEFAULT) <= allowed


def test_settings_roundtrip_and_sanitize(tmp_path):
    p = tmp_path / "PCCleaner" / "settings.json"
    data = cfg.load(str(p))
    assert data == cfg.sanitize(None)
    data["auto_categories"] = ["user_temp", "recycle", "old_installers", "nonsense", "user_temp"]
    data["schedule"] = {"freq": "DAILY", "day": "MON", "time": "07:05"}
    data["dup_min_size_mb"] = 5
    assert cfg.save(str(p), data)
    loaded = cfg.load(str(p))
    assert loaded["auto_categories"] == ["user_temp"]
    assert loaded["schedule"] == {"freq": "DAILY", "day": "MON", "time": "07:05"}
    assert loaded["dup_min_size_mb"] == 5
    p.write_text(json.dumps({"schedule": {"time": "99:99", "freq": "HOURLY"}}))
    assert cfg.load(str(p))["schedule"]["time"] == "12:00"
    p.write_text("{битый json")
    assert cfg.load(str(p)) == cfg.sanitize(None)


def test_list2cmdline_sanity():
    # проверка допущения, на котором строится передача /TR
    assert subprocess.list2cmdline(["/TR", '"C:\\a b\\x.exe" --auto']) == '/TR "\\"C:\\a b\\x.exe\\" --auto"'
