"""Всё, что зависит от Windows (ctypes, реестр, процессы, UAC, корзина, уведомления).

Модуль безопасно импортируется на Linux/macOS: обращения к ``ctypes.windll`` и
``winreg`` происходят только внутри функций и только если ``sys.platform == "win32"``.
Сетевых вызовов здесь нет.
"""

from __future__ import annotations

import contextlib
import ctypes
import ntpath
import os
import re
import string
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"

SHERB_NOCONFIRMATION = 0x1
SHERB_NOPROGRESSUI = 0x2
SHERB_NOSOUND = 0x4

FO_DELETE = 0x3
FOF_SILENT = 0x4
FOF_NOCONFIRMATION = 0x10
FOF_ALLOWUNDO = 0x40
FOF_NOERRORUI = 0x400
FOF_WANTNUKEWARNING = 0x4000

CREATE_NO_WINDOW = 0x08000000

FOLDERID = {
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_string(cls, s: str) -> _GUID:
        u = uuid.UUID(s)
        g = cls()
        g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
        for i, b in enumerate(u.bytes[8:]):
            g.Data4[i] = b
        return g


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("hWnd", ctypes.c_void_p),
        ("uID", ctypes.c_uint),
        ("uFlags", ctypes.c_uint),
        ("uCallbackMessage", ctypes.c_uint),
        ("hIcon", ctypes.c_void_p),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", ctypes.c_ulong),
        ("dwStateMask", ctypes.c_ulong),
        ("szInfo", ctypes.c_wchar * 256),
        ("uTimeout", ctypes.c_uint),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", ctypes.c_ulong),
        ("guidItem", _GUID),
        ("hBalloonIcon", ctypes.c_void_p),
    ]


class NullPlatform:
    """Заглушка для не-Windows систем и тестов: ничего не умеет и ничего не ломает."""

    def is_admin(self) -> bool:
        return False

    def running_processes(self) -> set[str] | None:
        return set()

    def recycle_query(self) -> tuple[int, int] | None:
        return None

    def recycle_empty(self) -> bool:
        return False

    def recycle_files(self, paths: list[str]) -> dict[str, str | None]:
        """Отправить файлы в корзину. Возвращает {путь: None — успех | текст ошибки}."""
        return {p: "корзина недоступна на этой системе" for p in paths}

    def memory_info(self) -> MemorySnapshot | None:
        return None

    def list_processes_memory(self) -> list[ProcessMem]:
        return []

    def foreground_pid(self) -> int | None:
        return None

    def empty_working_sets(self, pids: list[int]) -> dict[int, str | None]:
        """Сжать рабочие наборы. {pid: None — успех | 'denied' | текст ошибки}."""
        return {p: "недоступно на этой системе" for p in pids}

    def purge_standby_list(self) -> str | None:
        """Очистить standby list. None — успех, иначе текст ошибки."""
        return "очистка кэша ожидания доступна только в Windows и только от администратора"


class WindowsPlatform(NullPlatform):
    """Реальная реализация поверх Win32 API."""

    def is_admin(self) -> bool:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:
            return False

    def running_processes(self) -> set[str] | None:
        """Имена запущенных процессов в нижнем регистре или None, если узнать не удалось."""
        try:
            out = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                encoding="cp866",
                errors="replace",
                timeout=20,
                creationflags=CREATE_NO_WINDOW,
                check=False,
            ).stdout
        except Exception:
            return None
        names: set[str] = set()
        for line in out.splitlines():
            line = line.strip()
            if line.startswith('"'):
                names.add(line.split('","')[0].strip('"').lower())
        return names or None

    def recycle_query(self) -> tuple[int, int] | None:
        try:
            info = _SHQUERYRBINFO()
            info.cbSize = ctypes.sizeof(_SHQUERYRBINFO)
            res = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))  # type: ignore[attr-defined]
            if res != 0:
                return None
            return int(info.i64Size), int(info.i64NumItems)
        except Exception:
            return None

    def recycle_empty(self) -> bool:
        try:
            flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
            res = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)  # type: ignore[attr-defined]
            return res == 0
        except Exception:
            return False

    def recycle_files(self, paths: list[str]) -> dict[str, str | None]:
        """По одному файлу через SHFileOperationW с FOF_ALLOWUNDO — только в корзину.

        FOF_WANTNUKEWARNING: если корзина для диска отключена/переполнена, Windows
        спросит, а не удалит молча навсегда.
        """
        out: dict[str, str | None] = {}
        for p in paths:
            try:
                op = _SHFILEOPSTRUCTW()
                op.wFunc = FO_DELETE
                op.pFrom = os.path.abspath(p) + "\0"  # ctypes добавит второй \0
                op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING
                res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))  # type: ignore[attr-defined]
                if res != 0 or op.fAnyOperationsAborted:
                    out[p] = shfileop_reason(res, bool(op.fAnyOperationsAborted))
                elif os.path.exists(p):
                    out[p] = "файл остался на месте (занят?)"
                else:
                    out[p] = None
            except Exception as exc:
                out[p] = f"ошибка: {exc}"
        return out

    def memory_info(self) -> MemorySnapshot | None:
        return _memory_info()

    def list_processes_memory(self) -> list[ProcessMem]:
        return _list_processes_memory()

    def foreground_pid(self) -> int | None:
        return _foreground_pid()

    def empty_working_sets(self, pids: list[int]) -> dict[int, str | None]:
        return _empty_working_sets(pids)

    def purge_standby_list(self) -> str | None:
        return _purge_standby_list()


