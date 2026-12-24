"""Главное окно: боковое меню, страницы, общий прогресс и фоновые задачи."""

from __future__ import annotations

import contextlib
import os
import queue
import shutil
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import drivers as dr
import history as hist
import programs as pr
import settings as cfg
import startup as su
import updater
import winapi
from cleaner_core import Env
from ui import dialogs, kit, raster, theme
from ui.page_advice import AdvicePage
from ui.page_app_installer import AppInstallerPage
from ui.page_boot import BootPage
from ui.page_clean import CleanPage
from ui.page_disk import DiskPage
from ui.page_drivers import DriversPage
from ui.page_dups import DupPage
from ui.page_history import HistoryPage
from ui.page_hw_info import HwInfoPage
from ui.page_memory import MemoryPage
from ui.page_overview import OverviewPage
from ui.page_power import PowerPage
from ui.page_programs import ProgramsPage
from ui.page_schedule import SchedulePage
from ui.page_security import SecurityPage
from ui.page_services import ServicesPage
from ui.page_settings import SettingsPage
from ui.page_startup import StartupPage
from ui.page_win10_opt import Win10OptPage
from ui.theme import S
from version import read_version


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    icon: str
    pages: tuple[tuple[str, type], ...]


APP_TITLE = "PC Cleaner"
APP_VERSION = read_version()


# ---------------------------------------------------------------- разделы меню (2.7)
EXPERT_SECTIONS: tuple[Section, ...] = (
    Section("overview", "Обзор", "overview", (("Обзор", OverviewPage),)),
    Section(
        "clean",
        "Очистка и диск",
        "clean",
        (
            ("Очистка", CleanPage),
            ("Анализ диска", DiskPage),
            ("Дубликаты", DupPage),
            ("Здоровье и ПК", HwInfoPage),
        ),
    ),
    Section("security", "Безопасность", "shield", (("Безопасность", SecurityPage),)),
    Section(
        "speed",
        "Система",
        "compress",
        (
            ("Загрузка системы", BootPage),
            ("Оптимизация", Win10OptPage),
            ("Автозагрузка", StartupPage),
            ("Память", MemoryPage),
            ("Сервисы", ServicesPage),
            ("Питание и экран", PowerPage),
            ("Расписание", SchedulePage),
        ),
    ),
    Section(
        "programs",
        "Программы",
        "apps",
        (
            ("Программы", ProgramsPage),
            ("Драйверы", DriversPage),
            ("Установщик", AppInstallerPage),
        ),
    ),
    Section("journal", "Журнал", "history", (("История", HistoryPage), ("Советы", AdvicePage))),
    Section("settings", "Настройки", "shield", (("Настройки", SettingsPage),)),
)
SIMPLE_SECTIONS: tuple[Section, ...] = (
    Section("overview", "Обзор", "overview", (("Обзор", OverviewPage),)),
    Section("clean", "Очистка", "clean", (("Очистка", CleanPage),)),
    Section("security", "Безопасность", "shield", (("Безопасность", SecurityPage),)),
    Section("boot", "Загрузка", "startup", (("Загрузка системы", BootPage),)),
    Section("speed", "Оптимизация", "compress", (("Оптимизация", Win10OptPage),)),
    Section("settings", "Настройки", "shield", (("Настройки", SettingsPage),)),
)
PAGE_KEYS: dict[str, type] = {
    "overview": OverviewPage,
    "clean": CleanPage,
    "dups": DupPage,
    "disk": DiskPage,
    "startup": StartupPage,
    "memory": MemoryPage,
    "schedule": SchedulePage,
    "programs": ProgramsPage,
    "drivers": DriversPage,
    "services": ServicesPage,
    "win10_opt": Win10OptPage,
    "settings": SettingsPage,
    "history": HistoryPage,
    "advice": AdvicePage,
    "power": PowerPage,
    "hw_info": HwInfoPage,
    "installer": AppInstallerPage,
    "security": SecurityPage,
    "boot": BootPage,
}


def sections_for(mode: str) -> tuple[Section, ...]:
    return EXPERT_SECTIONS if mode == "expert" else SIMPLE_SECTIONS


def section_of(cls: type, mode: str) -> Section | None:
    for sec in sections_for(mode):
        if any(c is cls for _l, c in sec.pages):
            return sec
    return None


