"""Тесты логики очистки на Linux/Windows с подменой путей (tmp_path)."""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from pathlib import Path

import pytest
from helpers import OLD, FakePlatform, mk

import cleaner_core as core
from cleaner_core import (
    CATEGORIES,
    CATEGORY_BY_ID,
    CategoryResult,
    Env,
    FileItem,
    clean_category,
    clean_selected,
    find_large_files,
    scan_all,
    scan_category,
    validate_root,
)
from winapi import NullPlatform


def clean(cat_id, env, platform=None, dry_run=False, **kw):
    cat = CATEGORY_BY_ID[cat_id]
    platform = platform or FakePlatform()
    res = scan_category(cat, env, platform)
    rep = clean_category(cat, res, env, platform, dry_run=dry_run, **kw)
    return res, rep


# ---------------------------------------------------------------- temp
def test_scan_counts_old_and_ignores_fresh(env):
    t = Path(env.temp)
    mk(t / "old.tmp", b"a" * 10)
    mk(t / "sub" / "old2.tmp", b"b" * 20)
    mk(t / "fresh.tmp", mtime=time.time() - 60)
    res = scan_category(CATEGORY_BY_ID["user_temp"], env, FakePlatform())
    assert res.count == 2
    assert res.total_size == 30
    assert all("fresh" not in f.path for f in res.files)


def test_scan_never_deletes_and_dry_run_default(env):
    t = Path(env.temp)
    f = mk(t / "old.tmp")
    cat = CATEGORY_BY_ID["user_temp"]
    res = scan_category(cat, env, FakePlatform())
    assert f.exists()
    rep = clean_category(cat, res, env, FakePlatform())  # dry_run по умолчанию
    assert rep.dry_run is True and rep.deleted == 1 and rep.freed == 100
    assert f.exists()


def test_clean_deletes_files_and_empty_dirs_but_not_root(env):
    t = Path(env.temp)
    f1 = mk(t / "a.tmp")
    f2 = mk(t / "dir" / "deep" / "b.tmp")
    fresh = mk(t / "dir2" / "new.tmp", mtime=time.time())
    for d in (t / "dir", t / "dir" / "deep"):
        os.utime(d, (OLD, OLD))  # каталоги тоже «старые», как в реальной жизни
    young_empty = t / "young_empty"
    young_empty.mkdir()
    _, rep = clean("user_temp", env)
    assert young_empty.exists()  # свежая пустая папка (её мог только что создать софт) остаётся
    assert rep.deleted == 2 and rep.freed == 200
    assert not f1.exists() and not f2.exists()
    assert not (t / "dir").exists()  # опустевшие подпапки убраны
    assert fresh.exists() and (t / "dir2").exists()  # свежий файл и его папка остались
    assert t.exists()


def test_temp_root_with_wrong_name_rejected(env, tmp_path):
    bad = tmp_path / "Users" / "danil" / "Documents"
    mk(bad / "important.docx")
    env2 = Env(**{**env.__dict__, "temp": str(bad)})
    res, rep = clean("user_temp", env2)
    assert res.count == 0
    assert any("отклонён" in n for n in res.notes)
    assert (bad / "important.docx").exists()


# ---------------------------------------------------------------- whitelist
def test_validate_root_rejects_dangerous_roots(env, tmp_path):
    assert validate_root(env.home, env)
    assert validate_root(env.windir, env)
    assert validate_root(os.path.join(env.windir, "System32"), env)
    assert validate_root(env.localappdata, env)
    assert validate_root(str(tmp_path), env)  # предок защищённых
    assert validate_root(os.sep, env)
    assert validate_root(env.temp, env) is None
    assert validate_root(os.path.join(env.windir, "Temp"), env, ("temp",)) is None
    assert validate_root(env.temp, env, ("cache",))


def test_all_default_roots_pass_validation(env):
    for cat in CATEGORIES:
        for spec in cat.roots:
            base = env.base(spec.base)
            assert base, spec
            parts = [p.replace("*", "x") for p in spec.parts]
            path = os.path.realpath(os.path.join(base, *parts))
            assert validate_root(path, env, spec.required_names) is None, (cat.id, path)


