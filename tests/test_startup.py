"""Автозагрузка: StartupApproved на фейковом реестре, разбор команд и .lnk."""

from __future__ import annotations

import struct

import pytest

import startup as su
from cleaner_core import CleanupLog

APPROVED_RUN = su.APPROVED + r"\Run"


def _reg():
    return su.FakeRegistry(
        {
            (su.HKCU, su.RUN): {
                "Discord": r'"C:\Users\danil\AppData\Local\Discord\Update.exe" --processStart Discord.exe',
                "Steam": r'"C:\Program Files (x86)\Steam\steam.exe" -silent',
            },
            (su.HKLM, su.RUN): {"SecurityHealth": r"%windir%\system32\SecurityHealthSystray.exe"},
            (su.HKLM, su.RUN_WOW): {"Ghost": r"C:\Old App\gone.exe /tray"},
            (su.HKCU, APPROVED_RUN): {"Steam": bytes([3, 0, 0, 0]) + b"\x11" * 8},
        }
    )


def test_list_entries_status_and_sources():
    reg = _reg()
    exists = {r"C:\Users\danil\AppData\Local\Discord\Update.exe"}.__contains__
    entries = su.list_entries(None, None, reg, exists=exists)
    by = {e.name: e for e in entries}
    assert set(by) == {"Discord", "Steam", "SecurityHealth", "Ghost"}
    assert by["Discord"].enabled and by["Discord"].target_exists
    assert by["Steam"].enabled is False
    assert by["Ghost"].source.approved == "Run32" and by["Ghost"].requires_admin
    assert by["Ghost"].target == r"C:\Old App\gone.exe" and not by["Ghost"].target_exists
    assert by["SecurityHealth"].requires_admin and by["SecurityHealth"].source.approved == "Run"


def test_disable_enable_is_reversible_and_entry_kept():
    reg = _reg()
    e = next(x for x in su.list_entries(None, None, reg) if x.name == "Discord")
    before_run = dict(reg.values(su.HKCU, su.RUN))
    su.set_enabled(e, False, reg, is_admin=False, now=1_700_000_000)
    state = reg.get(su.HKCU, APPROVED_RUN, "Discord")
    assert len(state) == 12 and state[0] == 0x03 and state[1:4] == b"\0\0\0"
    assert struct.unpack("<Q", state[4:])[0] == int((1_700_000_000 + 11644473600) * 10_000_000)
    assert dict(reg.values(su.HKCU, su.RUN)) == before_run  # сама запись Run не тронута
    again = next(x for x in su.list_entries(None, None, reg) if x.name == "Discord")
    assert again.enabled is False
    su.set_enabled(again, True, reg, is_admin=False)
    assert reg.get(su.HKCU, APPROVED_RUN, "Discord") == bytes([2]) + bytes(11)
    assert next(x for x in su.list_entries(None, None, reg) if x.name == "Discord").enabled


def test_hklm_requires_admin():
    reg = _reg()
    e = next(x for x in su.list_entries(None, None, reg) if x.name == "Ghost")
    with pytest.raises(PermissionError):
        su.set_enabled(e, False, reg, is_admin=False)
    assert reg.get(su.HKLM, su.APPROVED + r"\Run32", "Ghost") is None
    su.set_enabled(e, False, reg, is_admin=True)
    assert reg.get(su.HKLM, su.APPROVED + r"\Run32", "Ghost")[0] == 3


@pytest.mark.parametrize(
    "data,expected",
    [
        (None, True),
        (b"", True),
        (bytes([2]) + bytes(11), True),
        (bytes([6]) + bytes(11), True),
        (bytes([3]) + bytes(11), False),
        (bytes([7]) + bytes(11), False),
        ("garbage", True),
    ],
)
def test_is_enabled_state(data, expected):
    assert su.is_enabled_state(data) is expected


