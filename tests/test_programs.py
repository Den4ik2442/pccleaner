"""v2.3: раздел «Программы» — реестр, разбор UninstallString, фильтры, чёрный список, остатки."""

from __future__ import annotations

import datetime as dt
import os
import threading

import pytest

import programs as pr

U = pr.UNINSTALL
UW = pr.UNINSTALL_WOW
GUID = "{12345678-ABCD-1234-ABCD-1234567890AB}"
ENV = {"SystemRoot": r"C:\Windows", "ProgramFiles": r"C:\Program Files"}


def prog(name="App", **kw) -> pr.Program:
    p = pr.Program(key=kw.pop("key", name), hive=kw.pop("hive", "HKLM"), reg_path=kw.pop("reg_path", f"{U}\\{name}"),
                   view="64-бит", name=name, **kw)  # fmt: skip
    p.block, p.risk, p.warn = pr.classify(p)
    return p


def yes(_p: str) -> bool:
    return True


# --------------------------------------------------------------------------- реестр и список
def make_reg() -> pr.FakeProgRegistry:
    return pr.FakeProgRegistry(
        {
            ("HKLM", f"{U}\\7-Zip"): {
                "DisplayName": "7-Zip 23.01 (x64)",
                "Publisher": "Igor Pavlov",
                "DisplayVersion": "23.01",
                "UninstallString": r'"C:\Program Files\7-Zip\Uninstall.exe"',
                "EstimatedSize": 5600,
                "InstallDate": "20230115",
                "InstallLocation": "C:\\Program Files\\7-Zip\\",
            },
            ("HKLM", f"{UW}\\{GUID}"): {
                "DisplayName": "Some MSI App",
                "UninstallString": f"MsiExec.exe /I{GUID}",
                "WindowsInstaller": 1,
            },
            ("HKLM", f"{U}\\Comp"): {"DisplayName": "Hidden", "SystemComponent": 1, "UninstallString": "x.exe"},
            ("HKLM", f"{U}\\Child"): {"DisplayName": "Upd", "ParentKeyName": "Office", "UninstallString": "x.exe"},
            ("HKLM", f"{U}\\KB5034441"): {"DisplayName": "Security Update for Windows (KB5034441)", "UninstallString": "x"},  # noqa: E501
            ("HKLM", f"{U}\\NoUn"): {"DisplayName": "No uninstaller"},
            ("HKLM", f"{U}\\Empty"): {},
            ("HKCU", f"{U}\\Discord"): {
                "DisplayName": "Discord",
                "Publisher": "Discord Inc.",
                "UninstallString": r"C:\Users\d\AppData\Local\Discord\Update.exe --uninstall",
                "InstallDate": "2020-05-01",
            },
            ("HKLM", f"{UW}\\7-Zip-dup"): {"DisplayName": "7-Zip 23.01 (x64)", "DisplayVersion": "23.01", "UninstallString": "u.exe"},  # noqa: E501
        }
    )  # fmt: skip


def test_list_programs_hides_system_updates_and_duplicates():
    progs, hidden = pr.list_programs(make_reg())
    names = [p.name for p in progs]
    assert names == ["7-Zip 23.01 (x64)", "Discord", "Some MSI App"]
    assert hidden["системный компонент"] == 1
    assert hidden["часть другой программы (обновление/компонент)"] == 1
    assert hidden["обновление KB"] == 1
    assert hidden["нет деинсталлятора"] == 1
    assert hidden["нет имени"] == 1
    assert hidden["дубликат записи"] == 1
    z = progs[0]
    assert z.size == 5600 * 1024 and z.size_source == "reg"
    assert z.install_date == dt.date(2023, 1, 15)
    assert z.install_location == r"C:\Program Files\7-Zip"
    assert progs[1].hive == "HKCU" and progs[1].install_date == dt.date(2020, 5, 1)
    assert progs[2].product_code == GUID and progs[2].view == "32-бит"


def test_list_programs_cancel():
    ev = threading.Event()
    ev.set()
    with pytest.raises(pr.Cancelled):
        pr.list_programs(make_reg(), ev)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("20240131", dt.date(2024, 1, 31)),
        ("2024-01-31", dt.date(2024, 1, 31)),
        ("31.01.2024", dt.date(2024, 1, 31)),
        ("1/31/2024", dt.date(2024, 1, 31)),
        ("garbage", None),
        ("", None),
        (None, None),
        ("18991230", None),
    ],
)
def test_parse_install_date(raw, expected):
    assert pr.parse_install_date(raw) == expected