def test_no_root_is_dangerous_by_construction():
    banned = {"documents", "desktop", "downloads", "pictures", "videos", "music", "system32", "users"}
    for cat in CATEGORIES:
        for spec in cat.roots:
            assert not banned & {p.lower() for p in spec.parts}, cat.id
            assert spec.parts or spec.required_names, f"{cat.id}: корень без подпути должен иметь required_names"


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="нет симлинков")
def test_symlink_dir_to_outside_is_not_followed(env, tmp_path):
    outside = tmp_path / "outside"
    victim = mk(outside / "precious.doc")
    t = Path(env.temp)
    try:
        os.symlink(outside, t / "link", target_is_directory=True)
    except OSError:
        pytest.skip("симлинки недоступны")
    mk(t / "junk.tmp")
    res, rep = clean("user_temp", env)
    assert victim.exists() and outside.exists()
    assert all("precious" not in f.path for f in res.files)
    assert (t / "link").is_symlink()  # сама ссылка тоже не тронута
    assert not (t / "junk.tmp").exists()


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="нет симлинков")
def test_symlink_file_to_outside_is_not_deleted(env, tmp_path):
    victim = mk(tmp_path / "outside" / "secret.txt")
    t = Path(env.temp)
    try:
        os.symlink(victim, t / "flink.tmp")
    except OSError:
        pytest.skip("симлинки недоступны")
    clean("user_temp", env)
    assert victim.exists()
    assert (t / "flink.tmp").is_symlink()


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="нет симлинков")
def test_root_itself_symlinked_outside_is_rejected(env, tmp_path):
    """TEMP -> симлинк на чужую папку: realpath ведёт на Documents, имя не temp — отказ."""
    docs = tmp_path / "Users" / "danil" / "Documents"
    victim = mk(docs / "thesis.docx")
    t = Path(env.temp)
    t.rmdir()
    try:
        os.symlink(docs, t, target_is_directory=True)
    except OSError:
        pytest.skip("симлинки недоступны")
    res, _ = clean("user_temp", env)
    assert victim.exists() and res.count == 0


def test_forged_scan_result_outside_whitelist_is_refused(env, tmp_path):
    victim = mk(tmp_path / "outside" / "victim.txt")
    cat = CATEGORY_BY_ID["user_temp"]
    forged = CategoryResult("user_temp", files=[FileItem(str(victim), 100, OLD, str(tmp_path / "outside"))])
    rep = clean_category(cat, forged, env, FakePlatform(), dry_run=False)
    assert victim.exists() and rep.deleted == 0 and len(rep.skipped) == 1


def test_forged_item_with_dotdot_escape_is_refused(env, tmp_path):
    victim = mk(tmp_path / "outside" / "victim.txt")
    cat = CATEGORY_BY_ID["user_temp"]
    sneaky = os.path.join(env.temp, "..", "..", "..", "..", "outside", "victim.txt")
    root = os.path.realpath(env.temp)
    forged = CategoryResult("user_temp", files=[FileItem(sneaky, 100, OLD, root)])
    rep = clean_category(cat, forged, env, FakePlatform(), dry_run=False)
    assert victim.exists() and rep.deleted == 0


def test_file_replaced_by_fresh_one_after_scan_is_kept(env):
    t = Path(env.temp)
    f = mk(t / "x.tmp")
    cat = CATEGORY_BY_ID["user_temp"]
    res = scan_category(cat, env, FakePlatform())
    os.utime(f, None)  # программа обновила файл после сканирования
    rep = clean_category(cat, res, env, FakePlatform(), dry_run=False)
    assert f.exists() and rep.deleted == 0


