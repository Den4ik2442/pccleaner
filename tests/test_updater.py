"""Автообновление через GitHub Releases (2.6): версии, разбор релиза, адреса, SHA-256, настройки и интерфейс."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import settings as cfg
import updater as up

ROOT = Path(__file__).resolve().parent.parent
SETUP = "PCCleaner_2_7_Setup.exe"
GH = "https://github.com/Den4ik2442/pccleaner/releases/download/v2.7.0/"


def release(tag="v2.7.0", assets=None, **kw):
    if assets is None:
        assets = [
            {"name": SETUP, "browser_download_url": GH + SETUP, "size": 1000},
            {"name": "SHA256SUMS.txt", "browser_download_url": GH + "SHA256SUMS.txt"},
        ]
    data = {"tag_name": tag, "name": "PC Cleaner " + tag, "body": "Что нового", "assets": assets}
    data.update(kw)
    return data


# ------------------------------------------------------------------ версии
@pytest.mark.parametrize(
    "latest,current,newer",
    [
        ("v2.6.1", "2.6.0", True),
        ("2.7.0", "2.6.0", True),
        ("v2.6.0", "2.6.0", False),
        ("2.5.9", "2.6.0", False),
        ("v2.10.0", "2.9.3", True),
        ("2.7", "2.6.9", True),
        ("V3.0.0", "2.99.99", True),
        ("release", "2.6.0", False),
    ],
)
def test_version_compare(latest, current, newer):
    assert up.is_newer(latest, current) is newer


def test_parse_version_forms():
    assert up.parse_version("v2.6.1") == (2, 6, 1)
    assert up.parse_version("2.7") == (2, 7, 0)
    assert up.parse_version("2.6.1-beta") == (2, 6, 1)
    assert up.parse_version("abc") is None
    assert up.compare_versions("2.6.0", "v2.6") == 0


def test_repo_normalization():
    assert up.normalize_repo("Den4ik2442/pccleaner") == "Den4ik2442/pccleaner"
    assert up.normalize_repo(" https://github.com/Den4ik2442/pccleaner.git ") == "Den4ik2442/pccleaner"
    assert up.normalize_repo("owner/repo/extra") is None
    assert up.normalize_repo("../x") is None
    assert up.normalize_repo("") is None


# ------------------------------------------------------------------ разбор релиза и выбор файла
def test_parse_release_and_check_latest():
    info = up.check_latest("Den4ik2442/pccleaner", "2.6.0", fetch=lambda *a, **k: json.dumps(release()).encode())
    assert info["version"] == "2.7.0" and info["available"] and info["newer"]
    assert info["setup_name"] == SETUP and info["sums_url"].endswith("SHA256SUMS.txt")
    same = up.check_latest("Den4ik2442/pccleaner", "2.7.0", fetch=lambda *a, **k: json.dumps(release()).encode())
    assert not same["available"]
    pre = up.check_latest(
        "Den4ik2442/pccleaner", "2.6.0", fetch=lambda *a, **k: json.dumps(release(prerelease=True)).encode()
    )
    assert not pre["available"]


def test_check_latest_rejects_bad_repo_and_bad_json():
    with pytest.raises(up.UpdateError):
        up.check_latest("not a repo", "2.6.0", fetch=lambda *a: b"{}")
    with pytest.raises(up.UpdateError):
        up.check_latest("a/b", "2.6.0", fetch=lambda *a: b"<html>")


def test_asset_selection_prefers_pccleaner_setup():
    assets = [
        {"name": "notes.txt"},
        {"name": "OtherSetup.exe"},
        {"name": "PCCleaner_2_7_Setup.exe"},
        {"name": "PCCleaner.zip"},
    ]
    assert up.pick_setup_asset(assets)["name"] == "PCCleaner_2_7_Setup.exe"
    assert up.pick_setup_asset([{"name": "My Setup.exe"}, {"name": "app.exe"}])["name"] == "My Setup.exe"
    assert up.pick_setup_asset([{"name": "app.exe"}, {"name": "readme.md"}]) is None


def test_release_without_setup_is_not_available():
    info = up.parse_release(release(assets=[{"name": "source.zip"}]))
    assert info["setup_url"] == ""


# ------------------------------------------------------------------ адреса
@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://github.com/a/b/releases/download/v1/x.exe", True),
        ("https://objects.githubusercontent.com/x", True),
        ("https://release-assets.githubusercontent.com/x", True),
        ("http://github.com/x", False),
        ("https://github.com.evil.example/x", False),
        ("https://evil.example/github.com/x", False),
        ("https://api.github.com/repos/a/b", False),
        ("https://user@github.com/x", False),
        ("file:///C:/x.exe", False),
    ],
)
def test_allowed_download_hosts(url, ok):
    assert up.url_allowed(url) is ok


def test_api_host_allowed_only_for_api_requests():
    assert up.url_allowed("https://api.github.com/repos/a/b/releases/latest", up.ALLOWED_API_HOSTS)
    with pytest.raises(up.UpdateError):
        up.http_download("https://evil.example/x.exe", "/tmp/x", "2.6.0")
    with pytest.raises(up.UpdateError):
        up.http_get_bytes("http://api.github.com/x", "2.6.0")


def test_redirect_to_foreign_host_is_blocked():
    handler = up._SafeRedirect(up.ALLOWED_DOWNLOAD_HOSTS)
    with pytest.raises(up.UpdateError):
        handler.redirect_request(None, None, 302, "", {}, "https://evil.example/setup.exe")


# ------------------------------------------------------------------ SHA-256
def test_sha_manifest_parsing():
    h = "a" * 64
    text = f"{'b' * 64}  other.exe\n{h.upper()} *PCCleaner_2_7_Setup.exe\n"
    assert up.parse_sha256sums(text, SETUP) == h
    assert up.parse_sha256sums(text, "missing.exe") is None
    assert up.parse_version_json(json.dumps({"version": "2.7.0", "file": SETUP, "sha256": h}), SETUP) == h
    assert up.parse_version_json(json.dumps({"sha256": "zz"}), SETUP) is None
    assert up.parse_version_json("not json", SETUP) is None


def _fake_download(content: bytes):
    def dl(url, dest, version, progress=None, cancel=None):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(content)
        if progress:
            progress(len(content), len(content))
        return dest

    return dl


def test_download_verifies_sha256_match(tmp_path):
    content = b"setup-bytes"
    sha = hashlib.sha256(content).hexdigest()
    info = up.parse_release(release())
    fetch = lambda url, ver, hosts=None: f"{sha}  {SETUP}\n".encode()  # noqa: E731
    path = up.download_update(info, "2.6.0", fetch=fetch, download=_fake_download(content), folder=str(tmp_path))
    assert Path(path).read_bytes() == content


def test_download_sha256_mismatch_deletes_file(tmp_path):
    info = up.parse_release(release())
    fetch = lambda url, ver, hosts=None: f"{'0' * 64}  {SETUP}\n".encode()  # noqa: E731
    with pytest.raises(up.UpdateError, match="не совпала"):
        up.download_update(info, "2.6.0", fetch=fetch, download=_fake_download(b"tampered"), folder=str(tmp_path))
    assert not (tmp_path / SETUP).exists()


def test_download_uses_version_json_when_no_sums(tmp_path):
    content = b"abc"
    sha = hashlib.sha256(content).hexdigest()
    info = up.parse_release(
        release(
            assets=[
                {"name": SETUP, "browser_download_url": GH + SETUP},
                {"name": "version.json", "browser_download_url": GH + "version.json"},
            ]
        )
    )
    fetch = lambda url, ver, hosts=None: json.dumps({"sha256": sha, "file": SETUP}).encode()  # noqa: E731
    assert up.download_update(info, "2.6.0", fetch=fetch, download=_fake_download(content), folder=str(tmp_path))


def test_download_without_checksum_is_refused(tmp_path):
    info = up.parse_release(release(assets=[{"name": SETUP, "browser_download_url": GH + SETUP}]))
    called = []
    with pytest.raises(up.UpdateError, match="контрольной суммы"):
        up.download_update(info, "2.6.0", download=lambda *a: called.append(a), folder=str(tmp_path))
    assert not called


def test_download_refuses_foreign_setup_url(tmp_path):
    info = up.parse_release(release())
    info["setup_url"] = "https://evil.example/PCCleaner_2_7_Setup.exe"
    with pytest.raises(up.UpdateError, match="GitHub"):
        up.download_update(info, "2.6.0", folder=str(tmp_path))


def test_generate_release_metadata(tmp_path):
    setup = tmp_path / "PCCleaner_2_6_Setup.exe"
    setup.write_bytes(b"installer")
    sums, vj = up.generate_release_metadata(str(setup), "2.6.0", str(tmp_path))
    sha = hashlib.sha256(b"installer").hexdigest()
    assert up.parse_sha256sums(Path(sums).read_text(), "PCCleaner_2_6_Setup.exe") == sha
    data = json.loads(Path(vj).read_text())
    assert data["sha256"] == sha and data["version"] == "2.6.0" and data["file"] == "PCCleaner_2_6_Setup.exe"


# ------------------------------------------------------------------ запуск установщика
def test_launch_setup_uses_runas_and_silent_flags(tmp_path):
    setup = tmp_path / SETUP
    setup.write_bytes(b"x")
    calls = []

    def shell(hwnd, verb, path, params, cwd, show):
        calls.append((verb, path, params))
        return 42

    ok, why = up.launch_setup(str(setup), shell_execute=shell)
    assert ok and not why
    assert calls[0][0] == "runas"
    assert calls[0][2] == "/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /SP-"
    ok, why = up.launch_setup(str(setup), shell_execute=lambda *a: 5)
    assert not ok and why
    assert up.launch_setup(str(tmp_path / "missing.exe"), shell_execute=shell)[0] is False


# ------------------------------------------------------------------ расписание проверки
def test_startup_check_rate_limit():
    now = datetime(2026, 12, 20, 12, 0, 0)
    assert up.due_for_check({"auto_check_updates": True, "last_update_check": ""}, now)
    recent = (now - timedelta(hours=3)).isoformat()
    assert not up.due_for_check({"auto_check_updates": True, "last_update_check": recent}, now)
    old = (now - timedelta(hours=12, minutes=1)).isoformat()
    assert up.due_for_check({"auto_check_updates": True, "last_update_check": old}, now)
    assert not up.due_for_check({"auto_check_updates": False, "last_update_check": ""}, now)
    assert up.due_for_check({"auto_check_updates": True, "last_update_check": "мусор"}, now)


# ------------------------------------------------------------------ настройки
def test_settings_update_defaults_and_sanitize(tmp_path):
    d = cfg.sanitize(None)
    assert d["update_repo"] == "Den4ik2442/pccleaner"
    assert d["auto_check_updates"] is True and d["last_update_check"] == ""
    s = cfg.sanitize({"update_repo": "https://github.com/Other/repo", "auto_check_updates": False,
                      "last_update_check": "2026-12-20T10:00:00"})  # fmt: skip
    assert s["update_repo"] == "Other/repo" and s["auto_check_updates"] is False
    assert cfg.sanitize({"update_repo": "bad repo"})["update_repo"] == "Den4ik2442/pccleaner"
    p = tmp_path / "settings.json"
    assert cfg.save(str(p), s)
    assert cfg.load(str(p))["update_repo"] == "Other/repo"


def test_selftest_and_installer_files_updated():
    assert '"updater"' in (ROOT / "pc_cleaner.py").read_text(encoding="utf-8")
    iss = (ROOT / "installer" / "PCCleaner.iss").read_text(encoding="utf-8-sig")
    assert "AppId={{6E2D7B1C-5C0A-4D8F-9B7E-2F4A1C9D3E52}" in iss
    assert "OutputBaseFilename=PCCleaner_{#AppVerShort}_Setup" in iss
    assert "RestartApplications=yes" in iss and "CloseApplications=yes" in iss
    assert "CloseApplicationsFilter=*.exe" in iss
    bat = (ROOT / "scripts" / "build_installer.bat").read_text(encoding="utf-8")
    assert "updater.py --metadata" in bat and "2_5" not in bat


# ------------------------------------------------------------------ интерфейс
def test_settings_page_updates_card_and_banner(env, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("нет дисплея (запустите через xvfb-run)")
    root.destroy()
    import time

    from helpers import FakePlatform

    import startup as su
    from ui import dialogs
    from ui.app import App
    from ui.page_settings import SettingsPage

    monkeypatch.setattr(up, "check_latest", lambda repo, cur, fetch=None: dict(up.parse_release(release()),
                                                                              available=True, newer=True))  # fmt: skip
    a = App(env, FakePlatform(), su.FakeRegistry(), schtasks_runner=lambda args: (1, ""), theme_mode="dark")

    def pump(cond=lambda: False, seconds=5):
        end = time.time() + seconds
        for _ in range(10):
            a.update()
        while (a.busy or cond()) and time.time() < end:
            a.update()
            time.sleep(0.01)

    try:
        page = a.tab(SettingsPage)
        a.select_tab(SettingsPage)
        pump()
        assert page.repo_var.get() == "Den4ik2442/pccleaner"
        assert a.update_banner is None  # под pytest фоновая проверка не запускается
        dialogs.responder = lambda *args: True
        page.check_updates()
        pump()
        assert page.update_info and page.update_info["version"] == "2.7.0"
        assert "2.7.0" in page.found_title.cget("text")
        assert a.settings["last_update_check"]
        page.repo_var.set("Someone/else")
        page.save_repo()
        assert a.settings["update_repo"] == "Someone/else"
        page.auto_upd_var.set(False)
        page.toggle_auto_updates()
        assert cfg.load(a.settings_file)["auto_check_updates"] is False

        a._startup_update_result(None)  # ошибка сети — молча, без баннера
        assert a.update_banner is None
        a._startup_update_result(dict(up.parse_release(release()), available=True, newer=True))
        pump()
        assert a.update_banner is not None and a.update_banner.winfo_ismapped()
        a.open_update()
        assert a.current is page
        a.hide_update_banner()
        pump()
        assert a.update_banner is None
    finally:
        dialogs.responder = None
        dialogs.LOG.clear()
        a.destroy()