def test_fake_registry_subkeys_and_remove():
    r = pr.FakeProgRegistry({("HKCU", r"Software\Vendor\App"): {"a": 1}})
    assert r.subkeys("HKCU", "Software") == ["Vendor"]
    assert r.subkeys("HKCU", r"software\vendor") == ["App"]
    assert r.exists("HKCU", r"Software\Vendor\App")
    r.remove("HKCU", r"Software\Vendor")
    assert not r.exists("HKCU", r"Software\Vendor\App")


# --------------------------------------------------------------------------- UninstallString
@pytest.mark.parametrize(
    ("cmd", "exe", "params"),
    [
        (r'"C:\Program Files\App X\unins000.exe" /SILENT', r"C:\Program Files\App X\unins000.exe", "/SILENT"),
        (r'"C:\Program Files\App X\uninst.exe"', r"C:\Program Files\App X\uninst.exe", ""),
        (r"C:\Program Files\App X\uninst.exe /S", r"C:\Program Files\App X\uninst.exe", "/S"),
        (r"C:\Apps\u.exe --uninstall --force", r"C:\Apps\u.exe", "--uninstall --force"),
        (r"rundll32.exe dfshim.dll,ShArpMaintain app.application", "rundll32.exe", "dfshim.dll,ShArpMaintain app.application"),  # noqa: E501
        (r'  "C:\a b\c.exe"   -x "y z"  ', r"C:\a b\c.exe", '-x "y z"'),
    ],
)  # fmt: skip
def test_split_command(cmd, exe, params):
    assert pr.split_command(cmd, exists=yes) == (exe, params)


def test_split_command_errors():
    with pytest.raises(pr.UninstallError):
        pr.split_command("")
    with pytest.raises(pr.UninstallError):
        pr.split_command('"C:\\no close quote.exe /S')


def test_split_unquoted_path_prefers_existing_exe():
    cmd = r"C:\Program Files\My.exe Tools\real.exe /x"
    assert pr.split_command(cmd, exists=lambda p: p.endswith("real.exe")) == (
        r"C:\Program Files\My.exe Tools\real.exe",
        "/x",
    )


def test_msiexec_i_becomes_x_and_quiet():
    p = prog("Some MSI App", key=GUID, uninstall=f"MsiExec.exe /I{GUID.lower()}", windows_installer=True)
    c = pr.build_uninstall_command(p, environ=ENV, exists=yes)
    assert c.msi and c.exe == r"C:\Windows\System32\msiexec.exe" and c.params == f"/X{GUID}"
    q = pr.build_uninstall_command(p, quiet=True, environ=ENV, exists=yes)
    assert q.params == f"/X{GUID} /qb- /norestart"
    assert p.has_quiet


def test_msiexec_without_guid_uses_key_or_fails():
    p = prog("M", key=GUID, uninstall="msiexec.exe /X", windows_installer=True)
    assert pr.build_uninstall_command(p, environ=ENV, exists=yes).params == f"/X{GUID}"
    bad = prog("M2", key="M2", uninstall="msiexec /I")
    with pytest.raises(pr.UninstallError, match="GUID"):
        pr.build_uninstall_command(bad, environ=ENV, exists=yes)


def test_quiet_uninstall_string_used_only_when_asked():
    p = prog("Q", uninstall=r'"C:\Q\unins.exe"', quiet_uninstall=r'"C:\Q\unins.exe" /VERYSILENT')
    assert pr.build_uninstall_command(p, exists=yes).params == ""
    assert pr.build_uninstall_command(p, quiet=True, exists=yes).params == "/VERYSILENT"


def test_env_vars_expanded_and_missing_exe_reported():
    p = prog("E", uninstall=r"%ProgramFiles%\E\u.exe /S")
    c = pr.build_uninstall_command(p, environ=ENV, exists=yes)
    assert c.exe == r"C:\Program Files\E\u.exe"
    with pytest.raises(pr.UninstallError, match="не найден"):
        pr.build_uninstall_command(p, environ=ENV, exists=lambda _p: False)


def test_refuses_shells_relative_paths_and_blocked():
    for cmd in (
        r"C:\Windows\System32\cmd.exe /c del x",
        r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe -c x",
    ):
        c = pr.build_uninstall_command(prog("S", uninstall=cmd), exists=yes)
        assert c.script  # 2.5: не отказ, а показ команды и подтверждение
        res = pr.run_uninstall(prog("S", uninstall=cmd), pr.FakeProgRegistry(), executor=lambda *a: pytest.fail("x"),
                               exists=yes)  # fmt: skip
        assert "подтвердить" in res.error
    with pytest.raises(pr.UninstallError, match="не абсолютный"):
        pr.build_uninstall_command(prog("R", uninstall="setup.exe /uninstall"), exists=yes)
    with pytest.raises(pr.UninstallError, match="запрещено"):
        pr.build_uninstall_command(prog("PC Cleaner", uninstall=r"C:\x\u.exe"), exists=yes)


