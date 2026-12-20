"""Установленные программы: список, штатное удаление, поиск и удаление остатков.

С версии 2.5 (по просьбе владельца ПК) удалить можно любую программу:
* критичные (компоненты Windows, драйверы, Edge, среды выполнения VC++/.NET) — после одного
  подтверждения с красным предупреждением и автоматической точки восстановления;
* абсолютный запрет остался только для самого PC Cleaner (и для системных путей — см. removal.py);
* штатный деинсталлятор (UninstallString / msiexec /X{GUID}); команды через cmd/PowerShell —
  только после показа команды и подтверждения;
* остатки ищутся по всему компьютеру (deep.py), папки уходят в Корзину, разделы реестра —
  сначала экспорт в .reg; неточные совпадения по умолчанию не отмечены.

Модуль импортируется на любой ОС: winreg и Windows-вызовы — только внутри функций.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import json
import ntpath
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from fsutil import Cancelled, check_cancel, is_cloud_only, is_link_like, is_within, norm, path_is_link_like

HKLM = "HKLM"
HKCU = "HKCU"
HKU = "HKU"
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
UNINSTALL_WOW = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
SOURCES: tuple[tuple[str, str, str], ...] = (
    (HKLM, UNINSTALL, "64-бит"),
    (HKLM, UNINSTALL_WOW, "32-бит"),
    (HKCU, UNINSTALL, "пользователь"),
    (HKCU, UNINSTALL_WOW, "пользователь"),
)

Runner = Callable[[list[str], int], tuple[int, str]]


# --------------------------------------------------------------------------- #
# Реестр (только чтение; удаление ключей — через reg.exe после экспорта)
# --------------------------------------------------------------------------- #
class ProgRegistry(Protocol):
    def subkeys(self, hive: str, key: str) -> list[str]: ...
    def values(self, hive: str, key: str) -> dict[str, object]: ...
    def exists(self, hive: str, key: str) -> bool: ...


class FakeProgRegistry:
    """Реестр в памяти: {(hive, путь_ключа): {имя: значение}}. Подключи выводятся из путей."""

    def __init__(self, data: dict[tuple[str, str], dict[str, object]] | None = None):
        self.data: dict[tuple[str, str], dict[str, object]] = {}
        self.names: dict[tuple[str, str], str] = {}
        for (h, k), v in (data or {}).items():
            self.add(h, k, v)

    def add(self, hive: str, key: str, values: dict[str, object] | None = None) -> None:
        parts = key.split("\\")
        for i in range(1, len(parts) + 1):
            sub = "\\".join(parts[:i])
            self.names.setdefault((hive, sub.lower()), sub)
            self.data.setdefault((hive, sub.lower()), {})
        self.data[(hive, key.lower())].update(values or {})

    def remove(self, hive: str, key: str) -> None:
        low = key.lower()
        for h, k in list(self.data):
            if h == hive and (k == low or k.startswith(low + "\\")):
                del self.data[(h, k)]
                self.names.pop((h, k), None)

    def subkeys(self, hive: str, key: str) -> list[str]:
        pre = key.lower() + "\\" if key else ""
        out = []
        for h, k in self.data:
            if h == hive and k.startswith(pre) and k != pre and "\\" not in k[len(pre) :]:
                out.append(self.names[(h, k)].split("\\")[-1])
        return out

    def values(self, hive: str, key: str) -> dict[str, object]:
        return dict(self.data.get((hive, key.lower()), {}))

    def exists(self, hive: str, key: str) -> bool:
        return (hive, key.lower()) in self.data


class WinProgRegistry:
    """Настоящий реестр; пути с WOW6432Node открываются буквально (KEY_WOW64_64KEY)."""

    def __init__(self) -> None:
        import winreg

        self.w = winreg
        self.roots = {HKCU: winreg.HKEY_CURRENT_USER, HKLM: winreg.HKEY_LOCAL_MACHINE, HKU: winreg.HKEY_USERS}

    def _open(self, hive: str, key: str):
        w = self.w
        return w.OpenKey(self.roots[hive], key, 0, w.KEY_READ | w.KEY_WOW64_64KEY)

    def subkeys(self, hive: str, key: str) -> list[str]:
        out: list[str] = []
        try:
            with self._open(hive, key) as k:
                i = 0
                while True:
                    try:
                        out.append(self.w.EnumKey(k, i))
                    except OSError:
                        break
                    i += 1
        except OSError:
            pass
        return out

    def values(self, hive: str, key: str) -> dict[str, object]:
        out: dict[str, object] = {}
        try:
            with self._open(hive, key) as k:
                i = 0
                while True:
                    try:
                        name, value, _t = self.w.EnumValue(k, i)
                    except OSError:
                        break
                    out[name] = value
                    i += 1
        except OSError:
            pass
        return out

    def exists(self, hive: str, key: str) -> bool:
        try:
            with self._open(hive, key):
                return True
        except OSError:
            return False


def default_registry() -> ProgRegistry:
    return WinProgRegistry() if sys.platform == "win32" else FakeProgRegistry()


# --------------------------------------------------------------------------- #
# Модель
# --------------------------------------------------------------------------- #
@dataclass
class Program:
    key: str  # имя подраздела Uninstall
    hive: str
    reg_path: str  # полный путь раздела внутри hive
    view: str  # «64-бит» / «32-бит» / «пользователь»
    name: str
    publisher: str = ""
    version: str = ""
    install_date: _dt.date | None = None
    install_location: str = ""
    size: int | None = None  # байты
    size_source: str = ""  # "reg" | "folder" | ""
    uninstall: str = ""
    quiet_uninstall: str = ""
    display_icon: str = ""
    windows_installer: bool = False
    warn: str = ""  # предупреждение: системная среда выполнения (VC++, .NET…)
    block: str = ""  # абсолютный запрет (только сам PC Cleaner)
    risk: str = ""  # критичная программа: что может сломаться (красное предупреждение)
    hidden: str = ""  # почему раньше скрывалась (системный компонент, обновление, без имени…)
    user: str = ""  # для чужих учётных записей (HKU): имя пользователя

    @property
    def critical(self) -> bool:
        """Перед удалением — красное предупреждение и точка восстановления."""
        return bool(self.risk or self.warn)

    @property
    def is_system(self) -> bool:
        """Для фильтра «Системные»: служебные записи и критичные программы."""
        return bool(self.hidden or self.risk or self.warn)

    @property
    def uid(self) -> str:
        return f"{self.hive}\\{self.reg_path}"

    @property
    def product_code(self) -> str | None:
        m = GUID_RE.fullmatch(self.key.strip())
        return m.group(0).upper() if m else None

    @property
    def has_quiet(self) -> bool:
        return bool(self.quiet_uninstall.strip()) or bool(self.windows_installer and self.product_code)

    def age_days(self, today: _dt.date | None = None) -> int | None:
        if not self.install_date:
            return None
        return ((today or _dt.date.today()) - self.install_date).days


GUID_RE = re.compile(r"\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}")
KB_RE = re.compile(r"\bKB\d{6,8}\b", re.I)
UPDATE_TYPES = {"update", "hotfix", "security update", "service pack", "update rollup"}


def _s(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, bytes):
        return ""
    return str(v).strip()


def _int(v: object) -> int | None:
    try:
        return int(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def parse_install_date(v: object) -> _dt.date | None:
    """InstallDate бывает «20240131», «2024-01-31», «31.01.2024», «1/31/2024» или мусор."""
    s = _s(v)
    if not s:
        return None
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            d = _dt.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
        if 1990 <= d.year <= _dt.date.today().year + 1:
            return d
    return None


def hidden_reason(key: str, values: dict[str, object]) -> str | None:
    """Почему запись не показывается в списке (None — показывать)."""
    name = _s(values.get("DisplayName"))
    if not name:
        return "нет имени"
    if _int(values.get("SystemComponent")) == 1:
        return "системный компонент"
    if _s(values.get("ParentKeyName")) or _s(values.get("ParentDisplayName")):
        return "часть другой программы (обновление/компонент)"
    if KB_RE.search(name) or KB_RE.fullmatch(key.strip()):
        return "обновление KB"
    if _s(values.get("ReleaseType")).lower() in UPDATE_TYPES:
        return "обновление"
    if not _s(values.get("UninstallString")):
        return "нет деинсталлятора"
    return None


def program_from_values(hive: str, base: str, view: str, key: str, values: dict[str, object]) -> Program:
    est = _int(values.get("EstimatedSize"))
    p = Program(
        key=key,
        hive=hive,
        reg_path=f"{base}\\{key}",
        view=view,
        name=_s(values.get("DisplayName")),
        publisher=_s(values.get("Publisher")),
        version=_s(values.get("DisplayVersion")),
        install_date=parse_install_date(values.get("InstallDate")),
        install_location=_s(values.get("InstallLocation")).strip('"').rstrip("\\/"),
        size=est * 1024 if est and est > 0 else None,
        size_source="reg" if est and est > 0 else "",
        uninstall=_s(values.get("UninstallString")),
        quiet_uninstall=_s(values.get("QuietUninstallString")),
        display_icon=_s(values.get("DisplayIcon")),
        windows_installer=_int(values.get("WindowsInstaller")) == 1,
    )
    p.block, p.risk, p.warn = classify(p)
    return p


def list_programs(reg: ProgRegistry, cancel: threading.Event | None = None) -> tuple[list[Program], dict[str, int]]:
    """Все видимые программы (без дублей 64/32) и статистика скрытых по причинам."""
    seen: dict[tuple[str, str], Program] = {}
    hidden: dict[str, int] = {}
    for hive, base, view in SOURCES:
        for key in reg.subkeys(hive, base):
            check_cancel(cancel)
            vals = reg.values(hive, f"{base}\\{key}")
            why = hidden_reason(key, vals)
            if why:
                hidden[why] = hidden.get(why, 0) + 1
                continue
            p = program_from_values(hive, base, view, key, vals)
            dk = (p.name.lower(), p.version.lower())
            if dk in seen:
                hidden["дубликат записи"] = hidden.get("дубликат записи", 0) + 1
                continue
            seen[dk] = p
    progs = sorted(seen.values(), key=lambda p: p.name.lower())
    return progs, hidden


def user_sources(reg: ProgRegistry, home: str | None = None) -> list[tuple[str, str, str, str]]:
    """(hive, base, view, user) разделов Uninstall других учётных записей (загруженные кусты HKU)."""
    out: list[tuple[str, str, str, str]] = []
    for sid in reg.subkeys(HKU, ""):
        low = sid.lower()
        if low.endswith("_classes") or low == ".default":
            continue
        prof = _s(reg.values(HKLM, PROFILE_LIST + "\\" + sid).get("ProfileImagePath"))
        if home and prof and norm(prof) == norm(home):
            continue  # это текущий пользователь — уже есть в HKCU
        user = ntpath.basename(prof.rstrip("\\/")) if prof else sid
        for base in (UNINSTALL, UNINSTALL_WOW):
            out.append((HKU, f"{sid}\\{base}", f"пользователь {user}", user))
    return out


PROFILE_LIST = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList"


def list_all_programs(
    reg: ProgRegistry, cancel: threading.Event | None = None, home: str | None = None
) -> tuple[list[Program], dict[str, int]]:
    """Все записи Uninstall всех учётных записей, включая системные компоненты, обновления и записи без имени.

    У раньше скрытых записей заполнено поле hidden (причина) — для фильтров «Обычные/Системные/Все».
    """
    seen: dict[tuple[str, str, str], Program] = {}
    stats: dict[str, int] = {}
    srcs = [(h, b, v, "") for h, b, v in SOURCES] + user_sources(reg, home)
    for hive, base, view, user in srcs:
        for key in reg.subkeys(hive, base):
            check_cancel(cancel)
            vals = reg.values(hive, f"{base}\\{key}")
            why = hidden_reason(key, vals) or ""
            if why == "нет имени":
                vals = dict(vals, DisplayName=key)
            p = program_from_values(hive, base, view, key, vals)
            p.hidden, p.user = why, user
            # «нет деинсталлятора» — обычный мусор, его убрать можно; остальное скрытое Windows не трогаем
            if why and why != "нет деинсталлятора" and not p.block:
                p.block = HIDDEN_BLOCK
            dk = (p.name.lower(), p.version.lower(), user)
            if dk in seen:
                stats["дубликат записи"] = stats.get("дубликат записи", 0) + 1
                continue
            seen[dk] = p
            stats[why or "обычные"] = stats.get(why or "обычные", 0) + 1
    progs = sorted(seen.values(), key=lambda p: p.name.lower())
    return progs, stats


def fill_folder_sizes(
    progs: list[Program], cancel: threading.Event | None = None, budget: float = 20.0, max_files: int = 150_000
) -> None:
    """Размер по InstallLocation для записей без EstimatedSize (с общим лимитом времени)."""
    deadline = time.monotonic() + budget
    for p in progs:
        if p.size is not None or not p.install_location:
            continue
        if time.monotonic() > deadline:
            return
        loc = p.install_location
        if not os.path.isdir(loc) or _too_broad(loc):
            continue
        size = folder_size(loc, cancel, max_files=max_files, deadline=deadline)
        if size:
            p.size, p.size_source = size, "folder"


def _too_broad(path: str) -> bool:
    """InstallLocation вроде «C:\\» или «C:\\Program Files» не считаем."""
    drive, rest = os.path.splitdrive(os.path.normpath(path))
    parts = [x for x in re.split(r"[\\/]+", rest) if x]
    if len(parts) < 1:
        return True
    return len(parts) == 1 and compact(parts[0]) in FORBIDDEN_FOLDERS


def folder_size(
    path: str, cancel: threading.Event | None = None, max_files: int = 200_000, deadline: float | None = None
) -> int:
    total = 0
    n = 0
    stack = [path]
    while stack:
        check_cancel(cancel)
        if deadline and time.monotonic() > deadline:
            break
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if is_link_like(e):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                        continue
                    st = e.stat(follow_symlinks=False)
                    if is_cloud_only(st):
                        continue
                    total += st.st_size
                    n += 1
                except OSError:
                    continue
                if n >= max_files:
                    return total
    return total


# --------------------------------------------------------------------------- #
# Чёрный список и классификация
# --------------------------------------------------------------------------- #
RUNTIME_RE = re.compile(
    r"visual c\+\+.*(redistributable|runtime)|vc_?redist|"
    r"\.net (framework|runtime|desktop runtime|core|host)|asp\.net core|windows desktop runtime|"
    r"directx|webview2 runtime|microsoft xna|openal|physx|vulkan run ?time",
    re.I,
)
SELF_RULE = re.compile(r"^pc ?cleaner\b", re.I)
SELF_BLOCK = "это сам PC Cleaner — из самой программы он не удаляется; удалите его в Параметры → Приложения"
RISK_COMPONENT = (
    "Компонент Windows. Его удаление может сломать обновления Windows, встроенные функции или "
    "другие программы, которые на него опираются."
)
RISK_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"^windows (driver package|software development|subsystem|app certification)|^windows \d+", re.I),
        RISK_COMPONENT,
    ),
    (
        re.compile(
            r"\bdrivers?\b|драйвер|chipset|\binf\b|\bhd audio\b|management engine|serial io|rapid storage", re.I
        ),
        "Драйвер устройства. После удаления устройство может перестать работать (нет звука, сети, "
        "изображения в высоком разрешении, USB). Windows обычно поставит базовый драйвер, но не всегда. "
        "Откат — точка восстановления или повторная установка драйвера с сайта производителя.",
    ),
    (
        re.compile(r"^microsoft edge( stable| beta| dev| canary)?$", re.I),
        "Встроенный браузер Windows. Microsoft мешает его удалять: деинсталлятор может отказать. Если удалится — "
        "перестанут открываться ссылки из виджетов, справки и некоторых программ, а WebView2-приложения "
        "могут сломаться; Windows Update может вернуть Edge.",
    ),
    (
        re.compile(r"^microsoft (update health tools|edge update)|^update for windows", re.I),
        "Служебный компонент обновлений Windows. Без него могут перестать приходить обновления "
        "Windows или Edge, а программы на WebView2 — не запускаться.",
    ),
)
BLOCK_RULES = RISK_RULES  # совместимость со старым именем


DRIVER_TOOLS = re.compile(r"driver ?(booster|easy|genius|pack(?!age)|updater|max|talent|hub|magician|fusion)", re.I)
WIN_COMPONENT = r"^microsoft windows (?!desktop runtime)|^windows (pc health|setup|update|defender|security|malicious)"


RUNTIME_WARN = (
    "Общая системная библиотека (среда выполнения). Она нужна играм и другим программам — после удаления "
    "они могут перестать запускаться с ошибкой про отсутствующую DLL. Вернуть можно, скачав её у Microsoft."
)


SYSTEM_BLOCK = "системный компонент — удаление отключено, чтобы не навредить Windows и другим программам"
HIDDEN_BLOCK = "служебный компонент, скрытый самой Windows — удаление отключено"


def classify(p: Program) -> tuple[str, str, str]:
    """(block, risk, warn): запрет удаления, чем это опасно, предупреждение про библиотеку."""
    name = p.name
    if SELF_RULE.search(name):
        return SELF_BLOCK, "", ""
    for rx, why in RISK_RULES:
        if rx.search(name) and not DRIVER_TOOLS.search(name):
            return SYSTEM_BLOCK, why, ""
    if RUNTIME_RE.search(name):
        return SYSTEM_BLOCK, "", RUNTIME_WARN
    if re.search(r"^microsoft windows ", name, re.I) or (
        p.publisher.lower().startswith(("microsoft", "корпорация майкрософт")) and re.search(WIN_COMPONENT, name, re.I)
    ):
        return SYSTEM_BLOCK, RISK_COMPONENT, ""
    return "", "", ""


# --------------------------------------------------------------------------- #
# Разбор UninstallString
# --------------------------------------------------------------------------- #
class UninstallError(Exception):
    pass


@dataclass(frozen=True)
class Command:
    exe: str
    params: str
    msi: bool = False
    script: bool = False  # запускает cmd/PowerShell/скрипт — только после показа команды и подтверждения


def expand_vars(s: str, environ: dict[str, str] | None = None) -> str:
    env = {k.upper(): v for k, v in (environ if environ is not None else os.environ).items()}
    return re.sub(r"%([^%]+)%", lambda m: env.get(m.group(1).upper(), m.group(0)), s)


def split_command(cmd: str, exists: Callable[[str], bool] = os.path.isfile) -> tuple[str, str]:
    """Отделить путь к exe от аргументов: «"C:\\a b\\u.exe" /S», «C:\\a b\\u.exe /S», «MsiExec.exe /X{…}»."""
    s = cmd.strip()
    if not s:
        raise UninstallError("пустая команда удаления")
    if s.startswith('"'):
        end = s.find('"', 1)
        if end < 0:
            raise UninstallError("незакрытая кавычка в команде удаления")
        return s[1:end].strip(), s[end + 1 :].strip()
    # без кавычек: ищем первое «.exe» на границе слова; пробелы в пути допустимы
    for m in re.finditer(r"\.(exe|com|bat|cmd)(?=\s|$|\")", s, re.I):
        exe = s[: m.end()]
        rest = s[m.end() :].strip()
        if exists(exe) or not re.search(r"\s", exe) or ntpath.basename(exe).lower() in KNOWN_SYSTEM_EXE:
            return exe, rest
    # не нашли существующий exe — по первому пробелу
    exe, _, rest = s.partition(" ")
    return exe, rest.strip()


KNOWN_SYSTEM_EXE = {"msiexec.exe", "rundll32.exe", "msiexec"}


def msi_params(product_code: str, quiet: bool) -> str:
    return f"/X{product_code}" + (" /qb- /norestart" if quiet else "")


def system_exe(name: str, environ: dict[str, str] | None = None) -> str:
    root = (environ if environ is not None else os.environ).get("SystemRoot") or r"C:\Windows"
    return ntpath.join(root, "System32", name)


def is_abs(path: str) -> bool:
    """Абсолютный путь Windows (C:\\…, \\\\server\\…); в тестах на Linux — и /tmp/…"""
    return ntpath.isabs(path) or os.path.isabs(path)


def build_uninstall_command(
    p: Program,
    quiet: bool = False,
    environ: dict[str, str] | None = None,
    exists: Callable[[str], bool] = os.path.isfile,
) -> Command:
    """Команда штатного удаления. Бросает UninstallError с понятной причиной."""
    if p.block:
        raise UninstallError(f"Удаление запрещено: {p.block}.")
    raw = p.quiet_uninstall if quiet and p.quiet_uninstall.strip() else p.uninstall
    raw = expand_vars(raw, environ)
    exe, params = split_command(raw, exists)
    base = ntpath.basename(exe).lower()
    if base in ("msiexec.exe", "msiexec"):
        m = GUID_RE.search(params) or (GUID_RE.fullmatch(p.key.strip()) if p.windows_installer else None)
        if not m:
            raise UninstallError("в команде msiexec нет кода продукта {GUID}")
        # /I{GUID} (режим «изменить») превращаем в /X{GUID} — удаление
        return Command(system_exe("msiexec.exe", environ), msi_params(m.group(0).upper(), quiet), True)
    if quiet and not p.quiet_uninstall.strip() and p.windows_installer and p.product_code:
        return Command(system_exe("msiexec.exe", environ), msi_params(p.product_code, True), True)
    if not is_abs(exe):
        if base in KNOWN_SYSTEM_EXE:
            exe = system_exe(base if base.endswith(".exe") else base + ".exe", environ)
        else:
            raise UninstallError(f"путь к деинсталлятору не абсолютный: {exe}")
    if not exists(exe):
        raise UninstallError(f"Деинсталлятор не найден: {exe}. Возможно, программа уже удалена вручную.")
    if _is_self(exe):
        raise UninstallError("Это деинсталлятор самого PC Cleaner.")
    if base in SCRIPT_HOSTS or base.endswith((".bat", ".cmd")):
        return Command(exe, params, False, script=True)
    return Command(exe, params, False)


SCRIPT_HOSTS = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "wscript.exe", "cscript.exe", "reg.exe", "regedit.exe", "mshta.exe",
}  # fmt: skip


SELF_DIR = os.path.dirname(os.path.abspath(__file__))


def _is_self(path: str) -> bool:
    try:
        return norm(ntpath.dirname(path)) == norm(SELF_DIR)
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Запуск деинсталлятора
# --------------------------------------------------------------------------- #
@dataclass
class UninstallResult:
    program: Program
    command: Command | None = None
    exit_code: int | None = None
    error: str = ""
    still_installed: bool = True
    note: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and not self.still_installed


MSI_CODES = {
    0: "",
    1602: "удаление отменено пользователем",
    1605: "продукт уже не установлен",
    1618: "уже идёт другая установка — дождитесь её окончания",
    1641: "удалено, Windows перезагрузится",
    3010: "удалено, нужна перезагрузка",
}


def run_uninstall(
    p: Program,
    reg: ProgRegistry,
    quiet: bool = False,
    cancel: threading.Event | None = None,
    executor: Callable[..., tuple[int | None, str | None]] | None = None,
    settle: float = 20.0,
    exists: Callable[[str], bool] = os.path.isfile,
    allow_script: bool = False,
) -> UninstallResult:
    """Запустить штатный деинсталлятор и дождаться. Потом проверить, исчезла ли запись в реестре.

    allow_script — пользователь видел команду через cmd/PowerShell и подтвердил её запуск."""
    res = UninstallResult(p)
    try:
        res.command = build_uninstall_command(p, quiet, exists=exists)
    except UninstallError as exc:
        res.error = str(exc)
        return res
    if res.command.script and not allow_script:
        res.error = (
            f"Команда удаления запускает {ntpath.basename(res.command.exe)} — её нужно сначала показать и подтвердить."
        )
        return res
    if executor is None:
        import winapi

        executor = winapi.shell_execute_wait
    code, err = executor(res.command.exe, res.command.params, "open", cancel)
    res.exit_code = code
    if err:
        res.error = err
    elif res.command.msi and code in MSI_CODES and MSI_CODES[code]:
        res.note = MSI_CODES[code]
        if code in (1602, 1618):
            res.error = MSI_CODES[code]
    # многие деинсталляторы (Inno, NSIS) копируют себя во временную папку и сразу выходят:
    # даём записи в реестре время исчезнуть
    deadline = time.monotonic() + (settle if not res.error else 0)
    while True:
        res.still_installed = reg.exists(p.hive, p.reg_path)
        if not res.still_installed or time.monotonic() >= deadline:
            break
        if cancel is not None and cancel.is_set():
            break
        time.sleep(0.5)
    if res.still_installed and not res.error:
        res.note = (
            "Деинсталлятор закрылся, но программа всё ещё в списке. Возможно, удаление продолжается в "
            "отдельном окне или было отменено. Когда закончите, нажмите «Обновить» и «Найти остатки»."
        )
    return res


# --------------------------------------------------------------------------- #
# Остатки
# --------------------------------------------------------------------------- #
FORBIDDEN_FOLDERS = {
    "microsoft", "windows", "commonfiles", "windowsapps", "packages", "programs", "temp", "tmp",
    "microsoftnet", "windowsdefender", "windowsdefenderadvancedthreatprotection", "windowsnt", "windowsmail",
    "windowsmediaplayer", "windowsphotoviewer", "windowsportabledevices", "windowssidebar", "windowspowershell",
    "internetexplorer", "referenceassemblies", "msbuild", "installshieldinstallationinformation", "packagecache",
    "modifiablewindowsapps", "uninstallinformation", "dotnet", "crashdumps", "d3dscache", "connecteddevicesplatform",
    "comms", "virtualstore", "history", "fonts", "assembly", "desktop", "documents", "usoshared", "usoprivate",
    "softwaredistribution", "microsofthelp", "regid199106commicrosoft", "ssh", "pccleaner", "nvidia",
    "nvidiacorporation", "intel", "amd", "ati", "realtek", "google", "mozilla", "adobe", "apple",
    "applecomputer", "oracle", "java", "startmenu", "templates", "application data", "applicationdata",
    "systemprofile", "drivers", "driverstore", "system32", "syswow64", "winsxs", "users", "public", "default",
    "allusers", "common", "shared", "data", "cache", "caches", "logs", "log", "config", "settings", "bin",
    "updates", "update", "setup", "installer", "install", "downloads", "steamapps", "steam", "elevateddiagnostics",
    "identities", "publisher", "python", "nodejs", "npm", "pip", "programdata", "localstate", "roaming",
    "local", "locallow", "appdata", "pcc",
}  # fmt: skip
SHARED_PUBLISHERS = {
    "microsoft", "google", "adobe", "intel", "nvidia", "amd", "realtek", "apple", "oracle", "mozilla",
    "valve", "hp", "dell", "lenovo", "asus", "acer", "msi", "samsung", "logitech", "corsair", "razer", "epicgames",
    "ubisoft", "electronicarts", "ea", "yandex", "mailru", "vk", "jetbrains", "python", "pythonsoftwarefoundation",
}  # fmt: skip
NEVER_DESCEND = {"microsoft", "windows", "windowsapps", "packages", "commonfiles", "temp", "programs"}
FORBIDDEN_REG = {
    "microsoft", "classes", "policies", "wow6432node", "clients", "registeredapplications", "appdatalow",
    "google", "mozilla", "intel", "nvidia", "nvidiacorporation", "realtek", "apple", "oracle", "adobe",
    "javasoft", "odbc", "khronos", "pccleaner", "valve", "chromium", "python", "netscape", "mozillaplugins",
}  # fmt: skip

_TM = re.compile(r"[™®©]")
_ARCH = re.compile(
    r"\((?:x64|x86|64-bit|32-bit|64 bit|32 bit|amd64|arm64)\)|\b(?:x64|x86|amd64|arm64)\b|\b(?:64|32)-?bit\b", re.I
)
_VER = re.compile(r"\bv?\d+(?:[._]\d+)+[a-z]?\b|\(\s*[\d.]+\s*\)|\s\d+$")
_CORP = re.compile(
    r"\b(inc|llc|ltd|limited|corp|corporation|co|gmbh|ag|s\.?a|s\.?r\.?o|oy|ab|bv|pty|plc|software|technologies|"
    r"technology|studios?|games|entertainment|interactive|group|ооо|зао|ао)\b\.?",
    re.I,
)


def compact(s: str) -> str:
    """Сравнимый вид: только буквы/цифры, нижний регистр (Notepad++ → notepad)."""
    return re.sub(r"[\W_]+", "", s.lower())


def norm_name(name: str) -> str:
    s = _TM.sub("", name)
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", s)
    s = _ARCH.sub(" ", s)
    s = _VER.sub(" ", s)
    s = re.split(r"\s[-–—:|]\s", s)[0]
    return compact(s)


def norm_publisher(pub: str) -> str:
    s = _TM.sub("", pub)
    s = _CORP.sub(" ", s)
    return compact(s)


def name_variants(p: Program) -> set[str]:
    out = {compact(p.name), norm_name(p.name)}
    pub = norm_publisher(p.publisher)
    for v in list(out):
        if pub and v.startswith(pub) and len(v) - len(pub) >= 3:
            out.add(v[len(pub) :])
    return {v for v in out if len(v) >= 3 and v not in FORBIDDEN_FOLDERS}


def weak_variants(p: Program) -> set[str]:
    """Имя папки установки: точное только для самой InstallLocation, в других местах — «похожее»."""
    if not p.install_location:
        return set()
    v = compact(ntpath.basename(p.install_location.rstrip("\\/")))
    return {v} if len(v) >= 3 and v not in FORBIDDEN_FOLDERS else set()


def publisher_variants(p: Program) -> set[str]:
    out = {compact(p.publisher), norm_publisher(p.publisher)}
    return {v for v in out if len(v) >= 2}


SURE, LIKELY, DOUBT = "sure", "likely", "doubtful"
CONFIDENCE_RU = {SURE: "точно", LIKELY: "вероятно", DOUBT: "сомнительно"}


@dataclass
class Leftover:
    kind: str  # "folder" | "file" | "regkey" | "regvalue" | "service" | "task" | "firewall" | "shortcut"
    path: str  # папка/файл, «HKLM\SOFTWARE\…», имя службы, путь задачи, id правила
    exact: bool
    why: str
    size: int = 0
    needs_admin: bool = False  # Program Files, HKLM, службы: нужны права администратора
    confidence: str = ""  # sure / likely / doubtful (по умолчанию из exact)
    data: bool = False  # похоже на ваши данные (tdata, профили, сохранения) — по умолчанию не отмечено
    value: str = ""  # для regvalue: имя значения ("" — значение по умолчанию)
    target: str = ""  # служба/задача/правило: служебный идентификатор
    critical: str = ""  # что может сломаться (системная задача/служба/правило)

    def __post_init__(self) -> None:
        if not self.confidence:
            self.confidence = SURE if self.exact else LIKELY

    @property
    def level(self) -> str:
        if self.confidence == DOUBT:
            return DOUBT
        return SURE if self.exact and self.confidence == SURE else LIKELY

    @property
    def level_ru(self) -> str:
        return CONFIDENCE_RU[self.level]

    @property
    def checked_default(self) -> bool:
        """По умолчанию отмечены только «точно»; данные, большие папки и системное — нет."""
        return self.level == SURE and not self.data and not self.critical and self.size < BIG_DATA


def leftover_bases(env) -> list[tuple[str, str]]:
    """(путь, подпись) мест, где ищем остатки."""
    out: list[tuple[str, str]] = []
    for pf in dict.fromkeys(env.program_files):
        out.append((pf, "Program Files"))
    if env.programdata:
        out.append((env.programdata, "ProgramData"))
    if env.localappdata:
        out.append((env.localappdata, "AppData\\Local"))
        out.append((os.path.join(env.localappdata, "Programs"), "AppData\\Local\\Programs"))
    if env.appdata:
        out.append((env.appdata, "AppData\\Roaming"))
    if env.home:
        out.append((os.path.join(env.home, "AppData", "LocalLow"), "AppData\\LocalLow"))
    seen: set[str] = set()
    uniq = []
    for b, label in out:
        if b and norm(b) not in seen and os.path.isdir(b):
            seen.add(norm(b))
            uniq.append((b, label))
    return uniq


def _match(folder: str, names: set[str], weak: set[str] | None = None) -> str:
    """Результат: "exact" | "fuzzy" | "" для имени папки против вариантов имени программы."""
    c = compact(folder)
    if len(c) < 3 or c in FORBIDDEN_FOLDERS:
        return ""
    if c in names or norm_name(folder) in names:
        return "exact"
    if weak and (c in weak or norm_name(folder) in weak):
        return "fuzzy"
    for n in names:
        if len(c) >= 5 and len(n) >= 5 and (n.startswith(c) or c.startswith(n)):
            return "fuzzy"
    return ""


def _listdir(path: str) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(path) as it:
            return [e for e in it if not is_link_like(e) and e.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def protected_dirs(env, self_dir: str = SELF_DIR) -> list[str]:
    out = [p for p in env.protected_paths() if p]
    if env.home:
        out.append(os.path.join(env.home, "AppData", "LocalLow"))
    if env.localappdata:
        out.append(os.path.join(env.localappdata, "Programs"))
    return out


def unsafe_folder_reason(path: str, env, others: list[Program], self_dir: str = SELF_DIR) -> str | None:
    """Почему папку нельзя предлагать/удалять как остаток (None — можно)."""
    if not path or not os.path.isabs(path):
        return "путь не абсолютный"
    try:
        real = os.path.realpath(path)
    except OSError:
        return "путь недоступен"
    if path_is_link_like(path):
        return "это ссылка/junction"
    bases = [b for b, _ in leftover_bases(env)]
    if not any(is_within(real, os.path.realpath(b)) for b in bases):
        return "вне разрешённых папок (Program Files, ProgramData, AppData)"
    for prot in protected_dirs(env, self_dir):
        rp = os.path.realpath(prot)
        if norm(real) == norm(rp) or is_within(rp, real):
            return "системная или общая папка"
    if env.windir and (is_within(real, os.path.realpath(env.windir)) or norm(real) == norm(env.windir)):
        return "папка Windows"
    for own in (self_dir, env.log_dir):
        if own and (norm(real) == norm(os.path.realpath(own)) or is_within(os.path.realpath(own), real)
                    or is_within(os.path.realpath(own), real)):  # fmt: skip
            return "папка самого PC Cleaner"
    if compact(os.path.basename(real)) in FORBIDDEN_FOLDERS:
        return "общая папка (в чёрном списке)"
    for o in others:
        loc = o.install_location
        if loc and os.path.isabs(loc):
            rl = os.path.realpath(loc)
            if norm(rl) == norm(real) or is_within(rl, real) or is_within(real, rl):
                return f"используется другой программой: {o.name}"
    return None


def find_leftovers(
    p: Program,
    env,
    reg: ProgRegistry,
    installed: list[Program],
    cancel: threading.Event | None = None,
    self_dir: str = SELF_DIR,
    extra_names: set[str] | frozenset[str] = frozenset(),
) -> list[Leftover]:
    """Остатки удалённой программы. installed — программы, которые остались установлены;
    extra_names — имена других установленных приложений (например, из Магазина): их папки не предлагаем."""
    others = [o for o in installed if o.uid != p.uid]
    other_names: set[str] = {compact(n) for n in extra_names}
    for o in others:
        other_names |= {compact(o.name), norm_name(o.name)}
    names = name_variants(p)
    pubs = publisher_variants(p)
    pub_shared = bool(pubs & SHARED_PUBLISHERS) or any(compact(p.publisher).startswith(s) for s in ("microsoft",))
    pub_used = any(publisher_variants(o) & pubs for o in others) if pubs else True
    found: dict[str, Leftover] = {}

    def offer(path: str, exact: bool, why: str) -> None:
        key = norm(os.path.realpath(path))
        if key in found:
            if exact and not found[key].exact:
                found[key].exact, found[key].why = True, why
            return
        c = compact(os.path.basename(path))
        if c in other_names:
            return
        if unsafe_folder_reason(path, env, others, self_dir):
            return
        admin = any(is_within(os.path.realpath(path), os.path.realpath(pf)) for pf in env.program_files if pf)
        found[key] = Leftover("folder", path, exact, why, needs_admin=admin)

    # 1) InstallLocation, если папка осталась
    if p.install_location and os.path.isdir(p.install_location) and not _too_broad(p.install_location):
        offer(p.install_location, True, "папка установки программы (InstallLocation)")

    weak = weak_variants(p)
    for base, label in leftover_bases(env):
        check_cancel(cancel)
        for e in _listdir(base):
            m = _match(e.name, names, weak)
            c = compact(e.name)
            is_pub = c in pubs or norm_publisher(e.name) in pubs
            if m == "exact" or (m and not is_pub):
                offer(
                    e.path,
                    m == "exact",
                    f"{label}: " + ("имя совпадает с программой" if m == "exact" else "похожее имя"),
                )
                continue
            if is_pub and c not in NEVER_DESCEND:
                # папка издателя: ищем внутри папку программы. В общих папках издателей
                # (Google, Mozilla, MSI…) совпадения всегда «неточные» — там бывают данные других программ.
                shared = c in FORBIDDEN_FOLDERS or c in SHARED_PUBLISHERS or pub_shared
                subs = _listdir(e.path)
                hit = False
                for s in subs:
                    ms = _match(s.name, names, weak)
                    if ms:
                        hit = True
                        offer(
                            s.path,
                            ms == "exact" and not shared,
                            f"{label}\\{e.name}: "
                            + ("имя совпадает" if ms == "exact" else "похожее имя")
                            + (" (общая папка издателя)" if shared else ""),
                        )
                rest = [s for s in subs if not _match(s.name, names, weak)]
                if not pub_shared and not pub_used and not rest and (hit or not subs):
                    offer(e.path, False, f"{label}: папка издателя «{e.name}» (других программ издателя нет)")
    out = list(found.values())
    # реестр
    out += find_reg_leftovers(p, reg, others)
    loc = norm(os.path.realpath(p.install_location)) if p.install_location else ""
    # Папка установки «доверенная» только в Program Files / Local\Programs: Telegram, например, ставится
    # в Roaming\Telegram Desktop, где рядом лежит tdata с сессией и загрузками.
    app_roots = [r for r in (*env.program_files, os.path.join(env.localappdata, "Programs")) if r]
    loc_trusted = bool(loc) and any(
        is_within(os.path.realpath(p.install_location), os.path.realpath(r)) for r in app_roots
    )
    for lo in out:
        if lo.kind == "folder":
            lo.size = folder_size(lo.path, cancel, max_files=100_000, deadline=time.monotonic() + 10)
            if lo.size >= BIG_DATA and not (loc_trusted and norm(os.path.realpath(lo.path)) == loc):
                lo.exact = False
                lo.why += " · большая папка — возможно, ваши данные (модели, сохранения, кэш)"
    out.sort(key=lambda lo: (lo.kind != "folder", not lo.exact, lo.path.lower()))
    return out


def find_reg_leftovers(p: Program, reg: ProgRegistry, others: list[Program]) -> list[Leftover]:
    names = name_variants(p)
    pubs = publisher_variants(p)
    other_names: set[str] = set()
    for o in others:
        other_names |= {compact(o.name), norm_name(o.name)}
    out: list[Leftover] = []
    for top in reg.subkeys(HKCU, "Software"):
        c = compact(top)
        if c in FORBIDDEN_REG or len(c) < 3:
            continue
        if c in names and c not in other_names:
            out.append(Leftover("regkey", f"HKCU\\Software\\{top}", True, "раздел настроек с именем программы"))
            continue
        if c in pubs or norm_publisher(top) in pubs:
            for sub in reg.subkeys(HKCU, f"Software\\{top}"):
                cs = compact(sub)
                if cs in other_names:
                    continue
                if cs in names or norm_name(sub) in names:
                    out.append(
                        Leftover("regkey", f"HKCU\\Software\\{top}\\{sub}", True, "раздел настроек издатель\\программа")
                    )
    return out


BIG_DATA = 500 * 1024**2  # папки данных больше 500 МБ по умолчанию не отмечаются
REG_PATH_RE = re.compile(r"^HKCU\\Software\\([^\\]+)(\\[^\\]+)?$", re.I)


def unsafe_reg_reason(path: str) -> str | None:
    m = REG_PATH_RE.match(path)
    if not m:
        return "разрешены только разделы HKCU\\Software\\<имя> или HKCU\\Software\\<издатель>\\<программа>"
    if compact(m.group(1)) in FORBIDDEN_REG:
        return "раздел в чёрном списке"
    return None


# --------------------------------------------------------------------------- #
# Удаление остатков
# --------------------------------------------------------------------------- #
@dataclass
class LeftoverReport:
    removed: list[Leftover] = field(default_factory=list)
    skipped: list[tuple[Leftover, str]] = field(default_factory=list)
    backups: list[str] = field(default_factory=list)
    cancelled: bool = False

    @property
    def freed(self) -> int:
        return sum(lo.size for lo in self.removed)


def safe_filename(s: str) -> str:
    return re.sub(r"[^\w.-]+", "_", s, flags=re.UNICODE).strip("_")[:60] or "key"


def remove_leftovers(
    items: list[Leftover],
    env,
    platform,
    installed: list[Program],
    reg: ProgRegistry,
    backup_dir: str | None,
    runner: Runner | None = None,
    log=None,
    cancel: threading.Event | None = None,
    self_dir: str = SELF_DIR,
    now: float | None = None,
) -> LeftoverReport:
    """Папки — в Корзину; ключи HKCU — экспорт в .reg, затем reg delete. Каждая проверка повторяется."""
    if runner is None:
        import winapi

        runner = winapi.run_hidden
    rep = LeftoverReport()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    try:
        for lo in items:
            check_cancel(cancel)
            if lo.kind in ("folder", "file"):
                if not os.path.exists(lo.path):
                    rep.skipped.append((lo, "уже удалено"))
                    continue
                why = unsafe_folder_reason(lo.path, env, installed, self_dir)
                if why:
                    rep.skipped.append((lo, why))
                    continue
                err = platform.recycle_files([lo.path]).get(lo.path, "нет ответа от Корзины")
                if err:
                    rep.skipped.append((lo, err))
                else:
                    rep.removed.append(lo)
                    if log:
                        log.write(f"RECYCLE\tleftover\t{lo.size}\t{lo.path}")
            elif lo.kind == "regkey":
                why = unsafe_reg_reason(lo.path)
                if why:
                    rep.skipped.append((lo, why))
                    continue
                sub = lo.path.split("\\", 1)[1]
                if not reg.exists(HKCU, sub):
                    rep.skipped.append((lo, "раздела уже нет"))
                    continue
                if not backup_dir:
                    rep.skipped.append((lo, "нет папки для резервной копии — раздел не тронут"))
                    continue
                os.makedirs(backup_dir, exist_ok=True)
                dest = os.path.join(backup_dir, f"{stamp}_{safe_filename(sub.split(chr(92), 1)[1])}.reg")
                code, out = runner(["reg", "export", lo.path, dest, "/y"], 30)
                if code != 0 or not os.path.isfile(dest) or os.path.getsize(dest) == 0:
                    rep.skipped.append(
                        (lo, f"не удалось сохранить резервную копию — раздел не тронут ({out.strip()[:120]})")
                    )
                    continue
                rep.backups.append(dest)
                code, out = runner(["reg", "delete", lo.path, "/f"], 30)
                if code != 0:
                    rep.skipped.append((lo, f"reg delete: {out.strip()[:120] or code}"))
                    continue
                rep.removed.append(lo)
                if log:
                    log.write(f"REGDEL\tleftover\t0\t{lo.path}\tbackup={dest}")
    except Cancelled:
        rep.cancelled = True
    return rep


# --------------------------------------------------------------------------- #
# Приложения Microsoft Store (Appx)
# --------------------------------------------------------------------------- #
@dataclass
class AppxPackage:
    name: str  # Microsoft.WindowsCalculator
    full_name: str
    family: str
    publisher: str
    version: str
    location: str
    signature: str
    install_date: _dt.date | None = None
    non_removable: bool = False
    framework: bool = False
    provisioned: bool = False  # пакет в образе системы (ставится каждому новому пользователю)

    @property
    def display_name(self) -> str:
        return friendly_appx_name(self.name)

    @property
    def block(self) -> str:
        """Запрет удаления: пакет неудаляемый или системный."""
        if self.non_removable:
            return "Windows помечает пакет как неудаляемый (NonRemovable) и не даст его удалить"
        return SYSTEM_BLOCK if self.risk else ""

    @property
    def risk(self) -> str:
        n = self.name.lower()
        if self.framework:
            return "Это библиотека-фреймворк для других приложений Магазина: они могут перестать запускаться."
        if n.startswith(APPX_PROTECTED_PREFIX) or n in APPX_PROTECTED or self.signature == "System":
            return (
                "Системный пакет Windows или Магазина. После удаления может пропасть функция Windows "
                "(Пуск, поиск, параметры, Магазин, кодеки, Xbox) — вернуть можно из Магазина или точкой восстановления."
            )
        return ""

    @property
    def is_system(self) -> bool:
        return bool(self.risk or self.block or self.provisioned)


APPX_PROTECTED_PREFIX = (
    "windows.", "microsoft.ui.", "microsoft.vclibs", "microsoft.net", "microsoftwindows.",
    "microsoft.windowsappruntime",
    "microsoft.languageexperiencepack", "microsoft.winget", "microsoft.microsoftedge", "microsoft.onedrivesync",
    "microsoft.startexperiencesapp", "microsoft.directx", "microsoft.services.store", "microsoft.windows.shell",
    "microsoft.windows.startmenu", "microsoft.windows.cloudexperiencehost", "microsoft.windows.search",
    "microsoft.desktopappinstaller", "microsoft.windows.securityhealth",
)  # fmt: skip
APPX_PROTECTED = {
    "microsoft.windowsstore", "microsoft.storepurchaseapp", "microsoft.desktopappinstaller", "microsoft.sechealthui",
    "microsoft.windowsappruntime", "microsoft.services.store.engagement", "microsoft.hevcvideoextension",
    "microsoft.webmediaextensions", "microsoft.vp9videoextensions", "microsoft.webpimageextension",
    "microsoft.heifimageextension", "microsoft.rawimageextension", "microsoft.avcencodervideoextension",
    "microsoft.mpeg2videoextension", "microsoft.av1videoextension", "microsoft.windowsterminal",
    "microsoft.xbox.tcui", "microsoft.xboxidentityprovider", "microsoft.xboxgameoverlay", "microsoft.xboxgamingoverlay",
    "microsoft.xboxspeechtotextoverlay", "microsoft.gamingservices", "microsoft.lockapp", "microsoft.aad.brokerplugin",
    "microsoft.accountscontrol", "microsoft.windows.shellexperiencehost", "microsoft.windows.startmenuexperiencehost",
    "microsoftwindows.client.webexperience", "microsoftwindows.client.cbs",
    "microsoft.applicationcompatibilityenhancements",
    "microsoft.widgetsplatformruntime", "microsoftwindows.crossdevice", "microsoft.windowsappsdk",
}  # fmt: skip

APPX_FRIENDLY = {
    "microsoft.windowscalculator": "Калькулятор", "microsoft.windowsstore": "Microsoft Store",
    "microsoft.windowscamera": "Камера", "microsoft.office.onenote": "OneNote",
    "microsoft.windowsalarms": "Часы", "microsoft.windowsnotepad": "Блокнот", "microsoft.paint": "Paint",
    "microsoft.mspaint": "Paint 3D", "microsoft.zunemusic": "Медиаплеер", "microsoft.zunevideo": "Кино и ТВ",
    "microsoft.bingweather": "Погода", "microsoft.bingnews": "Новости", "microsoft.getstarted": "Советы",
    "microsoft.windowsfeedbackhub": "Центр отзывов", "microsoft.microsoftsolitairecollection": "Solitaire Collection",
    "microsoft.people": "Люди", "microsoft.todos": "Microsoft To Do", "microsoft.yourphone": "Связь с телефоном",
    "microsoft.windowssoundrecorder": "Звукозапись", "microsoft.screensketch": "Ножницы",
    "microsoft.windows.photos": "Фотографии", "microsoft.xboxapp": "Xbox", "microsoft.gamingapp": "Xbox",
    "microsoft.microsoftofficehub": "Microsoft 365 (Office)", "microsoft.outlookforwindows": "Outlook (new)",
    "microsoft.windowsmaps": "Карты", "microsoft.microsoftstickynotes": "Записки", "clipchamp.clipchamp": "Clipchamp",
    "microsoft.powerautomatedesktop": "Power Automate", "microsoft.bingsearch": "Bing Search",
    "microsoftcorporationii.quickassist": "Быстрая помощь", "microsoft.copilot": "Copilot",
    "microsoft.549981c3f5f10": "Cortana", "microsoft.skypeapp": "Skype", "microsoftteams": "Microsoft Teams",
    "msteams": "Microsoft Teams", "microsoft.windowscommunicationsapps": "Почта и Календарь",
}  # fmt: skip


def friendly_appx_name(name: str) -> str:
    low = name.lower()
    if low in APPX_FRIENDLY:
        return APPX_FRIENDLY[low]
    tail = name.split(".", 1)[1] if "." in name and not name.split(".", 1)[0][-1:].isdigit() else name
    if re.fullmatch(r"[0-9A-F]{8,}\.?.*", name):
        tail = name.split(".", 1)[-1]
    tail = tail.replace(".", " ")
    tail = re.sub(r"(?<=[a-zа-я])(?=[A-ZА-Я])|(?<=[A-Z])(?=[A-Z][a-z]{2})", " ", tail)
    return re.sub(r"(?<=[a-z])(?=[a-z]{2}-[A-Z]{2}$)", " ", tail).strip() or name


APPX_PS = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'; "
    "Get-AppxPackage | Where-Object { -not $_.IsResourcePackage } | "
    "Select-Object Name,PackageFullName,PackageFamilyName,Publisher,IsFramework,NonRemovable,"
    "@{n='Version';e={$_.Version.ToString()}},InstallLocation,"
    "@{n='SignatureKind';e={$_.SignatureKind.ToString()}},"
    "@{n='Date';e={ try { (Get-Item -LiteralPath $_.InstallLocation -ErrorAction Stop)"
    ".CreationTime.ToString('yyyy-MM-dd') } catch { '' } }} | "
    "ConvertTo-Json -Compress"
)
APPX_PROV_PS = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'; "
    "Get-AppxProvisionedPackage -Online | Select-Object @{n='Name';e={$_.DisplayName}},"
    "@{n='PackageFullName';e={$_.PackageName}},@{n='Version';e={$_.Version.ToString()}},"
    "@{n='Publisher';e={$_.PublisherId}},InstallLocation,@{n='Provisioned';e={$true}} | ConvertTo-Json -Compress"
)


def powershell_cmd(script: str) -> list[str]:
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]


def parse_appx_json(text: str) -> list[AppxPackage]:
    text = text.strip()
    start = min([i for i in (text.find("["), text.find("{")) if i >= 0], default=-1)
    if start < 0:
        return []
    data = json.loads(text[start:])
    if isinstance(data, dict):
        data = [data]
    out = []
    for d in data:
        if not isinstance(d, dict) or not d.get("PackageFullName"):
            continue
        out.append(
            AppxPackage(
                name=str(d.get("Name") or ""),
                full_name=str(d.get("PackageFullName")),
                family=str(d.get("PackageFamilyName") or ""),
                publisher=_appx_publisher(str(d.get("Publisher") or "")),
                version=str(d.get("Version") or ""),
                location=str(d.get("InstallLocation") or ""),
                signature=str(d.get("SignatureKind") or ""),
                install_date=parse_install_date(d.get("Date")),
                non_removable=bool(d.get("NonRemovable")),
                framework=bool(d.get("IsFramework")),
                provisioned=bool(d.get("Provisioned")),
            )
        )
    out.sort(key=lambda a: a.display_name.lower())
    return out


def _appx_publisher(dn: str) -> str:
    m = re.search(r"CN=([^,]+)", dn)
    return m.group(1).strip().strip('"') if m else dn


def list_appx(runner: Runner | None = None, provisioned: bool = False) -> tuple[list[AppxPackage], str]:
    """(пакеты, ошибка). Все пакеты текущего пользователя, включая системные и фреймворки;
    provisioned=True — ещё и пакеты образа системы (нужны права администратора)."""
    if sys.platform != "win32" and runner is None:
        return [], "приложения Магазина есть только в Windows"
    if runner is None:
        import winapi

        runner = winapi.run_hidden
    code, out = runner(powershell_cmd(APPX_PS), 90)
    if code != 0:
        return [], f"PowerShell вернул код {code}: {out.strip()[:200]}"
    try:
        apps = parse_appx_json(out)
    except (ValueError, TypeError) as exc:
        return [], f"не удалось разобрать ответ PowerShell: {exc}"
    if not provisioned:
        return apps, ""
    code, out = runner(powershell_cmd(APPX_PROV_PS), 120)
    if code != 0:
        return apps, "provisioned-пакеты видны только с правами администратора"
    with contextlib.suppress(ValueError, TypeError):
        apps += parse_appx_json(out)
        apps.sort(key=lambda a: (a.display_name.lower(), a.provisioned))
    return apps, ""


FULLNAME_RE = re.compile(r"^[A-Za-z0-9.\-]+_[A-Za-z0-9.]+_[A-Za-z0-9]*_[A-Za-z0-9.~\-]*_[a-z0-9]{13}$")


def remove_appx(pkg: AppxPackage, runner: Runner | None = None) -> str | None:
    """Remove-AppxPackage для текущего пользователя. None — успех, иначе причина."""
    if pkg.block:
        return f"удаление запрещено: {pkg.block}"
    if not FULLNAME_RE.match(pkg.full_name):
        return "неожиданное имя пакета — удаление не запускалось"
    if runner is None:
        import winapi

        runner = winapi.run_hidden
    if pkg.provisioned:
        script = (
            "$ErrorActionPreference='Stop'; Remove-AppxProvisionedPackage -Online -PackageName '" + pkg.full_name + "'"
        )
    else:
        script = "$ErrorActionPreference='Stop'; Remove-AppxPackage -Package '" + pkg.full_name + "'"
    code, out = runner(powershell_cmd(script), 180)
    if code != 0:
        return out.strip()[:300] or f"код {code}"
    return None


# --------------------------------------------------------------------------- #
# Фильтры и сортировка (для страницы)
# --------------------------------------------------------------------------- #
BIG = 1024**3  # «большие» — от 1 ГБ
OLD_DAYS = 365  # «давно установленные» — больше года


def filter_programs(
    progs: list[Program], query: str = "", flt: str = "all", today: _dt.date | None = None
) -> list[Program]:
    q = query.strip().lower()
    out = []
    for p in progs:
        if q and q not in p.name.lower() and q not in p.publisher.lower():
            continue
        if flt == "big" and (p.size or 0) < BIG:
            continue
        if flt == "old":
            age = p.age_days(today)
            if age is None or age < OLD_DAYS:
                continue
        out.append(p)
    return out


SORTS: dict[str, Callable[[Program], object]] = {
    "name": lambda p: p.name.lower(),
    "publisher": lambda p: (p.publisher.lower() or "\uffff", p.name.lower()),
    "size": lambda p: -(p.size or 0),
    "date": lambda p: p.install_date or _dt.date.min,
    "version": lambda p: p.version,
}


def sort_programs(progs: list[Program], by: str = "name", reverse: bool = False) -> list[Program]:
    key = SORTS.get(by, SORTS["name"])
    return sorted(progs, key=key, reverse=reverse)  # type: ignore[arg-type]


def parse_icon_spec(spec: str, environ: dict[str, str] | None = None) -> tuple[str, int]:
    """DisplayIcon: «"C:\\a\\b.exe",0» / «C:\\a\\b.exe,-101» / «C:\\a\\b.ico» → (путь, индекс)."""
    s = expand_vars(spec.strip(), environ)
    idx = 0
    m = re.match(r"^(.*?)(?:,\s*(-?\d+))?$", s)
    if m:
        s = m.group(1)
        if m.group(2):
            idx = int(m.group(2))
    return s.strip().strip('"').strip(), idx
