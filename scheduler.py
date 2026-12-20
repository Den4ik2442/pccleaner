"""Задача Планировщика Windows для автоочистки (через штатную утилиту schtasks).

Задача создаётся от текущего пользователя, без повышения прав (/RL LIMITED),
запускает ``PCCleaner.exe --auto`` (или ``pythonw.exe pc_cleaner.py --auto``).
"""

from __future__ import annotations

import re
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass

from settings import DAYS

TASK_NAME = r"PCCleaner\AutoClean"
MAX_TR = 261  # ограничение schtasks на длину /TR
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_XML_DAYS = {
    "Monday": "MON",
    "Tuesday": "TUE",
    "Wednesday": "WED",
    "Thursday": "THU",
    "Friday": "FRI",
    "Saturday": "SAT",
    "Sunday": "SUN",
}

Runner = Callable[[list[str]], tuple[int, str]]


def build_task_run(exe: str, args: list[str]) -> str:
    """Строка для /TR: путь в кавычках (пути с пробелами) + --auto."""
    parts = [f'"{exe}"'] + [f'"{a}"' if " " in a else a for a in args] + ["--auto"]
    tr = " ".join(parts)
    if len(tr) > MAX_TR:
        raise ValueError(
            f"Слишком длинная команда для планировщика ({len(tr)} > {MAX_TR}). "
            "Перенесите программу в папку с коротким путём."
        )
    return tr


def build_create_args(task_run: str, freq: str, day: str, time_hhmm: str) -> list[str]:
    if freq not in ("DAILY", "WEEKLY"):
        raise ValueError("freq должен быть DAILY или WEEKLY")
    if not _TIME_RE.match(time_hhmm):
        raise ValueError("время в формате ЧЧ:ММ")
    args = ["schtasks", "/Create", "/TN", TASK_NAME, "/TR", task_run, "/SC", freq]
    if freq == "WEEKLY":
        if day not in DAYS:
            raise ValueError("неизвестный день недели")
        args += ["/D", day]
    args += ["/ST", time_hhmm, "/RL", "LIMITED", "/F"]
    return args


def build_delete_args() -> list[str]:
    return ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]


def build_query_args() -> list[str]:
    return ["schtasks", "/Query", "/TN", TASK_NAME, "/XML"]


def command_line(args: list[str]) -> str:
    """Как Windows увидит аргументы (кавычки внутри /TR экранируются как \\")."""
    return subprocess.list2cmdline(args)


@dataclass
class TaskStatus:
    exists: bool
    enabled: bool = False
    freq: str = ""
    day: str = ""
    time: str = ""
    command: str = ""
    error: str = ""

    def describe(self) -> str:
        from settings import DAYS_RU

        if self.error:
            return f"Не удалось узнать статус: {self.error}"
        if not self.exists:
            return "Задача не создана"
        when = "каждый день" if self.freq == "DAILY" else f"каждую неделю, {DAYS_RU.get(self.day, self.day).lower()}"
        state = "включена" if self.enabled else "ВЫКЛЮЧЕНА в Планировщике"
        return f"Задача {state}: {when} в {self.time}"


def parse_task_xml(xml_text: str) -> TaskStatus:
    try:
        root = ET.fromstring(xml_text.strip().lstrip("\ufeff"))
    except ET.ParseError as e:
        return TaskStatus(exists=False, error=f"неверный XML ({e})")

    def find(tag: str, base=root):
        for el in base.iter():
            if el.tag.split("}")[-1] == tag:
                return el
        return None

    st = TaskStatus(exists=True, enabled=True)
    settings_el = find("Settings")
    en = find("Enabled", settings_el if settings_el is not None else root)
    if en is not None and (en.text or "").strip().lower() == "false":
        st.enabled = False
    sb = find("StartBoundary")
    if sb is not None and sb.text and "T" in sb.text:
        st.time = sb.text.split("T")[1][:5]
    if find("ScheduleByWeek") is not None:
        st.freq = "WEEKLY"
        dow = find("DaysOfWeek")
        if dow is not None:
            for el in dow:
                st.day = _XML_DAYS.get(el.tag.split("}")[-1], st.day)
    elif find("ScheduleByDay") is not None:
        st.freq = "DAILY"
    cmd, args = find("Command"), find("Arguments")
    st.command = " ".join(x.text or "" for x in (cmd, args) if x is not None).strip()
    return st


def _default_runner(args: list[str]) -> tuple[int, str]:
    import winapi

    return winapi.run_hidden(args)


def create_task(
    exe: str, exe_args: list[str], freq: str, day: str, time_hhmm: str, runner: Runner | None = None
) -> tuple[bool, str]:
    args = build_create_args(build_task_run(exe, exe_args), freq, day, time_hhmm)
    code, out = (runner or _default_runner)(args)
    return code == 0, out.strip()


def delete_task(runner: Runner | None = None) -> tuple[bool, str]:
    code, out = (runner or _default_runner)(build_delete_args())
    return code == 0, out.strip()


def query_task(runner: Runner | None = None) -> TaskStatus:
    code, out = (runner or _default_runner)(build_query_args())
    if code != 0:
        return TaskStatus(exists=False)
    return parse_task_xml(out)