def test_run_uninstall_waits_and_checks_registry():
    reg = make_reg()
    p = pr.list_programs(reg)[0][0]
    calls = []

    def executor(exe, params, verb, cancel):
        calls.append((exe, params, verb))
        reg.remove("HKLM", p.reg_path)  # деинсталлятор отработал
        return 0, None

    res = pr.run_uninstall(p, reg, executor=executor, exists=yes)
    assert res.ok and not res.still_installed and calls[0][2] == "open"


def test_run_uninstall_still_installed_and_errors():
    reg = make_reg()
    p = pr.list_programs(reg)[0][0]
    res = pr.run_uninstall(p, reg, executor=lambda *a: (0, None), settle=0.1, exists=yes)
    assert res.still_installed and not res.ok and "Обновить" in res.note
    res = pr.run_uninstall(p, reg, executor=lambda *a: (None, "запрос прав администратора (UAC) отклонён"), exists=yes)
    assert "UAC" in res.error and res.still_installed
    msi = pr.list_programs(reg)[0][2]
    res = pr.run_uninstall(msi, reg, executor=lambda *a: (1602, None), exists=yes)
    assert "отменено" in res.error
    blocked = prog("PC Cleaner 2.4")
    res = pr.run_uninstall(blocked, reg, executor=lambda *a: pytest.fail("не должен запускаться"))
    assert "запрещено" in res.error
    assert prog("Windows Driver Package - Intel").risk and prog("Windows Driver Package - Intel").block


# --------------------------------------------------------------------------- чёрный список
@pytest.mark.parametrize(
    ("name", "blocked"),
    [
        ("PC Cleaner 2.3", True),
        ("Windows Driver Package - Realtek (HDAudio) 6.0", True),
        ("NVIDIA Graphics Driver 551.23", True),
        ("Realtek High Definition Audio Driver", True),
        ("AMD Chipset Software", True),
        ("Driver Booster 11", False),
        ("Discord", False),
        ("Steam", False),
        ("Microsoft Visual C++ 2015-2022 Redistributable (x64)", True),
    ],
)
def test_block_rules(name, blocked):
    p = prog(name)
    assert bool(p.block) is blocked  # 2.5: системное, драйверы, среды выполнения и сам PC Cleaner не удаляются


@pytest.mark.parametrize(
    "name",
    [
        "Microsoft Visual C++ 2015-2022 Redistributable (x64) - 14.38.33130",
        "Microsoft .NET Runtime - 8.0.1 (x64)",
        "Microsoft Windows Desktop Runtime - 6.0.25 (x64)",
        "Microsoft .NET Framework 4.8.1",
        "DirectX for Windows",
        "Microsoft Edge WebView2 Runtime",
    ],
)
def test_runtimes_warn(name):
    p = prog(name, publisher="Microsoft Corporation")
    assert p.warn and p.block


def test_windows_components_by_microsoft_blocked():
    assert prog("Windows PC Health Check", publisher="Microsoft Corporation").risk
    assert not prog("Windows Terminal Preview", publisher="Someone").risk


# --------------------------------------------------------------------------- фильтры
def test_filter_and_sort():
    today = dt.date(2026, 12, 7)
    a = prog("Alpha", publisher="Zeta", size=3 * pr.BIG, install_date=dt.date(2020, 1, 1))
    b = prog("beta", publisher="Acme", size=10, install_date=dt.date(2026, 11, 1))
    c = prog("Gamma", publisher="", size=None, install_date=None)
    allp = [a, b, c]
    assert pr.filter_programs(allp, "ACM") == [b]
    assert pr.filter_programs(allp, "gam") == [c]
    assert pr.filter_programs(allp, flt="big") == [a]
    assert pr.filter_programs(allp, flt="old", today=today) == [a]
    assert [p.name for p in pr.sort_programs(allp, "size")] == ["Alpha", "beta", "Gamma"]
    assert [p.name for p in pr.sort_programs(allp, "name", reverse=True)] == ["Gamma", "beta", "Alpha"]
    assert [p.name for p in pr.sort_programs(allp, "publisher")] == ["beta", "Alpha", "Gamma"]
    assert [p.name for p in pr.sort_programs(allp, "date")] == ["Gamma", "Alpha", "beta"]
    assert a.age_days(today) > 365 and c.age_days(today) is None


