"""Белый список категорий очистки (системные и браузеры).

Каждая категория — это набор конкретных папок (``RootSpec``) внутри известных
мусорных мест. Ничего вне этих папок программа удалить не может.
"""

from __future__ import annotations

from dataclasses import dataclass

HOUR = 3600
DAY = 24 * HOUR


@dataclass(frozen=True)
class RootSpec:
    """Одна разрешённая папка. ``parts`` могут содержать маски (``Profile *``)."""

    base: str  # имя поля Env: temp, windir, localappdata, appdata, programdata, steam, downloads
    parts: tuple[str, ...] = ()
    patterns: tuple[str, ...] | None = None  # None — всё внутри; иначе только файлы по маске
    recursive: bool = True
    min_age: int | None = None  # секунд; None — берётся из категории
    requires_admin: bool = False
    required_names: tuple[str, ...] | None = None  # допустимое имя конечной папки (нижний регистр)


@dataclass(frozen=True)
class Category:
    id: str
    title: str
    description: str
    roots: tuple[RootSpec, ...] = ()
    min_age: int = 0
    default_checked: bool = True
    warning: str = ""
    processes: tuple[str, ...] = ()  # если запущен любой — категорию не чистим
    kind: str = "files"  # "files" | "recycle"
    recycle_only: bool = False  # удалять только в Корзину (можно восстановить)
    group: str = "Система"
    report_only: str = ""  # только показываем размер: почему не удаляем

    @property
    def requires_admin(self) -> bool:
        return bool(self.roots) and all(r.requires_admin for r in self.roots)

    @property
    def partly_admin(self) -> bool:
        return any(r.requires_admin for r in self.roots) and not self.requires_admin


_CHROMIUM_CACHES = ("Cache", "Code Cache", "GPUCache")


def _chromium_roots(*vendor: str) -> tuple[RootSpec, ...]:
    out = []
    for profile in ("Default", "Profile *", "Guest Profile"):
        for cache in _CHROMIUM_CACHES:
            out.append(RootSpec("localappdata", (*vendor, "User Data", profile, cache)))
    return tuple(out)


def _opera_roots() -> tuple[RootSpec, ...]:
    out = []
    for base in ("localappdata", "appdata"):
        for cache in _CHROMIUM_CACHES:
            out.append(RootSpec(base, ("Opera Software", "Opera *", cache)))
            out.append(RootSpec(base, ("Opera Software", "Opera *", "Default", cache)))
    return tuple(out)


_WER_ADMIN = ("Microsoft", "Windows", "WER")