def shfileop_reason(code: int, aborted: bool = False) -> str:
    """Понятная причина по коду SHFileOperationW (коды DE_* и обычные Win32)."""
    if aborted and code == 0:
        return "операция прервана (Windows отказалась перемещать в Корзину)"
    if code in (5, 0x78):
        return "нет прав — нужен запуск от администратора"
    if code in (32, 33):
        return "занято другой программой — закройте её и повторите"
    if code in (2, 3, 0x7C):
        return "уже удалено или путь не найден"
    if code == 0x79:
        return "слишком длинный путь"
    return f"не удалось переместить в Корзину (код {code})"


def default_platform() -> NullPlatform:
    return WindowsPlatform() if IS_WINDOWS else NullPlatform()


# --------------------------------------------------------------------------- #
# Папки, реестр, диски
# --------------------------------------------------------------------------- #
def known_folder(name: str) -> str | None:
    """Путь к «Загрузкам», «Изображениям», «Видео» с учётом переноса папок (в т.ч. в OneDrive)."""
    if not IS_WINDOWS or name not in FOLDERID:
        return None
    try:
        guid = _GUID.from_string(FOLDERID[name])
        ptr = ctypes.c_wchar_p()
        res = ctypes.windll.shell32.SHGetKnownFolderPath(  # type: ignore[attr-defined]
            ctypes.byref(guid), 0, None, ctypes.byref(ptr)
        )
        if res != 0:
            return None
        value = ptr.value
        ctypes.windll.ole32.CoTaskMemFree(ptr)  # type: ignore[attr-defined]
        return value
    except Exception:
        return None


def reg_read_str(hive: str, key: str, name: str) -> str | None:
    """Прочитать строку из реестра (только чтение). hive: 'HKCU' | 'HKLM'."""
    if not IS_WINDOWS:
        return None
    try:
        import winreg

        root = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
        with winreg.OpenKey(root, key) as k:
            value, _t = winreg.QueryValueEx(k, name)
            return str(value) if value else None
    except OSError:
        return None


def list_drives() -> list[str]:
    if not IS_WINDOWS:
        return [os.sep]
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()  # type: ignore[attr-defined]
    except Exception:
        return ["C:\\"]
    return [f"{c}:\\" for i, c in enumerate(string.ascii_uppercase) if mask >> i & 1]


def local_drives() -> list[str]:
    """Только локальные несъёмные диски (DRIVE_FIXED) — для поиска программ и остатков."""
    if not IS_WINDOWS:
        return []
    out = []
    for d in list_drives():
        try:
            if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(d)) == 3:  # type: ignore[attr-defined]
                out.append(d)
        except Exception:
            continue
    return out