# --------------------------------------------------------------------------- нормализация
@pytest.mark.parametrize(
    ("name", "norm"),
    [
        ("Notepad++ (64-bit x64)", "notepad"),
        ("Mozilla Firefox (x64 ru)", "mozillafirefox"),
        ("7-Zip 23.01 (x64)", "7zip"),
        ("OBS Studio 30.0.2", "obsstudio"),
        ("Telegram Desktop version 4.14.9", "telegramdesktopversion"),
        ("WinRAR 6.24 (64-разрядная)", "winrar"),
        ("Discord™", "discord"),
        ("VLC media player - 3.0.20", "vlcmediaplayer"),
    ],
)
def test_norm_name(name, norm):
    assert pr.norm_name(name) == norm


def test_publisher_norm():
    assert pr.norm_publisher("Valve Corporation") == "valve"
    assert pr.norm_publisher("Discord Inc.") == "discord"
    assert pr.norm_publisher("Mozilla") == "mozilla"
    assert pr.norm_publisher("ООО «Яндекс»") == "яндекс"


# --------------------------------------------------------------------------- остатки
@pytest.fixture
def lenv(env, tmp_path):
    (tmp_path / "Users" / "danil" / "AppData" / "LocalLow").mkdir(parents=True)
    for p in env.program_files:
        os.makedirs(p, exist_ok=True)
    return env


def mk(path, data=b"x" * 100):
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "f.bin"), "wb") as fh:
        fh.write(data)
    return path


def test_find_leftovers_exact_fuzzy_and_protected(lenv, tmp_path):
    pf = lenv.program_files[0]
    mk(os.path.join(pf, "Cool Editor"))  # точное
    mk(os.path.join(lenv.appdata, "CoolEditor"))  # точное (без пробела)
    mk(os.path.join(lenv.localappdata, "Cool Editor Updater"))  # похожее
    mk(os.path.join(lenv.programdata, "CoolSoft", "Cool Editor"))  # издатель\программа
    mk(os.path.join(lenv.localappdata, "Microsoft"))  # чёрный список
    mk(os.path.join(lenv.localappdata, "Temp", "Cool Editor"))  # внутри Temp — не на 1-м уровне, не ищем
    mk(os.path.join(lenv.appdata, "Other App"))  # чужое
    mk(os.path.join(lenv.localappdata, "PCCleaner"))
    p = prog("Cool Editor 2.1 (x64)", publisher="CoolSoft Ltd")
    reg = pr.FakeProgRegistry(
        {("HKCU", r"Software\CoolSoft\Cool Editor"): {"x": 1}, ("HKCU", r"Software\Microsoft\Cool Editor"): {}}
    )
    los = pr.find_leftovers(p, lenv, reg, [], self_dir=str(tmp_path / "pcc"))
    got = {os.path.relpath(lo.path, str(tmp_path)) if lo.kind == "folder" else lo.path: lo.exact for lo in los}
    assert got[os.path.join("Program Files", "Cool Editor")] is True
    assert got[os.path.join("Users", "danil", "AppData", "Roaming", "CoolEditor")] is True
    assert got[os.path.join("Users", "danil", "AppData", "Local", "Cool Editor Updater")] is False
    assert got[os.path.join("ProgramData", "CoolSoft", "Cool Editor")] is True
    assert got["HKCU\\Software\\CoolSoft\\Cool Editor"] is True
    joined = " ".join(got)
    assert (
        "Microsoft" not in joined and "Other App" not in joined and "PCCleaner" not in joined and "Temp" not in joined
    )
    assert all(lo.size == 100 for lo in los if lo.kind == "folder")
    # точные отмечены по умолчанию, неточные — нет
    assert {lo.checked_default for lo in los} == {True, False}


def test_publisher_folder_offered_only_when_unused_and_unchecked(lenv, tmp_path):
    pd = lenv.programdata
    mk(os.path.join(pd, "Acme Soft", "Widget"))
    p = prog("Widget", publisher="Acme Soft")
    los = pr.find_leftovers(p, lenv, pr.FakeProgRegistry(), [], self_dir=str(tmp_path / "pcc"))
    pub = [lo for lo in los if lo.path.endswith("Acme Soft")]
    assert pub and pub[0].exact is False
    other = prog("Gadget", publisher="Acme Soft")
    los = pr.find_leftovers(p, lenv, pr.FakeProgRegistry(), [other], self_dir=str(tmp_path / "pcc"))
    assert not [lo for lo in los if lo.path.endswith("Acme Soft")]