SYSTEM_CATEGORIES: tuple[Category, ...] = (
    Category(
        "user_temp",
        "Временные файлы пользователя",
        "Папка %TEMP%. Файлы моложе 1 часа не трогаются — их могут использовать запущенные программы.",
        roots=(RootSpec("temp", (), required_names=("temp", "tmp")),),
        min_age=HOUR,
    ),
    Category(
        "win_temp",
        "Временные файлы Windows",
        "Папка Windows\\Temp. Файлы моложе 1 часа не трогаются.",
        roots=(RootSpec("windir", ("Temp",), requires_admin=True, required_names=("temp",)),),
        min_age=HOUR,
    ),
    Category(
        "recycle",
        "Корзина",
        "Корзины всех дисков. Очищается средствами Windows; восстановить файлы потом нельзя.",
        kind="recycle",
        default_checked=False,
        warning="Из корзины файлы не восстановить. Проверьте её перед очисткой.",
    ),
    Category(
        "thumbcache",
        "Кэш эскизов Проводника",
        "Файлы thumbcache_*.db. Windows пересоздаст их сама; часть файлов может быть занята Проводником.",
        roots=(
            RootSpec(
                "localappdata",
                ("Microsoft", "Windows", "Explorer"),
                patterns=("thumbcache_*.db",),
                recursive=False,
            ),
        ),
    ),
    Category(
        "wer",
        "Отчёты об ошибках и дампы падений",
        "CrashDumps, отчёты WER (ReportArchive/ReportQueue), Minidump.",
        roots=(
            RootSpec("localappdata", ("CrashDumps",)),
            RootSpec("localappdata", (*_WER_ADMIN, "ReportArchive")),
            RootSpec("localappdata", (*_WER_ADMIN, "ReportQueue")),
            RootSpec("programdata", (*_WER_ADMIN, "ReportArchive"), requires_admin=True),
            RootSpec("programdata", (*_WER_ADMIN, "ReportQueue"), requires_admin=True),
            RootSpec("windir", ("Minidump",), requires_admin=True, patterns=("*.dmp",), recursive=False),
        ),
        min_age=HOUR,
    ),
    Category(
        "browser_chrome",
        "Кэш Google Chrome",
        "Только Cache, Code Cache и GPUCache. Пароли, куки, история и закладки не затрагиваются.",
        roots=_chromium_roots("Google", "Chrome"),
        processes=("chrome.exe",),
    ),
    Category(
        "browser_edge",
        "Кэш Microsoft Edge",
        "Только Cache, Code Cache и GPUCache. Пароли, куки, история и закладки не затрагиваются.",
        roots=_chromium_roots("Microsoft", "Edge"),
        processes=("msedge.exe",),
    ),
    Category(
        "browser_yandex",
        "Кэш Яндекс Браузера",
        "Только Cache, Code Cache и GPUCache. Пароли, куки, история и закладки не затрагиваются.",
        roots=_chromium_roots("Yandex", "YandexBrowser"),
        processes=("browser.exe",),
    ),
    Category(
        "browser_opera",
        "Кэш Opera / Opera GX",
        "Только Cache, Code Cache и GPUCache. Пароли, куки, история и закладки не затрагиваются.",
        roots=_opera_roots(),
        processes=("opera.exe",),
    ),
    Category(
        "browser_firefox",
        "Кэш Firefox",
        "Только папка cache2 в профилях. Пароли, куки, история и закладки не затрагиваются.",
        roots=(RootSpec("localappdata", ("Mozilla", "Firefox", "Profiles", "*", "cache2")),),
        processes=("firefox.exe",),
    ),
    Category(
        "shader_cache",
        "Кэш шейдеров (DirectX / NVIDIA / AMD)",
        "D3DSCache, NVIDIA DXCache и GLCache, AMD DxCache. Пересоздаётся; первый запуск игр может быть чуть дольше.",
        roots=(
            RootSpec("localappdata", ("D3DSCache",)),
            RootSpec("localappdata", ("NVIDIA", "DXCache")),
            RootSpec("localappdata", ("NVIDIA", "GLCache")),
            RootSpec("localappdata", ("AMD", "DxCache")),
        ),
        default_checked=False,
        min_age=HOUR,
    ),
    Category(
        "wu_download",
        "Кэш обновлений Windows",
        "Windows\\SoftwareDistribution\\Download — уже скачанные обновления.",
        roots=(
            RootSpec(
                "windir",
                ("SoftwareDistribution", "Download"),
                requires_admin=True,
                required_names=("download",),
            ),
        ),
        report_only="чистится через «Очистку диска» Windows",
        default_checked=False,
        warning=(
            "Не чистите, пока Windows ставит обновления. Неустановленные обновления "
            "будут скачаны заново. Службы Windows программа не останавливает."
        ),
    ),
    Category(
        "old_logs",
        "Старые журналы (старше 30 дней)",
        "Журналы CBS, DISM и Debug в Windows\\Logs. Свежие журналы не трогаются.",
        roots=(
            RootSpec("windir", ("Logs", "CBS"), patterns=("*.log", "*.cab"), recursive=False, requires_admin=True),
            RootSpec("windir", ("Logs", "DISM"), patterns=("*.log",), recursive=False, requires_admin=True),
            RootSpec("windir", ("Debug",), patterns=("*.log",), recursive=False, requires_admin=True),
        ),
        min_age=30 * DAY,
    ),
    Category(
        "prefetch",
        "Prefetch (необязательно)",
        "Windows\\Prefetch, файлы *.pf. Обычно чистить НЕ нужно.",
        roots=(RootSpec("windir", ("Prefetch",), patterns=("*.pf",), recursive=False, requires_admin=True),),
        default_checked=False,
        warning=(
            "Prefetch ускоряет запуск программ. После очистки первые запуски станут "
            "медленнее, пока Windows не соберёт данные заново. Пользы почти нет."
        ),
    ),
)