# ---------------------------------------------------------------- locked
def test_locked_files_are_skipped_without_crash(env, monkeypatch):
    t = Path(env.temp)
    locked = mk(t / "locked.tmp")
    free = mk(t / "free.tmp")
    real_unlink = core._unlink

    def fake(path):
        if path.endswith("locked.tmp"):
            e = PermissionError(13, "Отказано в доступе")
            e.winerror = 32  # type: ignore[attr-defined]
            raise e
        real_unlink(path)

    monkeypatch.setattr(core, "_unlink", fake)
    _, rep = clean("user_temp", env)
    assert locked.exists() and not free.exists()
    assert rep.deleted == 1
    assert len(rep.skipped) == 1 and "занят" in rep.skipped[0].reason


# ---------------------------------------------------------------- admin
def test_admin_category_blocked_without_admin(env):
    f = mk(Path(env.windir) / "Temp" / "w.tmp")
    res, rep = clean("win_temp", env, FakePlatform(admin=False))
    assert res.blocked_reason and "администратор" in res.blocked_reason
    assert f.exists() and rep.deleted == 0 and rep.notes


def test_admin_category_works_with_admin(env):
    f = mk(Path(env.windir) / "Temp" / "w.tmp")
    _, rep = clean("win_temp", env, FakePlatform(admin=True))
    assert not f.exists() and rep.deleted == 1


def test_partial_admin_category_skips_admin_roots(env):
    user = mk(Path(env.localappdata) / "CrashDumps" / "a.dmp")
    sysf = mk(Path(env.programdata) / "Microsoft" / "Windows" / "WER" / "ReportArchive" / "r.wer")
    res, rep = clean("wer", env, FakePlatform(admin=False))
    assert not user.exists() and sysf.exists()
    assert any("администратора" in n for n in res.notes)
    res, rep = clean("wer", env, FakePlatform(admin=True))
    assert not sysf.exists()


# ---------------------------------------------------------------- patterns
def test_thumbcache_only_matching_files(env):
    ex = Path(env.localappdata) / "Microsoft" / "Windows" / "Explorer"
    a = mk(ex / "thumbcache_256.db")
    b = mk(ex / "thumbcache_idx.db")
    other = mk(ex / "iconcache_32.db")
    other2 = mk(ex / "sub" / "thumbcache_1.db")
    clean("thumbcache", env)
    assert not a.exists() and not b.exists()
    assert other.exists() and other2.exists()


def test_prefetch_only_pf_and_needs_admin(env):
    pf = Path(env.windir) / "Prefetch"
    a = mk(pf / "CHROME.EXE-1234.pf")
    keep = mk(pf / "Layout.ini")
    clean("prefetch", env, FakePlatform(admin=False))
    assert a.exists()
    assert not CATEGORY_BY_ID["prefetch"].default_checked
    clean("prefetch", env, FakePlatform(admin=True))
    assert not a.exists() and keep.exists()


def test_old_logs_respect_30_days(env):
    cbs = Path(env.windir) / "Logs" / "CBS"
    old = mk(cbs / "CBS.log", mtime=time.time() - 40 * 86400)
    new = mk(cbs / "CBS2.log", mtime=time.time() - 5 * 86400)
    clean("old_logs", env, FakePlatform(admin=True))
    assert not old.exists() and new.exists()


def test_wu_download_deletes_inside_only(env):
    base = Path(env.windir) / "SoftwareDistribution"
    dl = mk(base / "Download" / "abc" / "pkg.cab")
    ds = mk(base / "DataStore" / "DataStore.edb")
    assert not CATEGORY_BY_ID["wu_download"].default_checked
    # 2.5: кэш обновлений Windows только показывается: «чистится через Очистку диска», кнопки удаления нет
    assert "Очистку диска" in CATEGORY_BY_ID["wu_download"].report_only
    clean("wu_download", env, FakePlatform(admin=True))
    assert dl.exists() and ds.exists()


# ---------------------------------------------------------------- browsers
def _chrome(env):
    ud = Path(env.localappdata) / "Google" / "Chrome" / "User Data" / "Default"
    cache = mk(ud / "Cache" / "Cache_Data" / "f_000001")
    code = mk(ud / "Code Cache" / "js" / "x")
    gpu = mk(ud / "GPUCache" / "data_0")
    keep = [
        mk(ud / "Cookies"),
        mk(ud / "Login Data"),
        mk(ud / "History"),
        mk(ud / "Bookmarks"),
        mk(ud / "Network" / "Cookies"),
        mk(ud / "Extensions" / "e" / "manifest.json"),
        mk(ud.parent / "Local State"),
    ]
    return [cache, code, gpu], keep