def test_leftovers_skip_folders_of_other_installed_programs(lenv, tmp_path):
    pf = lenv.program_files[0]
    shared = mk(os.path.join(pf, "Game Launcher"))
    p = prog("Game Launcher Beta")
    other = prog("Game Launcher", install_location=shared)
    los = pr.find_leftovers(p, lenv, pr.FakeProgRegistry(), [other], self_dir=str(tmp_path / "pcc"))
    assert not los


def test_leftovers_install_location_and_broad_location(lenv, tmp_path):
    loc = mk(os.path.join(lenv.localappdata, "Programs", "tool-x"))
    p = prog("Tool X", install_location=loc)
    los = pr.find_leftovers(p, lenv, pr.FakeProgRegistry(), [], self_dir=str(tmp_path / "pcc"))
    assert [lo.path for lo in los if lo.exact] == [loc]
    broad = prog("Broad", install_location=lenv.program_files[0])
    assert pr.find_leftovers(broad, lenv, pr.FakeProgRegistry(), [], self_dir=str(tmp_path / "pcc")) == []


def test_unsafe_folder_reasons(lenv, tmp_path):
    sd = str(tmp_path / "pcc")
    assert pr.unsafe_folder_reason(lenv.program_files[0], lenv, [], sd)
    assert pr.unsafe_folder_reason(lenv.appdata, lenv, [], sd)
    assert pr.unsafe_folder_reason(os.path.join(lenv.windir, "x"), lenv, [], sd)
    assert pr.unsafe_folder_reason(mk(str(tmp_path / "elsewhere" / "App")), lenv, [], sd)
    assert pr.unsafe_folder_reason("relative\\path", lenv, [], sd)
    assert pr.unsafe_folder_reason(mk(os.path.join(lenv.appdata, "Microsoft")), lenv, [], sd)
    own = mk(os.path.join(lenv.appdata, "MyPCC"))
    assert "PC Cleaner" in pr.unsafe_folder_reason(own, lenv, [], own)
    ok = mk(os.path.join(lenv.appdata, "SomeApp"))
    assert pr.unsafe_folder_reason(ok, lenv, [], sd) is None


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="нет симлинков")
def test_unsafe_folder_symlink(lenv, tmp_path):
    target = mk(str(tmp_path / "outside"))
    link = os.path.join(lenv.appdata, "LinkedApp")
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        pytest.skip("нет прав на симлинки")
    assert pr.unsafe_folder_reason(link, lenv, [], str(tmp_path / "pcc"))


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        (r"HKCU\Software\Vendor\App", True),
        (r"HKCU\Software\App", True),
        (r"HKCU\Software\Microsoft\Windows", False),
        (r"HKCU\Software\Classes\x", False),
        (r"HKLM\Software\Vendor", False),
        (r"HKCU\Software", False),
        (r"HKCU\Software\A\B\C", False),
        (r"HKCU\Software\Policies", False),
    ],
)
def test_unsafe_reg_reason(path, ok):
    assert (pr.unsafe_reg_reason(path) is None) is ok


class FakePlat:
    def __init__(self, fail=None):
        self.fail = fail or {}
        self.calls = []

    def recycle_files(self, paths):
        self.calls += paths
        out = {}
        for p in paths:
            if p in self.fail:
                out[p] = self.fail[p]
            else:
                import shutil

                shutil.rmtree(p)
                out[p] = None
        return out


def test_remove_leftovers_recycles_and_backs_up_registry(lenv, tmp_path):
    a = mk(os.path.join(lenv.appdata, "AppA"))
    b = mk(os.path.join(lenv.appdata, "AppB"))
    bad = mk(os.path.join(lenv.appdata, "Microsoft"))
    reg = pr.FakeProgRegistry({("HKCU", r"Software\Vendor\AppA"): {"v": 1}})
    cmds = []

    def runner(args, timeout):
        cmds.append(args)
        if args[1] == "export":
            with open(args[3], "w", encoding="utf-8") as fh:
                fh.write("Windows Registry Editor Version 5.00\n")
            return 0, ""
        reg.remove("HKCU", args[2].split("\\", 1)[1])
        return 0, "ok"

    items = [
        pr.Leftover("folder", a, True, "", 100),
        pr.Leftover("folder", b, True, "", 100),
        pr.Leftover("folder", bad, True, "", 100),
        pr.Leftover("folder", os.path.join(lenv.appdata, "Gone"), True, ""),
        pr.Leftover("regkey", r"HKCU\Software\Vendor\AppA", True, ""),
        pr.Leftover("regkey", r"HKCU\Software\Microsoft\Windows", True, ""),
    ]
    plat = FakePlat(fail={b: "занято другой программой — закройте её и повторите"})
    backup = os.path.join(lenv.log_dir, "backups")
    rep = pr.remove_leftovers(items, lenv, plat, [], reg, backup, runner, self_dir=str(tmp_path / "pcc"))
    assert [lo.path for lo in rep.removed] == [a, r"HKCU\Software\Vendor\AppA"]
    reasons = {lo.path: why for lo, why in rep.skipped}
    assert "занято" in reasons[b]
    assert "чёрном списке" in reasons[bad]
    assert reasons[os.path.join(lenv.appdata, "Gone")] == "уже удалено"
    assert "чёрном списке" in reasons[r"HKCU\Software\Microsoft\Windows"]
    assert plat.calls == [a, b]  # Microsoft не передавался в Корзину вовсе
    assert rep.freed == 100 and len(rep.backups) == 1 and os.path.isfile(rep.backups[0])
    assert [c[1] for c in cmds] == ["export", "delete"]


