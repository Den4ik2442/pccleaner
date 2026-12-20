"""Оптимизация Windows 10 для слабого ПК с жёстким диском (HDD).

Раздел «Оптимизация Win10» (2.6). Каждый пункт («твик») описан данными: какие значения реестра,
службы, задачи планировщика и команды он меняет. Движок перед применением сохраняет исходное
состояние всего, что собирается менять, в JSON (%LOCALAPPDATA%\\PCCleaner\\backups), поэтому
«Откатить изменения» возвращает ровно то, что было.

Безопасность:
* Защитник Windows, брандмауэр и служба обновлений НЕ отключаются никогда (см. PROTECTED_SERVICES).
* Калькулятор, Фотографии, Paint, Блокнот, Ножницы, Edge и Microsoft Store не удаляются.
* Модуль импортируется на любой ОС: winreg и системные вызовы — только внутри функций.
"""

from __future__ import annotations

import base64
import contextlib
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

IS_WINDOWS = sys.platform == "win32"

HKLM = "HKLM"
HKCU = "HKCU"

OPTIMIZED, DEFAULT, UNSUPPORTED, ERROR = "optimized", "default", "unsupported", "error"
PARTIAL = "partial"  # внутри может быть «сделано наполовину»; в интерфейсе показывается как «По умолчанию»
STATUS_RU = {
    OPTIMIZED: "Оптимизировано",
    DEFAULT: "По умолчанию",
    PARTIAL: "По умолчанию",
    UNSUPPORTED: "Нет в системе",
    ERROR: "Ошибка",
}

# Службы, которые модуль не имеет права трогать ни при каких условиях.
PROTECTED_SERVICES = frozenset(
    s.lower()
    for s in (
        "WinDefend",
        "WdNisSvc",
        "Sense",
        "SecurityHealthService",
        "wscsvc",
        "wuauserv",
        "BITS",
        "CryptSvc",
        "MpsSvc",
        "BFE",
        "mpssvc",
        "RpcSs",
        "EventLog",
        "Schedule",
        "AudioSrv",
        "Audiosrv",
        "Dhcp",
        "Dnscache",
        "LanmanWorkstation",
        "Winmgmt",
        "TrustedInstaller",
        "msiserver",
        "Power",
        "ProfSvc",
        "UserManager",
        "SamSs",
        "LSM",
        "DcomLaunch",
    )
)

# Встроенные приложения, которые удалять нельзя.
PROTECTED_APPX = (
    "Microsoft.WindowsCalculator",
    "Microsoft.Windows.Photos",
    "Microsoft.MSPaint",
    "Microsoft.WindowsNotepad",
    "Microsoft.ScreenSketch",  # Ножницы
    "Microsoft.WindowsStore",
    "Microsoft.StorePurchaseApp",
    "Microsoft.DesktopAppInstaller",
    "Microsoft.MicrosoftEdge",
    "Microsoft.MicrosoftEdge.Stable",
    "Microsoft.Winget.Source",
    "Microsoft.SecHealthUI",
    "Microsoft.VCLibs",
    "Microsoft.NET.Native",
    "Microsoft.UI.Xaml",
    "Microsoft.Services.Store.Engagement",
    "windows.immersivecontrolpanel",
    "Microsoft.WindowsTerminal",
    "Microsoft.Paint",
)

# Лишние встроенные приложения (точное совпадение имени пакета, без учёта регистра).
BLOATWARE = (
    "Microsoft.Microsoft3DViewer",
    "Microsoft.BingWeather",
    "Microsoft.BingNews",
    "Microsoft.BingFinance",
    "Microsoft.BingSports",
    "Microsoft.BingSearch",
    "Microsoft.GetHelp",
    "Microsoft.Getstarted",
    "Microsoft.MixedReality.Portal",
    "Microsoft.MicrosoftOfficeHub",
    "Microsoft.MicrosoftSolitaireCollection",
    "Microsoft.SkypeApp",
    "Microsoft.YourPhone",
    "Microsoft.ZuneMusic",
    "Microsoft.ZuneVideo",
    "Microsoft.WindowsFeedbackHub",
    "Microsoft.WindowsMaps",
    "Microsoft.People",
    "Microsoft.549981C3F5F10",  # Кортана
    "Microsoft.WindowsAlarms",
    "Microsoft.WindowsSoundRecorder",
    "Microsoft.Todos",
    "Microsoft.PowerAutomateDesktop",
    "Microsoft.Wallet",
    "Microsoft.OneConnect",
    "Microsoft.Messaging",
    "Microsoft.Print3D",
    "Microsoft.3DBuilder",
    "Microsoft.XboxApp",
    "Microsoft.XboxGamingOverlay",
    "Microsoft.XboxGameOverlay",
    "Microsoft.XboxIdentityProvider",
    "Microsoft.XboxSpeechToTextOverlay",
    "Clipchamp.Clipchamp",
    "MicrosoftTeams",
    "MSTeams",
)


def is_protected_appx(name: str) -> bool:
    low = name.lower()
    return any(low == p.lower() or low.startswith(p.lower() + ".") for p in PROTECTED_APPX)


def removable_appx(installed: Iterable[str]) -> list[str]:
    """Из установленных пакетов — только те, что есть в списке лишних и не защищены."""
    allowed = {b.lower() for b in BLOATWARE}
    return sorted({n for n in installed if n.lower() in allowed and not is_protected_appx(n)}, key=str.lower)


HIGH_PERF = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
PAGEFILE_MB = 4096
PAGEFILE_MIN_FREE = 12 * 1024**3
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

TELEMETRY_TASKS = (
    r"\Microsoft\Windows\Application Experience\Microsoft Compatibility Appraiser",
    r"\Microsoft\Windows\Application Experience\ProgramDataUpdater",
    r"\Microsoft\Windows\Customer Experience Improvement Program\Consolidator",
    r"\Microsoft\Windows\Customer Experience Improvement Program\UsbCeip",
    r"\Microsoft\Windows\Feedback\Siuf\DmClient",
)

_GUID_RE = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.I)


