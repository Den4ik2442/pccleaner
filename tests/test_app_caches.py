"""Кэши программ: Telegram (сессия неприкосновенна), Discord, Steam, Store, установщики."""

from __future__ import annotations

import time
from pathlib import Path

from helpers import VERY_OLD, FakePlatform, mk

from cleaner_core import CATEGORY_BY_ID, clean_category, scan_category


def run(cat_id, env, plat=None, dry_run=False):
    cat = CATEGORY_BY_ID[cat_id]
    plat = plat or FakePlatform()
    res = scan_category(cat, env, plat)
    return res, clean_category(cat, res, env, plat, dry_run=dry_run)


def _telegram(env):
    td = Path(env.appdata) / "Telegram Desktop" / "tdata"
    junk = [
        mk(td / "user_data" / "cache" / "0" / "AB" / "file1"),
        mk(td / "user_data" / "media_cache" / "0" / "CD" / "file2"),
        mk(td / "user_data#2" / "cache" / "x"),
    ]
    session = [
        mk(td / "key_datas"),
        mk(td / "D877F783D5D3EF8C" / "maps"),
        mk(td / "D877F783D5D3EF8Cs"),
        mk(td / "settingss"),
        mk(td / "user_data" / "some_other_file"),
        mk(td / "emoji" / "e.webp"),
        mk(Path(env.appdata) / "Telegram Desktop" / "Telegram.exe"),
    ]
    return junk, session


def test_telegram_cache_only_session_untouched(env):
    junk, session = _telegram(env)
    _, rep = run("app_telegram", env)
    assert rep.deleted == 3
    assert all(not p.exists() for p in junk)
    assert all(p.exists() for p in session), "ключи/сессия Telegram должны остаться"


def test_telegram_running_is_skipped(env):
    junk, session = _telegram(env)
    res, rep = run("app_telegram", env, FakePlatform(procs={"telegram.exe"}))
    assert "telegram.exe" in res.blocked_reason
    assert rep.deleted == 0 and all(p.exists() for p in junk + session)


def test_telegram_roots_never_point_at_session():
    for spec in CATEGORY_BY_ID["app_telegram"].roots:
        assert spec.parts[-1] in ("cache", "media_cache")
        assert spec.required_names


def test_discord_cache_only(env):
    d = Path(env.appdata) / "discord"
    junk = [mk(d / "Cache" / "Cache_Data" / "a"), mk(d / "Code Cache" / "js" / "b"), mk(d / "GPUCache" / "c")]
    keep = [mk(d / "Local Storage" / "leveldb" / "000003.log"), mk(d / "settings.json"), mk(d / "Cookies")]
    _, rep = run("app_discord", env)
    assert rep.deleted == 3 and all(not p.exists() for p in junk) and all(p.exists() for p in keep)
    junk2 = mk(d / "Cache" / "again")
    _, rep = run("app_discord", env, FakePlatform(procs={"discord.exe"}))
    assert rep.deleted == 0 and junk2.exists()


def test_steam_caches_and_games_untouched(env):
    s = Path(env.steam)
    junk = [
        mk(s / "htmlcache" / "Cache" / "x"),
        mk(s / "appcache" / "httpcache" / "y"),
        mk(s / "dumps" / "z.dmp"),
        mk(s / "logs" / "content_log.txt", mtime=VERY_OLD),
    ]
    fresh_log = mk(s / "logs" / "bootstrap_log.txt", mtime=time.time() - 60)
    keep = [
        mk(s / "steamapps" / "common" / "Game" / "game.exe"),
        mk(s / "userdata" / "1" / "save.dat"),
        mk(s / "config" / "loginusers.vdf"),
        mk(s / "appcache" / "appinfo.vdf"),
        mk(s / "steamapps" / "shadercache" / "123" / "a.bin"),
    ]
    _, rep = run("app_steam", env)
    assert all(not p.exists() for p in junk)
    assert fresh_log.exists() and all(p.exists() for p in keep)


def test_steam_running_skipped_and_shader_separate(env):
    s = Path(env.steam)
    sc = mk(s / "steamapps" / "shadercache" / "123" / "a.bin")
    assert CATEGORY_BY_ID["app_steam_shader"].default_checked is False
    _, rep = run("app_steam_shader", env, FakePlatform(procs={"steamwebhelper.exe"}))
    assert rep.deleted == 0 and sc.exists()
    _, rep = run("app_steam_shader", env)
    assert not sc.exists()


def test_steam_without_path_is_harmless(env):
    from dataclasses import replace

    env2 = replace(env, steam=None)
    res, rep = run("app_steam", env2)
    assert res.count == 0 and rep.deleted == 0


def test_store_localcache_only(env):
    pkg = Path(env.localappdata) / "Packages" / "Microsoft.WindowsStore_8wekyb3d8bbwe"
    junk = mk(pkg / "LocalCache" / "x.dat")
    keep = mk(pkg / "Settings" / "settings.dat")
    run("app_store", env)
    assert not junk.exists() and keep.exists()


def test_old_installers_go_to_recycle_only(env, tmp_path):
    dl = Path(env.downloads)
    old_exe = mk(dl / "setup_old.exe", mtime=VERY_OLD)
    old_msi = mk(dl / "tool.MSI", mtime=VERY_OLD)
    new_exe = mk(dl / "fresh.exe", mtime=time.time() - 86400)
    photo = mk(dl / "photo.jpg", mtime=VERY_OLD)
    nested = mk(dl / "sub" / "deep.exe", mtime=VERY_OLD)
    cat = CATEGORY_BY_ID["old_installers"]
    assert cat.recycle_only and not cat.default_checked
    res, _ = run("old_installers", env, dry_run=True)
    assert sorted(Path(f.path).name for f in res.files) == ["setup_old.exe", "tool.MSI"]
    plat = FakePlatform(trash=tmp_path / "trash")
    _, rep = run("old_installers", env, plat)
    assert rep.deleted == 2 and sorted(Path(p).name for p in plat.recycled) == ["setup_old.exe", "tool.MSI"]
    assert not old_exe.exists() and not old_msi.exists()
    assert (tmp_path / "trash").exists() and len(list((tmp_path / "trash").iterdir())) == 2
    assert new_exe.exists() and photo.exists() and nested.exists()


def test_old_installers_without_recycle_bin_delete_nothing(env):
    f = mk(Path(env.downloads) / "setup.exe", mtime=VERY_OLD)
    _, rep = run("old_installers", env, FakePlatform(trash=None))
    assert f.exists() and rep.deleted == 0 and rep.skipped