def test_registry_not_deleted_if_export_failed(lenv, tmp_path):
    reg = pr.FakeProgRegistry({("HKCU", r"Software\Vendor\AppA"): {"v": 1}})
    cmds = []

    def runner(args, timeout):
        cmds.append(args[1])
        return 1, "Ошибка: доступ запрещён"

    lo = pr.Leftover("regkey", r"HKCU\Software\Vendor\AppA", True, "")
    rep = pr.remove_leftovers([lo], lenv, FakePlat(), [], reg, os.path.join(lenv.log_dir, "b"), runner)
    assert cmds == ["export"] and not rep.removed and "резервную копию" in rep.skipped[0][1]
    rep = pr.remove_leftovers([lo], lenv, FakePlat(), [], reg, None, runner)
    assert "резервной копии" in rep.skipped[0][1]


# --------------------------------------------------------------------------- Магазин
APPX_JSON = (
    '[{"Name":"Microsoft.WindowsCalculator","PackageFullName":"Microsoft.WindowsCalculator_11.2311.0.0_x64__8wekyb3d8bbwe",'
    '"PackageFamilyName":"Microsoft.WindowsCalculator_8wekyb3d8bbwe","Publisher":"CN=Microsoft Corporation, O=Microsoft",'  # noqa: E501
    '"Version":"11.2311.0.0","InstallLocation":"C:\\\\Program Files\\\\WindowsApps\\\\x","SignatureKind":"Store","Date":"2024-02-01"},'  # noqa: E501
    '{"Name":"SpotifyAB.SpotifyMusic","PackageFullName":"SpotifyAB.SpotifyMusic_1.2.3.0_x86__zpdnekdrzrea0",'
    '"Publisher":"CN=453637B3-4E12-4CDF-B0D3-2A3C863BF6EF","Version":"1.2.3.0","SignatureKind":"Store","Date":""},'
    '{"Name":"Microsoft.WindowsStore","PackageFullName":"Microsoft.WindowsStore_22312.1401.5.0_x64__8wekyb3d8bbwe",'
    '"Publisher":"CN=Microsoft Corporation","Version":"1","SignatureKind":"Store"}]'
)


def test_parse_appx_json_and_names():
    apps = pr.parse_appx_json("WARNING: noise\r\n" + APPX_JSON)
    assert [a.display_name for a in apps] == ["Microsoft Store", "Spotify Music", "Калькулятор"]
    calc = apps[2]
    assert calc.publisher == "Microsoft Corporation" and calc.install_date == dt.date(2024, 2, 1)
    assert not calc.risk and not calc.block and apps[0].risk and apps[0].block
    one = pr.parse_appx_json(APPX_JSON[1:].split("},{")[0] + "}")
    assert len(one) == 1
    assert pr.parse_appx_json("") == []


def test_list_and_remove_appx_with_runner():
    seen = []

    def runner(args, timeout):
        seen.append(args[-1])
        return (0, APPX_JSON) if "Get-AppxPackage" in args[-1] else (0, "")

    apps, err = pr.list_appx(runner)
    assert len(apps) == 3 and not err
    assert "IsFramework" in seen[0] and "IsResourcePackage" in seen[0] and "NonRemovable" in seen[0]
    assert pr.remove_appx(apps[1], runner) is None
    assert "Remove-AppxPackage -Package 'SpotifyAB.SpotifyMusic_1.2.3.0_x86__zpdnekdrzrea0'" in seen[-1]
    assert apps[0].risk and "запрещено" in pr.remove_appx(apps[0], runner)  # системные пакеты не удаляются
    evil = pr.AppxPackage("x", "x'; Remove-Item C:\\ -Recurse; '", "", "", "", "", "Store")
    assert "неожиданное" in pr.remove_appx(evil, runner)
    apps, err = pr.list_appx(lambda a, t: (1, "boom"))
    assert apps == [] and "boom" in err