# --------------------------------------------------------------------------- #
# Система: все обращения к реестру и Windows собраны здесь и подменяются в тестах
# --------------------------------------------------------------------------- #
class System:
    """Настоящая Windows. Отсутствующее значение — None."""

    windows = True

    def read(self, hive: str, key: str, name: str) -> tuple[Any, int] | None:
        import winreg

        root = winreg.HKEY_LOCAL_MACHINE if hive == HKLM else winreg.HKEY_CURRENT_USER
        try:
            with winreg.OpenKey(root, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                value, typ = winreg.QueryValueEx(k, name)
                return value, typ
        except OSError:
            return None

    def write(self, hive: str, key: str, name: str, typ: int, value: Any) -> None:
        import winreg

        root = winreg.HKEY_LOCAL_MACHINE if hive == HKLM else winreg.HKEY_CURRENT_USER
        with winreg.CreateKeyEx(root, key, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
            if typ in (winreg.REG_BINARY,) and isinstance(value, list):
                value = bytes(value)
            if typ == winreg.REG_MULTI_SZ and isinstance(value, tuple):
                value = list(value)
            winreg.SetValueEx(k, name, 0, typ, value)

    def delete(self, hive: str, key: str, name: str) -> None:
        import winreg

        root = winreg.HKEY_LOCAL_MACHINE if hive == HKLM else winreg.HKEY_CURRENT_USER
        try:
            with winreg.OpenKey(root, key, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
                winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass

    def run(self, args: list[str], timeout: int = 60) -> tuple[int, str]:
        try:
            cp = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW, check=False)
        except Exception as exc:  # noqa: BLE001
            return -1, str(exc)
        raw = cp.stdout + cp.stderr
        for enc in ("utf-8", "cp866", "cp1251"):
            try:
                return cp.returncode, raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return cp.returncode, raw.decode("utf-8", "replace")

    def ps(self, script: str, timeout: int = 120) -> tuple[int, str]:
        prefix = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; "
        return self.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", prefix + script],
            timeout,
        )

    def is_admin(self) -> bool:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            return False

    def disk_free(self, drive: str = "C:\\") -> int | None:
        try:
            return shutil.disk_usage(drive).free
        except OSError:
            return None

    def refresh_ui(self) -> None:
        """Сообщить окнам, что параметры изменились (эффекты применяются без перезахода)."""
        with contextlib.suppress(Exception):
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            res = ctypes.c_ulong()
            for area in ("Environment", "Policy", None):
                user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, area, 0x0002, 3000, ctypes.byref(res))

    def data_dir(self) -> str:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "PCCleaner")


class NullSystem(System):
    """Не Windows (тесты, разработка): ничего не читает и не меняет."""

    windows = False

    def read(self, hive: str, key: str, name: str) -> tuple[Any, int] | None:
        return None

    def write(self, hive: str, key: str, name: str, typ: int, value: Any) -> None:
        raise OSError("доступно только в Windows")

    def delete(self, hive: str, key: str, name: str) -> None:
        raise OSError("доступно только в Windows")

    def run(self, args: list[str], timeout: int = 60) -> tuple[int, str]:
        return -1, "доступно только в Windows"

    def ps(self, script: str, timeout: int = 120) -> tuple[int, str]:
        return -1, "доступно только в Windows"

    def is_admin(self) -> bool:
        return False

    def disk_free(self, drive: str = "C:\\") -> int | None:
        return None

    def refresh_ui(self) -> None:
        pass


def default_system() -> System:
    return System() if IS_WINDOWS else NullSystem()


# --------------------------------------------------------------------------- #
# Действия твиков
# --------------------------------------------------------------------------- #
REG_DWORD, REG_SZ, REG_MULTI_SZ, REG_BINARY = 4, 1, 7, 3


@dataclass(frozen=True)
class Reg:
    hive: str
    key: str
    name: str
    value: Any
    typ: int = REG_DWORD
    absent_ok: bool = False  # True: значение по умолчанию уже «оптимальное», отсутствие = оптимизировано
    delete: bool = False  # True: оптимизация = удалить значение (value не используется)

    @property
    def id(self) -> str:
        return f"reg|{self.hive}|{self.key}|{self.name}".lower()

    @property
    def needs_admin(self) -> bool:
        return self.hive == HKLM


@dataclass(frozen=True)
class Svc:
    name: str
    start: int = 4  # 3 — вручную, 4 — отключена
    stop: bool = True

    @property
    def id(self) -> str:
        return f"svc|{self.name}".lower()

    @property
    def needs_admin(self) -> bool:
        return True


@dataclass(frozen=True)
class Task:
    path: str

    @property
    def id(self) -> str:
        return f"task|{self.path}".lower()

    @property
    def needs_admin(self) -> bool:
        return True


@dataclass(frozen=True)
class Hibernate:
    @property
    def id(self) -> str:
        return "hibernate"

    @property
    def needs_admin(self) -> bool:
        return True


@dataclass(frozen=True)
class Pagefile:
    @property
    def id(self) -> str:
        return "pagefile"

    @property
    def needs_admin(self) -> bool:
        return True


@dataclass(frozen=True)
class Power:
    guid: str = HIGH_PERF

    @property
    def id(self) -> str:
        return "power"

    @property
    def needs_admin(self) -> bool:
        return False


@dataclass(frozen=True)
class Appx:
    @property
    def id(self) -> str:
        return "appx"

    @property
    def needs_admin(self) -> bool:
        return False


Action = Reg | Svc | Task | Hibernate | Pagefile | Power | Appx


@dataclass(frozen=True)
class Tweak:
    id: str
    group: str
    title: str
    desc: str
    actions: tuple[Action, ...]
    reboot: bool = False
    note: str = ""

    @property
    def needs_admin(self) -> bool:
        return any(a.needs_admin for a in self.actions)


G_DISK = "Диск (HDD) и память"
G_UI = "Интерфейс и быстродействие"
G_BG = "Фон, телеметрия и игры"
G_UPD = "Обновления Windows"
G_EXTRA = "Встроенный хлам и лишние службы"

CDM = r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"

