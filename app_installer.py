"""«Установщик программ»: проверенный набор программ через winget и программы Den4ik2442 с GitHub Releases.

* winget: установка по точному идентификатору пакета (winget install --id ... -e), без вопросов.
* GitHub: PC Monitor скачивается только по HTTPS с github.com / серверов файлов релизов GitHub,
  SHA-256 сверяется с SHA256SUMS.txt из релиза; без совпадения файл удаляется.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

CREATE_NO_WINDOW = 0x08000000

CAT_BROWSERS = "Браузеры"
CAT_BASE = "Базовый софт и офис"
CAT_USEFUL = "Общение и полезное"
CAT_OWN = "Утилиты Den4ik2442"
CATEGORIES = (CAT_BROWSERS, CAT_BASE, CAT_USEFUL, CAT_OWN)

STORE_APP_INSTALLER = "ms-windows-store://pdp/?ProductId=9NBLGGH4NNS1"

Runner = Callable[[list[str]], tuple[int, str]]


@dataclass(frozen=True)
class AppItem:
    key: str
    name: str
    desc: str
    category: str
    winget_id: str = ""
    github_repo: str = ""
    preset: bool = False
    detect_paths: tuple[str, ...] = ()  # относительно Program Files / LocalAppData, для проверки без winget


CATALOG: tuple[AppItem, ...] = (
    AppItem(
        "chrome",
        "Google Chrome",
        "Быстрый браузер Google с синхронизацией закладок.",
        CAT_BROWSERS,
        "Google.Chrome",
        preset=True,
        detect_paths=(r"Google\Chrome\Application\chrome.exe",),
    ),
    AppItem(
        "firefox",
        "Mozilla Firefox",
        "Браузер Mozilla, бережёт память на слабых ПК.",
        CAT_BROWSERS,
        "Mozilla.Firefox",
        detect_paths=(r"Mozilla Firefox\firefox.exe",),
    ),
    AppItem(
        "brave",
        "Brave",
        "Браузер на основе Chromium со встроенной блокировкой рекламы.",
        CAT_BROWSERS,
        "Brave.Brave",
        detect_paths=(r"BraveSoftware\Brave-Browser\Application\brave.exe",),
    ),
    AppItem(
        "yandex",
        "Яндекс Браузер",
        "Браузер Яндекса. По желанию — в набор не входит.",
        CAT_BROWSERS,
        "Yandex.Browser",
        detect_paths=(r"Yandex\YandexBrowser\Application\browser.exe",),
    ),
    AppItem(
        "7zip",
        "7-Zip",
        "Бесплатный архиватор: ZIP, 7z, RAR.",
        CAT_BASE,
        "7zip.7zip",
        preset=True,
        detect_paths=(r"7-Zip\7z.exe",),
    ),
    AppItem(
        "vlc",
        "VLC Media Player",
        "Проигрыватель видео и музыки, открывает почти любые форматы.",
        CAT_BASE,
        "VideoLAN.VLC",
        preset=True,
        detect_paths=(r"VideoLAN\VLC\vlc.exe",),
    ),
    AppItem(
        "libreoffice",
        "LibreOffice",
        "Бесплатный офис: документы, таблицы, презентации.",
        CAT_BASE,
        "TheDocumentFoundation.LibreOffice",
        preset=True,
        detect_paths=(r"LibreOffice\program\soffice.exe",),
    ),
    AppItem(
        "onlyoffice",
        "ONLYOFFICE",
        "Офис с интерфейсом, похожим на Microsoft Office.",
        CAT_BASE,
        "ONLYOFFICE.DesktopEditors",
        detect_paths=(r"ONLYOFFICE\DesktopEditors\DesktopEditors.exe",),
    ),
    AppItem(
        "notepadpp",
        "Notepad++",
        "Удобный текстовый редактор и редактор кода.",
        CAT_BASE,
        "Notepad++.Notepad++",
        detect_paths=(r"Notepad++\notepad++.exe",),
    ),
    AppItem(
        "telegram",
        "Telegram Desktop",
        "Мессенджер Telegram для компьютера.",
        CAT_USEFUL,
        "Telegram.TelegramDesktop",
        preset=True,
        detect_paths=(r"Telegram Desktop\Telegram.exe",),
    ),
    AppItem(
        "everything",
        "Everything",
        "Мгновенный поиск файлов по имени на всех дисках.",
        CAT_USEFUL,
        "voidtools.Everything",
        preset=True,
        detect_paths=(r"Everything\Everything.exe",),
    ),
    AppItem(
        "crystaldiskinfo",
        "CrystalDiskInfo",
        "Показывает здоровье и температуру дисков.",
        CAT_USEFUL,
        "CrystalDewWorld.CrystalDiskInfo",
        detect_paths=(r"CrystalDiskInfo\DiskInfo64.exe",),
    ),
    AppItem(
        "qbittorrent",
        "qBittorrent",
        "Бесплатный торрент-клиент без рекламы.",
        CAT_USEFUL,
        "qBittorrent.qBittorrent",
        detect_paths=(r"qBittorrent\qbittorrent.exe",),
    ),
    AppItem(
        "pcmonitor",
        "PC Monitor 1.3",
        "Мониторинг: температуры, нагрузка, здоровье дисков. С GitHub Den4ik2442.",
        CAT_OWN,
        github_repo="Den4ik2442/pcmonitor",
    ),
)

BY_KEY = {a.key: a for a in CATALOG}
PRESET_KEYS = tuple(a.key for a in CATALOG if a.preset)


def by_category() -> list[tuple[str, list[AppItem]]]:
    return [(c, [a for a in CATALOG if a.category == c]) for c in CATEGORIES]


# --------------------------------------------------------------------------- #
# winget
# --------------------------------------------------------------------------- #
def winget_path() -> str | None:
    found = shutil.which("winget")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cand = os.path.join(local, "Microsoft", "WindowsApps", "winget.exe")
        if os.path.isfile(cand):
            return cand
    return None


def winget_available(runner: Runner | None = None) -> bool:
    exe = winget_path()
    if not exe:
        return False
    code, _out = (runner or run_command)([exe, "--version"])
    return code == 0


_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{1,120}$")


def _check_id(winget_id: str) -> str:
    if not _ID_RE.match(winget_id or ""):
        raise ValueError(f"Непонятный идентификатор пакета: {winget_id!r}")
    return winget_id


def install_args(winget_id: str, exe: str = "winget") -> list[str]:
    return [exe, "install", "--id", _check_id(winget_id), "-e", "--silent", "--accept-package-agreements",
            "--accept-source-agreements", "--disable-interactivity"]  # fmt: skip


def list_args(winget_id: str, exe: str = "winget") -> list[str]:
    return [exe, "list", "--id", _check_id(winget_id), "-e", "--accept-source-agreements", "--disable-interactivity"]


def run_command(args: list[str], timeout: int = 1800) -> tuple[int, str]:
    try:
        cp = subprocess.run(
            args, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0, check=False,
        )  # fmt: skip
    except FileNotFoundError:
        return 1, "winget не найден"
    except subprocess.TimeoutExpired:
        return 1, "Превышено время ожидания"
    except OSError as exc:
        return 1, str(exc)
    raw = cp.stdout + cp.stderr
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            return cp.returncode, raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return cp.returncode, raw.decode("utf-8", "replace")


def winget_installed(winget_id: str, output: str, code: int) -> bool:
    """winget list печатает строку с идентификатором, если пакет установлен."""
    if code != 0:
        return False
    return any(winget_id.lower() == tok.lower() for tok in re.split(r"\s+", output or ""))


def path_installed(item: AppItem) -> bool:
    if item.github_repo:
        return os.path.isfile(pcmonitor_exe())
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(os.path.join(local, "Programs"))
    for root in roots:
        if not root:
            continue
        for rel in item.detect_paths:
            if os.path.isfile(os.path.join(root, rel)):
                return True
    return False


def detect_installed(items: tuple[AppItem, ...] = CATALOG, runner: Runner | None = None,
                     use_winget: bool | None = None) -> dict[str, bool]:  # fmt: skip
    run = runner or run_command
    exe = winget_path()
    if use_winget is None:
        use_winget = bool(exe)
    result: dict[str, bool] = {}
    for item in items:
        found = path_installed(item)
        if not found and item.winget_id and use_winget:
            code, out = run(list_args(item.winget_id, exe or "winget"))
            found = winget_installed(item.winget_id, out, code)
        result[item.key] = found
    return result


# --------------------------------------------------------------------------- #
# PC Monitor с GitHub
# --------------------------------------------------------------------------- #
def pcmonitor_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "PCMonitor")


def pcmonitor_exe() -> str:
    return os.path.join(pcmonitor_dir(), "PCMonitor.exe")


def desktop_dir() -> str:
    """Рабочий стол пользователя (учитывает перенос в OneDrive)."""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            ) as key:
                value = os.path.expandvars(str(winreg.QueryValueEx(key, "Desktop")[0]))
                if os.path.isdir(value):
                    return value
        except OSError:
            pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def find_pcmonitor_release(fetch: Callable[..., bytes] | None = None) -> dict:
    """Сведения о последнем релизе PC Monitor: версия, ссылка на exe, ожидаемая SHA-256."""
    import updater as up

    repo = BY_KEY["pcmonitor"].github_repo
    raw = (fetch or up.http_get_bytes)(up.API_LATEST.format(repo=repo), "2.8.0")
    data = json.loads(raw.decode("utf-8"))
    assets = data.get("assets") or []
    exe = next((a for a in assets if str(a.get("name", "")).lower() == "pcmonitor.exe"), None)
    sums = next((a for a in assets if str(a.get("name", "")).lower() == "sha256sums.txt"), None)
    info = {
        "version": str(data.get("tag_name") or "").lstrip("vV"),
        "prerelease": bool(data.get("prerelease")) or bool(data.get("draft")),
        "exe_url": (exe or {}).get("browser_download_url") or "",
        "exe_size": int((exe or {}).get("size") or 0),
        "sums_url": (sums or {}).get("browser_download_url") or "",
        "digest": str((exe or {}).get("digest") or ""),
        "sha256": "",
    }
    if info["sums_url"] and up.url_allowed(info["sums_url"]):
        text = (fetch or up.http_get_bytes)(info["sums_url"], "2.8.0").decode("utf-8", "replace")
        info["sha256"] = up.parse_sha256sums(text, "PCMonitor.exe") or ""
    if not info["sha256"] and info["digest"].lower().startswith("sha256:"):
        info["sha256"] = info["digest"][7:].lower()
    return info


def shortcut_script() -> str:
    return (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:PCM_LINK); "
        "$s.TargetPath = $env:PCM_TARGET; $s.WorkingDirectory = Split-Path $env:PCM_TARGET; "
        "$s.Description = 'PC Monitor'; $s.Save()"
    )


def create_desktop_shortcut(target: str, runner: Runner | None = None) -> tuple[bool, str]:
    link = os.path.join(desktop_dir(), "PC Monitor.lnk")
    env_backup = {k: os.environ.get(k) for k in ("PCM_LINK", "PCM_TARGET")}
    os.environ["PCM_LINK"], os.environ["PCM_TARGET"] = link, target
    try:
        code, out = (runner or run_command)(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
             shortcut_script()]
        )  # fmt: skip
    finally:
        for k, v in env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return code == 0 and os.path.isfile(link), link if code == 0 else out


def install_pcmonitor(progress: Callable[[int, int, str], None] | None = None, cancel=None,
                      fetch: Callable[..., bytes] | None = None, download: Callable[..., str] | None = None,
                      shortcut_runner: Runner | None = None, dest: str | None = None) -> tuple[bool, str]:  # fmt: skip
    import updater as up

    say = progress or (lambda *_a: None)
    try:
        say(0, 0, "PC Monitor: проверяю релиз на GitHub…")
        info = find_pcmonitor_release(fetch)
    except Exception as exc:  # сеть, разбор
        return False, f"PC Monitor: не удалось проверить релиз на GitHub ({exc})."
    if info["prerelease"] or not info["exe_url"]:
        return False, "PC Monitor: в последнем релизе нет файла PCMonitor.exe."
    if not up.url_allowed(info["exe_url"]):
        return False, "PC Monitor: ссылка ведёт не на GitHub — установка отменена."
    if not info["sha256"]:
        return False, "PC Monitor: в релизе нет контрольной суммы SHA256SUMS.txt — установка отменена."
    target = dest or pcmonitor_exe()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = target + ".download"
    try:
        say(0, info["exe_size"], "PC Monitor: скачиваю…")
        (download or up.http_download)(
            info["exe_url"], tmp, "2.8.0",
            progress=(lambda done, total: say(done, total, "PC Monitor: скачиваю…")) if progress else None,
            cancel=cancel,
        )  # fmt: skip
    except Exception as exc:
        _remove(tmp)
        return False, f"PC Monitor: не удалось скачать ({exc})."
    actual = sha256_file(tmp)
    if actual.lower() != info["sha256"].lower():
        _remove(tmp)
        return False, "PC Monitor: контрольная сумма не совпала — файл удалён, установка отменена."
    try:
        os.replace(tmp, target)
    except OSError as exc:
        _remove(tmp)
        return False, f"PC Monitor: не удалось сохранить файл ({exc}). Закройте PC Monitor и повторите."
    ok, _link = create_desktop_shortcut(target, shortcut_runner)
    ver = f" {info['version']}" if info["version"] else ""
    if ok:
        return True, f"PC Monitor{ver} установлен: {target}. Ярлык «PC Monitor» создан на рабочем столе."
    return True, f"PC Monitor{ver} установлен: {target}. Ярлык создать не удалось."


def _remove(path: str) -> None:
    with contextlib.suppress(OSError):
        os.remove(path)


# --------------------------------------------------------------------------- #
# Установка выбранного
# --------------------------------------------------------------------------- #
def install_selected(keys: list[str], progress: Callable[[int, int, str], None] | None = None, cancel=None,
                     runner: Runner | None = None, **pcmon_kw) -> list[tuple[str, bool, str]]:  # fmt: skip
    """Ставит программы по очереди. Возвращает [(key, успех, сообщение)]."""
    run = runner or run_command
    say = progress or (lambda *_a: None)
    results: list[tuple[str, bool, str]] = []
    todo = [BY_KEY[k] for k in keys if k in BY_KEY]
    exe = winget_path()
    for i, item in enumerate(todo):
        if cancel is not None and cancel.is_set():
            results.append((item.key, False, f"{item.name}: отменено."))
            break
        say(i, len(todo), f"{item.name}: устанавливаю…")
        if item.github_repo:
            ok, msg = install_pcmonitor(progress=None, cancel=cancel, **pcmon_kw)
        elif not exe:
            ok, msg = False, f"{item.name}: нужен winget, а он не найден."
        else:
            code, out = run(install_args(item.winget_id, exe))
            ok = code == 0
            msg = f"{item.name}: установлено." if ok else f"{item.name}: winget вернул ошибку {code}."
            if not ok and out.strip():
                msg += " " + out.strip().splitlines()[-1][:160]
        results.append((item.key, ok, msg))
        say(i + 1, len(todo), msg)
    return results
