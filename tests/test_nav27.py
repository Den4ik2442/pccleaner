"""PC Cleaner 2.7: новое меню (Простой / Эксперт), единый файл VERSION и новые Настройки."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

import settings as cfg

ROOT = Path(__file__).resolve().parent.parent


def test_version_file_is_single_source():
    import version
    from ui import app as ui_app

    assert (ROOT / "VERSION").read_text(encoding="utf-8").strip() == "3.0.1"
    assert version.VERSION == "3.0.1"
    assert ui_app.APP_VERSION == "3.0.1"
    assert "(3, 0, 1, 0)" in (ROOT / "scripts" / "version_info.txt").read_text(encoding="utf-8")
    assert '(_r("VERSION"), ".")' in (ROOT / "scripts" / "PCCleaner.spec").read_text(encoding="utf-8")
    bat = (ROOT / "scripts" / "build_installer.bat").read_text(encoding="utf-8")
    assert "VERSION" in bat and "/DAppVersion=%VER%" in bat and "%VER%" in bat
    iss = (ROOT / "installer" / "PCCleaner.iss").read_text(encoding="utf-8-sig")
    assert "#ifndef AppVersion" in iss and "PCCleaner_{#AppVerShort}_Setup" in iss
    assert "AppId={{6E2D7B1C-5C0A-4D8F-9B7E-2F4A1C9D3E52}" in iss


def test_ui_mode_setting_default_and_sanitize(tmp_path):
    assert cfg.sanitize(None)["ui_mode"] == "simple"
    assert cfg.sanitize({"ui_mode": "expert"})["ui_mode"] == "expert"
    assert cfg.sanitize({"ui_mode": "weird"})["ui_mode"] == "simple"
    assert cfg.sanitize(None)["recycle_delete"] is True
    p = tmp_path / "settings.json"
    assert cfg.save(str(p), {"ui_mode": "expert", "recycle_delete": False})
    loaded = cfg.load(str(p))
    assert loaded["ui_mode"] == "expert" and loaded["recycle_delete"] is False


def test_sections_definition():
    from ui import app as a

    assert [s.title for s in a.SIMPLE_SECTIONS] == ["Обзор", "Очистка", "Безопасность", "Загрузка", "Оптимизация", "Настройки"]
    assert all(len(s.pages) == 1 for s in a.SIMPLE_SECTIONS)
    assert [s.title for s in a.EXPERT_SECTIONS] == [
        "Обзор",
        "Очистка и диск",
        "Безопасность",
        "Система",
        "Программы",
        "Журнал",
        "Настройки",
    ]
    expert_pages = {c for s in a.EXPERT_SECTIONS for _l, c in s.pages}
    assert expert_pages == set(a.PAGES) and len(a.PAGE_KEYS) == 19
    assert set(a.PAGE_KEYS.values()) == set(a.PAGES)


@pytest.fixture
def app(env, tmp_path):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("нет дисплея (запустите через xvfb-run)")
    root.destroy()
    from helpers import FakePlatform

    import startup as su
    from ui.app import App

    a = App(env, FakePlatform(), su.FakeRegistry(), schtasks_runner=lambda args: (1, ""), theme_mode="dark")
    a.ps_runner = lambda _s, _t=25: (0, "{}")
    a.geometry("1180x800+0+0")
    yield a
    a.destroy()


def pump(a, n=15):
    for _ in range(n):
        a.update()
        time.sleep(0.005)


def nav_titles(a):
    return [item._text for item in a.section_nav.values()]


def test_simple_mode_default_four_items(app):
    pump(app)
    assert app.ui_mode == "simple"
    assert nav_titles(app) == ["Обзор", "Очистка", "Безопасность", "Загрузка", "Оптимизация", "Настройки"]
    assert app.subtabs is None  # в простом режиме вкладок нет


def test_expert_mode_six_sections_and_all_pages_reachable(app):
    from ui.app import PAGE_KEYS

    app.set_ui_mode("expert")
    pump(app)
    assert nav_titles(app) == ["Обзор", "Очистка и диск", "Безопасность", "Система", "Программы", "Журнал", "Настройки"]
    for key, cls in PAGE_KEYS.items():
        app.show_page(key)
        pump(app, 4)
        assert type(app.current) is cls, key
        assert app.nav[cls].active
    app.show_page("disk")
    pump(app)
    assert app.subtabs is not None and [lbl for _k, lbl in app.subtabs.values] == [
        "Очистка",
        "Анализ диска",
        "Дубликаты",
        "Здоровье и ПК",
    ]
    assert app.subtab_var.get() == "disk"
    app.subtab_var.set("dups")
    app.show_page("dups")
    pump(app)
    assert type(app.current).__name__ == "DupPage"


def test_show_page_expert_only_switches_mode_and_persists(app):
    from ui.page_drivers import DriversPage

    assert app.ui_mode == "simple"
    app.show_page("drivers")
    pump(app)
    assert app.ui_mode == "expert"
    assert type(app.current) is DriversPage
    assert app.subtab_var.get() == "drivers"
    assert cfg.load(app.settings_file)["ui_mode"] == "expert"
    app.select_tab(DriversPage)
    app.navigate("memory")
    pump(app)
    assert type(app.current).__name__ == "MemoryPage"


def test_mode_toggle_persists_and_falls_back(app):
    app.set_ui_mode("expert")
    app.show_page("history")
    pump(app)
    app.set_ui_mode("simple")
    pump(app)
    assert nav_titles(app) == ["Обзор", "Очистка", "Безопасность", "Загрузка", "Оптимизация", "Настройки"]
    assert type(app.current).__name__ == "OverviewPage"  # «История» в простом режиме не показывается
    assert cfg.load(app.settings_file)["ui_mode"] == "simple"
    app.set_ui_mode("expert")
    app.set_theme("light")
    pump(app)
    assert len(app.section_nav) == 7
    app.set_theme("dark")
    pump(app)


def test_settings_page_has_four_cards_and_controls(app):
    from ui.page_settings import SettingsPage

    app.show_page("settings")
    pump(app)
    p = app.tab(SettingsPage)

    def texts(w):
        out = []
        for c in w.winfo_children():
            if c.winfo_class() == "Label":
                out.append(str(c.cget("text")))
            out += texts(c)
        return out

    labels = texts(p.sf.inner)
    for title in ("Интерфейс и поведение", "Обновления программы", "Журналы и резервные копии"):
        assert title in labels
    assert "Режим меню" in labels and "Источник обновлений" in labels
    assert not p.source_box.winfo_ismapped()
    p.toggle_source()
    pump(app)
    assert p.source_box.winfo_ismapped()
    p.menu_var.set("expert")
    p.apply_menu_mode()
    pump(app)
    assert app.ui_mode == "expert" and len(app.section_nav) == 6


def test_29_settings_only_app_settings_and_moves(app):
    from ui.app import HwInfoPage, PowerPage, SettingsPage

    def texts(w):
        out = [str(w.cget("text"))] if w.winfo_class() == "Label" else []
        for c in w.winfo_children():
            out += texts(c)
        return out

    s = texts(app.tab(SettingsPage).sf.inner)
    assert not {"Питание и экран", "Оптимизация диска", "Диск и диагностика"} & set(s)
    assert "Оптимизация диска" in texts(app.tab(HwInfoPage).sf.inner)
    assert PowerPage.title == "Питание и экран"