def key_of(cls: type) -> str:
    return next(k for k, c in PAGE_KEYS.items() if c is cls)


TaskFn = Callable[[threading.Event, Callable[[int, int, str], None]], Any]

PAGES = (
    OverviewPage,
    CleanPage,
    DupPage,
    DiskPage,
    MemoryPage,
    ProgramsPage,
    DriversPage,
    StartupPage,
    ServicesPage,
    Win10OptPage,
    SchedulePage,
    HistoryPage,
    AdvicePage,
    SettingsPage,
    HwInfoPage,
    AppInstallerPage,
    PowerPage,
    SecurityPage,
    BootPage,
)

C = theme.color


def default_drives() -> list[tuple[str, int, int]]:
    """[(диск, всего, свободно)] для обзора; недоступные диски (пустой кард-ридер) пропускаются."""
    out: list[tuple[str, int, int]] = []
    for d in winapi.list_drives():
        try:
            u = shutil.disk_usage(d)
        except OSError:
            continue
        if u.total > 0:
            out.append((d, u.total, u.free))
    return out


class App(tk.Tk):
    def __init__(
        self,
        env: Env | None = None,
        platform: Any = None,
        registry: Any = None,
        schtasks_runner: Any = None,
        path_exists: Callable[[str], bool] | None = None,
        drives: Callable[[], list[tuple[str, int, int]]] | None = None,
        theme_mode: str | None = None,
        prog_registry: Any = None,
        prog_runner: Any = None,
        uninstall_executor: Any = None,
        driver_backend: Any = None,
        scan_drives: Callable[[], list[str]] | None = None,
        version_info: Callable[[str], dict] | None = None,
        removal_elevator: Any = None,
        ask_open_file: Any = None,
    ) -> None:
        super().__init__()
        self.withdraw()
        self.env = env or Env.from_system()
        self.platform = platform or winapi.default_platform()
        self.is_admin = self.platform.is_admin()
        self.registry = registry if registry is not None else su.default_registry()
        self.schtasks_runner = schtasks_runner
        # «Программы»: реестр Uninstall, запуск PowerShell/reg.exe и деинсталляторов (подменяются в тестах)
        self.prog_registry = prog_registry if prog_registry is not None else pr.default_registry()
        self.prog_runner = prog_runner
        self.uninstall_executor = uninstall_executor
        # 2.5: диски для поиска portable/остатков, свойства exe, задания удаления с UAC, выбор файла .reg
        self.scan_drives = scan_drives or winapi.local_drives
        self.version_info = version_info or winapi.exe_version_info
        self.removal_elevator = removal_elevator or _run_elevated
        self.ask_open_file = ask_open_file or _ask_open_file
        # «Драйверы»: инвентаризация, Windows Update, NVIDIA, задания с правами администратора
        self.driver_backend = driver_backend if driver_backend is not None else dr.default_backend()
        self.path_exists = path_exists or os.path.exists
        self.drives = drives or default_drives
        self.settings_file = cfg.settings_path(self.env.log_dir)
        self.settings = cfg.load(self.settings_file)
        self.history = hist.History(hist.history_path(self.env.log_dir))
        # общие результаты для обзора и страницы «Советы»
        self.scan_results: dict = {}
        self.large_files: list = []
        self.disk_result: Any = None
        self.startup_entries: list = []
        self.disk_usage: tuple[int, int] | None = None
        self.memory_snapshot = None
        self.memory_processes: list = []

        self.q: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False

        theme.set_mode(theme_mode or theme.load_mode(self.env.log_dir))
        theme.init(self)
        kit.reset_cache()
        theme.apply_ttk(self)
        self.configure(bg=C("bg"))
        self.title(f"{APP_TITLE} {APP_VERSION}")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(S(1280), sw - S(60)), min(S(860), sh - S(100))
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        self.minsize(min(S(1000), sw - S(40)), min(S(700), sh - S(80)))
        theme.set_window_icon(self)
        self.ui_mode = "expert" if self.settings.get("ui_mode") == "expert" else "simple"
        self._build()
        kit.install_wheel(self)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_id = self.after(80, self._poll)
        self._refresh()
        self.select_tab(OverviewPage)
        self.apply_window_style()
        self.deiconify()
        # автообновление: тихая проверка через ~3 с после запуска, в фоне
        if winapi.IS_WINDOWS and not os.environ.get("PYTEST_CURRENT_TEST") and updater.due_for_check(self.settings):
            self._update_after_id = self.after(3000, self.start_update_check)

    # ------------------------------------------------------------------ вид
    def _build(self) -> None:
        body = kit.Frame(self, bg="bg")
        body.pack(fill="both", expand=True)
        self.sidebar = kit.Frame(body, bg="sidebar", width=S(256))
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        self._build_sidebar()
        main = kit.Frame(body, bg="bg")
        main.pack(side="left", fill="both", expand=True)
        self.main_area = main
        self.update_banner: kit.Card | None = None
        self.update_info: dict | None = None
        self.subtab_bar = kit.Frame(main, bg="bg")
        self.subtab_var = tk.StringVar(value="")
        self.subtabs: kit.Segmented | None = None
        self.page_host = kit.Frame(main, bg="bg")
        self.page_host.pack(fill="both", expand=True, padx=S(36), pady=(S(30), 0))
        self._build_status(main)
        self.tabs: list[Any] = []
        for cls in PAGES:
            self.tabs.append(cls(self, self.page_host))
        self.current: Any = None
        self._last_in_section: dict[str, type] = {}
        self._fill_nav()

    def _build_sidebar(self) -> None:
        head = kit.Frame(self.sidebar, bg="sidebar")
        head.pack(fill="x", padx=S(20), pady=(S(18), S(8)))
        logo = None
        for n in (36, 48, 72):
            if n >= S(34) or n == 72:
                with contextlib.suppress(tk.TclError):
                    logo = tk.PhotoImage(file=theme.resource_path("assets", f"logo-{n}.png"))
                    if logo.width() > S(40):
                        k = max(1, round(logo.width() / S(36)))
                        logo = logo.subsample(k, k)
                break
        self._logo = logo
        if logo is not None:
            tk.Label(head, image=logo, bg=C("sidebar"), bd=0).pack(side="left", padx=(0, S(12)))
            head._logo_label = True  # type: ignore[attr-defined]
        tbox = kit.Frame(head, bg="sidebar")
        tbox.pack(side="left")
        kit.Label(tbox, APP_TITLE, font="h2").pack(anchor="w")
        kit.Label(tbox, f"версия {APP_VERSION}", font="small", fg="faint").pack(anchor="w")
        foot = kit.Frame(self.sidebar, bg="sidebar")
        foot.pack(fill="x", padx=S(16), pady=(S(8), S(16)), side="bottom")
        self.nav_box = kit.Frame(self.sidebar, bg="sidebar")
        self.nav_box.pack(fill="both", expand=True, padx=S(12))
        self.mode_holder = kit.Frame(foot, bg="sidebar")
        self.mode_holder.pack(fill="x", pady=(0, S(12)))
        kit.Label(self.mode_holder, "РЕЖИМ МЕНЮ", font="small_strong", fg="faint", anchor="w").pack(
            fill="x", padx=S(6), pady=(0, S(4))
        )
        self.mode_var = tk.StringVar(value=self.ui_mode)
        self.mode_seg = kit.Segmented(
            self.mode_holder, [("simple", "Простой"), ("expert", "Эксперт")], self.mode_var, command=self._mode_clicked
        )
        self.mode_seg.pack(anchor="w", fill="x")
        self.admin_holder = kit.Frame(foot, bg="sidebar")
        self.admin_holder.pack(fill="x", pady=(0, S(8)))
        if self.is_admin:
            kit.Pill(self.admin_holder, "Права администратора", "ok").pack(anchor="w")
        else:
            kit.Button(
                self.admin_holder,
                "Запустить как админ",
                command=self._relaunch,
                style="secondary",
                icon="shield",
                compact=True,
            ).pack(anchor="w", fill="x")
            kit.Label(
                self.admin_holder,
                "Для Windows\\Temp и Prefetch",
                font="small",
                fg="faint",
                wraplength=S(220),
                justify="left",
                anchor="w",
            ).pack(anchor="w", pady=(S(6), 0))
        kit.Label(foot, "сделано людьми для людей", font="small", fg="faint", anchor="w").pack(fill="x")
        kit.Label(foot, "Den4ik2442", font="small_strong", fg="muted", anchor="w").pack(fill="x")
        # переключатель темы живёт в «Настройках»
        self.dark_var = tk.BooleanVar(value=theme.mode() == "dark")

    def _fill_nav(self) -> None:
        for w in self.nav_box.winfo_children():
            w.destroy()
        self.nav = {}
        self.section_nav: dict[str, kit.NavItem] = {}
        for sec in sections_for(self.ui_mode):
            item = kit.NavItem(self.nav_box, sec.title, sec.icon, lambda k=sec.key: self.open_section(k))
            item.pack(fill="x", pady=S(2))
            self.section_nav[sec.key] = item
            for _label, cls in sec.pages:
                self.nav[cls] = item
        self._sync_nav()

    def sections(self) -> tuple[Section, ...]:
        return sections_for(self.ui_mode)

    def _mode_clicked(self) -> None:
        self.set_ui_mode(self.mode_var.get())

    def set_ui_mode(self, mode: str, persist: bool = True) -> None:
        mode = "expert" if mode == "expert" else "simple"
        if persist:
            self.settings["ui_mode"] = mode
            self.save_settings()
        if mode == self.ui_mode:
            self.mode_var.set(mode)
            return
        self.ui_mode = mode
        self.mode_var.set(mode)
        if self.current is not None and section_of(type(self.current), mode) is None:
            # текущая страница в простом режиме не показывается — открываем «Ускорение» / «Обзор»
            self._fill_nav()
            self.show_page("overview")
        else:
            self._fill_nav()
            self._update_subtabs()
        with contextlib.suppress(Exception):
            self.tab(SettingsPage).sync_mode()
        text = "Эксперт — все инструменты." if mode == "expert" else "Простой — только основное."
        self.set_status("Режим меню: " + text)

    def open_section(self, key: str) -> None:
        sec = next((x for x in sections_for(self.ui_mode) if x.key == key), None)
        if sec is None:
            return
        cls = self._last_in_section.get(key)
        if cls is None or cls not in [c for _l, c in sec.pages]:
            cls = sec.pages[0][1]
        self.select_tab(cls)

    def show_page(self, key) -> None:
        """Открыть страницу по ключу ("drivers", "startup", ...) или классу страницы."""
        cls = PAGE_KEYS.get(key) if isinstance(key, str) else key
        if cls is None:
            return
        if section_of(cls, self.ui_mode) is None:
            # страница есть только в режиме «Эксперт» — переключаемся, иначе ссылка вела бы в никуда
            self.ui_mode = "expert"
            self.settings["ui_mode"] = "expert"
            self.save_settings()
            self.mode_var.set("expert")
            self._fill_nav()
            with contextlib.suppress(Exception):
                self.tab(SettingsPage).sync_mode()
        self.select_tab(cls)

    navigate = show_page

    def _sync_nav(self) -> None:
        if self.current is None:
            return
        sec = section_of(type(self.current), self.ui_mode)
        for k, item in self.section_nav.items():
            item.set_active(sec is not None and k == sec.key)

    def _update_subtabs(self) -> None:
        if self.current is None:
            return
        sec = section_of(type(self.current), self.ui_mode)
        if self.subtabs is not None:
            self.subtabs.destroy()
            self.subtabs = None
        if sec is None or len(sec.pages) < 2:
            self.subtab_bar.pack_forget()
            return
        key = next(k for k, c in PAGE_KEYS.items() if c is type(self.current))
        self.subtab_var.set(key)
        self.subtabs = kit.Segmented(
            self.subtab_bar,
            [(k, label) for label, c in sec.pages for k in [key_of(c)]],
            self.subtab_var,
            command=lambda: self.show_page(self.subtab_var.get()),
        )
        self.subtabs.pack(anchor="w")
        self.subtab_bar.pack(fill="x", padx=S(36), pady=(S(22), 0), before=self.page_host)

    def _build_status(self, main: tk.Misc) -> None:
        bar = kit.Frame(main, bg="bg")
        bar.pack(fill="x", padx=S(36), pady=(S(8), S(14)), side="bottom")
        self.progress = kit.ProgressBar(bar, width=200, height=6)
        self.status = kit.Label(
            bar, "Готово. Ничего не удаляется без вашего подтверждения.", font="small", fg="muted", anchor="w"
        )
        self.status.pack(side="left", fill="x", expand=True)
        self.cancel_btn = kit.Button(bar, "Отмена", command=self.request_cancel, style="ghost", compact=True)
        self._status_bar = bar

    def tab(self, cls: type) -> Any:
        return next(t for t in self.tabs if isinstance(t, cls))

    def select_tab(self, cls: type) -> None:
        if section_of(cls, self.ui_mode) is None:
            self.show_page(cls)
            return
        tab = self.tab(cls)
        if self.current is tab:
            return
        if self.current is not None:
            self.current.pack_forget()
            with contextlib.suppress(Exception):
                self.current.on_hide()
        self.current = tab
        tab.pack(fill="both", expand=True)
        sec = section_of(cls, self.ui_mode)
        if sec is not None:
            self._last_in_section[sec.key] = cls
        self._sync_nav()
        self._update_subtabs()
        tab.on_show()

    def notify_data(self, kind: str) -> None:
        for t in self.tabs:
            with contextlib.suppress(Exception):
                t.on_data(kind)

    # ------------------------------------------------------------ тема и окно
    def _toggle_theme(self) -> None:
        self.set_theme("dark" if self.dark_var.get() else "light")

    def set_theme(self, mode: str) -> None:
        mode = "light" if mode == "light" else "dark"
        if mode == theme.mode():
            return
        theme.set_mode(mode)
        theme.save_mode(self.env.log_dir, mode)
        self.dark_var.set(mode == "dark")
        kit.reset_cache()
        theme.apply_ttk(self)
        self.configure(bg=C("bg"))
        kit.retheme_all(self)
        for t in self.tabs:
            with contextlib.suppress(Exception):
                t.on_theme()
        self.apply_window_style()

    def apply_window_style(self) -> None:
        dialogs.style_window_main(self)

    # ------------------------------------------------------------ задачи
    def set_status(self, text: str) -> None:
        self.status.configure(text=text)

    def run_task(self, fn: TaskFn, on_done: Callable[[Any], None], status: str = "Работаю…") -> bool:
        """Выполнить fn(cancel, progress) в фоне; on_done(result) — в главном потоке."""
        if self.busy:
            self.set_status("Дождитесь окончания текущей операции или нажмите «Отмена».")
            return False
        self.busy = True
        self.cancel.clear()
        self.set_status(status)
        self.progress.stop()
        self.progress.set(0)
        self._show_busy(True)
        self._refresh()

        def progress(done: int, total: int, text: str) -> None:
            self.q.put(("progress", done, total, text))

        def runner() -> None:
            try:
                result = fn(self.cancel, progress)
                self.q.put(("done", on_done, result))
            except Exception as exc:  # поток не должен молча умирать
                self._log_error()
                self.q.put(("error", repr(exc)))

        threading.Thread(target=runner, daemon=True).start()
        return True

    def _show_busy(self, on: bool) -> None:
        if on:
            self.cancel_btn.pack(side="right", padx=(S(10), 0))
            self.progress.pack(side="right")
        else:
            self.progress.pack_forget()
            self.cancel_btn.pack_forget()

    def _poll(self) -> None:
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "progress":
                    self._set_progress(msg[1], msg[2], msg[3])
                elif msg[0] == "done":
                    self._finish()
                    try:
                        msg[1](msg[2])
                    except Exception as exc:
                        self._log_error()
                        dialogs.error(self, "Ошибка при показе результата", repr(exc))
                elif msg[0] == "profile29":
                    with contextlib.suppress(Exception):
                        self.tab(Win10OptPage).apply_profile(msg[1])
                elif msg[0] == "update":
                    with contextlib.suppress(Exception):
                        self._startup_update_result(msg[1])
                elif msg[0] == "error":
                    self._finish()
                    where = self.error_log_path()
                    dialogs.error(
                        self,
                        "Неожиданная ошибка",
                        msg[1] + (f"\n\nПодробности записаны в {where}" if where else ""),
                    )
        except queue.Empty:
            pass
        self._poll_id = self.after(80, self._poll)

    def _set_progress(self, done: int, total: int, text: str) -> None:
        if total > 0:
            self.progress.stop()
            self.progress.set(done / total)
        else:
            self.progress.start()
        self.set_status(text)

    def _finish(self) -> None:
        self.busy = False
        self.progress.stop()
        self.progress.set(0)
        self._show_busy(False)
        self._refresh()

    def _refresh(self) -> None:
        state = "disabled" if self.busy else "normal"
        for t in self.tabs:
            for w in t.busy_widgets():
                w.configure(state=state)
            t.refresh_state()

    def request_cancel(self) -> None:
        if self.busy:
            self.cancel.set()
            self.set_status("Отменяю…")

    def _on_close(self) -> None:
        self.cancel.set()
        self.destroy()

    def destroy(self) -> None:
        with contextlib.suppress(Exception):
            self.after_cancel(self._poll_id)
        with contextlib.suppress(Exception):
            self.after_cancel(self._update_after_id)
        super().destroy()

    def save_settings(self) -> None:
        cfg.save(self.settings_file, self.settings)
        self.settings = cfg.load(self.settings_file) if self.settings_file else cfg.sanitize(self.settings)

    def error_log_path(self) -> str | None:
        return os.path.join(self.env.log_dir, "errors.log") if self.env.log_dir else None

    def _log_error(self) -> None:
        import time
        import traceback

        path = self.error_log_path()
        if not path:
            return
        with contextlib.suppress(OSError):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} PC Cleaner {APP_VERSION}\n")
                fh.write(traceback.format_exc())

    def log_path(self) -> str | None:
        return os.path.join(self.env.log_dir, "cleanup.log") if self.env.log_dir else None

    # ------------------------------------------------------------ обновления
    def start_update_check(self) -> None:
        """Фоновая проверка GitHub при запуске. Любая ошибка сети — молча."""
        repo = self.settings.get("update_repo") or updater.DEFAULT_REPO

        def work() -> None:
            try:
                info = updater.check_latest(repo, APP_VERSION)
            except Exception:  # noqa: BLE001 — нет сети, лимит GitHub и т.п.: просто молчим
                info = None
            with contextlib.suppress(Exception):
                self.q.put(("update", info))

        threading.Thread(target=work, daemon=True).start()

    def _startup_update_result(self, info: dict | None) -> None:
        if info is None:
            return  # не удалось проверить — попробуем в следующий запуск
        self.settings["last_update_check"] = updater.now_iso()
        self.save_settings()
        if info.get("available"):
            self.update_info = info
            self.show_update_banner(info)
            with contextlib.suppress(Exception):
                self.tab(SettingsPage).show_update(info)

    def show_update_banner(self, info: dict) -> None:
        self.hide_update_banner()
        card = kit.Card(self.main_area, pad=10, radius=12)
        row = kit.Frame(card.body)
        row.pack(fill="x")
        kit.Label(row, f"Доступна версия {info.get('version', '')}", font="strong").pack(side="left")
        kit.Button(row, "Обновить", command=self.open_update, style="primary", compact=True).pack(
            side="left", padx=(S(14), 0)
        )
        kit.Button(row, "×", command=self.hide_update_banner, style="ghost", compact=True).pack(side="right")
        card.pack(fill="x", padx=S(36), pady=(S(16), 0), before=self.page_host)
        self.update_banner = card

    def hide_update_banner(self) -> None:
        if self.update_banner is not None:
            with contextlib.suppress(Exception):
                self.update_banner.destroy()
            self.update_banner = None

    def open_update(self) -> None:
        self.select_tab(SettingsPage)

    # ------------------------------------------------------------ админ
    def _relaunch(self) -> None:
        if not dialogs.confirm(
            self,
            "Перезапустить от имени администратора?",
            "Windows покажет запрос UAC. Текущие результаты проверки будут сброшены.",
            ok="Перезапустить",
            kind="info",
        ):
            return
        if winapi.relaunch_as_admin():
            self.destroy()
        else:
            dialogs.info(self, "Запрос отклонён или недоступен", "Программа продолжает работу без прав администратора.")


def hex_rgb(role: str) -> tuple[int, int, int]:
    return raster.hex_to_rgb(C(role))


def _run_elevated(job, base_dir: str, cancel=None):
    import removal

    return removal.run_elevated(job, base_dir, cancel)


def _ask_open_file(title: str, initialdir: str, filetypes: list[tuple[str, str]]) -> str:
    from tkinter import filedialog

    return filedialog.askopenfilename(title=title, initialdir=initialdir or None, filetypes=filetypes) or ""
