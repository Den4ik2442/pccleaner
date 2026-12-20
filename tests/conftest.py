import os
import sys
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cleaner_core import Env  # noqa: E402


@pytest.fixture
def env(tmp_path: Path) -> Env:
    home = tmp_path / "Users" / "danil"
    local = home / "AppData" / "Local"
    roaming = home / "AppData" / "Roaming"
    for d in (local / "Temp", roaming, home / "Downloads", home / "Pictures", home / "Videos"):
        d.mkdir(parents=True)
    (tmp_path / "Windows" / "Temp").mkdir(parents=True)
    (tmp_path / "ProgramData").mkdir()
    steam = tmp_path / "Program Files (x86)" / "Steam"
    steam.mkdir(parents=True)
    return Env(
        home=str(home),
        temp=str(local / "Temp"),
        windir=str(tmp_path / "Windows"),
        localappdata=str(local),
        appdata=str(roaming),
        programdata=str(tmp_path / "ProgramData"),
        log_dir=str(local / "PCCleaner"),
        downloads=str(home / "Downloads"),
        pictures=str(home / "Pictures"),
        videos=str(home / "Videos"),
        steam=str(steam),
        program_files=(str(tmp_path / "Program Files"), str(tmp_path / "Program Files (x86)")),
    )


# --------------------------------------------------------------------------- #
# Страховка для запуска тестов на настоящем Windows: любые функции, которые что-то
# меняют в системе (корзина, UAC, процессы, реестр, schtasks, деинсталляторы), в тестах
# запрещены — вызов немедленно роняет тест, а не трогает систему.
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _no_real_system_changes(monkeypatch):
    import winapi

    if not winapi.IS_WINDOWS:
        yield
        return

    def forbid(name):
        def _f(*_a, **_k):
            raise AssertionError(f"тест попытался вызвать системную функцию {name}")

        return _f

    for name in ("relaunch_as_admin", "run_hidden", "notify", "reveal_in_explorer", "shell_execute_wait"):
        monkeypatch.setattr(winapi, name, forbid(name))
    for name in ("recycle_files", "recycle_empty", "empty_working_sets", "purge_standby_list"):
        monkeypatch.setattr(winapi.WindowsPlatform, name, forbid(name))
    import startup

    monkeypatch.setattr(startup.WinRegistry, "set_binary", forbid("set_binary"))
    for name in ("verify_authenticode", "open_device_properties", "open_system_tool", "terminate_process"):
        monkeypatch.setattr(winapi, name, forbid(name))
    import removal

    monkeypatch.setattr(removal, "run_elevated", forbid("removal.run_elevated"))
    import webbrowser

    import driver_net

    monkeypatch.setattr(webbrowser, "open", forbid("webbrowser.open"))
    monkeypatch.setattr(driver_net, "get", forbid("driver_net.get"))
    monkeypatch.setattr(driver_net, "download", forbid("driver_net.download"))
    yield