def test_icon_spec():
    assert pr.parse_icon_spec('"C:\\a b\\x.exe",-101') == ("C:\\a b\\x.exe", -101)
    assert pr.parse_icon_spec("C:\\x\\app.ico") == ("C:\\x\\app.ico", 0)
    assert pr.parse_icon_spec("%SystemRoot%\\i.dll,3", ENV) == ("C:\\Windows\\i.dll", 3)


def test_folder_size_and_fill(lenv):
    d = mk(os.path.join(lenv.appdata, "Sized"), b"y" * 1000)
    assert pr.folder_size(d) == 1000
    p = prog("Sized", install_location=d)
    pr.fill_folder_sizes([p])
    assert p.size == 1000 and p.size_source == "folder"


# --------------------------------------------------------------------------- по итогам проверки на реальном ПК
@pytest.mark.parametrize(
    ("name", "pub", "blocked", "warn"),
    [
        ("Microsoft Edge", "Корпорация Майкрософт", True, False),
        ("Microsoft Edge WebView2 Runtime", "Microsoft Corporation", False, True),
        ("Microsoft Windows Application Compatibility Fix", "", True, False),
        ("Microsoft Windows Desktop Runtime 10.0.13 (x64)", "Microsoft Corporation", False, True),
        ("Intel(R) Serial IO", "Intel Corporation", True, False),
        ("Intel(R) Management Engine Components", "Intel Corporation", True, False),
        ("Intel(R) Chipset Device Software", "Intel(R) Corporation", True, False),
        ("Microsoft OneDrive", "Microsoft Corporation", False, False),
        ("Telegram Desktop", "Telegram FZ-LLC", False, False),
    ],
)
def test_real_pc_classification(name, pub, blocked, warn):
    p = prog(name, publisher=pub)
    assert bool(p.risk) is blocked and bool(p.warn) is warn and bool(p.block) is (blocked or warn) and p.critical is (blocked or warn)


@pytest.mark.parametrize(
    ("name", "blocked"),
    [
        ("Microsoft.LanguageExperiencePackru-RU", True),
        ("Microsoft.MicrosoftEdge.Stable", True),
        ("Microsoft.OneDriveSync", True),
        ("Microsoft.Winget.Source", True),
        ("Microsoft.StartExperiencesApp", True),
        ("Microsoft.WindowsStore", True),
        ("Microsoft.Windows.Photos", False),
        ("Microsoft.WindowsCalculator", False),
        ("Microsoft.SkypeApp", False),
        ("A025C540.Yandex.Music", False),
        ("Claude", False),
    ],
)
def test_appx_protection(name, blocked):
    a = pr.AppxPackage(name, name + "_1.0.0.0_x64__8wekyb3d8bbwe", "", "", "", "", "Store")
    assert bool(a.risk) is blocked and bool(a.block) is blocked


@pytest.mark.parametrize(
    ("raw", "nice"),
    [
        ("Microsoft.HEIFImageExtension", "HEIF Image Extension"),
        ("NVIDIACorp.NVIDIAControlPanel", "NVIDIA Control Panel"),
        ("Microsoft.LanguageExperiencePackru-RU", "Language Experience Pack ru-RU"),
        ("A025C540.Yandex.Music", "Yandex Music"),
        ("Microsoft.Windows.Photos", "Фотографии"),
    ],
)
def test_friendly_appx_names(raw, nice):
    assert pr.friendly_appx_name(raw) == nice


def test_leftover_in_program_files_needs_admin(lenv, tmp_path):
    mk(os.path.join(lenv.program_files[0], "Cool Editor"))
    mk(os.path.join(lenv.appdata, "Cool Editor"))
    los = pr.find_leftovers(prog("Cool Editor"), lenv, pr.FakeProgRegistry(), [], self_dir=str(tmp_path / "pcc"))
    flags = {os.path.basename(os.path.dirname(lo.path)): lo.needs_admin for lo in los}
    assert flags == {"Program Files": True, "Roaming": False}


