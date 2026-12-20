"""v2.5: полный деинсталлятор — запреты, задание удаления, поиск остатков по всему ПК, portable-скан."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest
from helpers import FakePlatform

import deep
import discovery as dsc
import programs as pr
import removal as rm


@pytest.fixture
def fenv(env, tmp_path):
    (tmp_path / "Users" / "danil" / "AppData" / "LocalLow").mkdir(parents=True)
    for p in env.program_files:
        os.makedirs(p, exist_ok=True)
    (tmp_path / "Windows" / "Prefetch").mkdir(parents=True)
    (tmp_path / "Windows" / "System32" / "drivers").mkdir(parents=True)
    return env


def mk(path, data=b"x" * 100):
    os.makedirs(path, exist_ok=True)
    Path(path, "f.bin").write_bytes(data)
    return path


def prog(name, **kw):
    p = pr.Program(key=kw.pop("key", name), hive=kw.pop("hive", "HKLM"), reg_path=kw.pop("reg_path", f"{pr.UNINSTALL}\\{name}"),
                   view="64-бит", name=name, **kw)  # fmt: skip
    p.block, p.risk, p.warn = pr.classify(p)
    return p


# --------------------------------------------------------------------------- запреты
def test_absolute_bans_for_paths(fenv, tmp_path):
    sd = str(tmp_path / "pcc")
    os.makedirs(sd)
    w = fenv.windir
    bad = [
        w, os.path.join(w, "System32"), os.path.join(w, "System32", "kernel32.dll"), str(tmp_path / "Users"),
        fenv.home, fenv.appdata, fenv.localappdata, fenv.programdata, fenv.program_files[0],
        os.path.join(fenv.home, "Desktop"), os.path.join(fenv.home, "Documents"), sd, fenv.log_dir, "relative",
        str(tmp_path / "Users" / "other"),
    ]  # fmt: skip
    for b in bad:
        assert rm.path_forbidden(b, fenv, sd), b
    ok = [
        os.path.join(fenv.program_files[0], "Cool"), os.path.join(fenv.appdata, "Cool"),
        os.path.join(w, "Temp", "x.tmp"), os.path.join(w, "Prefetch", "COOL.EXE-12345678.pf"),
        os.path.join(w, "System32", "drivers", "cooldrv.sys"), str(tmp_path / "D" / "Games" / "Cool"),
    ]  # fmt: skip
    for o in ok:
        assert rm.path_forbidden(o, fenv, sd) is None, o
    assert rm.path_forbidden(os.path.join(w, "System32", "drivers", "ntfs.sys"), fenv, sd)


def test_boot_driver_and_critical_services_banned():
    reg = pr.FakeProgRegistry({
        ("HKLM", rf"{rm.SERVICES}\bootdrv"): {"Start": 0, "ImagePath": r"\SystemRoot\System32\drivers\bootdrv.sys"},
        ("HKLM", rf"{rm.SERVICES}\Winmgmt"): {"Start": 2, "ImagePath": r"C:\Windows\system32\svchost.exe -k netsvcs"},
        ("HKLM", rf"{rm.SERVICES}\CoolSvc"): {"Start": 2, "ImagePath": r'"C:\Program Files\Cool\svc.exe"'},
        ("HKLM", rf"{rm.SERVICES}\CoolDrv"): {"Start": 1, "Type": 1},
    })  # fmt: skip
    assert rm.service_forbidden("bootdrv", reg) and rm.service_forbidden("Winmgmt", reg)
    assert rm.service_forbidden("ntfs", reg) and rm.service_forbidden("x\\y", reg)
    assert rm.service_forbidden("CoolSvc", reg) is None and rm.service_forbidden("CoolDrv", reg) is None


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        (r"HKLM\SOFTWARE\Cool", True),
        (r"HKLM\SOFTWARE\WOW6432Node\CoolSoft\Cool", True),
        (r"HKCU\Software\Cool", True),
        (r"HKLM\SOFTWARE\Classes\CLSID\{1}", True),
        (r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Cool", True),
        (r"HKU\S-1-5-21-1\Software\Cool", True),
        (r"HKCR\CoolFile", True),
        (r"HKLM\SOFTWARE", False),
        (r"HKLM\SOFTWARE\Microsoft", False),
        (r"HKLM\SOFTWARE\Microsoft\Windows", False),
        (r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run", False),
        (r"HKLM\SYSTEM\CurrentControlSet", False),
        (r"HKLM\SAM\x", False),
        (r"HKCU\Software", False),
        (r"HKCU\Software\Classes", False),
        (r"HKU\S-1-5-21-1", False),
        (r"HKLM\SOFTWARE\Classes\CLSID", False),
        (r"HKLM", False),
        (r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Installer\UserData\S-1\Products\X", False),
        ("HKXX\\Software\\x", False),
    ],
)
def test_registry_bans(path, ok):
    assert (rm.reg_forbidden(path) is None) is ok


def test_registry_values_allowed_in_run_but_not_winlogon():
    assert rm.reg_forbidden(r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run", value_mode=True) is None
    assert rm.reg_forbidden(r"HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon", value_mode=True)
    assert rm.reg_forbidden(r"HKLM\SYSTEM\CurrentControlSet\Control", value_mode=True)


# --------------------------------------------------------------------------- задание удаления
def test_apply_job_order_backups_and_bans(fenv, tmp_path):
    folder = mk(os.path.join(fenv.program_files[0], "Cool"))
    reg = pr.FakeProgRegistry({("HKLM", r"SOFTWARE\Cool"): {"a": 1}, ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"): {"Cool": "x"},
                               ("HKLM", rf"{rm.SERVICES}\CoolSvc"): {"Start": 3}})  # fmt: skip
    calls = []

    def runner(args, timeout):
        calls.append(args)
        if args[:2] == ["reg", "export"]:
            Path(args[3]).write_text("Windows Registry Editor Version 5.00\n", encoding="utf-8")
            return 0, ""
        if args[:2] == ["reg", "delete"]:
            if "/v" in args:
                reg.data[("HKCU", r"software\microsoft\windows\currentversion\run")].pop(args[args.index("/v") + 1])
            else:
                reg.remove(*rm.split_reg(args[2]))
            return 0, ""
        if args[0] == "schtasks" and args[1] == "/Query":
            return 0, "<Task/>"
        return 0, "OK"

    killed = []

    class P:
        def __init__(self, pid, path):
            self.pid, self.path, self.name = pid, path, os.path.basename(path)

    procs = lambda: [P(10, os.path.join(folder, "cool.exe")), P(11, str(tmp_path / "other.exe"))]  # noqa: E731
    job = rm.Job([
        rm.Action("folder", folder), rm.Action("regkey", r"HKLM\SOFTWARE\Cool"),
        rm.Action("regvalue", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run", "Cool"),
        rm.Action("service", "CoolSvc"), rm.Action("task", "\\Cool Update"), rm.Action("kill", folder),
        rm.Action("folder", fenv.windir), rm.Action("regkey", r"HKLM\SOFTWARE\Microsoft"),
    ], restore=True, restore_name="Cool")  # fmt: skip
    plat = FakePlatform(trash=tmp_path / "trash")
    backup = os.path.join(fenv.log_dir, "backups")
    rep = rm.apply_job(job, fenv, plat, reg, runner, backup, procs=procs, terminate=lambda pid: killed.append(pid))
    assert rep.restore == "ok" and "Checkpoint-Computer" in calls[0][-1]
    kinds = [a.kind for a, _ in rep.done]
    assert kinds == ["kill", "service", "task", "regvalue", "regkey", "folder"]
    assert killed == [10] and plat.recycled == [folder] and not reg.exists("HKLM", r"SOFTWARE\Cool")
    assert {a.path for a, m in rep.failed} == {fenv.windir, r"HKLM\SOFTWARE\Microsoft"}
    assert all(m.startswith("запрещено") for _a, m in rep.failed)
    assert any(b.endswith(".xml") for b in rep.backups) and sum(b.endswith(".reg") for b in rep.backups) == 3
    assert ["sc", "delete", "CoolSvc"] in calls


def test_restore_failure_aborts_unless_forced(fenv, tmp_path):
    folder = mk(os.path.join(fenv.appdata, "Cool"))
    runner = lambda args, t: (3, "FAIL защита системы отключена")  # noqa: E731
    job = rm.Job([rm.Action("folder", folder)], restore=True)
    plat = FakePlatform(trash=tmp_path / "trash")
    rep = rm.apply_job(job, fenv, plat, pr.FakeProgRegistry(), runner, None)
    assert rep.aborted and rep.restore.startswith("fail") and os.path.isdir(folder)
    job.force_without_restore = True
    rep = rm.apply_job(job, fenv, plat, pr.FakeProgRegistry(), runner, None)
    assert not rep.aborted and plat.recycled == [folder]


def test_job_and_report_json_roundtrip(tmp_path):
    job = rm.Job([rm.Action("regvalue", r"HKCU\Software\X", "v", "lbl")], restore=True, title="t")
    assert rm.Job.from_json(job.to_json()) == job
    rep = rm.Report(done=[(rm.Action("folder", "C:\\x"), "ok")], backups=["b.reg"], restore="ok")
    assert rm.Report.from_json(rep.to_json()) == rep
    p = rm.write_job(job, str(tmp_path))
    assert os.path.isfile(p) and rm.result_path(p).endswith("result.json")
    assert "Сделано" in rm.report_text(rep)


def test_run_elevated_uses_runas_and_reads_result(tmp_path, monkeypatch):
    import winapi

    monkeypatch.setattr(winapi, "self_command", lambda gui=True: ("pcc.exe", []))
    seen = {}

    def executor(exe, params, verb, cancel, timeout, show):
        seen.update(exe=exe, params=params, verb=verb)
        job_path = params.split("--apply-removal ", 1)[1].strip('"')
        Path(rm.result_path(job_path)).write_text(rm.Report(restore="ok").to_json(), encoding="utf-8")
        return 0, None

    rep = rm.run_elevated(rm.Job([rm.Action("regkey", r"HKLM\SOFTWARE\X")]), str(tmp_path), executor=executor)
    assert seen["verb"] == "runas" and "--apply-removal" in seen["params"] and rep.restore == "ok"


def test_import_reg_elevates_only_for_hklm(tmp_path):
    hkcu = tmp_path / "a.reg"
    hkcu.write_text("Windows Registry Editor Version 5.00\n\n[HKEY_CURRENT_USER\\Software\\X]\n", encoding="utf-8")
    hklm = tmp_path / "b.reg"
    hklm.write_bytes(
        "Windows Registry Editor Version 5.00\r\n\r\n[HKEY_LOCAL_MACHINE\\SOFTWARE\\X]\r\n".encode("utf-16")
    )
    runs, ex = [], []
    assert rm.import_reg(str(hkcu), lambda a, t: (runs.append(a), (0, ""))[1], False) is None
    assert (
        rm.import_reg(str(hklm), lambda a, t: pytest.fail("x"), False, executor=lambda *a: (ex.append(a), (0, None))[1])
        is None
    )
    assert runs[0][:2] == ["reg", "import"] and ex[0][2] == "runas"
    assert rm.import_reg(str(tmp_path / "x.txt"), None, True)


# --------------------------------------------------------------------------- остатки по всему ПК
def lnk_bytes(target: str) -> bytes:
    """Минимальный .lnk с LinkInfo/LocalBasePath."""
    path = target.encode("latin-1") + b"\x00"
    li_hdr = 0x1C
    li = struct.pack("<IIIIIII", li_hdr + len(path), li_hdr, 1, 0, li_hdr, 0, 0) + path
    hdr = bytearray(0x4C)
    hdr[0:4] = b"\x4c\x00\x00\x00"
    struct.pack_into("<I", hdr, 0x14, 0x2)
    return bytes(hdr) + li


def test_read_lnk(tmp_path):
    p = tmp_path / "a.lnk"
    p.write_bytes(lnk_bytes(r"C:\Program Files\Cool\cool.exe"))
    assert deep.read_lnk(str(p)) == r"C:\Program Files\Cool\cool.exe"
    (tmp_path / "bad.lnk").write_bytes(b"nope")
    assert deep.read_lnk(str(tmp_path / "bad.lnk")) == ""


def test_clean_image():
    assert deep.clean_image(r'"C:\Program Files\Cool\svc.exe" -run') == r"C:\Program Files\Cool\svc.exe"
    assert (
        deep.clean_image(r"\SystemRoot\System32\drivers\cool.sys", r"C:\Windows")
        == r"C:\Windows\System32\drivers\cool.sys"
    )
    assert deep.clean_image(r"\??\C:\Cool\drv.sys") == r"C:\Cool\drv.sys"


def test_deep_leftovers_whole_pc(fenv, tmp_path):
    pf = fenv.program_files[0]
    loc = mk(os.path.join(pf, "CoolEditor"))
    Path(loc, "cooleditor.exe").write_bytes(b"MZ")
    mk(os.path.join(fenv.appdata, "CoolEditor"))
    mk(os.path.join(fenv.appdata, "CoolEditor", "tdata"))  # данные: не отмечать
    other_prof = tmp_path / "Users" / "anna"
    mk(str(other_prof / "AppData" / "Roaming" / "CoolEditor"))
    drive_d = tmp_path / "D"
    mk(str(drive_d / "Games" / "CoolEditor"))
    Path(fenv.windir, "Prefetch", "COOLEDITOR.EXE-1A2B3C4D.pf").write_bytes(b"x")
    desk = Path(fenv.home, "Desktop")
    desk.mkdir()
    (desk / "Cool Editor.lnk").write_bytes(lnk_bytes(os.path.join(loc, "cooleditor.exe")))
    (desk / "Other.lnk").write_bytes(lnk_bytes(str(tmp_path / "Other" / "o.exe")))
    S = rm.SERVICES
    reg = pr.FakeProgRegistry({
        ("HKLM", r"SOFTWARE\CoolSoft\Cool Editor"): {"x": 1},
        ("HKLM", r"SOFTWARE\Microsoft\Edge"): {"x": 1},
        ("HKCU", r"Software\CoolEditor"): {"x": 1},
        ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\cooleditor.exe"): {"": os.path.join(loc, "cooleditor.exe")},
        ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"): {"CoolEditor": f'"{loc}\\cooleditor.exe" /tray', "Discord": "x"},
        ("HKLM", r"SOFTWARE\Classes\CoolEditor.Doc\shell\open\command"): {"": f'"{loc}\\cooleditor.exe" "%1"'},
        ("HKLM", r"SOFTWARE\Classes\.cool\OpenWithProgids"): {"CoolEditor.Doc": ""},
        ("HKLM", r"SOFTWARE\Classes\CLSID\{AAA}\InprocServer32"): {"": f"{loc}\\shellext.dll"},
        ("HKLM", r"SOFTWARE\Classes\*\shellex\ContextMenuHandlers\CoolMenu"): {"": "{AAA}"},
        ("HKLM", rf"{S}\CoolEditorSvc"): {"ImagePath": f'"{loc}\\svc.exe"', "Start": 2, "Type": 16},
        ("HKLM", rf"{S}\Winmgmt"): {"ImagePath": r"C:\Windows\system32\svchost.exe -k netsvcs", "Start": 2, "DisplayName": "CoolEditor"},
        ("HKLM", deep.FW): {"{R1}": f"v2.31|Action=Allow|App={loc}\\cooleditor.exe|Name=Cool Editor|", "{R2}": "v2.31|App=C:\\x.exe|Name=@shell32|"},
        ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\SharedDLLs"): {f"{loc}\\shared.dll": 1},
        ("HKLM", r"SOFTWARE\Vendor\Settings"): {"InstallDir": loc},
    })  # fmt: skip
    p = prog("Cool Editor", publisher="CoolSoft", install_location=loc, display_icon=f"{loc}\\cooleditor.exe,0")
    import json

    tasks = [{"Path": "\\", "Name": "CoolEditor Update", "Exec": f"{loc}\\cooleditor.exe /update"},
             {"Path": "\\Microsoft\\Windows\\", "Name": "Defrag", "Exec": "defrag.exe"}]  # fmt: skip
    runner = lambda a, t: (0, json.dumps(tasks))  # noqa: E731
    ctx = deep.DeepContext(fenv, reg, installed=[], drives=[str(drive_d)], profiles=[fenv.home, str(other_prof)],
                           runner=runner, self_dir=str(tmp_path / "pcc"))  # fmt: skip
    t = deep.target_from_program(p, fenv, [])
    los = deep.deep_leftovers(t, ctx)
    got = {(lo.kind, lo.path if lo.kind != "regvalue" else f"{lo.path}|{lo.value}"): lo for lo in los}

    def lvl(kind, path):
        return got[(kind, path)].level

    assert lvl("folder", loc) == "sure" and got[("folder", loc)].checked_default
    roaming = got[("folder", os.path.join(fenv.appdata, "CoolEditor"))]
    assert roaming.level == "sure" and roaming.data and not roaming.checked_default
    assert lvl("folder", str(other_prof / "AppData" / "Roaming" / "CoolEditor")) == "sure"
    d = got[("folder", str(drive_d / "Games" / "CoolEditor"))]
    assert d.level == "likely" and not d.checked_default
    assert lvl("file", os.path.join(fenv.windir, "Prefetch", "COOLEDITOR.EXE-1A2B3C4D.pf")) == "sure"
    assert lvl("file", str(desk / "Cool Editor.lnk")) == "sure" and ("file", str(desk / "Other.lnk")) not in got
    assert lvl("regkey", r"HKLM\SOFTWARE\CoolSoft\Cool Editor") == "sure"
    assert lvl("regkey", r"HKCU\Software\CoolEditor") == "sure"
    assert lvl("regkey", r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\cooleditor.exe") == "sure"
    assert lvl("regvalue", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run|CoolEditor") == "sure"
    assert (r"regvalue", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run|Discord") not in got
    assert lvl("regkey", r"HKLM\SOFTWARE\Classes\CoolEditor.Doc") == "sure"
    assert lvl("regvalue", r"HKLM\SOFTWARE\Classes\.cool\OpenWithProgids|CoolEditor.Doc") == "sure"
    assert lvl("regkey", r"HKLM\SOFTWARE\Classes\CLSID\{AAA}") == "sure"
    assert lvl("regkey", r"HKLM\SOFTWARE\Classes\*\shellex\ContextMenuHandlers\CoolMenu") == "sure"
    assert lvl("service", "CoolEditorSvc") == "sure" and ("service", "Winmgmt") not in got
    assert lvl("firewall", "{R1}") == "sure" and ("firewall", "{R2}") not in got
    assert lvl("task", "\\CoolEditor Update") == "sure" and ("task", "\\Microsoft\\Windows\\Defrag") not in got
    assert lvl("regvalue", rf"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\SharedDLLs|{loc}\shared.dll") == "sure"
    assert lvl("regvalue", r"HKLM\SOFTWARE\Vendor\Settings|InstallDir") == "likely"
    assert not any(lo.path.endswith("Edge") for lo in los)
    # всё найденное проходит абсолютные запреты, и каждое действие строится
    for a in rm.actions_from_leftovers(los):
        assert rm.forbidden_reason(a, fenv, str(tmp_path / "pcc"), reg) is None, a


def test_shared_publisher_never_sure_by_name_only(fenv, tmp_path):
    mk(os.path.join(fenv.localappdata, "IntelGraphics"))
    mk(os.path.join(fenv.programdata, "NVIDIA Corporation", "NvContainer"))
    reg = pr.FakeProgRegistry({("HKLM", r"SOFTWARE\Intel\IntelGraphics"): {}, ("HKCU", r"Software\IntelGraphics"): {}})
    p = prog("Intel Graphics", publisher="Intel Corporation")
    t = deep.target_from_program(p, fenv, [])
    los = deep.deep_leftovers(t, deep.DeepContext(fenv, reg, self_dir=str(tmp_path / "pcc")))
    assert los and all(not lo.checked_default for lo in los)
    p2 = prog("NVIDIA Container", publisher="NVIDIA Corporation")
    los2 = deep.deep_leftovers(
        deep.target_from_program(p2, fenv, []),
        deep.DeepContext(fenv, pr.FakeProgRegistry(), self_dir=str(tmp_path / "pcc")),
    )
    assert all(not lo.checked_default for lo in los2)


def test_other_installed_programs_folders_never_offered(fenv, tmp_path):
    shared = mk(os.path.join(fenv.program_files[0], "CoolSuite"))
    mk(os.path.join(shared, "Editor"))
    other = prog("Cool Viewer", install_location=os.path.join(shared, "Viewer"))
    mk(other.install_location)
    p = prog("Cool Editor", install_location=shared)
    t = deep.target_from_program(p, fenv, [other])
    assert t.folders == []  # общая папка не «личная»
    los = deep.deep_leftovers(
        t, deep.DeepContext(fenv, pr.FakeProgRegistry(), installed=[other], self_dir=str(tmp_path / "x"))
    )
    assert all(lo.path != shared and lo.path != other.install_location for lo in los)


# --------------------------------------------------------------------------- обнаружение
def test_list_all_programs_shows_hidden_and_other_users():
    U = pr.UNINSTALL
    reg = pr.FakeProgRegistry({
        ("HKLM", f"{U}\\App"): {"DisplayName": "App", "UninstallString": "C:\\a\\u.exe"},
        ("HKLM", f"{U}\\Sys"): {"DisplayName": "Sys Comp", "SystemComponent": 1, "UninstallString": "x"},
        ("HKLM", f"{U}\\KB5000001"): {"DisplayName": "Update for X (KB5000001)"},
        ("HKLM", f"{U}\\{{1234}}"): {},
        ("HKU", f"S-1-5-21-9\\{U}\\AnnaApp"): {"DisplayName": "Anna App", "UninstallString": "C:\\b\\u.exe"},
        ("HKU", "S-1-5-21-9_Classes\\x"): {},
        ("HKLM", f"{pr.PROFILE_LIST}\\S-1-5-21-9"): {"ProfileImagePath": r"C:\Users\anna"},
    })  # fmt: skip
    progs, stats = pr.list_all_programs(reg, home=r"C:\Users\danil")
    by = {p.name: p for p in progs}
    assert set(by) == {"App", "Sys Comp", "Update for X (KB5000001)", "{1234}", "Anna App"}
    assert (
        by["App"].hidden == "" and by["Sys Comp"].hidden == "системный компонент" and by["{1234}"].hidden == "нет имени"
    )
    assert by["Anna App"].user == "anna" and by["Anna App"].hive == "HKU"
    assert stats["обычные"] == 2 and by["Sys Comp"].is_system and not by["App"].is_system
    assert len(pr.list_programs(reg)[0]) == 1  # старый API: только видимые


def test_scan_found_portable_orphans_and_registered(fenv, tmp_path):
    pf = fenv.program_files[0]
    reg_loc = mk(os.path.join(pf, "Installed"))
    Path(reg_loc, "inst.exe").write_bytes(b"MZ")
    orphan = mk(os.path.join(pf, "OldTool"))
    Path(orphan, "oldtool.exe").write_bytes(b"MZ" * 100)
    winc = mk(os.path.join(pf, "Windows Defender"))
    Path(winc, "MsMpEng.exe").write_bytes(b"MZ")
    drive = tmp_path / "Ddrive"
    game = drive / "Games" / "Witcher3" / "bin" / "x64"
    game.mkdir(parents=True)
    (game / "witcher3.exe").write_bytes(b"MZ" * 50)
    (drive / "Games" / "Witcher3" / "redist").mkdir()
    (drive / "Games" / "Witcher3" / "redist" / "vcredist.exe").write_bytes(b"MZ")
    dl = Path(fenv.downloads)
    (dl / "setup_x.exe").write_bytes(b"MZ")
    (drive / "node_modules" / "x").mkdir(parents=True)
    (drive / "node_modules" / "x" / "n.exe").write_bytes(b"MZ")
    progs = [prog("Installed", install_location=reg_loc)]
    vi = lambda p: {"CompanyName": "CD PROJEKT RED", "ProductName": "The Witcher 3"} if "witcher3" in p else {}  # noqa: E731
    found, stats = dsc.scan_found(fenv, progs, [], [str(drive), str(tmp_path)], [fenv.home], version_info=vi,
                                  self_dir=str(tmp_path / "pcc"))  # fmt: skip
    by = {f.root: f for f in found}
    w = by[str(drive / "Games" / "Witcher3")]
    assert w.kind == "portable" and w.publisher == "CD PROJEKT RED" and w.name == "The Witcher 3" and w.size > 0
    assert w.main_exe.endswith("witcher3.exe")
    assert by[orphan].kind == "orphan" and by[winc].kind == "system"
    assert by[str(dl / "setup_x.exe")].kind == "single"
    assert reg_loc not in by and stats["уже установлены"] >= 1
    assert not any("node_modules" in r for r in by)
    groups = dsc.group_by_publisher(found)
    assert "CD PROJEKT RED" in groups and list(groups)[-1] == "Издатель неизвестен"


def test_parse_winget_and_compare():
    text = (
        "\r   - \r   \\ \r"
        "Name                         Id                          Version      Available Source\n"
        "-------------------------------------------------------------------------------------\n"
        "7-Zip 24.08 (x64)            7zip.7zip                   24.08                  winget\n"
        "Some Tool                    ARP\\Machine\\X64\\SomeTool     1.0\n"
    )
    rows = dsc.parse_winget(text)
    assert rows[0]["id"] == "7zip.7zip" and rows[0]["source"] == "winget" and rows[1]["name"] == "Some Tool"
    matched, unmatched = dsc.winget_compare(rows, [prog("7-Zip 24.08 (x64)")], [])
    assert matched == 1 and unmatched[0]["name"] == "Some Tool"
    assert dsc.parse_winget("нет вывода") == []


def test_target_from_folder(tmp_path):
    root = tmp_path / "Games" / "Witcher3"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "witcher3.exe").write_bytes(b"MZ")
    t = deep.target_from_folder(str(root), "The Witcher 3", "CD PROJEKT RED")
    assert "witcher3" in t.names and "witcher3.exe" in t.exes and t.folders == [str(root)]
