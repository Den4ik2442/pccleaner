"""PC Cleaner 2.5: полная проверка, сервисы, настройки системы, крупные файлы."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest
from helpers import FakePlatform

import fullcheck as fc
import services as svc
import startup as su
import sysopt


def _ctx(env, runner=None):
    class Drivers:
        def inventory(self):
            return []

    return fc.Context(env, FakePlatform(), su.FakeRegistry(), None, Drivers(), runner or (lambda a, t=0: (1, "")),
                      os.path.exists, lambda: [("C:\\", 100 * 1024**3, 40 * 1024**3)])  # fmt: skip


# ----------------------------------------------------------------------------- сервисы
JSON = (
    '[{"Name":"gupdate","DisplayName":"Google Update","State":"Running","StartMode":"Auto","PathName":"C:\\\\x\\\\g.exe"},'
    '{"Name":"Spooler","DisplayName":"Диспетчер печати","State":"Running","StartMode":"Auto",'
    '"PathName":"C:\\\\Windows\\\\System32\\\\spoolsv.exe"},'
    '{"Name":"Mystery","DisplayName":"Что-то","State":"Stopped","StartMode":"Manual","PathName":"D:\\\\m\\\\m.exe"}]'
)


def test_services_parse_and_verdicts():
    items = svc.parse(JSON)
    assert [s.name for s in items] == ["gupdate", "Spooler", "Mystery"]
    assert svc.verdict(items[0])[0] == svc.EXTRA
    assert svc.verdict(items[1])[0] == svc.NEEDED
    assert svc.verdict(items[2])[0] == svc.UNKNOWN
    assert "работает" in items[0].status_ru and "остановлена" in items[2].status_ru
    assert svc.parse("мусор") == []


def test_services_only_extra_can_be_changed():
    items = svc.parse(JSON)
    calls = []

    def execute(exe, params, verb, **kw):
        calls.append((exe, params, verb))
        return 0, None

    assert svc.set_start(items[0], "manual", True, execute) is None
    assert calls == [("sc.exe", 'config "gupdate" start= demand', "open")]
    assert "не из списка" in svc.set_start(items[1], "manual", True, execute)
    assert "не из списка" in svc.set_start(items[2], "manual", True, execute)
    assert len(calls) == 1
    # вернуть прежний режим можно всегда
    assert svc.set_start(items[0], "auto", False, execute) is None and calls[-1][2] == "runas"
    with pytest.raises(ValueError):
        svc.start_mode_args('x" & calc & "', "manual")


def test_services_list_via_runner():
    items, err = svc.list_services(lambda a, t=0: (0, JSON))
    assert len(items) == 3 and not err
    items, err = svc.list_services(lambda a, t=0: (1, ""))
    assert not items and err


# ----------------------------------------------------------------------------- настройки системы
def test_sysopt_commands_and_validation():
    seen = []

    def runner(args, timeout=0):
        seen.append(args)
        return 0, "SSD"

    assert sysopt.disk_type("C", runner) == "SSD"
    assert sysopt.disk_type(r"C:\; calc", runner) == ""
    assert sysopt.set_run_at_startup(True, ["C:\\App\\PCCleaner.exe", "--tray"], runner)
    assert '"C:\\App\\PCCleaner.exe" "--tray"' in seen[-1]
    assert sysopt.set_run_at_startup(False, [], runner) and seen[-1][1] == "delete"
    calls = []
    assert sysopt.optimize_disk("D", True, lambda *a, **k: calls.append(a) or (0, None)) is None
    assert calls[0][:3] == ("defrag.exe", "D: /O", "open")
    assert sysopt.optimize_disk("1", True) == "непонятная буква диска"
    assert sysopt.set_hibernate(False, False, lambda *a, **k: (0, None)) is None


# ----------------------------------------------------------------------------- проверка ПК
def test_quick_and_full_check_lists():
    quick = [c.id for c in fc.checks_for(fc.QUICK)]
    full = [c.id for c in fc.checks_for(fc.FULL)]
    for need in ("junk", "startup", "power", "services", "drivers", "registry", "large"):
        assert need in quick
    assert set(quick) < set(full) and len(full) >= len(quick) + 3  # ярлыки, мёртвые программы, неиспользуемые


def test_run_all_reports_every_category_in_order_and_never_changes_files(env):
    junk = Path(env.temp) / "a.tmp"
    junk.write_bytes(b"x" * 4000)
    started, got = [], []
    res = fc.run_all(_ctx(env), fc.QUICK, threading.Event(), started.append, got.append)
    ids = [r.id for r in res]
    assert ids == started == [c.id for c in fc.checks_for(fc.QUICK)] == [r.id for r in got]
    assert all(r.status in (fc.OK, fc.WARN, fc.SKIP) for r in res)
    assert junk.exists()  # проверка только читает
    done, warn, skipped = fc.totals(res)
    assert done + skipped == len(res) and warn == sum(r.status == fc.WARN for r in res)


def test_cancel_stops_remaining_checks(env):
    cancel = threading.Event()
    res = fc.run_all(_ctx(env), fc.QUICK, cancel, on_result=lambda r: cancel.set())
    assert len(res) == 1


def test_report_text_save_and_export(env, tmp_path):
    res = fc.run_all(_ctx(env), fc.QUICK, threading.Event())
    text = fc.report_text(res, fc.QUICK, when=1_700_000_000)
    assert "PC Cleaner" in text and "Den4ik2442" not in text.splitlines()[0]
    for r in res:
        assert fc.BY_ID[r.id].title in text
    name = fc.save_report(env.log_dir, text, when=1_700_000_000)
    assert name.startswith("check-") and name.endswith(".txt")
    assert (Path(fc.reports_dir(env.log_dir)) / name).read_text(encoding="utf-8-sig") == text
    out = tmp_path / "report.txt"
    assert fc.export(str(out), text) is None and out.read_text(encoding="utf-8-sig") == text


def test_dead_shortcuts_found(env, monkeypatch):
    desk = Path(env.home) / "Desktop"
    desk.mkdir(exist_ok=True)
    (desk / "Старая игра.lnk").write_bytes(b"x")
    ctx = _ctx(env)
    gone = str(Path(env.home) / "gone" / "game.exe")  # путь, которого нет (на Windows так же работает с диском Z:)
    monkeypatch.setattr(su, "parse_lnk", lambda data: (gone, ""))
    found = fc.dead_shortcuts(ctx, threading.Event())
    assert found and found[0][0].endswith("Старая игра.lnk")


# ----------------------------------------------------------------------------- большие файлы
def test_large_files_protection_and_delete(env):
    ok = Path(env.home) / "Videos" / "big.mkv"
    ok.write_bytes(b"x" * 100)
    appdata = Path(env.appdata) / "prog.bin"
    appdata.write_bytes(b"x")
    outside = Path(env.windir) / "huge.sys"
    outside.write_bytes(b"x")
    assert fc.large_forbidden(str(ok), env) == ""
    assert fc.large_forbidden(str(appdata), env) and fc.large_forbidden(str(outside), env)
    plat = FakePlatform(trash=Path(env.home) / "trash")
    done, failed = fc.delete_large([str(ok), str(appdata), str(outside)], env, plat, permanent=False)
    assert [p for p, _s in done] == [str(ok)] and set(failed) == {str(appdata), str(outside)}
    assert appdata.exists() and outside.exists()
    again = Path(env.home) / "Videos" / "again.mkv"
    again.write_bytes(b"yy")
    done, failed = fc.delete_large([str(again)], env, plat, permanent=True)
    assert done == [(str(again), 2)] and not again.exists() and not failed


# ----------------------------------------------------------------------------- интерфейс
@pytest.fixture
def display():
    tk = pytest.importorskip("tkinter")
    try:
        tk.Tk().destroy()
    except tk.TclError:
        pytest.skip("нет дисплея")


@pytest.fixture
def app(env, display):
    from ui.app import App

    a = App(env, FakePlatform(), su.FakeRegistry(), schtasks_runner=lambda args: (1, "нет"),
            drives=lambda: [("C:\\", 100 * 1024**3, 40 * 1024**3)], theme_mode="dark",
            prog_runner=lambda a, t=0: (1, ""), driver_backend=_NoDrivers())  # fmt: skip
    a.geometry("1280x860+0+0")
    yield a
    a.destroy()


class _NoDrivers:
    def inventory(self):
        return []

    def __getattr__(self, name):
        return lambda *a, **k: None


def _wait(app, secs=15):
    import time

    end = time.time() + secs
    while time.time() < end:
        app.update()
        if not app.busy:
            app.update()
            if not app.busy:
                return
        time.sleep(0.01)


def test_overview_runs_check_and_saves_report_to_history(app, env):
    from ui.page_overview import OverviewPage

    page = app.tab(OverviewPage)
    app.select_tab(OverviewPage)
    page.start()
    _wait(app)
    assert page.results and page.report
    assert list(page.results) == [c.id for c in fc.checks_for(fc.QUICK)]
    run = app.history.runs(3)[0]
    assert run.mode == "check" and run.note.startswith("check-")
    assert (Path(fc.reports_dir(env.log_dir)) / run.note).exists()
    exported = []
    page.export_to = lambda path, text: exported.append(path)  # хук не обязателен, проверяем лишь отсутствие падений
    app.select_tab(type(app.tabs[-1]))  # «Настройки»


def test_services_and_settings_pages_open(app):
    from ui.page_services import ServicesPage
    from ui.page_settings import SettingsPage

    for cls in (ServicesPage, SettingsPage):
        app.select_tab(cls)
        for _ in range(10):
            app.update()
        assert app.current is app.tab(cls)
    st = app.tab(SettingsPage)
    assert st.run_var.get() is False  # «Запускать с Windows» выключено по умолчанию


def test_clean_page_big_files_off_by_default_and_permanent_needs_confirm(app, env):
    from ui import dialogs
    from ui.page_clean import CleanPage

    page = app.tab(CleanPage)
    assert page.permanent.get() is False and page.big_checked == set()
    dialogs.responder = lambda kind, *_a: False
    try:
        page.permanent.set(True)
        page._permanent_changed()
    finally:
        dialogs.responder = None
    assert page.permanent.get() is False  # отказ в подтверждении возвращает переключатель
    assert not hasattr(app, "no_such_large_page") and all(type(t).__name__ != "LargePage" for t in app.tabs)


def test_memory_page_has_no_trim_and_splits_processes(app):
    import memory as mem
    from ui.page_memory import MemoryPage

    page = app.tab(MemoryPage)
    assert not hasattr(page, "trim_btn") and page.standby_btn.cget("text") == "Освободить под игры"
    procs = [mem.ProcessMem(10, "chrome.exe", 500 * 1024**2), mem.ProcessMem(11, "svchost.exe", 90 * 1024**2)]
    page._fill_tree(procs)
    assert page.tree.exists("user:10") and page.tree.exists("sys:11")
    assert page.tree.set("user:10", "kill") == "Завершить" and page.tree.set("sys:11", "kill") == ""
    killed = []
    page.kill_process = lambda pid: killed.append(pid)
    app.memory_processes = procs
    from ui import dialogs

    dialogs.responder = lambda *_a: True
    try:
        page.kill(11)  # системный — не завершается
        page.kill(10)
    finally:
        dialogs.responder = None
    assert killed == [10]


def test_disk_page_is_single_column_without_buttons(app):
    from ui.page_disk import DiskPage

    page = app.tab(DiskPage)
    assert not hasattr(page, "up_btn") and not hasattr(page, "reveal_btn")
    assert page.menu.entrycget(0, "label") == "Наверх" and "Проводник" in page.menu.entrycget(1, "label")


def test_wu_download_is_grey_without_delete():
    import cleaner_core as core
    from cleaner_core import CATEGORY_BY_ID

    cat = CATEGORY_BY_ID["wu_download"]
    assert "Очистку диска" in cat.report_only and "Очистку диска" in core.blocked_reason(cat, FakePlatform(admin=True), True)


def test_clean_page_lists_and_deletes_large_files(app, env):
    from ui import dialogs
    from ui.page_clean import BIG_GROUP, CleanPage

    big = Path(env.home) / "Videos" / "film.mkv"
    with open(big, "wb") as fh:
        fh.truncate(600 * 1024**2)  # разреженный файл: места на диске почти не занимает
    page = app.tab(CleanPage)
    page.scan()
    _wait(app)
    assert page.tree.exists(BIG_GROUP)
    iid = next(c for c in page.tree.get_children(BIG_GROUP) if page.tree.item(c, "text").strip().endswith("film.mkv"))
    assert not page.big_checked  # по умолчанию ничего не отмечено
    page._toggle_big(iid)
    assert page.big_checked
    # по умолчанию — в корзину, с подтверждением; отказ ничего не удаляет
    dialogs.responder = lambda kind, *_a: False
    try:
        page.clean()
    finally:
        dialogs.responder = None
    assert big.exists()
    dialogs.responder = lambda kind, *_a: True
    try:
        page.permanent.set(True)
        page.clean()
    finally:
        dialogs.responder = None
    assert not big.exists()


def test_reveal_in_explorer_quotes_path_and_opens_folders(monkeypatch, tmp_path):
    import subprocess

    import winapi

    monkeypatch.setattr(winapi, "IS_WINDOWS", True)
    folder = tmp_path / "Program Files" / "PCCleaner"
    folder.mkdir(parents=True)
    file = folder / "PCCleaner.exe"
    file.write_bytes(b"x")
    opened, spawned = [], []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: spawned.append(cmd))
    assert winapi.reveal_in_explorer(str(folder)) and opened == [os.path.normpath(str(folder))] and not spawned
    assert winapi.reveal_in_explorer(str(file))
    assert spawned == [f'explorer /select,"{os.path.normpath(str(file))}"']  # путь с пробелами — в кавычках