TWEAKS: tuple[Tweak, ...] = (
    Tweak(
        "disable_sysmain",
        G_DISK,
        "Отключить SysMain (Superfetch)",
        "SysMain заранее подгружает программы в память и постоянно читает диск. На HDD из-за этого "
        "диск загружен на 100% после включения. Отключение заметно ускоряет слабый ПК с HDD.",
        (Svc("SysMain"),),
    ),
    Tweak(
        "disable_wsearch",
        G_DISK,
        "Отключить индексацию поиска (Windows Search)",
        "Индексатор постоянно сканирует файлы и грузит HDD. Поиск в меню «Пуск» продолжит работать, "
        "но будет чуть медленнее.",
        (Svc("WSearch"),),
    ),
    Tweak(
        "disable_delivery_opt",
        G_DISK,
        "Отключить раздачу обновлений другим ПК",
        "Оптимизация доставки раздаёт скачанные обновления другим компьютерам через интернет и нагружает "
        "диск и сеть. Сами обновления Windows продолжают работать.",
        (
            Reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization", "DODownloadMode", 0),
            Reg(
                HKCU,
                r"Software\Microsoft\Windows\CurrentVersion\DeliveryOptimization",
                "SystemSettingsDownloadMode",
                0,
            ),
        ),
    ),
    Tweak(
        "disable_hibernation",
        G_DISK,
        "Отключить гибернацию",
        "Удаляет файл hiberfil.sys (обычно 2–4 ГБ) и прекращает запись в него. Обычный сон продолжит работать. "
        "«Быстрый запуск» выключится — загрузка может стать на пару секунд дольше.",
        (Hibernate(),),
    ),
    Tweak(
        "optimize_pagefile",
        G_DISK,
        f"Файл подкачки фиксированного размера ({PAGEFILE_MB} МБ)",
        "Файл подкачки перестаёт расти и уменьшаться, поэтому не фрагментируется на HDD. "
        "Применяется, только если на C: свободно не меньше 12 ГБ. Нужна перезагрузка.",
        (Pagefile(),),
        reboot=True,
    ),
    Tweak(
        "visual_effects_perf",
        G_UI,
        "Визуальные эффекты: лучшее быстродействие",
        "Выключает анимации, тени и плавную прокрутку, но оставляет сглаживание шрифтов и эскизы картинок — "
        "интерфейс остаётся чётким.",
        (
            Reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects", "VisualFXSetting", 3),
            Reg(HKCU, r"Control Panel\Desktop\WindowMetrics", "MinAnimate", "0", REG_SZ),
            Reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "TaskbarAnimations", 0),
            Reg(HKCU, r"Control Panel\Desktop", "DragFullWindows", "0", REG_SZ),
            Reg(HKCU, r"Control Panel\Desktop", "MenuShowDelay", "0", REG_SZ),
            Reg(
                HKCU,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
                "ListviewShadow",
                0,
            ),
            Reg(HKCU, r"Control Panel\Desktop", "FontSmoothing", "2", REG_SZ),
            Reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "IconsOnly", 0),
        ),
    ),
    Tweak(
        "disable_transparency",
        G_UI,
        "Отключить прозрачность",
        "Прозрачные панели «Пуск» и панели задач требуют ресурсов видеокарты. Без прозрачности слабой "
        "видеокарте легче.",
        (Reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "EnableTransparency", 0),),
    ),
    Tweak(
        "disable_widgets_tips",
        G_UI,
        "Отключить советы, рекламу и ленту новостей",
        "Убирает «Новости и интересы» на панели задач, подсказки Windows, предложения приложений, "
        "рекламу в меню «Пуск» и на экране блокировки.",
        (
            Reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Feeds", "ShellFeedsTaskbarViewMode", 2),
            Reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\Windows Feeds", "EnableFeeds", 0),
            Reg(HKCU, CDM, "SoftLandingEnabled", 0),
            Reg(HKCU, CDM, "SystemPaneSuggestionsEnabled", 0),
            Reg(HKCU, CDM, "SubscribedContent-338388Enabled", 0),
            Reg(HKCU, CDM, "SubscribedContent-338389Enabled", 0),
            Reg(HKCU, CDM, "SubscribedContent-338393Enabled", 0),
            Reg(HKCU, CDM, "SubscribedContent-310093Enabled", 0),
            Reg(HKCU, CDM, "SubscribedContent-338387Enabled", 0),
            Reg(HKCU, CDM, "SilentInstalledAppsEnabled", 0),
            Reg(
                HKCU,
                r"Software\Microsoft\Windows\CurrentVersion\UserProfileEngagement",
                "ScoobeSystemSettingEnabled",
                0,
            ),
            Reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\CloudContent", "DisableWindowsConsumerFeatures", 1),
        ),
    ),
    Tweak(
        "disable_bg_apps",
        G_BG,
        "Запретить фоновые приложения",
        "Приложения из Магазина перестают работать в фоне и тратить память и диск. "
        "Открытые программы работают как обычно.",
        (
            Reg(
                HKCU,
                r"Software\Microsoft\Windows\CurrentVersion\BackgroundAccessApplications",
                "GlobalUserDisabled",
                1,
            ),
            Reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Search", "BackgroundAppGlobalToggle", 0),
        ),
    ),
    Tweak(
        "disable_telemetry",
        G_BG,
        "Отключить телеметрию и сбор данных",
        "Останавливает службы диагностики (DiagTrack) и задачи сбора сведений о совместимости, которые "
        "нагружают процессор и HDD в фоне. Защитник Windows продолжает работать.",
        (
            Svc("DiagTrack"),
            Svc("dmwappushservice"),
            Reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry", 0),
            *(Task(t) for t in TELEMETRY_TASKS),
        ),
    ),
    Tweak(
        "disable_game_dvr",
        G_BG,
        "Отключить Xbox Game Bar и запись игр (Game DVR)",
        "Фоновая запись видео из игр вызывает подтормаживания в старых играх. Запись экрана через "
        "другие программы не затрагивается.",
        (
            Reg(HKCU, r"System\GameConfigStore", "GameDVR_Enabled", 0),
            Reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0),
            Reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\GameDVR", "AllowGameDVR", 0),
        ),
    ),
    Tweak(
        "high_perf_power",
        G_BG,
        "Схема питания «Высокая производительность»",
        "Процессор не снижает частоту ради экономии энергии — меньше задержек на слабом Core 2 Duo. "
        "Для ноутбука от батареи не рекомендуется.",
        (Power(),),
    ),
    Tweak(
        "wu_manual_mode",
        G_UPD,
        "Обновления Windows: уведомлять, скачивать вручную",
        "Windows сообщит о новых обновлениях, но не будет скачивать и ставить их сама в фоне. "
        "Служба обновлений и Защитник Windows остаются включёнными. Обновления можно ставить вручную "
        "в «Параметры → Обновление и безопасность».",
        (
            Reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU", "AUOptions", 2),
            Reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU", "NoAutoUpdate", 0),
            Reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU", "NoAutoRebootWithLoggedOnUsers", 1),
        ),
    ),
    Tweak(
        "remove_bloatware",
        G_EXTRA,
        "Удалить лишние встроенные приложения",
        "Удаляет для текущего пользователя Новости, Погоду, Xbox, Skype, Ваш телефон, Карты, Кортану и т.п. "
        "Калькулятор, Фотографии, Paint, Блокнот, Ножницы, Edge и Microsoft Store остаются. "
        "Откат из резервной копии удалённые приложения НЕ возвращает (их можно поставить из Microsoft Store).",
        (Appx(),),
        note="не возвращается откатом",
    ),
    Tweak(
        "disable_onedrive_autostart",
        G_EXTRA,
        "Убрать OneDrive из автозагрузки",
        "OneDrive не будет запускаться и синхронизироваться в фоне. Файлы OneDrive на диске не удаляются.",
        (
            Reg(
                HKCU,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                "OneDrive",
                None,
                REG_SZ,
                delete=True,
                absent_ok=True,
            ),
            Reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\OneDrive", "DisableFileSyncNGSC", 1),
        ),
    ),
    Tweak(
        "disable_xbox_services",
        G_EXTRA,
        "Службы Xbox — вручную",
        "Службы Xbox нужны только играм из Microsoft Store и приложению Xbox. Обычные старые игры работают без них.",
        (
            Svc("XblAuthManager", 3),
            Svc("XblGameSave", 3),
            Svc("XboxNetApiSvc", 3),
            Svc("XboxGipSvc", 3),
        ),
    ),
    Tweak(
        "disable_unused_sys_services",
        G_EXTRA,
        "Отключить факс, загрузку карт, удалённый реестр, отчёты об ошибках",
        "Службы Fax, MapsBroker, RemoteRegistry и WerSvc почти никогда не нужны дома, а удалённый реестр "
        "ещё и снижает безопасность.",
        (Svc("Fax"), Svc("MapsBroker"), Svc("RemoteRegistry"), Svc("WerSvc")),
    ),
    Tweak(
        "disable_print_spooler",
        G_EXTRA,
        "Отключить диспетчер печати — только если нет принтера/сканера",
        "Служба «Диспетчер печати» держит очередь печати. Если принтера и сканера нет, её можно отключить. "
        "Если позже понадобится принтер — откатите изменения.",
        (Svc("Spooler"),),
    ),
    Tweak(
        "disable_bluetooth",
        G_EXTRA,
        "Отключить Bluetooth — только если нет Bluetooth",
        "Служба поддержки Bluetooth (bthserv). На стационарном ПК без Bluetooth не нужна.",
        (Svc("bthserv"),),
    ),
)

