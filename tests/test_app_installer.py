"""«Установщик программ» (2.8): каталог, набор, команды winget, установка PC Monitor с проверкой SHA-256."""

from __future__ import annotations

import hashlib
import json

import pytest

import app_installer as ai

EXPECTED_IDS = {
    "Google.Chrome", "Mozilla.Firefox", "Brave.Brave", "Yandex.Browser", "7zip.7zip", "VideoLAN.VLC",
    "TheDocumentFoundation.LibreOffice", "ONLYOFFICE.DesktopEditors", "Notepad++.Notepad++",
    "Telegram.TelegramDesktop", "voidtools.Everything", "CrystalDewWorld.CrystalDiskInfo", "qBittorrent.qBittorrent",
}  # fmt: skip


def test_catalog_integrity():
    assert {a.winget_id for a in ai.CATALOG if a.winget_id} == EXPECTED_IDS
    assert len({a.key for a in ai.CATALOG}) == len(ai.CATALOG)
    assert [c for c, _items in ai.by_category()] == list(ai.CATEGORIES)
    assert all(items for _c, items in ai.by_category())
    pcm = ai.BY_KEY["pcmonitor"]
    assert pcm.github_repo == "Den4ik2442/pcmonitor" and pcm.category == ai.CAT_OWN
    assert not ai.BY_KEY["yandex"].preset


def test_preset_basic_set():
    names = {ai.BY_KEY[k].name for k in ai.PRESET_KEYS}
    assert names == {"7-Zip", "VLC Media Player", "LibreOffice", "Google Chrome", "Telegram Desktop", "Everything"}


def test_winget_commands():
    args = ai.install_args("7zip.7zip")
    assert args[:2] == ["winget", "install"] and args[args.index("--id") + 1] == "7zip.7zip"
    for flag in ("-e", "--silent", "--accept-package-agreements", "--accept-source-agreements"):
        assert flag in args
    assert ai.list_args("Google.Chrome")[1] == "list"
    with pytest.raises(ValueError):
        ai.install_args("bad id & calc")
    out = "Имя      ИД           Версия\n-----\n7-Zip    7zip.7zip    24.08\n"
    assert ai.winget_installed("7zip.7zip", out, 0)
    assert not ai.winget_installed("7zip.7zip", out, 1)
    assert not ai.winget_installed("VideoLAN.VLC", out, 0)


def _release(sha, sums=True, host="github.com"):
    assets = [{"name": "PCMonitor.exe", "size": 5,
               "browser_download_url": f"https://{host}/Den4ik2442/pcmonitor/releases/download/v1.3.0/PCMonitor.exe"}]  # noqa: E501
    if sums:
        assets.append({"name": "SHA256SUMS.txt",
                       "browser_download_url": "https://github.com/Den4ik2442/pcmonitor/releases/download/v1.3.0/SHA256SUMS.txt"})  # noqa: E501
    return json.dumps({"tag_name": "v1.3.0", "assets": assets}).encode(), sha


def make_fetch(sha, **kw):
    body, _ = _release(sha, **kw)

    def fetch(url, *a, **k):
        if url.endswith("SHA256SUMS.txt"):
            return f"{sha}  PCMonitor.exe\n".encode()
        return body

    return fetch


def downloader(content: bytes):
    def download(url, dest, version, progress=None, cancel=None):
        with open(dest, "wb") as fh:
            fh.write(content)
        return dest

    return download


def test_github_allowlist():
    import updater as up

    assert up.url_allowed("https://github.com/Den4ik2442/pcmonitor/releases/download/v1.3.0/PCMonitor.exe")
    assert up.url_allowed("https://release-assets.githubusercontent.com/x")
    assert not up.url_allowed("http://github.com/x")
    assert not up.url_allowed("https://evil.example/PCMonitor.exe")
    info = ai.find_pcmonitor_release(make_fetch("a" * 64, host="evil.example"))
    assert not up.url_allowed(info["exe_url"])


def test_pcmonitor_install_verifies_sha(tmp_path):
    content = b"MZ fake exe"
    sha = hashlib.sha256(content).hexdigest()
    dest = tmp_path / "PCMonitor" / "PCMonitor.exe"
    links = []

    def shortcut(args):
        links.append(args)
        return 1, ""

    ok, msg = ai.install_pcmonitor(fetch=make_fetch(sha), download=downloader(content), shortcut_runner=shortcut,
                                   dest=str(dest))  # fmt: skip
    assert ok, msg
    assert dest.read_bytes() == content and links
    assert "1.3.0" in msg


def test_pcmonitor_install_rejects_bad_sha(tmp_path):
    dest = tmp_path / "PCMonitor.exe"
    ok, msg = ai.install_pcmonitor(fetch=make_fetch("b" * 64), download=downloader(b"tampered"),
                                   shortcut_runner=lambda a: (1, ""), dest=str(dest))  # fmt: skip
    assert not ok and "не совпала" in msg
    assert not dest.exists() and not (tmp_path / "PCMonitor.exe.download").exists()


def test_pcmonitor_install_requires_checksum(tmp_path):
    ok, msg = ai.install_pcmonitor(fetch=make_fetch("", sums=False), download=downloader(b"x"),
                                   shortcut_runner=lambda a: (1, ""), dest=str(tmp_path / "PCMonitor.exe"))  # fmt: skip
    assert not ok and "контрольн" in msg


def test_pcmonitor_install_rejects_foreign_host(tmp_path):
    sha = hashlib.sha256(b"x").hexdigest()
    ok, msg = ai.install_pcmonitor(fetch=make_fetch(sha, host="evil.example"), download=downloader(b"x"),
                                   shortcut_runner=lambda a: (1, ""), dest=str(tmp_path / "PCMonitor.exe"))  # fmt: skip
    assert not ok and "GitHub" in msg


def test_install_selected_runs_winget_in_order(monkeypatch):
    calls = []
    monkeypatch.setattr(ai, "winget_path", lambda: "winget")

    def runner(args):
        calls.append(args)
        return 0, ""

    res = ai.install_selected(["7zip", "vlc"], runner=runner)
    assert [r[0] for r in res] == ["7zip", "vlc"] and all(r[1] for r in res)
    assert [c[c.index("--id") + 1] for c in calls] == ["7zip.7zip", "VideoLAN.VLC"]


def test_install_selected_without_winget(monkeypatch):
    monkeypatch.setattr(ai, "winget_path", lambda: None)
    res = ai.install_selected(["7zip"], runner=lambda a: (0, ""))
    assert not res[0][1] and "winget" in res[0][2]


def test_scheduler_detects_missing_task_target():
    import scheduler as sch

    assert sch.task_exe_path('"C:\\Program Files\\PCCleaner\\PCCleaner.exe" --auto') == (
        "C:\\Program Files\\PCCleaner\\PCCleaner.exe"
    )
    assert sch.task_exe_path("C:\\Old\\PCCleaner.exe --auto") == "C:\\Old\\PCCleaner.exe"
    st = sch.TaskStatus(exists=True, command='"D:\\Old\\PCCleaner.exe" --auto')
    assert sch.task_target_missing(st, exists=lambda p: False)
    assert not sch.task_target_missing(st, exists=lambda p: True)
    assert not sch.task_target_missing(sch.TaskStatus(exists=False))