def test_change_is_logged(tmp_path):
    reg = _reg()
    e = next(x for x in su.list_entries(None, None, reg) if x.name == "Discord")
    log_path = tmp_path / "cleanup.log"
    with CleanupLog(str(log_path)) as log:
        su.set_enabled(e, False, reg, is_admin=False, log=log)
    text = log_path.read_text(encoding="utf-8")
    assert "STARTUP\tdisable\thkcu_run\tDiscord" in text and "new=03000000" in text


def test_extract_target_variants():
    ex = {r"C:\Program Files\App\app.exe"}.__contains__
    assert su.extract_target(r'"C:\X Y\a.exe" -min') == r"C:\X Y\a.exe"
    assert su.extract_target(r"C:\Program Files\App\app.exe /background", exists=ex) == r"C:\Program Files\App\app.exe"
    assert su.extract_target(r"%WINDIR%\a.exe", environ={"windir": r"C:\Windows"}) == r"C:\Windows\a.exe"
    assert su.extract_target("rundll32.exe shell32.dll,Control_RunDLL") == "rundll32.exe"
    assert su.extract_target("") == ""


def make_lnk(target: str, args: str = "") -> bytes:
    """Минимальный .lnk: заголовок + LinkInfo (с Unicode-путём) + аргументы."""
    flags = 0x2 | 0x80 | (0x20 if args else 0)
    header = struct.pack("<I16sI", 0x4C, b"\x01\x14\x02\x00" + bytes(12), flags) + bytes(0x4C - 24)
    ansi = target.encode("cp1251", "replace") + b"\0"
    uni = target.encode("utf-16-le") + b"\0\0"
    hsize = 0x24
    base_off = hsize
    suffix_off = base_off + len(ansi)
    uoff = suffix_off + 1
    body = ansi + b"\0" + uni
    li = struct.pack("<IIIIIIIII", hsize + len(body), hsize, 1, 0, base_off, 0, suffix_off, uoff, 0)
    li = li[:hsize] + body
    out = header + li
    if args:
        out += struct.pack("<H", len(args)) + args.encode("utf-16-le")
    return out


def test_parse_lnk_roundtrip():
    t, a = su.parse_lnk(make_lnk(r"C:\Program Files\Телеграм\Telegram.exe", "-autostart"))
    assert t == r"C:\Program Files\Телеграм\Telegram.exe" and a == "-autostart"
    assert su.parse_lnk(b"not a link") == ("", "")


def test_startup_folders(tmp_path):
    appdata = tmp_path / "Roaming"
    progdata = tmp_path / "ProgramData"
    uf = appdata.joinpath(*su.USER_STARTUP)
    cf = progdata.joinpath(*su.COMMON_STARTUP)
    uf.mkdir(parents=True)
    cf.mkdir(parents=True)
    target = tmp_path / "Telegram.exe"
    target.write_bytes(b"MZ")
    (uf / "Telegram.lnk").write_bytes(make_lnk(str(target), "-autostart"))
    (uf / "desktop.ini").write_text("x")
    (cf / "Helper.bat").write_text("@echo off")
    reg = su.FakeRegistry({(su.HKCU, su.APPROVED + r"\StartupFolder"): {"Telegram.lnk": bytes([3]) + bytes(11)}})
    entries = su.list_entries(str(appdata), str(progdata), reg)
    by = {e.name: e for e in entries}
    assert set(by) == {"Telegram.lnk", "Helper.bat"}
    tg = by["Telegram.lnk"]
    assert tg.display_name == "Telegram" and tg.target == str(target) and tg.target_exists and not tg.enabled
    assert "-autostart" in tg.command
    assert by["Helper.bat"].requires_admin and by["Helper.bat"].enabled
    su.set_enabled(tg, True, reg, is_admin=False)
    assert reg.get(su.HKCU, su.APPROVED + r"\StartupFolder", "Telegram.lnk")[0] == 2
    assert (uf / "Telegram.lnk").exists()  # ярлык не удалён и не перемещён
