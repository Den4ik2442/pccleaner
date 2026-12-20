"""Оптимизация Windows 10 для слабого ПК (2.6): определения, пресеты, безопасность, копии и откат.

Настоящая система не трогается: используется поддельная Windows в памяти (FakeSystem).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

import win10_opt as opt

ROOT = Path(__file__).resolve().parent.parent


class FakeSystem(opt.System):
    windows = True

    def __init__(self, admin=True, free=50 * 1024**3, localappdata: str | None = None):
        self.reg: dict[tuple[str, str, str], tuple[object, int]] = {}
        self.cmds: list[list[str]] = []
        self.scripts: list[str] = []
        self.admin = admin
        self.free = free
        self.power = "381b4222-f694-41f0-9685-ff5bb260df2e"
        self.schemes = {self.power, opt.HIGH_PERF}
        self.appx = [
            "Microsoft.WindowsCalculator",
            "Microsoft.Windows.Photos",
            "Microsoft.WindowsStore",
            "Microsoft.BingWeather",
            "Microsoft.XboxGamingOverlay",
            "microsoft.skypeapp",
        ]
        self.tasks_disabled: set[str] = set()
        self.dir = localappdata
        self.restore_ok = True

    # реестр
    def set(self, hive, key, name, value, typ=opt.REG_DWORD):
        self.reg[(hive, key.lower(), name.lower())] = (value, typ)

    def read(self, hive, key, name):
        return self.reg.get((hive, key.lower(), name.lower()))

    def write(self, hive, key, name, typ, value):
        self.set(hive, key, name, value, typ)

    def delete(self, hive, key, name):
        self.reg.pop((hive, key.lower(), name.lower()), None)

    def add_service(self, name, start=2, delayed=False):
        self.set(opt.HKLM, opt.SVC_KEY + name, "Start", start)
        if delayed:
            self.set(opt.HKLM, opt.SVC_KEY + name, "DelayedAutostart", 1)

    def svc(self, name):
        return opt.service_start(self, name)

    def run(self, args, timeout=60):
        self.cmds.append(list(args))
        exe = args[0].lower()
        if exe == "sc.exe" and args[1] == "config":
            mode = args[4]
            start = {"auto": 2, "delayed-auto": 2, "demand": 3, "disabled": 4}[mode]
            self.set(opt.HKLM, opt.SVC_KEY + args[2], "Start", start)
            if mode == "delayed-auto":
                self.set(opt.HKLM, opt.SVC_KEY + args[2], "DelayedAutostart", 1)
            elif self.read(opt.HKLM, opt.SVC_KEY + args[2], "DelayedAutostart") is not None:
                self.set(opt.HKLM, opt.SVC_KEY + args[2], "DelayedAutostart", 0)
            return 0, ""
        if exe == "schtasks" and args[1] == "/Change":
            if args[4] == "/Disable":
                self.tasks_disabled.add(args[3])
            else:
                self.tasks_disabled.discard(args[3])
            return 0, ""
        if exe == "powercfg" and args[1] == "/getactivescheme":
            return 0, f"Power Scheme GUID: {self.power}  (схема)"
        if exe == "powercfg" and args[1] == "/list":
            return 0, "\n".join(f"GUID схемы питания: {g}" for g in self.schemes)
        if exe == "powercfg" and args[1] == "/setactive":
            self.power = args[2].lower()
            return 0, ""
        if exe == "powercfg" and args[1] == "/h":
            self.set(
                opt.HKLM, r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled", 1 if args[2] == "on" else 0
            )
            return 0, ""
        return 0, ""

    def ps(self, script, timeout=120):
        self.scripts.append(script)
        if "Checkpoint-Computer" in script:
            return 0, "CREATED" if self.restore_ok else "ERR: System restore is disabled"
        if "Remove-AppxPackage" in script:
            m = re.search(r"\$list=@\((.*?)\);", script)
            names = [x.strip("'") for x in m.group(1).split(",")] if m else []
            low = {n.lower() for n in names}
            self.appx = [a for a in self.appx if a.lower() not in low]
            return 0, "REMOVED:" + ",".join(names) + "\nFAILED:"
        if "Get-AppxPackage" in script:
            return 0, "\n".join(self.appx)
        return 0, ""

    def is_admin(self):
        return self.admin

    def disk_free(self, drive="C:\\"):
        return self.free

    def refresh_ui(self):
        pass

    def data_dir(self):
        return self.dir

    def task_state_override(self, path):
        return "disabled" if path in self.tasks_disabled else "enabled"


SERVICES = (
    "SysMain", "WSearch", "DiagTrack", "dmwappushservice", "XblAuthManager", "XblGameSave", "XboxNetApiSvc",
    "XboxGipSvc", "Fax", "MapsBroker", "RemoteRegistry", "WerSvc", "Spooler", "bthserv", "WinDefend", "wuauserv",
)  # fmt: skip


@pytest.fixture
def fake(tmp_path):
    s = FakeSystem(localappdata=str(tmp_path / "PCCleaner"))
    for name in SERVICES:
        s.add_service(name, 2)
    s.add_service("SysMain", 2, delayed=True)
    s.set(opt.HKLM, r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled", 1)
    s.set(opt.HKLM, opt.PF_KEY, "PagingFiles", [r"?:\pagefile.sys"], opt.REG_MULTI_SZ)
    s.set(opt.HKCU, r"Software\Microsoft\Windows\CurrentVersion\Run", "OneDrive", '"C:\\OneDrive.exe" /background', 1)
    return s


def snapshot(s: FakeSystem):
    return dict(s.reg), s.power, list(s.appx)


# ------------------------------------------------------------------ определения и пресеты
def test_nineteen_tweaks_unique_ids_and_groups():
    ids = [t.id for t in opt.TWEAKS]
    assert len(ids) == 19 == len(set(ids))
    expected = {
        "disable_sysmain", "disable_wsearch", "disable_delivery_opt", "disable_hibernation", "optimize_pagefile",
        "visual_effects_perf", "disable_transparency", "disable_widgets_tips", "disable_bg_apps", "disable_telemetry",
        "disable_game_dvr", "high_perf_power", "wu_manual_mode", "remove_bloatware", "disable_onedrive_autostart",
        "disable_xbox_services", "disable_unused_sys_services", "disable_print_spooler", "disable_bluetooth",
    }  # fmt: skip
    assert set(ids) == expected
    assert len(opt.GROUPS) == 5
    for t in opt.TWEAKS:
        assert t.title and t.desc and t.actions


def test_presets():
    rec = opt.preset_ids(opt.PRESET_RECOMMENDED)
    assert set(rec) == {t.id for t in opt.TWEAKS}
    safe = set(opt.preset_ids(opt.PRESET_SAFE))
    assert safe == {
        "visual_effects_perf", "disable_bg_apps", "disable_game_dvr", "disable_widgets_tips", "disable_sysmain",
        "disable_delivery_opt", "disable_onedrive_autostart", "wu_manual_mode",
    }  # fmt: skip
    for untouched in ("disable_wsearch", "remove_bloatware", "disable_print_spooler", "disable_bluetooth",
                      "optimize_pagefile"):  # fmt: skip
        assert untouched not in safe
    assert opt.preset_ids(opt.PRESET_NONE) == []
    assert opt.PRESETS[opt.PRESET_RECOMMENDED][0] == "Слабый ПК + HDD (Win10)"


def test_optional_hardware_tweaks_are_labelled():
    assert "только если нет принтера/сканера" in opt.TWEAK_BY_ID["disable_print_spooler"].title
    assert "только если нет Bluetooth" in opt.TWEAK_BY_ID["disable_bluetooth"].title
    assert "НЕ возвращает" in opt.TWEAK_BY_ID["remove_bloatware"].desc


# ------------------------------------------------------------------ безопасность
def test_defender_and_update_services_never_touched():
    for t in opt.TWEAKS:
        for a in t.actions:
            if isinstance(a, opt.Svc):
                assert a.name.lower() not in opt.PROTECTED_SERVICES, (t.id, a.name)
            if isinstance(a, opt.Reg):
                low = (a.key + "\\" + a.name).lower()
                assert "windows defender" not in low and "disableantispyware" not in low, t.id
                assert "nouauto" not in low
    wu = opt.TWEAK_BY_ID["wu_manual_mode"]
    names = {a.name: a.value for a in wu.actions if isinstance(a, opt.Reg)}
    assert names["AUOptions"] == 2 and names["NoAutoRebootWithLoggedOnUsers"] == 1
    assert not any(isinstance(a, opt.Svc) for a in wu.actions)


def test_apply_never_changes_defender(fake):
    before = {n: fake.svc(n) for n in ("WinDefend", "wuauserv")}
    res = opt.apply_tweaks(opt.preset_ids(opt.PRESET_RECOMMENDED), True, system=fake, is_admin=True)
    assert not res["errors"]
    assert {n: fake.svc(n) for n in ("WinDefend", "wuauserv")} == before
    for cmd in fake.cmds:
        assert not any(p.lower() in ("windefend", "wdnissvc", "wuauserv", "sense") for p in cmd[2:3])
    for script in fake.scripts:
        assert "defender" not in script.lower()


def test_protected_service_change_is_refused(fake):
    assert opt._set_service_start(fake, "WinDefend", 4) == "служба защищена и не изменяется"
    assert fake.svc("WinDefend") == 2


def test_bloatware_never_contains_protected_apps():
    for keep in ("Microsoft.WindowsCalculator", "Microsoft.Windows.Photos", "Microsoft.MSPaint",
                 "Microsoft.WindowsNotepad", "Microsoft.ScreenSketch", "Microsoft.WindowsStore",
                 "Microsoft.MicrosoftEdge"):  # fmt: skip
        assert keep.lower() not in {b.lower() for b in opt.BLOATWARE}
        assert opt.is_protected_appx(keep)
    installed = ["Microsoft.WindowsCalculator", "Microsoft.WindowsStore", "Microsoft.Windows.Photos",
                 "Microsoft.BingWeather", "Microsoft.MSPaint"]  # fmt: skip
    assert opt.removable_appx(installed) == ["Microsoft.BingWeather"]


def test_remove_bloatware_keeps_calculator_photos_store(fake):
    opt.apply_tweaks(["remove_bloatware"], False, system=fake, is_admin=True)
    assert {"Microsoft.WindowsCalculator", "Microsoft.Windows.Photos", "Microsoft.WindowsStore"} <= set(fake.appx)
    assert "Microsoft.BingWeather" not in fake.appx and "microsoft.skypeapp" not in fake.appx


def test_source_has_no_defender_disable_commands():
    text = (ROOT / "src" / "win10_opt.py").read_text(encoding="utf-8").lower()
    for bad in ("disableantispyware", "set-mppreference", "tamperprotection"):
        assert bad not in text


# ------------------------------------------------------------------ проверка статуса
def test_check_on_non_windows_is_unsupported():
    st = opt.check_all_tweaks(opt.NullSystem())
    assert {st[t.id] for t in opt.TWEAKS} == {opt.UNSUPPORTED}
    res = opt.apply_tweaks(["disable_sysmain"], system=opt.NullSystem())
    assert res["errors"] and not res["applied"]


def test_check_default_then_optimized(fake):
    st = opt.check_all_tweaks(fake)
    assert st["disable_sysmain"] == opt.DEFAULT
    assert st["disable_onedrive_autostart"] == opt.DEFAULT
    opt.apply_tweaks(opt.preset_ids(opt.PRESET_RECOMMENDED), False, system=fake, is_admin=True)
    st = opt.check_all_tweaks(fake)
    for t in opt.TWEAKS:
        assert st[t.id] == opt.OPTIMIZED, (t.id, st[t.id])
    assert opt.summary_counts(st) == (19, 19)


def test_missing_service_is_unsupported(fake):
    fake.reg.pop((opt.HKLM, (opt.SVC_KEY + "bthserv").lower(), "start"))
    assert opt.check_all_tweaks(fake)["disable_bluetooth"] == opt.UNSUPPORTED


# ------------------------------------------------------------------ применение, копия, откат
def test_apply_writes_backup_and_changes(fake):
    progress = []
    res = opt.apply_tweaks(["disable_sysmain", "wu_manual_mode", "high_perf_power"], True,
                           lambda d, t, s: progress.append(s), system=fake, is_admin=True)  # fmt: skip
    assert sorted(res["applied"]) == ["disable_sysmain", "high_perf_power", "wu_manual_mode"]
    assert res["restore_point"].startswith("Точка восстановления создана")
    assert progress
    path = res["backup_path"]
    assert path and os.path.basename(path).startswith("win10_opt_")
    assert os.path.dirname(path) == os.path.join(fake.dir, "backups")
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    svc = next(i for i in data["items"] if i["kind"] == "svc")
    assert svc["name"] == "SysMain" and svc["start"] == 2 and svc["delayed"] is True
    assert opt.latest_backup(fake) == path
    assert fake.svc("SysMain") == 4
    assert fake.read(opt.HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU", "AUOptions")[0] == 2
    assert fake.power == opt.HIGH_PERF


def test_rollback_restores_everything(fake):
    before = snapshot(fake)
    res = opt.apply_tweaks(opt.preset_ids(opt.PRESET_RECOMMENDED), False, system=fake, is_admin=True)
    assert snapshot(fake) != before
    rb = opt.rollback_backup(system=fake, is_admin=True)
    assert not rb["errors"], rb
    after_reg, power, _appx = snapshot(fake)
    before_reg = dict(before[0])
    # файл подкачки и гибернация тоже вернулись
    assert power == before[1]
    assert after_reg == before_reg, {k: (before_reg.get(k), after_reg.get(k)) for k in set(before_reg) | set(after_reg)
                                     if before_reg.get(k) != after_reg.get(k)}  # fmt: skip
    # SysMain снова автозапуск с отложенным стартом
    assert ["sc.exe", "config", "SysMain", "start=", "delayed-auto"] in fake.cmds
    # OneDrive вернулся в автозагрузку
    assert fake.read(opt.HKCU, r"Software\Microsoft\Windows\CurrentVersion\Run", "OneDrive") is not None
    assert any("appx" in (i or "") for i, _ in rb["skipped"])
    assert res["backup_path"] == rb["backup_path"]
    data = json.loads(Path(rb["backup_path"]).read_text(encoding="utf-8"))
    assert data.get("rolled_back")


def test_second_apply_keeps_original_values(fake):
    opt.apply_tweaks(["disable_transparency"], False, system=fake, is_admin=True)
    opt.apply_tweaks(["disable_transparency"], False, system=fake, is_admin=True)
    opt.rollback_backup(system=fake, is_admin=True)
    key = (opt.HKCU, r"software\microsoft\windows\currentversion\themes\personalize", "enabletransparency")
    assert key not in fake.reg  # значения не было изначально — его удалили


def test_pagefile_skipped_when_disk_low(fake):
    fake.free = 5 * 1024**3
    res = opt.apply_tweaks(["optimize_pagefile"], False, system=fake, is_admin=True)
    assert res["skipped"] and "12 ГБ" in res["skipped"][0][1]
    assert fake.read(opt.HKLM, opt.PF_KEY, "PagingFiles")[0] == [r"?:\pagefile.sys"]


def test_pagefile_fixed_and_reboot(fake):
    res = opt.apply_tweaks(["optimize_pagefile"], False, system=fake, is_admin=True)
    assert res["applied"] == ["optimize_pagefile"] and res["reboot_recommended"]
    assert fake.read(opt.HKLM, opt.PF_KEY, "PagingFiles")[0] == [r"C:\pagefile.sys 4096 4096"]


def test_without_admin_system_tweaks_skipped_user_tweaks_applied(fake):
    res = opt.apply_tweaks(["disable_sysmain", "disable_transparency"], True, system=fake, is_admin=False)
    assert res["applied"] == ["disable_transparency"]
    assert res["skipped"] == [("disable_sysmain", "нужны права администратора")]
    assert fake.svc("SysMain") == 2
    assert "администратора" in res["restore_point"]


def test_restore_point_failure_does_not_block(fake):
    fake.restore_ok = False
    res = opt.apply_tweaks(["disable_game_dvr"], True, system=fake, is_admin=True)
    assert res["applied"] == ["disable_game_dvr"]
    assert "выключена" in res["restore_point"]


def test_rollback_without_backup(fake):
    rb = opt.rollback_backup(system=fake, is_admin=True)
    assert rb["errors"] and "не найдена" in rb["errors"][0][1]


def test_nothing_selected(fake):
    res = opt.apply_tweaks([], False, system=fake, is_admin=True)
    assert res["errors"] and res["backup_path"] is None


def test_binary_values_survive_json_roundtrip():
    raw = b"\x9e\x1e\x07\x80"
    assert opt._dec(json.loads(json.dumps(opt._enc(raw)))) == raw


# ------------------------------------------------------------------ интеграция
def test_version_and_selftest_include_module():
    from ui import app as ui_app

    assert ui_app.APP_VERSION == "2.9.0"
    assert ui_app.Win10OptPage in ui_app.PAGES
    names = [type(t).__name__ for t in []] or None
    del names
    idx = [c.__name__ for c in ui_app.PAGES]
    assert idx.index("Win10OptPage") == idx.index("ServicesPage") + 1
    text = (ROOT / "pc_cleaner.py").read_text(encoding="utf-8")
    assert '"win10_opt"' in text and '"ui.page_win10_opt"' in text


def test_page_presets_apply_and_rollback_in_window(env, tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("нет дисплея (запустите через xvfb-run)")
    root.destroy()
    from helpers import FakePlatform

    import startup as su
    from ui import dialogs
    from ui.app import App
    from ui.page_win10_opt import Win10OptPage

    fake = FakeSystem(localappdata=str(tmp_path / "PCCleaner"))
    for name in SERVICES:
        fake.add_service(name, 2)
    fake.set(opt.HKLM, r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled", 1)
    monkeypatch.setattr(opt, "default_system", lambda: fake)
    a = App(env, FakePlatform(admin=True), su.FakeRegistry(), schtasks_runner=lambda args: (1, ""), theme_mode="dark")

    def pump(n=20):
        import time

        end = time.time() + 5
        while (a.busy or n > 0) and time.time() < end:
            a.update()
            time.sleep(0.01)
            n -= 1

    try:
        page = a.tab(Win10OptPage)
        a.select_tab(Win10OptPage)
        pump()
        assert page.loaded
        assert set(page.selected()) == set(opt.preset_ids(opt.PRESET_SAFE))
        page.use_preset(opt.PRESET_SAFE)
        assert set(page.selected()) == set(opt.preset_ids(opt.PRESET_SAFE))
        page.use_preset(opt.PRESET_NONE)
        assert page.selected() == []
        page.use_preset(opt.PRESET_RECOMMENDED)
        dialogs.responder = lambda kind, h, b: True
        before = dict(fake.reg)
        page.apply()
        pump()
        assert fake.svc("SysMain") == 4
        assert page.statuses["disable_sysmain"] == opt.OPTIMIZED
        assert "Оптимизировано" in page.count_lbl.cget("text")
        page.rollback()
        pump()
        assert fake.svc("SysMain") == 2
        assert {k: v for k, v in fake.reg.items()} == before
    finally:
        dialogs.responder = None
        dialogs.LOG.clear()
        a.destroy()


# ------------------------------------------------------------------ 2.9: профиль ПК
class ProfileSystem(FakeSystem):
    def __init__(self, build, media):
        super().__init__()
        self.build, self.media = build, media

    def read(self, hive, key, name):
        if name == "CurrentBuildNumber":
            return (self.build, 1) if self.build else None
        return super().read(hive, key, name)

    def ps(self, script, timeout=120):
        if "Get-PhysicalDisk" in script and "Get-Partition" in script:
            return (0, self.media) if self.media else (0, "")
        return super().ps(script, timeout)


@pytest.mark.parametrize(
    ("build", "media", "win", "disk", "preset"),
    [
        ("22631", "SSD|NVMe", "Windows 11", "SSD", opt.PRESET_WIN11_SSD),
        ("19045", "HDD|SATA", "Windows 10", "HDD", opt.PRESET_RECOMMENDED),
        ("19045", "SSD|SATA", "Windows 10", "SSD", opt.PRESET_WIN11_SSD),
        ("26100", "HDD|SATA", "Windows 11", "HDD", opt.PRESET_RECOMMENDED),
        ("22631", "Unspecified|NVMe", "Windows 11", "SSD", opt.PRESET_WIN11_SSD),
        ("22631", "", "Windows 11", "неизвестно", opt.PRESET_SAFE),
    ],
)
def test_detect_profile(build, media, win, disk, preset):
    prof = opt.detect_profile(ProfileSystem(build, media))
    assert (prof["windows"], prof["media"], prof["preset"]) == (win, disk, preset)
    assert prof["text"].startswith(f"Определено: {win}")


def test_detect_profile_non_windows():
    prof = opt.detect_profile(opt.NullSystem())
    assert prof["media"] == "неизвестно" and prof["preset"] == opt.PRESET_SAFE


def test_win11_ssd_preset_contents():
    ids = set(opt.preset_ids(opt.PRESET_WIN11_SSD))
    assert "disable_delivery_opt" in ids and "disable_hibernation" in ids
    assert not ids & {"disable_sysmain", "disable_wsearch", "visual_effects_perf", "disable_onedrive_autostart"}
