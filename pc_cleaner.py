"""PC Cleaner — точка входа.

python pc_cleaner.py            — окно программы
python pc_cleaner.py --auto     — тихая автоочистка (для Планировщика), без окна
python pc_cleaner.py --selftest — импорт всех модулей, включая ssl; код выхода 0 или 1
python pc_cleaner.py --apply-removal job.json — выполнить задание удаления (запускается самим PC Cleaner с UAC)
"""

from __future__ import annotations

import os
import sys

if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))


def _null_stream():
    return open(os.devnull, "w", encoding="utf-8", errors="replace")  # noqa: SIM115


def ensure_stdio() -> None:
    """В windowed-сборке (pythonw / PyInstaller --noconsole) stdout и stderr равны None.

    Тогда sys.stderr.write и обработчики logging падают с
    «'NoneType' object has no attribute 'write'». Подставляем поток в никуда.
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None or not hasattr(stream, "write"):
            setattr(sys, name, _null_stream())


ensure_stdio()


def safe_write(stream, text: str) -> None:
    if stream is None or not hasattr(stream, "write"):
        return
    try:
        stream.write(text)
        flush = getattr(stream, "flush", None)
        if flush:
            flush()
    except OSError:
        pass


def selftest_log_path() -> str:
    return os.path.join(
        os.environ.get("TEMP") or os.environ.get("TMP") or os.environ.get("TMPDIR") or "/tmp",
        "pccleaner-selftest.log",
    )


def _attach_parent_console() -> None:
    """Если --selftest запущен из cmd, показать вывод в той же консоли (у noconsole-exe её нет)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        if ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
            out = open("CONOUT$", "w", encoding="utf-8", errors="replace")  # noqa: SIM115
            sys.stdout = out
            sys.stderr = out
    except OSError:
        pass


SELFTEST_MODULES = (
    "ssl",
    "_ssl",
    "driver_net",
    "drivers",
    "winapi",
    "cleaner_core",
    "history",
    "programs",
    "removal",
    "deep",
    "discovery",
    "settings",
    "startup",
    "advisor",
    "app_caches",
    "auto_clean",
    "categories",
    "disk_analyzer",
    "duplicates",
    "fsutil",
    "memory",
    "ollama_client",
    "scheduler",
    "treemap",
    "fullcheck",
    "services",
    "sysopt",
    "win10_opt",
    "updater",
    "version",
    "ui.app",
    "ui.page_win10_opt",
    "hw_info",
    "app_installer",
    "ui.page_hw_info",
    "ui.page_power",
    "ui.page_app_installer",
    "security_scanner",
    "boot_analyzer",
    "ui.page_security",
    "ui.page_boot",
)


def run_selftest() -> int:
    import importlib
    import traceback

    _attach_parent_console()
    lines: list[str] = []
    ok = True
    for name in SELFTEST_MODULES:
        try:
            importlib.import_module(name)
            lines.append(f"OK  {name}")
        except Exception as exc:
            ok = False
            lines.append(f"FAIL {name}: {type(exc).__name__}: {exc}")
            lines.append(traceback.format_exc())
    if ok:
        try:
            ssl = importlib.import_module("ssl")
            ssl.create_default_context()
            lines.append("OK  ssl.create_default_context")
        except Exception as exc:
            ok = False
            lines.append(f"FAIL ssl.create_default_context: {type(exc).__name__}: {exc}")
    text = ("PASS\n" if ok else "FAIL\n") + "\n".join(lines) + "\n"
    path = selftest_log_path()
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError as exc:
        lines.append(f"(не удалось записать {path}: {exc})")
        text = ("PASS\n" if ok else "FAIL\n") + "\n".join(lines) + "\n"
    safe_write(sys.stdout, text)
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    ensure_stdio()
    if "--selftest" in argv:
        return run_selftest()
    if "--apply-removal" in argv:  # задание удаления программы/остатков с правами администратора (UAC)
        i = argv.index("--apply-removal")
        if i + 1 >= len(argv):
            return 2
        from removal import main_apply

        return main_apply(argv[i + 1])
    if "--auto" in argv:
        from auto_clean import run_auto

        return run_auto()

    import winapi

    winapi.enable_dpi_awareness()
    winapi.set_app_user_model_id()
    try:
        from ui.app import App
    except ImportError as exc:  # на Python без tkinter окна нет
        safe_write(
            sys.stderr,
            f"Не удалось открыть окно: {exc}. Нужен Python с tkinter (стандартная установка с python.org).\n",
        )
        return 1

    app = App()
    if "--page" in argv:
        idx = argv.index("--page")
        if idx + 1 < len(argv):
            target_page = argv[idx + 1]
            app.after(150, lambda p=target_page: app.show_page(p))
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