# --------------------------------------------------------------------------- #
# Интерфейс и система
# --------------------------------------------------------------------------- #
def enable_dpi_awareness() -> None:
    """Чёткий (не размытый) интерфейс на экранах с масштабом 125/150%. Вызывать до создания окна Tk."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]  # system DPI aware
    except Exception:
        with contextlib.suppress(Exception):
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]


# --- оформление окна (Windows 10 1809+ / Windows 11); на других системах и при ошибках — тихо ничего ---
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMSBT_MAINWINDOW = 2  # Mica
DWMWCP_ROUND = 2


def toplevel_hwnd(winfo_id: int) -> int:
    """HWND верхнего окна по winfo_id() внутреннего виджета Tk (у Tk это дочернее окно, рамкой владеет родитель)."""
    if not IS_WINDOWS:
        return 0
    try:
        parent = ctypes.windll.user32.GetParent(winfo_id)  # type: ignore[attr-defined]
        return int(parent or winfo_id)
    except Exception:
        return 0


def _dwm_set(hwnd: int, attr: int, value: int) -> bool:
    try:
        val = ctypes.c_int(value)
        res = ctypes.windll.dwmapi.DwmSetWindowAttribute(  # type: ignore[attr-defined]
            ctypes.c_void_p(hwnd), ctypes.c_uint(attr), ctypes.byref(val), ctypes.sizeof(val)
        )
        return res == 0
    except Exception:
        return False


def _colorref(rgb: tuple[int, int, int]) -> int:
    r, g, b = rgb
    return r | (g << 8) | (b << 16)


def apply_window_style(
    hwnd: int, dark: bool, caption_rgb: tuple[int, int, int] | None = None, mica: bool = False
) -> dict[str, bool]:
    """Тёмный/светлый заголовок окна, цвет заголовка под тему, скруглённые углы, по желанию Mica.

    Возвращает, что получилось применить (для диагностики). Без Windows или с hwnd=0 — пустой словарь.
    """
    done: dict[str, bool] = {}
    if not IS_WINDOWS or not hwnd:
        return done
    flag = 1 if dark else 0
    done["dark"] = _dwm_set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, flag) or _dwm_set(
        hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, flag
    )
    done["corners"] = _dwm_set(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
    if caption_rgb is not None:
        done["caption"] = _dwm_set(hwnd, DWMWA_CAPTION_COLOR, _colorref(caption_rgb))
        done["border"] = _dwm_set(hwnd, DWMWA_BORDER_COLOR, _colorref(caption_rgb))
        done["text"] = _dwm_set(hwnd, DWMWA_TEXT_COLOR, _colorref((242, 244, 247) if dark else (28, 32, 40)))
    if mica:
        done["mica"] = _dwm_set(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_MAINWINDOW)
    refresh_window_frame(hwnd)
    return done


def refresh_window_frame(hwnd: int) -> None:
    """Заставить Windows перерисовать рамку/заголовок после смены атрибутов (иначе тема меняется лишь после ресайза)."""
    if not IS_WINDOWS or not hwnd:
        return
    with contextlib.suppress(Exception):
        flags = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE | NOMOVE | NOZORDER | FRAMECHANGED
        ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, flags)  # type: ignore[attr-defined]


def set_app_user_model_id(app_id: str = "Den4ik2442.PCCleaner") -> None:
    """Чтобы своя иконка была в панели задач, а не иконка Python."""
    if IS_WINDOWS:
        with contextlib.suppress(Exception):
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)  # type: ignore[attr-defined]


def relaunch_as_admin(extra_args: list[str] | None = None) -> bool:
    """Запустить эту же программу заново с запросом UAC. True — запрос принят пользователем."""
    if not IS_WINDOWS:
        return False
    try:
        exe, args = self_command(gui=True)
        params = subprocess.list2cmdline(args + (extra_args or []))
        res = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)  # type: ignore[attr-defined]
        return int(res) > 32
    except Exception:
        return False


def self_command(gui: bool = True) -> tuple[str, list[str]]:
    """(исполняемый файл, аргументы) для повторного запуска этой программы.

    * собранный exe (PyInstaller) — сам exe;
    * скрипт — pythonw.exe (без окна консоли) + путь к pc_cleaner.py.
    """
    return build_self_command(
        frozen=bool(getattr(sys, "frozen", False)),
        executable=sys.executable,
        script=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pc_cleaner.py"),
        prefer_windowless=gui,
    )


def build_self_command(
    frozen: bool, executable: str, script: str, prefer_windowless: bool = True, exists=os.path.exists
) -> tuple[str, list[str]]:
    if frozen:
        return executable, []
    exe = executable
    base = ntpath.basename(exe).lower()
    if prefer_windowless and base == "python.exe":
        pyw = ntpath.join(ntpath.dirname(exe), "pythonw.exe")
        if exists(pyw):
            exe = pyw
    return exe, [script]


def reveal_in_explorer(path: str) -> bool:
    """Показать файл/папку в Проводнике (только показать, ничего не удаляется)."""
    if not IS_WINDOWS or not os.path.isabs(path) or not os.path.exists(path):
        return False
    target = os.path.normpath(path)
    try:
        if os.path.isdir(target):
            os.startfile(target)  # type: ignore[attr-defined]  # папку просто открываем
        else:
            # Путь обязан быть в кавычках внутри самого аргумента: /select,"C:\a b\c.txt".
            # Если передать список, Python заключит в кавычки весь аргумент, Проводник его не поймёт
            # и откроет «Документы» (так было при путях с пробелами, например Program Files).
            subprocess.Popen(f'explorer /select,"{target}"', creationflags=CREATE_NO_WINDOW)
        return True
    except Exception:
        return False


def run_hidden(args: list[str], timeout: int = 30) -> tuple[int, str]:
    """Запустить системную утилиту без окна. Возвращает (код, вывод)."""
    try:
        cp = subprocess.run(
            args,
            capture_output=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW if IS_WINDOWS else 0,
            check=False,
        )
        raw = cp.stdout + cp.stderr
        for enc in ("utf-8", "cp866", "cp1251"):
            try:
                return cp.returncode, raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return cp.returncode, raw.decode("utf-8", "replace")
    except Exception as exc:
        return -1, str(exc)


def notify(title: str, text: str, seconds: float = 8.0) -> bool:
    """Всплывающее уведомление Windows через Shell_NotifyIconW (на 10/11 показывается как toast).

    Без сторонних библиотек и без PowerShell. False — показать не удалось.
    """
    if not IS_WINDOWS:
        return False
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.LoadIconW.restype = ctypes.c_void_p
        hwnd = user32.CreateWindowExW(0, "STATIC", "PCCleanerNotify", 0, 0, 0, 0, 0, None, None, None, None)
        if not hwnd:
            return False
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = 0x2 | 0x4 | 0x10  # NIF_ICON | NIF_TIP | NIF_INFO
        nid.hIcon = user32.LoadIconW(None, ctypes.c_void_p(32516))  # IDI_INFORMATION
        nid.szTip = title[:127]
        nid.szInfo = text[:255]
        nid.szInfoTitle = title[:63]
        nid.dwInfoFlags = 0x1  # NIIF_INFO
        if not shell32.Shell_NotifyIconW(0, ctypes.byref(nid)):  # NIM_ADD
            user32.DestroyWindow(ctypes.c_void_p(hwnd))
            return False
        time.sleep(seconds)
        shell32.Shell_NotifyIconW(2, ctypes.byref(nid))  # NIM_DELETE
        user32.DestroyWindow(ctypes.c_void_p(hwnd))
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Память (ОЗУ): состояние, процессы, сжатие рабочих наборов, standby list
# --------------------------------------------------------------------------- #
# Константы и структуры — часть публичного контракта модуля, их можно
# импортировать на любой ОС. Вызовы windll только при IS_WINDOWS.


@dataclass(frozen=True)
class MemorySnapshot:
    """Снимок физической и виртуальной памяти.

    * ``used`` + ``avail`` = ``total`` (как «занято»/«доступно» в Диспетчере задач).
    * ``free`` — действительно пустые страницы (zero + free), если известен standby.
    * ``standby`` — кэш ожидания; ``None``, если NtQuerySystemInformation недоступна.
    """

    total: int
    avail: int
    used: int
    load_pct: int
    free: int | None = None
    standby: int | None = None
    commit: int | None = None
    commit_limit: int | None = None
    page_size: int = 4096


@dataclass(frozen=True)
class ProcessMem:
    pid: int
    name: str
    working_set: int


SystemMemoryListInformation = 80
MemoryPurgeStandbyList = 4

_PROCESS_QUERY_INFORMATION = 0x0400
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_VM_READ = 0x0010
_TH32CS_SNAPPROCESS = 0x00000002
_ERROR_ACCESS_DENIED = 5
_TOKEN_ADJUST_PRIVILEGES = 0x0020
_TOKEN_QUERY = 0x0008
_SE_PRIVILEGE_ENABLED = 0x00000002
_INVALID_HANDLE = ctypes.c_void_p(-1).value


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", ctypes.c_ulong),
        ("ProcessCount", ctypes.c_ulong),
        ("ThreadCount", ctypes.c_ulong),
    ]


class _SYSTEM_MEMORY_LIST_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("ZeroPageCount", ctypes.c_size_t),
        ("FreePageCount", ctypes.c_size_t),
        ("ModifiedPageCount", ctypes.c_size_t),
        ("ModifiedNoWritePageCount", ctypes.c_size_t),
        ("BadPageCount", ctypes.c_size_t),
        ("PageCountByPriority", ctypes.c_size_t * 8),
        ("RepurposedPagesByPriority", ctypes.c_size_t * 8),
        ("ModifiedPageCountPageFile", ctypes.c_size_t),
    ]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_ulong),
        ("cntUsage", ctypes.c_ulong),
        ("th32ProcessID", ctypes.c_ulong),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", ctypes.c_ulong),
        ("cntThreads", ctypes.c_ulong),
        ("th32ParentProcessID", ctypes.c_ulong),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_ulong),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_ulong), ("HighPart", ctypes.c_long)]


class _LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", _LUID), ("Attributes", ctypes.c_ulong)]


class _TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", ctypes.c_ulong), ("Privileges", _LUID_AND_ATTRIBUTES * 1)]


def _memory_info() -> MemorySnapshot | None:
    if not IS_WINDOWS:
        return None
    try:
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        msx = _MEMORYSTATUSEX()
        msx.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not k32.GlobalMemoryStatusEx(ctypes.byref(msx)):
            return None
        total, avail = int(msx.ullTotalPhys), int(msx.ullAvailPhys)
        used = max(0, total - avail)
        load = int(msx.dwMemoryLoad)
        page_size, commit, commit_limit = 4096, None, None
        try:
            pi = _PERFORMANCE_INFORMATION()
            pi.cb = ctypes.sizeof(_PERFORMANCE_INFORMATION)
            if ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):  # type: ignore[attr-defined]
                page_size = int(pi.PageSize) or 4096
                commit = int(pi.CommitTotal) * page_size
                commit_limit = int(pi.CommitLimit) * page_size
        except Exception:
            pass
        standby, free = _standby_and_free(page_size)
        return MemorySnapshot(
            total=total,
            avail=avail,
            used=used,
            load_pct=load,
            free=free,
            standby=standby,
            commit=commit,
            commit_limit=commit_limit,
            page_size=page_size,
        )
    except Exception:
        return None


def _standby_and_free(page_size: int) -> tuple[int | None, int | None]:
    """Кэш ожидания и реально свободные страницы. (None, None), если API недоступен."""
    if not IS_WINDOWS:
        return None, None
    try:
        ntdll = ctypes.windll.ntdll  # type: ignore[attr-defined]
        info = _SYSTEM_MEMORY_LIST_INFORMATION()
        ret = ctypes.c_ulong()
        ntdll.NtQuerySystemInformation.restype = ctypes.c_long
        status = ntdll.NtQuerySystemInformation(
            SystemMemoryListInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
            ctypes.byref(ret),
        )
        if status != 0:
            return None, None
        standby = sum(int(p) for p in info.PageCountByPriority) * page_size
        free = (int(info.ZeroPageCount) + int(info.FreePageCount)) * page_size
        return standby, free
    except Exception:
        return None, None


def _list_processes_memory() -> list[ProcessMem]:
    if not IS_WINDOWS:
        return []
    try:
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
        snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snap or snap == _INVALID_HANDLE:
            return []
        out: list[ProcessMem] = []
        try:
            pe = _PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            if not k32.Process32FirstW(snap, ctypes.byref(pe)):
                return []
            while True:
                pid = int(pe.th32ProcessID)
                name = pe.szExeFile or f"pid:{pid}"
                ws = _working_set_of(k32, psapi, pid)
                if ws is not None:
                    out.append(ProcessMem(pid=pid, name=name, working_set=ws))
                if not k32.Process32NextW(snap, ctypes.byref(pe)):
                    break
        finally:
            k32.CloseHandle(snap)
        out.sort(key=lambda p: p.working_set, reverse=True)
        return out
    except Exception:
        return []


def _working_set_of(k32, psapi, pid: int) -> int | None:
    if pid == 0:
        return 0
    access = _PROCESS_QUERY_LIMITED_INFORMATION
    h = k32.OpenProcess(access, False, pid)
    if not h:
        h = k32.OpenProcess(_PROCESS_QUERY_INFORMATION | _PROCESS_VM_READ, False, pid)
    if not h:
        return None
    try:
        pmc = _PROCESS_MEMORY_COUNTERS_EX()
        pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS_EX)
        if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
            return int(pmc.WorkingSetSize)
        return None
    finally:
        k32.CloseHandle(h)


def _foreground_pid() -> int | None:
    if not IS_WINDOWS:
        return None
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) or None
    except Exception:
        return None


def _empty_working_sets(pids: list[int]) -> dict[int, str | None]:
    if not IS_WINDOWS:
        return {p: "недоступно на этой системе" for p in pids}
    out: dict[int, str | None] = {}
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        k32.SetProcessWorkingSetSizeEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.c_ulong,
        ]
        k32.SetProcessWorkingSetSizeEx.restype = ctypes.c_int
        psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
        psapi.EmptyWorkingSet.restype = ctypes.c_int
    except Exception:
        return {p: "API сжатия памяти недоступен" for p in pids}

    minus_one = ctypes.c_size_t(-1).value
    access = _PROCESS_QUERY_INFORMATION | _PROCESS_SET_QUOTA
    for pid in pids:
        h = k32.OpenProcess(access, False, pid)
        if not h:
            err = ctypes.get_last_error()
            out[pid] = "denied" if err in (0, _ERROR_ACCESS_DENIED) else f"не удалось открыть (код {err})"
            if err == 0:
                # OpenProcess иногда не выставляет LastError; считаем отказ в доступе
                out[pid] = "denied"
            continue
        try:
            ok = bool(psapi.EmptyWorkingSet(h))
            if not ok:
                ok = bool(k32.SetProcessWorkingSetSizeEx(h, minus_one, minus_one, 0))
            if ok:
                out[pid] = None
            else:
                err = ctypes.get_last_error()
                out[pid] = "denied" if err in (0, _ERROR_ACCESS_DENIED) else f"не удалось сжать (код {err})"
        except Exception as exc:
            out[pid] = f"ошибка: {exc}"
        finally:
            k32.CloseHandle(h)
    return out


def _enable_privilege(name: str) -> str | None:
    """Включить привилегию текущего процесса. None — успех, иначе текст ошибки."""
    try:
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        token = ctypes.c_void_p()
        if not adv.OpenProcessToken(
            k32.GetCurrentProcess(), _TOKEN_ADJUST_PRIVILEGES | _TOKEN_QUERY, ctypes.byref(token)
        ):
            return f"не удалось открыть токен (код {ctypes.get_last_error()})"
        try:
            luid = _LUID()
            if not adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                return f"привилегия {name} не найдена (код {ctypes.get_last_error()})"
            tp = _TOKEN_PRIVILEGES()
            tp.PrivilegeCount = 1
            tp.Privileges[0].Luid = luid
            tp.Privileges[0].Attributes = _SE_PRIVILEGE_ENABLED
            if not adv.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None):
                return f"не удалось включить привилегию (код {ctypes.get_last_error()})"
            err = ctypes.get_last_error()
            if err == 1300:  # ERROR_NOT_ALL_ASSIGNED
                return "нет привилегии SeProfileSingleProcessPrivilege (нужны права администратора)"
            return None
        finally:
            k32.CloseHandle(token)
    except Exception as exc:
        return f"ошибка привилегии: {exc}"


def _purge_standby_list() -> str | None:
    if not IS_WINDOWS:
        return "очистка кэша ожидания доступна только в Windows"
    err = _enable_privilege("SeProfileSingleProcessPrivilege")
    if err:
        return err
    try:
        ntdll = ctypes.windll.ntdll  # type: ignore[attr-defined]
        cmd = ctypes.c_ulong(MemoryPurgeStandbyList)
        ntdll.NtSetSystemInformation.restype = ctypes.c_long
        status = ntdll.NtSetSystemInformation(SystemMemoryListInformation, ctypes.byref(cmd), ctypes.sizeof(cmd))
        if status == 0:
            return None
        if status in (0xC0000022, 0xC0000061):
            return "отказано в доступе: нужны права администратора"
        # NTSTATUS как беззнаковое 32-битное
        return f"NtSetSystemInformation вернул статус 0x{status & 0xFFFFFFFF:08X}"
    except Exception as exc:
        return f"ошибка: {exc}"


# --------------------------------------------------------------------------- #
# Программы: запуск деинсталлятора с ожиданием, иконки
# --------------------------------------------------------------------------- #
SEE_MASK_NOCLOSEPROCESS = 0x40
SEE_MASK_NOASYNC = 0x100
SEE_MASK_FLAG_NO_UI = 0x400
ERROR_CANCELLED = 1223
ERROR_ELEVATION_REQUIRED = 740


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("fMask", ctypes.c_ulong),
        ("hwnd", ctypes.c_void_p),
        ("lpVerb", ctypes.c_wchar_p),
        ("lpFile", ctypes.c_wchar_p),
        ("lpParameters", ctypes.c_wchar_p),
        ("lpDirectory", ctypes.c_wchar_p),
        ("nShow", ctypes.c_int),
        ("hInstApp", ctypes.c_void_p),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", ctypes.c_wchar_p),
        ("hkeyClass", ctypes.c_void_p),
        ("dwHotKey", ctypes.c_uint32),
        ("hIconOrMonitor", ctypes.c_void_p),
        ("hProcess", ctypes.c_void_p),
    ]


def shell_execute_wait(
    exe: str, params: str, verb: str = "open", cancel=None, timeout: float | None = None, show: int = 1
) -> tuple[int | None, str | None]:
    """Запустить программу через ShellExecuteExW и дождаться её завершения.

    verb "open" сам вызывает UAC, если в манифесте exe требуется администратор; "runas" —
    принудительно с правами администратора. Возвращает (код выхода, None) или (None, причина).
    Отмена (cancel.set()) только перестаёт ждать — сам процесс не убивается.
    """
    if not IS_WINDOWS:
        return None, "доступно только в Windows"
    try:
        sei = _SHELLEXECUTEINFOW()
        sei.cbSize = ctypes.sizeof(sei)
        sei.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
        sei.lpVerb = verb
        sei.lpFile = exe
        sei.lpParameters = params or None
        sei.nShow = show
        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
        if not shell32.ShellExecuteExW(ctypes.byref(sei)):
            err = ctypes.GetLastError()
            if err == ERROR_CANCELLED:
                return None, "запрос прав администратора (UAC) отклонён"
            if err == ERROR_ELEVATION_REQUIRED and verb != "runas":
                return shell_execute_wait(exe, params, "runas", cancel, timeout, show)
            return None, f"не удалось запустить (код {err})"
        if not sei.hProcess:
            return 0, None  # процесс завершился сразу или передан другому
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        start = time.monotonic()
        try:
            while True:
                if k32.WaitForSingleObject(sei.hProcess, 500) == 0:
                    code = ctypes.c_uint32()
                    k32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
                    return int(code.value), None
                if cancel is not None and cancel.is_set():
                    return None, "ожидание отменено (запущенный процесс может продолжать работу)"
                if timeout and time.monotonic() - start > timeout:
                    return None, "процесс не завершился за отведённое время"
        finally:
            k32.CloseHandle(sei.hProcess)
    except Exception as exc:
        return None, f"ошибка запуска: {exc}"


def png_from_rgba(w: int, h: int, rgba: bytes) -> bytes:
    import struct
    import zlib

    raw = b"".join(b"\x00" + rgba[y * w * 4 : (y + 1) * w * 4] for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def bgra_to_rgba(buf: bytes, mask: bytes | None = None) -> bytes:
    """BGRA (GetDIBits) → RGBA. Если альфа-канал пуст — прозрачность по маске (белое = фон)."""
    out = bytearray(buf)
    out[0::4], out[2::4] = buf[2::4], buf[0::4]
    if not any(buf[3::4]):
        if mask is not None:
            out[3::4] = bytes(0 if m else 255 for m in mask[0::4])
        else:
            out[3::4] = b"\xff" * (len(buf) // 4)
    return bytes(out)


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", ctypes.c_int),
        ("xHotspot", ctypes.c_uint32),
        ("yHotspot", ctypes.c_uint32),
        ("hbmMask", ctypes.c_void_p),
        ("hbmColor", ctypes.c_void_p),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


def extract_icon_png(path: str, index: int = 0, size: int = 32) -> bytes | None:
    """Иконка из exe/dll/ico как PNG (только чтение файла). None — не получилось."""
    if not IS_WINDOWS or not path or not os.path.isfile(path):
        return None
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        gdi32 = ctypes.windll.gdi32  # type: ignore[attr-defined]
        user32.PrivateExtractIconsW.argtypes = [
            ctypes.c_wchar_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32, ctypes.c_uint32,
        ]  # fmt: skip
        user32.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ICONINFO)]
        user32.DestroyIcon.argtypes = [ctypes.c_void_p]
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.GetDIBits.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
        ]  # fmt: skip
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        hicon = ctypes.c_void_p()
        icon_id = ctypes.c_uint32()
        n = user32.PrivateExtractIconsW(path, index, size, size, ctypes.byref(hicon), ctypes.byref(icon_id), 1, 0)
        if n < 1 or not hicon.value or n == 0xFFFFFFFF:
            return None
        info = _ICONINFO()
        try:
            if not user32.GetIconInfo(hicon, ctypes.byref(info)) or not info.hbmColor:
                return None
            hdc = user32.GetDC(None)
            try:

                def bits(hbm) -> bytes | None:
                    bmi = _BITMAPINFOHEADER()
                    bmi.biSize = ctypes.sizeof(bmi)
                    bmi.biWidth, bmi.biHeight = size, -size
                    bmi.biPlanes, bmi.biBitCount = 1, 32
                    buf = (ctypes.c_ubyte * (size * size * 4 + 64))()  # запас под палитру
                    if gdi32.GetDIBits(hdc, hbm, 0, size, buf, ctypes.byref(bmi), 0) != size:
                        return None
                    return bytes(buf[: size * size * 4])

                color = bits(info.hbmColor)
                mask = bits(info.hbmMask) if info.hbmMask else None
            finally:
                user32.ReleaseDC(None, hdc)
            if color is None:
                return None
            return png_from_rgba(size, size, bgra_to_rgba(color, mask))
        finally:
            if info.hbmColor:
                gdi32.DeleteObject(info.hbmColor)
            if info.hbmMask:
                gdi32.DeleteObject(info.hbmMask)
            user32.DestroyIcon(hicon)
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Драйверы: подпись файла, свойства устройства, системные окна
# --------------------------------------------------------------------------- #
TRUST_E_NOSIGNATURE = 0x800B0100
TRUST_ERRORS = {
    0x800B0100: "файл не подписан",
    0x800B0101: "срок действия сертификата истёк",
    0x800B010C: "сертификат отозван",
    0x80096010: "подпись повреждена (файл изменён после подписи)",
    0x800B0109: "сертификат выдан недоверенным центром",
    0x800B0111: "издатель явно запрещён",
    0x800B0003: "формат файла не поддерживает цифровую подпись",
}


def verify_authenticode(path: str) -> tuple[bool, str]:
    """WinVerifyTrust (WINTRUST_ACTION_GENERIC_VERIFY_V2) без интерфейса. (True, "") — подпись действительна."""
    if not IS_WINDOWS:
        return False, "проверка подписи доступна только в Windows"
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class WINTRUST_FILE_INFO(ctypes.Structure):
        _fields_ = [
            ("cbStruct", wintypes.DWORD),
            ("pcwszFilePath", wintypes.LPCWSTR),
            ("hFile", wintypes.HANDLE),
            ("pgKnownSubject", ctypes.c_void_p),
        ]

    class WINTRUST_DATA(ctypes.Structure):
        _fields_ = [
            ("cbStruct", wintypes.DWORD),
            ("pPolicyCallbackData", ctypes.c_void_p),
            ("pSIPClientData", ctypes.c_void_p),
            ("dwUIChoice", wintypes.DWORD),
            ("fdwRevocationChecks", wintypes.DWORD),
            ("dwUnionChoice", wintypes.DWORD),
            ("pFile", ctypes.POINTER(WINTRUST_FILE_INFO)),
            ("dwStateAction", wintypes.DWORD),
            ("hWVTStateData", wintypes.HANDLE),
            ("pwszURLReference", wintypes.LPCWSTR),
            ("dwProvFlags", wintypes.DWORD),
            ("dwUIContext", wintypes.DWORD),
            ("pSignatureSettings", ctypes.c_void_p),
        ]

    action = GUID(0x00AAC56B, 0xCD44, 0x11D0, (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE))
    fi = WINTRUST_FILE_INFO(ctypes.sizeof(WINTRUST_FILE_INFO), path, None, None)
    wd = WINTRUST_DATA()
    wd.cbStruct = ctypes.sizeof(WINTRUST_DATA)
    wd.dwUIChoice = 2  # WTD_UI_NONE
    wd.fdwRevocationChecks = 0  # WTD_REVOKE_NONE (отзыв проверяет Windows при запуске)
    wd.dwUnionChoice = 1  # WTD_CHOICE_FILE
    wd.pFile = ctypes.pointer(fi)
    wd.dwStateAction = 1  # WTD_STATEACTION_VERIFY
    try:
        wt = ctypes.windll.wintrust  # type: ignore[attr-defined]
        wt.WinVerifyTrust.argtypes = [wintypes.HWND, ctypes.POINTER(GUID), ctypes.POINTER(WINTRUST_DATA)]
        wt.WinVerifyTrust.restype = ctypes.c_long
        res = wt.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(wd))
        wd.dwStateAction = 2  # WTD_STATEACTION_CLOSE
        wt.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(wd))
    except Exception as exc:
        return False, f"WinVerifyTrust: {exc}"
    code = res & 0xFFFFFFFF
    if code == 0:
        return True, ""
    return False, TRUST_ERRORS.get(code, f"код 0x{code:08X}")


DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_&\\.{}#\-]+$")


def open_device_properties(device_id: str) -> bool:
    """Открыть свойства устройства (вкладка «Драйвер» с кнопкой «Откатить»). Ничего не меняет."""
    if not IS_WINDOWS:
        return False
    sysdir = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32")
    try:
        if device_id and DEVICE_ID_RE.match(device_id):
            subprocess.Popen(
                [os.path.join(sysdir, "rundll32.exe"), "devmgr.dll,DeviceProperties_RunDLL", "/DeviceID", device_id]
            )
        else:
            subprocess.Popen([os.path.join(sysdir, "mmc.exe"), "devmgmt.msc"])
        return True
    except Exception:
        return False


SYSTEM_TOOLS = {
    "devmgmt": ["mmc.exe", "devmgmt.msc"],
    "rstrui": ["rstrui.exe"],
    "protection": ["SystemPropertiesProtection.exe"],
}


def open_system_tool(name: str) -> bool:
    """Открыть окно Windows: диспетчер устройств, восстановление системы, настройки защиты системы."""
    if not IS_WINDOWS or name not in SYSTEM_TOOLS:
        return False
    sysdir = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32")
    args = SYSTEM_TOOLS[name]
    try:
        subprocess.Popen([os.path.join(sysdir, args[0]), *args[1:]])
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Программы: сведения из exe, процессы по папке (только для страницы «Программы»)
# --------------------------------------------------------------------------- #
VERSION_FIELDS = ("CompanyName", "ProductName", "FileDescription", "FileVersion", "ProductVersion")


def exe_version_info(path: str) -> dict[str, str]:
    """Строки VERSIONINFO из exe/dll (издатель, продукт, версия). Только чтение файла; {} — нет данных."""
    if not IS_WINDOWS or not path or not os.path.isfile(path):
        return {}
    try:
        ver = ctypes.windll.version  # type: ignore[attr-defined]
        ver.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        ver.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        ver.VerQueryValueW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_uint32),
        ]
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size or size > 4 * 1024 * 1024:
            return {}
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return {}
        ptr, ln = ctypes.c_void_p(), ctypes.c_uint32()
        langs: list[str] = []
        if ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(ln)) and ln.value >= 4:
            arr = (ctypes.c_uint16 * (ln.value // 2)).from_address(ptr.value)
            langs = [f"{arr[i]:04x}{arr[i + 1]:04x}" for i in range(0, len(arr) - 1, 2)]
        langs += ["040904b0", "040904e4", "041904b0", "000004b0"]
        out: dict[str, str] = {}
        for lang in dict.fromkeys(langs):
            for field in VERSION_FIELDS:
                if field in out:
                    continue
                q = f"\\StringFileInfo\\{lang}\\{field}"
                if ver.VerQueryValueW(buf, q, ctypes.byref(ptr), ctypes.byref(ln)) and ln.value > 1 and ptr.value:
                    s = ctypes.wstring_at(ptr.value, ln.value).split("\x00", 1)[0].strip()
                    if s:
                        out[field] = s[:200]
        return out
    except Exception:
        return {}


@dataclass
class ProcessPath:
    pid: int
    name: str
    path: str


_PROCESS_TERMINATE = 0x0001


def list_process_paths() -> list[ProcessPath]:
    """PID, имя и полный путь exe всех процессов, к которым есть доступ на чтение."""
    if not IS_WINDOWS:
        return []
    out: list[ProcessPath] = []
    try:
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snap or snap == _INVALID_HANDLE:
            return []
        try:
            pe = _PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = k32.Process32FirstW(snap, ctypes.byref(pe))
            while ok:
                pid = int(pe.th32ProcessID)
                path = ""
                h = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if h:
                    try:
                        buf = ctypes.create_unicode_buffer(1024)
                        n = ctypes.c_uint32(1024)
                        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                            path = buf.value
                    finally:
                        k32.CloseHandle(h)
                if path:
                    out.append(ProcessPath(pid, pe.szExeFile or os.path.basename(path), path))
                ok = k32.Process32NextW(snap, ctypes.byref(pe))
        finally:
            k32.CloseHandle(snap)
    except Exception:
        return out
    return out


def terminate_process(pid: int) -> str | None:
    """Завершить процесс (TerminateProcess). None — успех, иначе причина."""
    if not IS_WINDOWS:
        return "доступно только в Windows"
    if pid in (0, 4, os.getpid()):
        return "этот процесс завершать нельзя"
    try:
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        h = k32.OpenProcess(_PROCESS_TERMINATE, False, int(pid))
        if not h:
            return f"нет доступа к процессу (код {ctypes.GetLastError()})"
        try:
            if not k32.TerminateProcess(h, 1):
                return f"не удалось завершить (код {ctypes.GetLastError()})"
        finally:
            k32.CloseHandle(h)
        return None
    except Exception as exc:
        return f"ошибка: {exc}"
