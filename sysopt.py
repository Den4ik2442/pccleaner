"""Страница «Настройки»: питание, сон, гибернация, яркость, оптимизация диска, запуск с Windows."""

from __future__ import annotations

import re
from collections.abc import Callable

import winapi

BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
SAVER = "a1841308-3541-4fab-bc81-f71556f20b4a"
RUN_KEY = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "PCCleaner"
SLEEP_CHOICES = (("15", "15 мин"), ("30", "30 мин"), ("60", "1 час"), ("0", "Никогда"))
_GUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.I)


def _ps(script: str) -> list[str]:
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]


def power_scheme(runner: Callable | None = None) -> tuple[str, str]:
    """(guid, название) активной схемы питания; ("", "") — не узнали."""
    code, out = (runner or winapi.run_hidden)(["powercfg", "/getactivescheme"], 20)
    m = _GUID.search(out or "")
    if code != 0 or not m:
        return "", ""
    name = re.search(r"\((.+)\)", out)
    return m.group(0).lower(), name.group(1).strip() if name else ""


def set_power_scheme(guid: str, runner: Callable | None = None) -> bool:
    if not _GUID.fullmatch(guid):
        return False
    return (runner or winapi.run_hidden)(["powercfg", "/setactive", guid], 20)[0] == 0


def set_sleep_minutes(minutes: int, runner: Callable | None = None) -> bool:
    run = runner or winapi.run_hidden
    m = str(max(0, int(minutes)))
    codes = [run(["powercfg", "/change", f"standby-timeout-{src}", m], 20)[0] for src in ("ac", "dc")]
    return all(c == 0 for c in codes)


def set_hibernate(on: bool, is_admin: bool, execute: Callable | None = None) -> str | None:
    execute = execute or winapi.shell_execute_wait
    code, err = execute("powercfg.exe", f"/hibernate {'on' if on else 'off'}", "open" if is_admin else "runas", show=0)
    return err or (None if code == 0 else f"powercfg вернул код {code}")


def get_brightness(runner: Callable | None = None) -> int | None:
    """Яркость встроенного экрана (ноутбук). На обычном мониторе Windows её не отдаёт."""
    code, out = (runner or winapi.run_hidden)(
        _ps("(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness).CurrentBrightness"), 20
    )
    first = (out or "").strip().splitlines()
    return int(first[0]) if code == 0 and first and first[0].strip().isdigit() else None


def set_brightness(value: int, runner: Callable | None = None) -> bool:
    v = min(100, max(10, int(value)))
    script = (
        "$m = Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods; "
        f"$m | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={v}}} | Out-Null"
    )
    return (runner or winapi.run_hidden)(_ps(script), 20)[0] == 0


def disk_type(letter: str, runner: Callable | None = None) -> str:
    """«SSD», «HDD» или «» — не определили."""
    if not re.fullmatch(r"[A-Za-z]", letter):
        return ""
    code, out = (runner or winapi.run_hidden)(
        _ps(f"(Get-Partition -DriveLetter {letter} | Get-Disk | Get-PhysicalDisk).MediaType"), 40
    )
    up = (out or "").upper()
    return "SSD" if code == 0 and "SSD" in up else "HDD" if code == 0 and "HDD" in up else ""


def optimize_disk(letter: str, is_admin: bool, execute: Callable | None = None, cancel=None) -> str | None:
    """Встроенный defrag /O сам выбирает действие: TRIM для SSD, дефрагментацию для HDD."""
    if not re.fullmatch(r"[A-Za-z]", letter):
        return "непонятная буква диска"
    execute = execute or winapi.shell_execute_wait
    code, err = execute("defrag.exe", f"{letter}: /O", "open" if is_admin else "runas", cancel=cancel, show=0)
    return err or (None if code == 0 else f"defrag вернул код {code}")


def runs_at_startup(runner: Callable | None = None) -> bool:
    return (runner or winapi.run_hidden)(["reg", "query", RUN_KEY, "/v", RUN_NAME], 20)[0] == 0


def set_run_at_startup(on: bool, command: list[str], runner: Callable | None = None) -> bool:
    run = runner or winapi.run_hidden
    if on:
        value = " ".join(f'"{part}"' for part in command)
        return run(["reg", "add", RUN_KEY, "/v", RUN_NAME, "/t", "REG_SZ", "/d", value, "/f"], 20)[0] == 0
    return run(["reg", "delete", RUN_KEY, "/v", RUN_NAME, "/f"], 20)[0] == 0