TWEAK_BY_ID: dict[str, Tweak] = {t.id: t for t in TWEAKS}
GROUPS: tuple[str, ...] = tuple(dict.fromkeys(t.group for t in TWEAKS))

PRESET_RECOMMENDED = "recommended"
PRESET_SAFE = "safe"
PRESET_WIN11_SSD = "win11_ssd"
PRESET_NONE = "none"
PRESETS: dict[str, tuple[str, tuple[str, ...]]] = {
    PRESET_RECOMMENDED: ("Слабый ПК + HDD (Win10)", tuple(t.id for t in TWEAKS)),
    PRESET_SAFE: (
        "Только безопасный минимум",
        (
            "visual_effects_perf",
            "disable_bg_apps",
            "disable_game_dvr",
            "disable_widgets_tips",
            "disable_sysmain",
            "disable_delivery_opt",
            "disable_onedrive_autostart",
            "wu_manual_mode",
        ),
    ),
    PRESET_WIN11_SSD: (
        "ПК с SSD (Win10/11)",
        (
            "disable_delivery_opt",
            "disable_hibernation",
            "disable_widgets_tips",
            "disable_bg_apps",
            "disable_telemetry",
            "disable_game_dvr",
            "wu_manual_mode",
            "disable_unused_sys_services",
            "disable_xbox_services",
        ),
    ),
    PRESET_NONE: ("Снять все", ()),
}


SYSTEM_MEDIA_PS = (
    "$ErrorActionPreference='SilentlyContinue'; "
    "$n = (Get-Partition -DriveLetter C | Select-Object -First 1).DiskNumber; "
    "if ($n -ne $null) { (Get-PhysicalDisk | Where-Object { [int]$_.DeviceId -eq [int]$n } | "
    "Select-Object -First 1 | ForEach-Object { \"$($_.MediaType)|$($_.BusType)\" }) }"
)


def windows_version_name(build: int | None) -> str:
    if not build:
        return "неизвестно"
    return "Windows 11" if build >= 22000 else "Windows 10"


def _windows_build(system: System) -> int | None:
    if not getattr(system, "windows", True):
        return None
    got = system.read(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "CurrentBuildNumber")
    try:
        if got and got[0]:
            return int(str(got[0]).strip())
    except (TypeError, ValueError):
        pass
    try:
        return int(sys.getwindowsversion().build)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return None


def system_drive_media(system: System) -> str:
    """Тип физического диска, на котором лежит системный раздел C: («SSD», «HDD» или «неизвестно»)."""
    if not getattr(system, "windows", True):
        return "неизвестно"
    try:
        code, out = system.ps(SYSTEM_MEDIA_PS, 40)
    except Exception:  # noqa: BLE001
        return "неизвестно"
    text = (out or "").strip().upper()
    if code != 0 or not text:
        return "неизвестно"
    media, _sep, bus = text.partition("|")
    if "SSD" in media:
        return "SSD"
    if "HDD" in media:
        return "HDD"
    if "NVME" in bus:
        return "SSD"
    return "неизвестно"


def detect_profile(system: System) -> dict:
    """Windows 10/11, тип системного диска C: и рекомендуемый набор оптимизации."""
    build = _windows_build(system)
    media = system_drive_media(system)
    if media == "SSD":
        preset = PRESET_WIN11_SSD
    elif media == "HDD":
        preset = PRESET_RECOMMENDED
    else:
        preset = PRESET_SAFE
    win = windows_version_name(build)
    if media == "неизвестно":
        text = f"Определено: {win}, системный диск C: — тип неизвестен · рекомендован набор «{PRESETS[preset][0]}»"
    else:
        text = f"Определено: {win}, системный диск C: — {media} · рекомендован набор «{PRESETS[preset][0]}»"
    return {"windows": win, "build": build, "media": media, "preset": preset, "text": text}


def preset_ids(name: str) -> list[str]:
    return list(PRESETS[name][1])


# --------------------------------------------------------------------------- #
# Вспомогательное: службы, задачи, питание, файл подкачки
# --------------------------------------------------------------------------- #
SVC_KEY = r"SYSTEM\CurrentControlSet\Services" + "\\"
START_SC = {2: "auto", 3: "demand", 4: "disabled"}
_SAFE_SVC = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


def _int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return str(a).strip().lower() == str(b).strip().lower()
    if isinstance(a, bytes | bytearray) or isinstance(b, bytes | bytearray):
        return bytes(a) == bytes(b)
    if isinstance(a, list | tuple) or isinstance(b, list | tuple):
        return [str(x).lower() for x in a] == [str(x).lower() for x in b]
    return a == b


def service_start(sys_: System, name: str) -> int | None:
    got = sys_.read(HKLM, SVC_KEY + name, "Start")
    return _int(got[0]) if got else None


def task_file(path: str) -> str:
    windir = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
    return os.path.join(windir, "System32", "Tasks", *path.strip("\\").split("\\"))


def task_state(path: str, sys_: System | None = None) -> str:
    """'enabled', 'disabled' или 'missing'."""
    if sys_ is not None and hasattr(sys_, "task_state_override"):
        return sys_.task_state_override(path)  # type: ignore[attr-defined]
    fp = task_file(path)
    if not os.path.exists(fp):
        return "missing"
    try:
        with open(fp, "rb") as fh:
            raw = fh.read()
    except OSError:
        return "enabled"
    text = raw.decode("utf-16", "replace") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "replace")
    m = re.search(r"<Enabled>\s*(true|false)\s*</Enabled>", text, re.I)
    # <Enabled> встречается и в триггерах; выключенная задача имеет <Settings><Enabled>false
    settings = re.search(r"<Settings\b.*?</Settings>", text, re.I | re.S)
    if settings:
        m = re.search(r"<Enabled>\s*(true|false)\s*</Enabled>", settings.group(0), re.I)
        return "disabled" if m and m.group(1).lower() == "false" else "enabled"
    return "enabled"