def test_chrome_cache_cleaned_only_cache_dirs(env):
    junk, keep = _chrome(env)
    _, rep = clean("browser_chrome", env, FakePlatform(procs={"explorer.exe"}))
    assert rep.deleted == 3
    assert all(not p.exists() for p in junk)
    assert all(p.exists() for p in keep)


def test_browser_running_is_skipped_and_reported(env):
    junk, keep = _chrome(env)
    res, rep = clean("browser_chrome", env, FakePlatform(procs={"chrome.exe"}))
    assert "chrome.exe" in res.blocked_reason
    assert rep.deleted == 0 and rep.notes
    assert all(p.exists() for p in junk + keep)


def test_browser_process_check_unknown_is_safe(env):
    junk, _ = _chrome(env)
    plat = FakePlatform()
    plat.procs = None
    _, rep = clean("browser_chrome", env, plat)
    assert rep.deleted == 0 and all(p.exists() for p in junk)


def test_other_browser_running_does_not_block_chrome(env):
    junk, _ = _chrome(env)
    _, rep = clean("browser_chrome", env, FakePlatform(procs={"firefox.exe"}))
    assert rep.deleted == 3


def test_firefox_only_cache2(env):
    prof = Path(env.localappdata) / "Mozilla" / "Firefox" / "Profiles" / "abc.default-release"
    c = mk(prof / "cache2" / "entries" / "AAAA")
    other = [mk(prof / "places.sqlite"), mk(prof / "logins.json"), mk(prof / "cookies.sqlite")]
    clean("browser_firefox", env)
    assert not c.exists() and all(p.exists() for p in other)


def test_yandex_edge_opera_profiles(env):
    L = Path(env.localappdata)
    y = mk(L / "Yandex" / "YandexBrowser" / "User Data" / "Profile 1" / "Cache" / "a")
    ykeep = mk(L / "Yandex" / "YandexBrowser" / "User Data" / "Profile 1" / "Cookies")
    e = mk(L / "Microsoft" / "Edge" / "User Data" / "Default" / "GPUCache" / "a")
    o = mk(L / "Opera Software" / "Opera Stable" / "Cache" / "a")
    okeep = mk(L / "Opera Software" / "Opera Stable" / "Login Data")
    for cid in ("browser_yandex", "browser_edge", "browser_opera"):
        clean(cid, env)
    assert not y.exists() and not e.exists() and not o.exists()
    assert ykeep.exists() and okeep.exists()


# ---------------------------------------------------------------- recycle
def test_recycle_dry_run_and_real(env):
    plat = FakePlatform(recycle=(5000, 7))
    cat = CATEGORY_BY_ID["recycle"]
    res = scan_category(cat, env, plat)
    assert (res.total_size, res.count) == (5000, 7)
    rep = clean_category(cat, res, env, plat)  # dry-run
    assert plat.empty_calls == 0 and rep.freed == 5000
    rep = clean_category(cat, res, env, plat, dry_run=False)
    assert plat.empty_calls == 1 and rep.freed == 5000 and rep.deleted == 7


def test_recycle_not_available(env):
    res = scan_category(CATEGORY_BY_ID["recycle"], env, NullPlatform())
    assert res.total_size == 0 and res.notes


# ---------------------------------------------------------------- log / cancel
def test_cleanup_log_written(env):
    mk(Path(env.temp) / "a.tmp")
    cat = CATEGORY_BY_ID["user_temp"]
    plat = FakePlatform()
    results = scan_all([cat], env, plat)
    reps = clean_selected([cat], results, env, plat, dry_run=False)
    assert reps[0].deleted == 1
    log = Path(env.log_dir) / "cleanup.log"
    text = log.read_text(encoding="utf-8")
    assert "DEL\tuser_temp\t100\t" in text and "a.tmp" in text and "SESSION" in text


