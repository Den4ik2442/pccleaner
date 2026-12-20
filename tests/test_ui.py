"""Тесты нового интерфейса v2.2 с Tk: палитры, диалоги и дымовой тест окна (окно — только под xvfb-run)."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from helpers import FakePlatform

import startup as su

pytest.importorskip("tkinter")

from ui import dialogs, theme  # noqa: E402


# ------------------------------------------------------------------ тема
def test_palettes_have_same_roles_and_valid_colors():
    assert set(theme.DARK) == set(theme.LIGHT)
    for pal in (theme.DARK, theme.LIGHT):
        for role, val in pal.items():
            assert val.startswith("#") and len(val) == 7, role
            int(val[1:], 16)
    for role in ("bg", "sidebar", "card", "accent", "hero", "text", "muted", "danger", "ok", "warn", "on_accent_muted"):
        assert role in theme.DARK


def test_theme_mode_and_prefs(tmp_path):
    theme.set_mode("light")
    assert theme.mode() == "light"
    assert theme.color("bg") == theme.LIGHT["bg"]
    theme.set_mode("dark")
    assert theme.color("bg") == theme.DARK["bg"]
    theme.set_mode("nonsense")
    assert theme.mode() == "dark"
    theme.save_mode(str(tmp_path), "light")
    assert theme.load_mode(str(tmp_path)) == "light"
    assert theme.load_mode(str(tmp_path / "nothing")) == "dark"
    assert theme.load_mode(None) == "dark"
    theme.save_mode(str(tmp_path), "dark")


def test_scale_default_is_one():
    assert theme.S(10) >= 10 or theme.scale() >= 1.0


# ------------------------------------------------------------------ диалоги
def test_dialog_hook_records_and_answers():
    dialogs.LOG.clear()
    dialogs.responder = lambda kind, heading, body: kind == "confirm"
    try:
        assert dialogs.confirm(None, "Очистить?", "тело") is True
        dialogs.info(None, "Инфо")
        dialogs.error(None, "Ошибка", "текст")
        dialogs.report(None, "Отчёт", "строки")
    finally:
        dialogs.responder = None
    assert [k for k, _h, _b in dialogs.LOG] == ["confirm", "info", "error", "report"]
    dialogs.responder = lambda *_a: False
    try:
        assert dialogs.confirm(None, "Нет", "") is False
    finally:
        dialogs.responder = None
        dialogs.LOG.clear()


# ------------------------------------------------------------------ окно (нужен дисплей: xvfb-run)
@pytest.fixture
def display():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("нет дисплея (запустите через xvfb-run)")
    root.destroy()


@pytest.fixture
def app(env, display):
    from ui.app import App

    gb = 1024**3
    a = App(
        env,
        FakePlatform(),
        su.FakeRegistry(),
        schtasks_runner=lambda args: (1, "нет задачи"),
        drives=lambda: [("C:\\", 100 * gb, 40 * gb)],
        theme_mode="dark",
    )
    a.geometry("1100x760+0+0")
    yield a
    a.destroy()


def _pump(app, n=15):
    for _ in range(n):
        app.update()


def test_window_opens_all_pages_and_toggles_theme(app):
    from ui.app import PAGES

    _pump(app)
    assert len(app.tabs) == len(PAGES) == 14
    assert app.current is app.tabs[0]
    for cls in PAGES:
        app.select_tab(cls)
        _pump(app, 5)
        assert app.current is app.tab(cls)
        assert app.nav[cls].active
    app.set_theme("light")
    _pump(app)
    assert theme.mode() == "light"
    app.set_theme("dark")
    _pump(app)
    assert theme.mode() == "dark"


def test_window_scan_overview_and_confirmation_hook(app, env):
    from ui.page_clean import CleanPage
    from ui.page_overview import OverviewPage

    (Path(env.temp) / "a.tmp").write_bytes(b"x" * 5000)
    old = 1_000_000_000
    os.utime(Path(env.temp) / "a.tmp", (old, old))
    clean = app.tab(CleanPage)
    clean.scan()
    end = time.time() + 10
    while time.time() < end:
        app.update()
        if not app.busy:
            break
        time.sleep(0.01)
    assert app.scan_results
    assert str(clean.clean_btn.cget("state")) == "normal"
    # подтверждение показывается всегда и отказ ничего не удаляет
    dialogs.LOG.clear()
    dialogs.responder = lambda kind, h, b: False
    try:
        clean.clean()
    finally:
        dialogs.responder = None
    assert dialogs.LOG and dialogs.LOG[0][0] == "confirm"
    assert (Path(env.temp) / "a.tmp").exists()
    app.select_tab(OverviewPage)
    _pump(app)
    page = app.tab(OverviewPage)
    assert page.title == "Проверить ПК" and page.mode.get() == "quick"


def test_window_busy_disables_buttons(app):
    from ui.page_clean import CleanPage

    page = app.tab(CleanPage)
    app.busy = True
    app._refresh()
    assert str(page.scan_btn.cget("state")) == "disabled"
    assert str(page.clean_btn.cget("state")) == "disabled"
    app.busy = False
    app._refresh()
    assert str(page.scan_btn.cget("state")) == "normal"


# ------------------------------------------------------------------ v2.3: «Программы»
def _wait(app, secs=10):
    end = time.time() + secs
    while time.time() < end:
        app.update()
        if not app.busy:
            app.update()
            if not app.busy:
                return
        time.sleep(0.01)


@pytest.fixture
def papp(env, display, tmp_path):
    import programs as pr
    from ui.app import App

    loc = Path(env.localappdata) / "Programs" / "Cool Editor"
    loc.mkdir(parents=True)
    (loc / "app.exe").write_bytes(b"x" * 300)
    (Path(env.appdata) / "Cool Editor").mkdir()
    (Path(env.appdata) / "Cool Editor" / "settings.json").write_bytes(b"{}")
    unins = loc / "unins000.exe"
    unins.write_bytes(b"MZ")
    key = pr.UNINSTALL + "\\CoolEditor"
    reg = pr.FakeProgRegistry(
        {
            ("HKCU", key): {
                "DisplayName": "Cool Editor 2.1",
                "Publisher": "CoolSoft",
                "DisplayVersion": "2.1",
                "UninstallString": f'"{unins}" /x',
                "InstallLocation": str(loc),
                "EstimatedSize": 2048,
                "InstallDate": "20200101",
            },
            ("HKLM", pr.UNINSTALL + "\\Drv"): {"DisplayName": "Realtek Audio Driver", "UninstallString": f'"{unins}"'},
            ("HKCU", r"Software\CoolSoft\Cool Editor"): {"x": 1},
        }
    )
    runs, jobs, asks = [], [], []
    game = tmp_path / "Ddrive" / "Games" / "IndieGame"
    game.mkdir(parents=True)
    (game / "game.exe").write_bytes(b"MZ" * 500)

    def executor(exe, params, verb, cancel):
        runs.append((exe, params))
        import shutil

        shutil.rmtree(loc)  # «деинсталлятор» удалил свою папку, но оставил настройки
        reg.remove("HKCU", key)
        return 0, None

    def runner(args, timeout):
        if args[:2] == ["reg", "export"]:
            Path(args[3]).write_text("Windows Registry Editor Version 5.00\n", encoding="utf-8")
            return 0, ""
        if args[:2] == ["reg", "delete"]:
            reg.remove("HKCU", args[2].split("\\", 1)[1])
            return 0, ""
        return 1, "нет"

    a = App(
        env,
        FakePlatform(trash=tmp_path / "trash"),
        su.FakeRegistry(),
        schtasks_runner=lambda args: (1, "нет задачи"),
        drives=lambda: [("C:\\", 100 * 1024**3, 40 * 1024**3)],
        theme_mode="dark",
        prog_registry=reg,
        prog_runner=runner,
        uninstall_executor=executor,
        scan_drives=lambda: [str(tmp_path / "Ddrive")],
        version_info=lambda p: {"CompanyName": "Indie Dev"} if p.endswith("game.exe") else {},
        removal_elevator=lambda job, base, cancel: (jobs.append(job), __import__("removal").Report(restore="ok"))[1],
        ask_open_file=lambda *a: asks.pop(0) if asks else "",
    )
    a.geometry("1100x760+0+0")
    a._runs = runs  # type: ignore[attr-defined]
    a._jobs, a._asks = jobs, asks  # type: ignore[attr-defined]
    yield a
    a.destroy()


def test_programs_page_lists_filters_and_blocks(papp):
    from ui.page_programs import ProgramsPage

    papp.select_tab(ProgramsPage)
    _wait(papp)
    page = papp.tab(ProgramsPage)
    assert [p.name for p in page.programs] == ["Cool Editor 2.1", "Realtek Audio Driver"]
    assert len(page.tree.get_children()) == 1  # «Обычные»: драйвер — в «Системных»
    page.pick_more(page.cat, "system")  # «Ещё ▾» → «Системные»
    assert [page.tree.item(i, "text").strip() for i in page.tree.get_children()] == ["Realtek Audio Driver"]
    page._view_changed()
    page.cat.set("all")
    page.fill()
    assert len(page.tree.get_children()) == 2
    page.query.set("cool")
    page.fill()
    assert len(page.tree.get_children()) == 1
    page.query.set("")
    page.pick_more(page.flt, "old")  # «Ещё ▾» → «Давние»
    assert page.cat.get() == "normal"
    assert [page.tree.item(i, "text").strip() for i in page.tree.get_children()] == ["Cool Editor 2.1"]
    page.cat.set("all")
    page._view_changed()
    page._sort("name")  # повторный клик — обратный порядок
    assert page.sort_rev and page.tree.item(page.tree.get_children()[0], "text").strip() == "Realtek Audio Driver"
    # 2.5: системные компоненты и драйверы не удаляются вовсе — кнопка недоступна, деинсталлятор не запускается
    page.tree.selection_set(page.tree.get_children()[0])
    papp.update()
    assert str(page.remove_btn.cget("state")) == "disabled"
    dialogs.responder = lambda kind, *_a: True
    try:
        page.uninstall()
        _wait(papp)
    finally:
        dialogs.responder = None
    assert not papp._runs and not papp._jobs


def test_programs_pc_cleaner_itself_is_blocked():
    import programs as pr

    p = pr.Program(key="PCCleaner", hive="HKCU", reg_path="x", view="", name="PC Cleaner", publisher="PC Cleaner")
    block, _risk, _warn = pr.classify(p)
    assert block


def test_programs_uninstall_then_leftovers_to_recycle_and_reg_backup(papp, env):
    from ui.page_history import HistoryPage
    from ui.page_programs import ProgramsPage

    papp.select_tab(ProgramsPage)
    _wait(papp)
    page = papp.tab(ProgramsPage)
    page.tree.selection_set("0")
    papp.update()
    answers = []

    def responder(kind, heading, body):
        answers.append((kind, heading))
        return True

    dialogs.responder = responder
    try:
        page.uninstall()
        for _ in range(4):  # удаление → поиск остатков → удаление остатков
            _wait(papp)
    finally:
        dialogs.responder = None
    kinds = [k for k, _h in answers]
    assert kinds[:2] == ["confirm", "confirm"]  # «Удалить?» и «Поискать остатки по всему ПК?»
    assert "checklist" in kinds and kinds[-1] == "report"
    assert papp._runs and papp._runs[0][1] == "/x"
    assert not (Path(env.appdata) / "Cool Editor").exists()  # ушла в «Корзину»
    assert papp.platform.recycled == [str(Path(env.appdata) / "Cool Editor")]
    backups = list((Path(env.log_dir) / "backups").glob("*.reg"))
    assert len(backups) == 1
    assert not papp.prog_registry.exists("HKCU", r"Software\CoolSoft\Cool Editor")
    runs = papp.history.runs(10)
    assert {r.mode for r in runs} == {"programs"} and len(runs) == 2
    log = (Path(env.log_dir) / "cleanup.log").read_text(encoding="utf-8")
    assert "UNINSTALL\tstart" in log and "REMOVE\tok\t0\tregkey" in log and "REMOVE\tok\t0\tfolder" in log
    papp.select_tab(HistoryPage)
    _pump(papp)


def test_programs_store_tab_without_windows(papp):
    from ui.page_programs import ProgramsPage

    papp.select_tab(ProgramsPage)
    _wait(papp)
    page = papp.tab(ProgramsPage)
    page.kind.set("store")
    page._kind_changed()
    _wait(papp)
    assert page.appx == [] and "PowerShell" in page.appx_error
    assert "Ошибка" in page.count.cget("text")


def test_programs_portable_tab_force_removal_and_registry_restore(papp, tmp_path):
    from ui.page_programs import ProgramsPage

    papp.select_tab(ProgramsPage)
    _wait(papp)
    page = papp.tab(ProgramsPage)
    page.kind.set("found")
    page._kind_changed()
    _wait(papp)
    names = [page.tree.item(i, "text") for i in page.tree.get_children()]
    assert any("IndieGame" in n and "portable" in n for n in names)
    page.by_pub.set(True)
    page.fill()
    groups = page.tree.get_children()
    assert any("Indie Dev" in page.tree.item(g, "text") for g in groups)
    gid = next(g for g in groups if "Indie Dev" in page.tree.item(g, "text"))
    page.tree.selection_set(gid)  # выбор группы = все её программы
    papp.update()
    assert [f.name for f in page._selected()] == ["IndieGame"]
    dialogs.LOG.clear()
    dialogs.responder = lambda *_a: True
    try:
        page.uninstall()
        for _ in range(3):
            _wait(papp)
    finally:
        dialogs.responder = None
    kinds = [k for k, _h, _b in dialogs.LOG]
    assert kinds[0] == "checklist" and kinds[-1] == "report"
    game = str(tmp_path / "Ddrive" / "Games" / "IndieGame")
    assert game in papp.platform.recycled
    # «Восстановить реестр»: файл выбирается диалогом, HKCU импортируется без UAC
    reg_file = tmp_path / "back.reg"
    reg_file.write_text("Windows Registry Editor Version 5.00\n\n[HKEY_CURRENT_USER\\Software\\X]\n", encoding="utf-8")
    papp._asks.append(str(reg_file))
    imported = []
    papp.prog_runner = lambda args, t: (imported.append(args), (0, ""))[1]
    dialogs.responder = lambda *_a: True
    try:
        page.restore_registry()
        _wait(papp)
    finally:
        dialogs.responder = None
    assert imported and imported[0][:2] == ["reg", "import"]


# ------------------------------------------------------------------ v2.4: «Драйверы»
@pytest.fixture
def dapp(env, display, tmp_path):
    import drivers as dr
    from ui.app import App

    be = dr.demo_backend()
    a = App(
        env,
        FakePlatform(trash=tmp_path / "trash"),
        su.FakeRegistry(),
        schtasks_runner=lambda args: (1, "нет задачи"),
        drives=lambda: [("C:\\", 100 * 1024**3, 40 * 1024**3)],
        theme_mode="dark",
        prog_registry=__import__("programs").FakeProgRegistry(),
        prog_runner=lambda a, t: (1, "нет"),
        driver_backend=be,
    )
    a.geometry("1200x800+0+0")
    yield a
    a.destroy()


def _drivers_scanned(dapp):
    from ui.page_drivers import DriversPage

    dapp.select_tab(DriversPage)
    page = dapp.tab(DriversPage)
    _pump(dapp)
    assert page.hero.winfo_manager() and page.result is None  # сначала — экран с большой кнопкой
    page.dial.invoke()
    _wait(dapp)
    _pump(dapp)
    return page


def test_drivers_scan_shows_cards_tabs_and_vendor_tools(dapp):
    page = _drivers_scanned(dapp)
    assert page.result is not None and not page.hero.winfo_manager()
    assert len(page.cards) == 4  # 3 из Windows Update + NVIDIA
    assert "Найдено 4 устаревших драйвера" in page.sum_title.cget("text")
    labels = [lbl for _k, lbl in page.tabs.values]
    assert labels[0] == "Устаревшие (4)" and labels[2] == "Проблемы (1)" and "Резервные" in labels[3]
    assert page.update_all_btn._text == "Обновить всё (4)"
    # снять флажок — кнопка становится «Обновить выбранные (3)»
    first = next(iter(page.cards.values()))
    first.var.set(False)
    page._sel_changed()
    assert page.update_all_btn._text == "Обновить выбранные (3)"
    # актуальные: устаревшие устройства туда не попадают
    page.view.set("current")
    page._show_view()
    names = [page.cur_tree.item(i, "text").strip() for i in page.cur_tree.get_children()]
    assert "Realtek PCIe GbE Family Controller" not in names and "Generic PnP Monitor" in names
    page.flt.set("unsigned")
    page.fill_current()
    assert [page.cur_tree.item(i, "text").strip() for i in page.cur_tree.get_children()] == [
        "USB Serial Device (CH340)"
    ]  # noqa: E501
    page.cur_tree.selection_set("0")
    dapp.update()
    page._cur_selected()
    page.search_hwid()
    page.open_device()
    be = dapp.driver_backend
    assert be.opened[0].startswith("https://www.catalog.update.microsoft.com/") and be.opened[1].startswith("device:")
    # проблемы
    page.view.set("problems")
    page._show_view()
    page.prob_tree.selection_set("0")
    dapp.update()
    page._prob_selected()
    assert "драйвер не установлен" in page.detail.cget("text")
    page.view.set("backup")
    page._show_view()
    _pump(dapp)


def test_drivers_install_all_creates_restore_point_logs_and_history(dapp, env):
    page = _drivers_scanned(dapp)
    dialogs.LOG.clear()
    dialogs.responder = lambda kind, heading, body: True
    try:
        page.install_all()
        _wait(dapp)
        _pump(dapp)
    finally:
        dialogs.responder = None
    be = dapp.driver_backend
    assert len(be.jobs) == 1 and not be.jobs[0].skip_restore
    assert len(be.jobs[0].wu) == 3 and len(be.jobs[0].vendor) == 1
    assert be.downloads == [page.result.updates[-1].url] or be.downloads[0].startswith(
        "https://us.download.nvidia.com/"
    )
    assert be.jobs[0].vendor[0].sha256 and be.jobs[0].vendor[0].path.endswith(".exe")
    assert page.done_keys == set(page.cards)
    assert all(c.state_lbl.cget("text").startswith("Установлено") for c in page.cards.values())
    kinds = [k for k, _h, _b in dialogs.LOG]
    assert kinds[0] == "confirm" and kinds[-1] == "info"
    runs = dapp.history.runs(5)
    assert runs and runs[0].mode == "drivers" and runs[0].files == 4
    log = (Path(env.log_dir) / "cleanup.log").read_text(encoding="utf-8")
    assert "DRIVERS\tscan" in log and "DRIVERS\tok" in log
    assert str(page.update_all_btn.cget("state")) == "disabled"


def test_drivers_restore_point_failure_asks_before_installing_without_it(dapp):
    import drivers as dr

    page = _drivers_scanned(dapp)
    be = dapp.driver_backend

    def events(job):
        if job.skip_restore:
            return dr.default_events(job)
        return [
            {"stage": "restore", "state": "start"},
            {"stage": "restore", "state": "fail", "msg": "защита выключена"},
        ]  # noqa: E501

    be.job_events = events
    answers = []

    def responder(kind, heading, body):
        answers.append(heading)
        return True

    dialogs.responder = responder
    key = next(k for k in page.cards if k.startswith("wu:"))
    try:
        page.install([key])
        _wait(dapp)
        _wait(dapp)
        _pump(dapp)
    finally:
        dialogs.responder = None
    assert "Точку восстановления создать не удалось" in answers
    assert [j.skip_restore for j in be.jobs] == [False, True]
    assert key in page.done_keys


def test_drivers_protection_off_warns_and_cancel_installs_nothing(env, display, tmp_path):
    import drivers as dr
    from ui.app import App
    from ui.page_drivers import DriversPage

    be = dr.demo_backend(protection="off")
    a = App(env, FakePlatform(trash=tmp_path / "t"), su.FakeRegistry(), schtasks_runner=lambda args: (1, ""),
            drives=lambda: [], theme_mode="light", prog_registry=__import__("programs").FakeProgRegistry(),
            driver_backend=be)  # fmt: skip
    try:
        a.select_tab(DriversPage)
        page = a.tab(DriversPage)
        page.dial.invoke()
        _wait(a)
        assert "защита системы выключена" in page.sum_sub.cget("text")
        seen = []
        dialogs.responder = lambda kind, heading, body: (seen.append(heading), heading != "Защита системы выключена")[1]  # noqa: E501
        try:
            page.install_all()
            _wait(a)
        finally:
            dialogs.responder = None
        assert "Защита системы выключена" in seen and be.jobs == []
    finally:
        a.destroy()


def test_drivers_bad_signature_is_not_installed(dapp):
    page = _drivers_scanned(dapp)
    be = dapp.driver_backend
    be.verify_ok = False
    dialogs.responder = lambda *_a: True
    key = next(k for k in page.cards if k.startswith("nvidia:"))
    try:
        page.install([key])
        _wait(dapp)
        _pump(dapp)
    finally:
        dialogs.responder = None
    assert be.jobs == []  # нечего запускать: файл с неверной подписью отброшен
    assert "подпись" in page.cards[key].state_lbl.cget("text") and key not in page.done_keys


def test_drivers_backup_via_pnputil_job(dapp, tmp_path):
    page = _drivers_scanned(dapp)
    page.ask_folder = lambda: str(tmp_path / "Копии")
    (tmp_path / "Копии").mkdir()
    dialogs.responder = lambda *_a: True
    try:
        page.backup()
        _wait(dapp)
        _pump(dapp)
    finally:
        dialogs.responder = None
    job = dapp.driver_backend.jobs[-1]
    assert job.skip_restore and job.export_to.startswith(str(tmp_path / "Копии"))
    import drivers as dr

    baks = dr.load_backups(dapp.env.log_dir)
    assert baks and baks[0]["count"] == 1
    assert dapp.history.runs(1)[0].mode == "drivers"