def active_power_scheme(sys_: System) -> str:
    code, out = sys_.run(["powercfg", "/getactivescheme"], 20)
    m = _GUID_RE.search(out or "")
    return m.group(0).lower() if code == 0 and m else ""


def power_schemes(sys_: System) -> set[str]:
    code, out = sys_.run(["powercfg", "/list"], 20)
    return {g.lower() for g in _GUID_RE.findall(out or "")} if code == 0 else set()


def hibernate_enabled(sys_: System) -> bool | None:
    got = sys_.read(HKLM, r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled")
    return bool(_int(got[0])) if got else None


PF_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management"


def pagefile_state(sys_: System) -> tuple[bool, list[str]]:
    auto = sys_.read(HKLM, PF_KEY, "AutomaticManagedPagefile")
    pf = sys_.read(HKLM, PF_KEY, "PagingFiles")
    files = [str(x) for x in (pf[0] if pf else []) if str(x).strip()]
    if auto is not None:
        managed = bool(_int(auto[0]))
    else:
        managed = not files or all(re.search(r"\s0\s+0\s*$", f) or not re.search(r"\d", f) for f in files)
    return managed, files


def pagefile_is_fixed(files: list[str], managed: bool) -> bool:
    if managed:
        return False
    return any(re.fullmatch(rf"c:\\pagefile\.sys\s+{PAGEFILE_MB}\s+{PAGEFILE_MB}", f.strip(), re.I) for f in files)


def installed_appx(sys_: System) -> list[str] | None:
    code, out = sys_.ps("Get-AppxPackage | Select-Object -ExpandProperty Name", 120)
    if code != 0:
        return None
    names = [line.strip() for line in (out or "").splitlines()]
    return [n for n in names if n and ("." in n or n in ("MicrosoftTeams", "MSTeams"))]


# --------------------------------------------------------------------------- #
# Проверка состояния
# --------------------------------------------------------------------------- #
class _Missing:
    pass


MISSING = _Missing()


def _reg_status(sys_: System, a: Reg) -> str:
    got = sys_.read(a.hive, a.key, a.name)
    if a.delete:
        return OPTIMIZED if got is None else DEFAULT
    if got is None:
        return OPTIMIZED if a.absent_ok else DEFAULT
    return OPTIMIZED if _same(got[0], a.value) else DEFAULT


def _svc_status(sys_: System, a: Svc) -> str:
    start = service_start(sys_, a.name)
    if start is None:
        return UNSUPPORTED
    if a.start == 3:
        return OPTIMIZED if start in (3, 4) else DEFAULT
    return OPTIMIZED if start == 4 else DEFAULT


def _action_status(sys_: System, a: Action, cache: dict) -> str:
    if isinstance(a, Reg):
        return _reg_status(sys_, a)
    if isinstance(a, Svc):
        return _svc_status(sys_, a)
    if isinstance(a, Task):
        st = task_state(a.path, sys_)
        return UNSUPPORTED if st == "missing" else OPTIMIZED if st == "disabled" else DEFAULT
    if isinstance(a, Hibernate):
        en = hibernate_enabled(sys_)
        return DEFAULT if en is None else (DEFAULT if en else OPTIMIZED)
    if isinstance(a, Pagefile):
        managed, files = pagefile_state(sys_)
        return OPTIMIZED if pagefile_is_fixed(files, managed) else DEFAULT
    if isinstance(a, Power):
        if "power" not in cache:
            cache["power"] = active_power_scheme(sys_)
        cur = cache["power"]
        if not cur:
            return DEFAULT
        return OPTIMIZED if cur == a.guid else DEFAULT
    if isinstance(a, Appx):
        if "appx" not in cache:
            cache["appx"] = installed_appx(sys_)
        inst = cache["appx"]
        if inst is None:
            return DEFAULT
        left = removable_appx(inst)
        cache["appx_left"] = left
        return OPTIMIZED if not left else DEFAULT
    return ERROR


def check_all_tweaks(system: System | None = None) -> dict[str, str]:
    """{id твика: optimized | default | unsupported | error}."""
    sys_ = system or default_system()
    out: dict[str, str] = {}
    if not getattr(sys_, "windows", True):
        return {t.id: UNSUPPORTED for t in TWEAKS}
    cache: dict = {}
    for t in TWEAKS:
        try:
            sts = [_action_status(sys_, a, cache) for a in t.actions]
        except Exception:  # noqa: BLE001
            out[t.id] = ERROR
            continue
        known = [s for s in sts if s != UNSUPPORTED]
        if not known:
            out[t.id] = UNSUPPORTED
        elif all(s == OPTIMIZED for s in known):
            out[t.id] = OPTIMIZED
        elif any(s == OPTIMIZED for s in known):
            out[t.id] = PARTIAL
        else:
            out[t.id] = DEFAULT
    out["_appx_left"] = cache.get("appx_left")  # type: ignore[assignment]
    return out


# --------------------------------------------------------------------------- #
# Резервные копии
# --------------------------------------------------------------------------- #
def backups_dir(system: System | None = None) -> str:
    return os.path.join((system or default_system()).data_dir(), "backups")


def list_backups(system: System | None = None) -> list[str]:
    d = backups_dir(system)
    try:
        names = [n for n in os.listdir(d) if re.fullmatch(r"win10_opt_\d{8}_\d{6}(_\d+)?\.json", n)]
    except OSError:
        return []
    return [os.path.join(d, n) for n in sorted(names, reverse=True)]


def latest_backup(system: System | None = None) -> str | None:
    d = backups_dir(system)
    ptr = os.path.join(d, "win10_opt_latest.txt")
    try:
        with open(ptr, encoding="utf-8") as fh:
            name = fh.read().strip()
        path = os.path.join(d, name)
        if name and os.path.isfile(path):
            return path
    except OSError:
        pass
    items = list_backups(system)
    # последняя копия, которая ещё не откатывалась
    for p in items:
        try:
            with open(p, encoding="utf-8") as fh:
                if not json.load(fh).get("rolled_back"):
                    return p
        except (OSError, ValueError):
            continue
    return items[0] if items else None


def _enc(value: Any) -> Any:
    if isinstance(value, bytes | bytearray):
        return {"__b64__": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, tuple):
        return list(value)
    return value


def _dec(value: Any) -> Any:
    if isinstance(value, dict) and "__b64__" in value:
        return base64.b64decode(value["__b64__"])
    return value


def _snapshot(sys_: System, a: Action) -> dict | None:
    """Исходное состояние одного действия; None — сохранять нечего (нет в системе)."""
    if isinstance(a, Reg):
        got = sys_.read(a.hive, a.key, a.name)
        return {
            "kind": "reg",
            "id": a.id,
            "hive": a.hive,
            "key": a.key,
            "name": a.name,
            "existed": got is not None,
            "type": got[1] if got else a.typ,
            "value": _enc(got[0]) if got else None,
        }
    if isinstance(a, Svc):
        start = service_start(sys_, a.name)
        if start is None:
            return None
        delayed = sys_.read(HKLM, SVC_KEY + a.name, "DelayedAutostart")
        return {
            "kind": "svc",
            "id": a.id,
            "name": a.name,
            "start": start,
            "delayed": bool(_int(delayed[0])) if delayed else False,
        }
    if isinstance(a, Task):
        st = task_state(a.path, sys_)
        return None if st == "missing" else {"kind": "task", "id": a.id, "path": a.path, "enabled": st == "enabled"}
    if isinstance(a, Hibernate):
        en = hibernate_enabled(sys_)
        return {"kind": "hibernate", "id": a.id, "enabled": True if en is None else en}
    if isinstance(a, Pagefile):
        managed, files = pagefile_state(sys_)
        auto = sys_.read(HKLM, PF_KEY, "AutomaticManagedPagefile")
        return {
            "kind": "pagefile",
            "id": a.id,
            "auto_existed": auto is not None,
            "auto": _int(auto[0]) if auto else None,
            "managed": managed,
            "files": files,
            "pf_existed": sys_.read(HKLM, PF_KEY, "PagingFiles") is not None,
        }
    if isinstance(a, Power):
        return {"kind": "power", "id": a.id, "guid": active_power_scheme(sys_)}
    if isinstance(a, Appx):
        inst = installed_appx(sys_) or []
        return {"kind": "appx", "id": a.id, "packages": removable_appx(inst), "restorable": False}
    return None


def _previous_items(system: System) -> dict[str, dict]:
    """Записи из ещё не откаченных копий: при повторном применении сохраняем самое первое состояние."""
    out: dict[str, dict] = {}
    for p in reversed(list_backups(system)):
        try:
            with open(p, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if data.get("rolled_back"):
            continue
        for item in data.get("items", []):
            out.setdefault(item.get("id", ""), item)
    return out


def save_backup(system: System, tweaks: list[Tweak], restore_point: str = "") -> str:
    d = backups_dir(system)
    os.makedirs(d, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(d, f"win10_opt_{stamp}.json")
    i = 1
    while os.path.exists(path):
        path = os.path.join(d, f"win10_opt_{stamp}_{i}.json")
        i += 1
    previous = _previous_items(system)
    items: list[dict] = []
    seen: set[str] = set()
    for t in tweaks:
        for a in t.actions:
            if a.id in seen:
                continue
            seen.add(a.id)
            snap = previous.get(a.id) or _snapshot(system, a)
            if snap is not None:
                items.append(dict(snap, tweak=t.id))
    data = {
        "format": 1,
        "program": "PC Cleaner 2.6 — оптимизация Win10",
        "created": datetime.now().isoformat(timespec="seconds"),
        "tweaks": [t.id for t in tweaks],
        "restore_point": restore_point,
        "items": items,
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    with open(os.path.join(d, "win10_opt_latest.txt"), "w", encoding="utf-8") as fh:
        fh.write(os.path.basename(path))
    return path


# --------------------------------------------------------------------------- #
# Точка восстановления
# --------------------------------------------------------------------------- #
def create_restore_point(system: System, description: str = "PC Cleaner: перед оптимизацией Win10") -> tuple[bool, str]:
    """(успех, пояснение). Если защита системы выключена — не ошибка применения, просто сообщаем."""
    safe = description.replace("'", "")
    script = (
        "$ErrorActionPreference='Stop'; try { "
        "$before=@(Get-ComputerRestorePoint -ErrorAction SilentlyContinue).Count; "
        f"Checkpoint-Computer -Description '{safe}' -RestorePointType 'MODIFY_SETTINGS' -WarningVariable w "
        "-WarningAction SilentlyContinue; "
        "$after=@(Get-ComputerRestorePoint -ErrorAction SilentlyContinue).Count; "
        "if($after -gt $before){'CREATED'} elseif($w){'WARN: ' + (($w | Out-String).Trim())} else {'NOCHANGE'} "
        "} catch { 'ERR: ' + $_.Exception.Message }"
    )
    code, out = system.ps(script, 300)
    text = (out or "").strip()
    if "CREATED" in text:
        return True, "Точка восстановления создана."
    if "NOCHANGE" in text:
        return True, "Windows не создала новую точку: одна уже была создана за последние сутки."
    if "WARN" in text:
        return False, "Точка восстановления не создана: " + text.split("WARN:", 1)[-1].strip()
    msg = text.split("ERR:", 1)[-1].strip() if "ERR:" in text else (text or f"код {code}")
    low = msg.lower()
    if "disabled" in low or "отключ" in low or "80070422" in low:
        return False, "Защита системы (точки восстановления) выключена в Windows."
    return False, "Точка восстановления не создана: " + msg[:300]


# --------------------------------------------------------------------------- #
# Применение
# --------------------------------------------------------------------------- #
ProgressCb = Callable[..., None]


def _progress(cb: ProgressCb | None, done: int, total: int, text: str) -> None:
    if cb is None:
        return
    with contextlib.suppress(Exception):
        cb(done, total, text)


def _log_line(system: System, text: str) -> None:
    with contextlib.suppress(OSError):
        d = system.data_dir()
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "win10_opt.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")


def _set_service_start(sys_: System, name: str, start: int, delayed: bool = False) -> str | None:
    if name.lower() in PROTECTED_SERVICES:
        return "служба защищена и не изменяется"
    if not _SAFE_SVC.match(name):
        return "непонятное имя службы"
    mode = "delayed-auto" if start == 2 and delayed else START_SC.get(start, "demand")
    code, out = sys_.run(["sc.exe", "config", name, "start=", mode], 30)
    return None if code == 0 else f"sc.exe config {name}: код {code} {out.strip()[:120]}"


def _apply_action(sys_: System, a: Action, admin: bool) -> tuple[str, str]:
    """('applied' | 'skipped', пояснение). Исключение — ошибка."""
    if a.needs_admin and not admin:
        return "skipped", "нужны права администратора"
    if isinstance(a, Reg):
        if a.delete:
            if sys_.read(a.hive, a.key, a.name) is None:
                return "skipped", "уже нет"
            sys_.delete(a.hive, a.key, a.name)
            return "applied", ""
        sys_.write(a.hive, a.key, a.name, a.typ, a.value)
        return "applied", ""
    if isinstance(a, Svc):
        if a.name.lower() in PROTECTED_SERVICES:
            return "skipped", "служба защищена"
        start = service_start(sys_, a.name)
        if start is None:
            return "skipped", "службы нет в системе"
        if a.stop:
            sys_.run(["sc.exe", "stop", a.name], 30)  # ошибка «не запущена» не важна
        if start == a.start or (a.start == 3 and start == 4):
            return "applied", "уже настроена"
        err = _set_service_start(sys_, a.name, a.start)
        if err:
            raise OSError(err)
        return "applied", ""
    if isinstance(a, Task):
        st = task_state(a.path, sys_)
        if st == "missing":
            return "skipped", "задачи нет в системе"
        if st == "disabled":
            return "skipped", "уже отключена"
        code, out = sys_.run(["schtasks", "/Change", "/TN", a.path, "/Disable"], 30)
        if code != 0:
            raise OSError(f"schtasks {a.path}: код {code} {out.strip()[:120]}")
        return "applied", ""
    if isinstance(a, Hibernate):
        code, out = sys_.run(["powercfg", "/h", "off"], 60)
        if code != 0:
            raise OSError(f"powercfg /h off: код {code} {out.strip()[:120]}")
        return "applied", ""
    if isinstance(a, Pagefile):
        managed, files = pagefile_state(sys_)
        if pagefile_is_fixed(files, managed):
            return "skipped", "уже фиксированный"
        free = sys_.disk_free("C:\\")
        if free is None or free < PAGEFILE_MIN_FREE:
            gb = f"{free / 1024**3:.1f} ГБ" if free is not None else "неизвестно"
            return "skipped", f"на C: свободно {gb}, нужно не меньше 12 ГБ"
        sys_.write(HKLM, PF_KEY, "AutomaticManagedPagefile", REG_DWORD, 0)
        sys_.write(HKLM, PF_KEY, "PagingFiles", REG_MULTI_SZ, [rf"C:\pagefile.sys {PAGEFILE_MB} {PAGEFILE_MB}"])
        return "applied", ""
    if isinstance(a, Power):
        schemes = power_schemes(sys_)
        if a.guid not in schemes:
            sys_.run(["powercfg", "-duplicatescheme", a.guid], 30)
        code, out = sys_.run(["powercfg", "/setactive", a.guid], 30)
        if code != 0:
            raise OSError(f"powercfg /setactive: код {code} {out.strip()[:120]}")
        return "applied", ""
    if isinstance(a, Appx):
        inst = installed_appx(sys_)
        if inst is None:
            raise OSError("не удалось получить список встроенных приложений")
        names = removable_appx(inst)
        if not names:
            return "skipped", "лишних приложений не найдено"
        quoted = ",".join("'" + n.replace("'", "") + "'" for n in names)
        script = (
            f"$list=@({quoted}); $done=@(); $bad=@(); foreach($n in $list){{ try {{ "
            "Get-AppxPackage -Name $n -ErrorAction Stop | Remove-AppxPackage -ErrorAction Stop; $done+=$n "
            "} catch { $bad+=$n } }; "
            "'REMOVED:' + ($done -join ','); 'FAILED:' + ($bad -join ',')"
        )
        code, out = sys_.ps(script, 600)
        m = re.search(r"FAILED:(.*)", out or "")
        failed = [x.strip() for x in (m.group(1).split(",") if m else []) if x.strip()]
        if code != 0 and not m:
            raise OSError(f"PowerShell: код {code} {(out or '').strip()[:200]}")
        if failed and len(failed) == len(names):
            raise OSError("не удалось удалить: " + ", ".join(failed))
        return "applied", (
            f"удалено {len(names) - len(failed)}; не удалось: {', '.join(failed)}"
            if failed
            else f"удалено приложений: {len(names)}"
        )
    return "skipped", "неизвестное действие"


@dataclass
class ApplyResult:
    applied: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    backup_path: str | None = None
    reboot_recommended: bool = False
    restore_point: str = ""
    log: list[str] = field(default_factory=list)
    cancelled: bool = False

    def as_dict(self) -> dict:
        return {
            "applied": self.applied,
            "skipped": self.skipped,
            "errors": self.errors,
            "backup_path": self.backup_path,
            "reboot_recommended": self.reboot_recommended,
            "restore_point": self.restore_point,
            "log": self.log,
            "cancelled": self.cancelled,
        }


def apply_tweaks(
    selected_ids: Iterable[str],
    create_restore_point_: bool = True,
    progress_cb: ProgressCb | None = None,
    system: System | None = None,
    is_admin: bool | None = None,
    cancel: Any = None,
) -> dict:
    """Применить выбранные твики. Перед изменением сохраняет исходное состояние в JSON."""
    sys_ = system or default_system()
    res = ApplyResult()

    def log(text: str) -> None:
        res.log.append(text)
        _log_line(sys_, text)

    if not getattr(sys_, "windows", True):
        res.errors.append(("", "Оптимизация доступна только в Windows."))
        return res.as_dict()
    admin = sys_.is_admin() if is_admin is None else bool(is_admin)
    wanted = [i for i in dict.fromkeys(selected_ids) if i in TWEAK_BY_ID]
    tweaks = [TWEAK_BY_ID[i] for i in wanted]
    if not tweaks:
        res.errors.append(("", "Ничего не выбрано."))
        return res.as_dict()

    if create_restore_point_:
        if not admin:
            res.restore_point = "Точка восстановления не создана: нужны права администратора."
        else:
            _progress(progress_cb, 0, len(tweaks), "Создаю точку восстановления…")
            ok, msg = create_restore_point(sys_)
            res.restore_point = msg
        log(res.restore_point)

    try:
        res.backup_path = save_backup(sys_, tweaks, res.restore_point)
        log(f"Резервная копия исходных настроек: {res.backup_path}")
    except OSError as exc:
        res.errors.append(("", f"Не удалось сохранить резервную копию ({exc}). Ничего не изменено."))
        log(res.errors[-1][1])
        return res.as_dict()

    total = len(tweaks)
    for n, t in enumerate(tweaks, 1):
        if cancel is not None and cancel.is_set():
            res.cancelled = True
            log("Остановлено пользователем.")
            break
        _progress(progress_cb, n - 1, total, f"{t.title}…")
        states: list[str] = []
        notes: list[str] = []
        errs: list[str] = []
        for a in t.actions:
            try:
                st, note = _apply_action(sys_, a, admin)
            except Exception as exc:  # noqa: BLE001
                st, note = "error", str(exc) or type(exc).__name__
            states.append(st)
            if note:
                notes.append(note)
            if st == "error":
                errs.append(note)
        if errs:
            res.errors.append((t.id, "; ".join(errs)))
            log(f"ОШИБКА  {t.title}: {'; '.join(errs)}")
        elif "applied" in states:
            res.applied.append(t.id)
            if t.reboot:
                res.reboot_recommended = True
            extra = "; ".join(dict.fromkeys(n for n in notes if n not in ("уже нет",)))
            log(f"OK      {t.title}" + (f" ({extra})" if extra else ""))
        else:
            why = "; ".join(dict.fromkeys(notes)) or "пропущено"
            res.skipped.append((t.id, why))
            log(f"ПРОПУСК {t.title}: {why}")
    with contextlib.suppress(Exception):
        sys_.refresh_ui()
    _progress(progress_cb, total, total, "Готово.")
    return res.as_dict()


# --------------------------------------------------------------------------- #
# Откат
# --------------------------------------------------------------------------- #
def _restore_item(sys_: System, item: dict, admin: bool) -> tuple[str, str]:
    kind = item.get("kind")
    if kind == "reg":
        if item["hive"] == HKLM and not admin:
            return "skipped", "нужны права администратора"
        if item.get("existed"):
            sys_.write(item["hive"], item["key"], item["name"], int(item.get("type") or REG_DWORD), _dec(item["value"]))
        else:
            sys_.delete(item["hive"], item["key"], item["name"])
        return "restored", ""
    if kind == "svc":
        if not admin:
            return "skipped", "нужны права администратора"
        name = item["name"]
        if name.lower() in PROTECTED_SERVICES:
            return "skipped", "служба защищена"
        start = int(item.get("start", 3))
        err = _set_service_start(sys_, name, start, bool(item.get("delayed")))
        if err:
            raise OSError(err)
        if start == 2:
            sys_.run(["sc.exe", "start", name], 30)
        return "restored", ""
    if kind == "task":
        if not admin:
            return "skipped", "нужны права администратора"
        if item.get("enabled"):
            code, out = sys_.run(["schtasks", "/Change", "/TN", item["path"], "/Enable"], 30)
            if code != 0:
                raise OSError(f"schtasks {item['path']}: код {code}")
        return "restored", ""
    if kind == "hibernate":
        if not admin:
            return "skipped", "нужны права администратора"
        if item.get("enabled", True):
            code, out = sys_.run(["powercfg", "/h", "on"], 60)
            if code != 0:
                raise OSError(f"powercfg /h on: код {code}")
        return "restored", ""
    if kind == "pagefile":
        if not admin:
            return "skipped", "нужны права администратора"
        if item.get("auto_existed"):
            sys_.write(HKLM, PF_KEY, "AutomaticManagedPagefile", REG_DWORD, int(item.get("auto") or 0))
        else:
            sys_.delete(HKLM, PF_KEY, "AutomaticManagedPagefile")
        files = list(item.get("files") or [])
        if files:
            sys_.write(HKLM, PF_KEY, "PagingFiles", REG_MULTI_SZ, files)
        elif not item.get("managed"):
            sys_.delete(HKLM, PF_KEY, "PagingFiles")
        elif not item.get("files") and not item.get("pf_existed", True):
            # изначально записи о файле подкачки не было (управлялся системой) — убрать наш фиксированный
            sys_.delete(HKLM, PF_KEY, "PagingFiles")
        return "restored", ""
    if kind == "power":
        guid = str(item.get("guid") or "")
        if not _GUID_RE.fullmatch(guid):
            return "skipped", "прежняя схема питания неизвестна"
        code, out = sys_.run(["powercfg", "/setactive", guid], 30)
        if code != 0:
            raise OSError(f"powercfg /setactive: код {code}")
        return "restored", ""
    if kind == "appx":
        pkgs = item.get("packages") or []
        return "skipped", ("удалённые приложения не возвращаются откатом" + (f" ({len(pkgs)})" if pkgs else ""))
    return "skipped", "неизвестная запись"


def rollback_backup(
    backup_path: str | None = None,
    progress_cb: ProgressCb | None = None,
    system: System | None = None,
    is_admin: bool | None = None,
) -> dict:
    """Вернуть настройки из резервной копии JSON (по умолчанию — последней не откаченной)."""
    sys_ = system or default_system()
    res: dict = {
        "restored": [],
        "skipped": [],
        "errors": [],
        "backup_path": None,
        "reboot_recommended": False,
        "log": [],
    }
    if not getattr(sys_, "windows", True):
        res["errors"].append(("", "Откат доступен только в Windows."))
        return res
    path = backup_path or latest_backup(sys_)
    if not path or not os.path.isfile(path):
        res["errors"].append(("", "Резервная копия не найдена: откатывать нечего."))
        return res
    res["backup_path"] = path
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        res["errors"].append(("", f"Не удалось прочитать резервную копию: {exc}"))
        return res
    admin = sys_.is_admin() if is_admin is None else bool(is_admin)
    items = list(data.get("items", []))
    for n, item in enumerate(items, 1):
        label = item.get("tweak") or item.get("id") or ""
        title = TWEAK_BY_ID[label].title if label in TWEAK_BY_ID else label
        _progress(progress_cb, n - 1, len(items), f"Возвращаю: {title}…")
        try:
            st, note = _restore_item(sys_, item, admin)
        except Exception as exc:  # noqa: BLE001
            st, note = "error", str(exc) or type(exc).__name__
        if st == "restored":
            res["restored"].append(item.get("id"))
            if item.get("kind") == "pagefile":
                res["reboot_recommended"] = True
        elif st == "skipped":
            res["skipped"].append((item.get("id"), note))
        else:
            res["errors"].append((item.get("id"), note))
        res["log"].append(f"{st.upper():8} {item.get('id')}" + (f": {note}" if note else ""))
    if not res["errors"] and not any("администратора" in n for _i, n in res["skipped"]):
        data["rolled_back"] = datetime.now().isoformat(timespec="seconds")
        with contextlib.suppress(OSError):
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            ptr = os.path.join(backups_dir(sys_), "win10_opt_latest.txt")
            if os.path.exists(ptr):
                os.remove(ptr)
    with contextlib.suppress(Exception):
        sys_.refresh_ui()
    for line in res["log"]:
        _log_line(sys_, "ОТКАТ " + line)
    _progress(progress_cb, len(items), len(items), "Откат завершён.")
    return res


def summary_counts(statuses: dict[str, str]) -> tuple[int, int]:
    """(оптимизировано, всего доступных)."""
    vals = [statuses.get(t.id, DEFAULT) for t in TWEAKS]
    avail = [v for v in vals if v != UNSUPPORTED]
    return sum(1 for v in avail if v == OPTIMIZED), len(avail)


__all__ = [
    "TWEAKS",
    "PRESETS",
    "apply_tweaks",
    "rollback_backup",
    "check_all_tweaks",
    "list_backups",
    "latest_backup",
]
