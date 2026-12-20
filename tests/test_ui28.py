"""Интерфейс 2.8: страницы «Здоровье и ПК» и «Установщик» в обеих темах."""

from __future__ import annotations

import time

import pytest
from test_nav27 import app, pump  # noqa: F401


def labels(w):
    out = []
    for c in w.winfo_children():
        if c.winfo_class() == "Label":
            out.append(str(c.cget("text")))
        out += labels(c)
    return out


def test_new_pages_in_expert_sections(app):  # noqa: F811
    from ui.app import PAGE_KEYS

    app.set_ui_mode("expert")
    app.show_page("hw_info")
    pump(app)
    assert type(app.current).__name__ == "HwInfoPage"
    assert [lbl for _k, lbl in app.subtabs.values][-1] == "Здоровье и ПК"
    app.show_page("installer")
    pump(app)
    assert type(app.current).__name__ == "AppInstallerPage"
    assert [lbl for _k, lbl in app.subtabs.values] == ["Программы", "Драйверы", "Установщик"]
    assert len(app.section_nav) == 6
    assert PAGE_KEYS["hw_info"] and PAGE_KEYS["installer"]
    app.set_ui_mode("simple")
    pump(app)
    assert len(app.section_nav) == 4


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_hw_info_page_renders(app, theme):  # noqa: F811
    from test_hw_info import fake_runner

    import hw_info as hw
    from ui.page_hw_info import HwInfoPage

    app.set_theme(theme)

    app.show_page("hw_info")
    p = app.tab(HwInfoPage)
    pump(app, 40)
    while app.busy:
        pump(app, 5)
    p._show(hw.collect_all(fake_runner))
    pump(app)
    text = labels(p.disk_box) + labels(p.sys_box)
    assert "Samsung SSD 980" in text and "Процессор" in text
    p.copy_config()
    assert "Конфигурация компьютера" in app.clipboard_get()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_installer_page_renders_and_presets(app, theme):  # noqa: F811
    from ui.page_app_installer import AppInstallerPage

    app.set_theme(theme)
    app.show_page("installer")
    pump(app)
    p = app.tab(AppInstallerPage)
    assert set(p.vars) >= {"chrome", "7zip", "telegram", "pcmonitor", "yandex"}
    text = labels(p.sf.inner)
    for cat in ("Браузеры", "Базовый софт и офис", "Общение и полезное", "Утилиты Den4ik2442"):
        assert cat in text
    p.apply_preset()
    assert set(p.selected()) == {"chrome", "7zip", "vlc", "libreoffice", "telegram", "everything"}
    p.clear_all()
    assert p.selected() == []
    p._show_status((False, {"chrome": True}))
    assert p.status_lbls["chrome"].cget("text") == "Установлено"
    p._show_status((True, {}))
    time.sleep(0.01)