def test_real_pc_leftover_cases(lenv, tmp_path):
    sd = str(tmp_path / "pcc")
    local, pd, roam, pf = lenv.localappdata, lenv.programdata, lenv.appdata, lenv.program_files[0]
    # OneDrive: в AppData\Local\Microsoft не заходим вовсе
    mk(os.path.join(local, "Microsoft", "OneDrive"))
    mk(os.path.join(pd, "Microsoft OneDrive"))
    los = pr.find_leftovers(
        prog("Microsoft OneDrive", publisher="Microsoft Corporation"), lenv, pr.FakeProgRegistry(), [], self_dir=sd
    )
    assert [os.path.basename(lo.path) for lo in los] == ["Microsoft OneDrive"]
    # CPUID: папка издателя предлагается как папка издателя (не отмечена), программа — точно
    loc = mk(os.path.join(pf, "CPUID", "CPU-Z MSI"))
    los = pr.find_leftovers(
        prog("CPUID CPU-Z MSI 2.20.2", publisher="CPUID, Inc.", install_location=loc),
        lenv,
        pr.FakeProgRegistry(),
        [],
        self_dir=sd,
    )
    got = {os.path.basename(lo.path): (lo.exact, lo.why) for lo in los}
    assert got["CPU-Z MSI"][0] is True
    assert got["CPUID"][0] is False and "издателя" in got["CPUID"][1]
    # MSI Center SDK: имя папки установки «MSI Center» в ProgramData\MSI — только «похожее», общая папка издателя
    loc = mk(os.path.join(lenv.program_files[1], "MSI", "MSI Center"))
    mk(os.path.join(pd, "MSI", "MSI Center"))
    los = pr.find_leftovers(
        prog("MSI Center SDK", publisher="MSI", install_location=loc), lenv, pr.FakeProgRegistry(), [], self_dir=sd
    )
    pdl = [lo for lo in los if lo.path.startswith(pd)]
    assert pdl and not pdl[0].exact
    # …а если приложение «MSI Center» из Магазина установлено — папку не предлагаем
    los = pr.find_leftovers(
        prog("MSI Center SDK", publisher="MSI", install_location=loc),
        lenv,
        pr.FakeProgRegistry(),
        [],
        self_dir=sd,
        extra_names={"MSI Center"},
    )
    assert not [lo for lo in los if lo.path.startswith(pd)]
    # Discord: имя = издатель — папка программы точная
    mk(os.path.join(roam, "discord"))
    los = pr.find_leftovers(prog("Discord", publisher="Discord Inc."), lenv, pr.FakeProgRegistry(), [], self_dir=sd)
    assert [(os.path.basename(lo.path), lo.exact) for lo in los] == [("discord", True)]


def test_big_data_folder_not_checked(lenv, tmp_path, monkeypatch):
    monkeypatch.setattr(pr, "BIG_DATA", 50)
    mk(os.path.join(lenv.appdata, "Locally Uncensored"))  # 100 байт > 50
    loc = mk(os.path.join(lenv.localappdata, "Programs", "Locally Uncensored"))
    los = pr.find_leftovers(
        prog("Locally Uncensored", install_location=loc), lenv, pr.FakeProgRegistry(), [], self_dir=str(tmp_path / "x")
    )
    got = {lo.path: lo for lo in los}
    assert got[loc].exact  # папку установки размер не смущает
    data = got[os.path.join(lenv.appdata, "Locally Uncensored")]
    assert not data.exact and "ваши данные" in data.why


def test_big_install_dir_in_roaming_not_checked(lenv, tmp_path, monkeypatch):
    # Telegram ставится в Roaming\Telegram Desktop, рядом tdata — большую папку не отмечаем
    monkeypatch.setattr(pr, "BIG_DATA", 50)
    loc = mk(os.path.join(lenv.appdata, "Telegram Desktop"))
    los = pr.find_leftovers(
        prog("Telegram Desktop", install_location=loc), lenv, pr.FakeProgRegistry(), [], self_dir=str(tmp_path / "x")
    )
    got = {lo.path: lo for lo in los}
    assert not got[loc].exact and "ваши данные" in got[loc].why


def test_appx_non_removable_blocked_and_provisioned_removal():
    a = pr.AppxPackage("Microsoft.Windows.ShellExperienceHost", "Microsoft.Windows.ShellExperienceHost_1.0.0.0_neutral__cw5n1h2txyewy",
                       "", "", "", "", "System", non_removable=True)  # fmt: skip
    assert a.block and pr.remove_appx(a, lambda *x: (0, "")).startswith("удаление запрещено")
    prov = pr.AppxPackage("Clipchamp.Clipchamp", "Clipchamp.Clipchamp_2.0.0.0_neutral_~_yxz26nhyzhsrt", "", "", "", "", "",
                          provisioned=True)  # fmt: skip
    seen = []
    assert pr.remove_appx(prov, lambda args, t: (seen.append(args[-1]), (0, ""))[1]) is None
    assert "Remove-AppxProvisionedPackage -Online" in seen[0]