def test_dry_run_log_has_no_del_lines(env):
    mk(Path(env.temp) / "a.tmp")
    cat = CATEGORY_BY_ID["user_temp"]
    plat = FakePlatform()
    clean_selected([cat], scan_all([cat], env, plat), env, plat)  # dry_run по умолчанию
    text = (Path(env.log_dir) / "cleanup.log").read_text(encoding="utf-8")
    assert "DEL\t" not in text


def test_cancel_scan_and_clean(env):
    for i in range(5):
        mk(Path(env.temp) / f"f{i}.tmp")
    ev = threading.Event()
    ev.set()
    res = scan_category(CATEGORY_BY_ID["user_temp"], env, FakePlatform(), cancel=ev)
    assert res.cancelled
    full = scan_category(CATEGORY_BY_ID["user_temp"], env, FakePlatform())
    rep = clean_category(CATEGORY_BY_ID["user_temp"], full, env, FakePlatform(), dry_run=False, cancel=ev)
    assert rep.cancelled and rep.deleted == 0
    assert len(list(Path(env.temp).iterdir())) == 5


def test_scan_all_progress(env):
    calls = []
    scan_all(CATEGORIES[:3], env, FakePlatform(), progress=lambda d, t, m: calls.append((d, t)))
    assert calls[-1] == (3, 3)


# ---------------------------------------------------------------- large files
def test_large_files_top_n_and_symlink_skipped(env, tmp_path):
    home = Path(env.home)
    for i, size in enumerate([300, 100, 500, 200, 50]):
        mk(home / "Videos" / f"v{i}.bin", b"0" * size)
    outside = mk(tmp_path / "outside" / "huge.bin", b"0" * 10_000)
    try:
        os.symlink(outside.parent, home / "link", target_is_directory=True)
        os.symlink(outside, home / "huge_link.bin")
    except (OSError, AttributeError):
        pass
    res = find_large_files(str(home), min_size=100, limit=3)
    assert [f.size for f in res.files] == [500, 300, 200]
    assert all("huge" not in f.path for f in res.files)
    assert all(Path(f.path).exists() for f in res.files)  # ничего не удалено


def test_large_files_cancel(env):
    ev = threading.Event()
    ev.set()
    assert find_large_files(env.home, min_size=1, cancel=ev).cancelled


# ---------------------------------------------------------------- hygiene
NET_RE = re.compile(
    r"^\s*(?:import|from)\s+(socket|urllib|requests|http|httpx|ftplib|smtplib|aiohttp|websocket|ssl|asyncio)\b",
    re.M,
)


def test_no_network_outside_ollama_client():
    """Сетевой код есть только в ollama_client.py (локальный Ollama) и driver_net.py (официальные сервисы NVIDIA)."""
    root = Path(__file__).resolve().parent.parent
    files = [p for p in root.rglob("*.py") if "tests" not in p.parts and ".venv" not in p.parts]
    assert len(files) > 15
    for p in files:
        text = p.read_text(encoding="utf-8")
        if p.name in (
            "ollama_client.py",
            "driver_net.py",
            "updater.py",
            "app_installer.py",
        ):  # updater.py — GitHub Releases (2.6)
            continue
        assert not NET_RE.search(text), p
        assert "urlopen" not in text and "HTTPConnection" not in text, p


def test_format_helpers():
    assert core.format_size(0) == "0 Б"
    assert core.format_size(1536) == "1.5 КБ"
    assert core.plural_files(1) == "1 файл"
    assert core.plural_files(3) == "3 файла"
    assert core.plural_files(11) == "11 файлов"
    assert core.plural_files(21) == "21 файл"


@pytest.mark.skipif(sys.platform == "win32", reason="проверка для Linux; на Windows не вызываем UAC")
def test_module_imports_without_windows():
    import winapi

    assert isinstance(winapi.default_platform(), NullPlatform)
    assert winapi.relaunch_as_admin() is False or winapi.IS_WINDOWS
