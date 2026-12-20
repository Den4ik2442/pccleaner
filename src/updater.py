"""Автообновление PC Cleaner через GitHub Releases (только стандартная библиотека).

Как это работает:
* программа спрашивает ``https://api.github.com/repos/{owner}/{repo}/releases/latest``;
* сравнивает версию релиза (тег ``v2.6.1`` или ``2.6.1``) с текущей;
* выбирает установщик ``PCCleaner_*_Setup.exe`` и файл с контрольной суммой
  (``SHA256SUMS.txt`` или ``version.json``);
* скачивает установщик в ``%TEMP%\\PCCleaner_update`` и сверяет SHA-256;
* запускает установщик с правами администратора в тихом режиме Inno Setup:
  ``/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /SP-``.

Безопасность: скачивать можно только по HTTPS с github.com и серверов файлов релизов GitHub
(проверяется и адрес, и каждый редирект). Без опубликованной контрольной суммы обновление
не ставится; при несовпадении суммы скачанный файл удаляется.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import ssl
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

DEFAULT_REPO = "Den4ik2442/pccleaner"
API_LATEST = "https://api.github.com/repos/{repo}/releases/latest"
TIMEOUT = 12
CHECK_INTERVAL = timedelta(hours=12)
MAX_SETUP_BYTES = 400 * 1024 * 1024
MAX_META_BYTES = 1024 * 1024

ALLOWED_DOWNLOAD_HOSTS = frozenset(
    {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
)
ALLOWED_API_HOSTS = ALLOWED_DOWNLOAD_HOSTS | {"api.github.com"}

SILENT_ARGS = "/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /SP-"

_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
_SETUP_RE = re.compile(r"^PCCleaner_.*_Setup\.exe$", re.I)
_SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class UpdateError(Exception):
    """Ошибка обновления с понятным русским текстом."""


# --------------------------------------------------------------------------- #
# Версии и репозиторий
# --------------------------------------------------------------------------- #
def parse_version(text: str) -> tuple[int, ...] | None:
    """'v2.6.1' -> (2, 6, 1); '2.7' -> (2, 7, 0); непонятное -> None. Предрелизы (-beta) отбрасываются."""
    if not isinstance(text, str):
        return None
    s = text.strip()
    if s[:1] in ("v", "V"):
        s = s[1:]
    s = re.split(r"[-+ ]", s, maxsplit=1)[0]
    if not re.fullmatch(r"\d+(?:\.\d+){0,3}", s):
        return None
    parts = [int(p) for p in s.split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def compare_versions(a: str, b: str) -> int:
    """-1 если a < b, 0 если равны, 1 если a > b. Непонятная версия считается самой старой."""
    pa, pb = parse_version(a), parse_version(b)
    if pa is None and pb is None:
        return 0
    if pa is None:
        return -1
    if pb is None:
        return 1
    return (pa > pb) - (pa < pb)


def is_newer(latest: str, current: str) -> bool:
    return parse_version(latest) is not None and compare_versions(latest, current) > 0


def normalize_repo(text: str) -> str | None:
    """'owner/repo', ссылка https://github.com/owner/repo(.git) -> 'owner/repo'; иначе None."""
    s = (text or "").strip()
    s = re.sub(r"^https?://(www\.)?github\.com/", "", s, flags=re.I).strip("/")
    if s.lower().endswith(".git"):
        s = s[:-4]
    parts = s.split("/")
    if len(parts) != 2:
        return None
    s = "/".join(p.strip() for p in parts)
    return s if _REPO_RE.match(s) else None


def url_allowed(url: str, hosts: frozenset[str] = ALLOWED_DOWNLOAD_HOSTS) -> bool:
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if p.scheme != "https" or p.username or p.password:
        return False
    host = (p.hostname or "").lower()
    return host in hosts


# --------------------------------------------------------------------------- #
# Сеть
# --------------------------------------------------------------------------- #
class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts: frozenset[str]) -> None:
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        if not url_allowed(newurl, self.hosts):
            raise UpdateError("GitHub перенаправил скачивание на посторонний адрес — обновление отменено.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener(hosts: frozenset[str]):
    ctx = ssl.create_default_context()
    return urllib.request.build_opener(_SafeRedirect(hosts), urllib.request.HTTPSHandler(context=ctx))


def _headers(version: str, accept: str) -> dict[str, str]:
    return {"User-Agent": f"PCCleaner/{version}", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}


def http_get_bytes(url: str, version: str, hosts: frozenset[str] = ALLOWED_API_HOSTS, limit: int = MAX_META_BYTES,
                   opener: Any = None) -> bytes:  # fmt: skip
    if not url_allowed(url, hosts):
        raise UpdateError("Недопустимый адрес загрузки.")
    req = urllib.request.Request(url, headers=_headers(version, "application/vnd.github+json"))
    try:
        with (opener or _opener(hosts)).open(req, timeout=TIMEOUT) as resp:
            final = resp.geturl()
            if not url_allowed(final, hosts):
                raise UpdateError("Ответ пришёл с постороннего адреса — обновление отменено.")
            data = resp.read(limit + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("Релизы не найдены: проверьте репозиторий GitHub в настройках.") from exc
        if exc.code in (403, 429):
            raise UpdateError("GitHub временно ограничил число запросов. Попробуйте позже.") from exc
        raise UpdateError(f"GitHub ответил ошибкой {exc.code}.") from exc
    except UpdateError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError, ssl.SSLError) as exc:
        raise UpdateError("Нет связи с GitHub. Проверьте интернет.") from exc
    if len(data) > limit:
        raise UpdateError("Ответ GitHub слишком большой.")
    return data


def http_download(url: str, dest: str, version: str, progress: Callable[[int, int], None] | None = None,
                  cancel: Any = None, opener: Any = None) -> str:  # fmt: skip
    """Скачать файл по разрешённому HTTPS-адресу. Возвращает путь; при отмене удаляет недокачанное."""
    if not url_allowed(url):
        raise UpdateError("Адрес установщика не принадлежит GitHub — обновление отменено.")
    req = urllib.request.Request(url, headers=_headers(version, "application/octet-stream"))
    tmp = dest + ".part"
    try:
        with (opener or _opener(ALLOWED_DOWNLOAD_HOSTS)).open(req, timeout=TIMEOUT) as resp:
            if not url_allowed(resp.geturl()):
                raise UpdateError("Файл пришёл с постороннего адреса — обновление отменено.")
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            if total > MAX_SETUP_BYTES:
                raise UpdateError("Файл обновления подозрительно большой — обновление отменено.")
            done = 0
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(tmp, "wb") as fh:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise UpdateError("Скачивание отменено.")
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if done > MAX_SETUP_BYTES:
                        raise UpdateError("Файл обновления подозрительно большой — обновление отменено.")
                    if progress:
                        with contextlib.suppress(Exception):
                            progress(done, total)
        os.replace(tmp, dest)
        return dest
    except UpdateError:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    except urllib.error.HTTPError as exc:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise UpdateError(f"Не удалось скачать обновление: GitHub ответил ошибкой {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError, ssl.SSLError) as exc:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise UpdateError("Не удалось скачать обновление: нет связи с GitHub.") from exc


# --------------------------------------------------------------------------- #
# Разбор релиза
# --------------------------------------------------------------------------- #
def pick_setup_asset(assets: list[dict]) -> dict | None:
    exes = [a for a in assets if isinstance(a, dict) and str(a.get("name", "")).lower().endswith(".exe")]
    for a in exes:
        if _SETUP_RE.match(str(a.get("name", ""))):
            return a
    for a in exes:
        if "setup" in str(a.get("name", "")).lower():
            return a
    return None


def _asset_by_name(assets: list[dict], name: str) -> dict | None:
    for a in assets:
        if isinstance(a, dict) and str(a.get("name", "")).lower() == name.lower():
            return a
    return None


def parse_sha256sums(text: str, filename: str) -> str | None:
    """Строки вида '<sha256>  <имя>' или '<sha256> *<имя>'."""
    for line in text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not _SHA_RE.match(parts[0]):
            continue
        name = parts[1].strip().lstrip("*").strip()
        if os.path.basename(name.replace("\\", "/")).lower() == filename.lower():
            return parts[0].lower()
    return None


def parse_version_json(text: str, filename: str) -> str | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    sha = data.get("sha256")
    if isinstance(sha, str) and _SHA_RE.match(sha.strip()):
        fname = data.get("file") or data.get("filename") or data.get("setup")
        if not fname or str(fname).lower() == filename.lower():
            return sha.strip().lower()
    files = data.get("files")
    if isinstance(files, dict):
        for k, v in files.items():
            if str(k).lower() == filename.lower() and isinstance(v, str) and _SHA_RE.match(v.strip()):
                return v.strip().lower()
    return None


def parse_release(data: dict) -> dict:
    """Сведения о релизе: версия, установщик, файл контрольной суммы, заметки."""
    if not isinstance(data, dict):
        raise UpdateError("GitHub вернул непонятный ответ.")
    tag = str(data.get("tag_name") or data.get("name") or "")
    assets = data.get("assets") if isinstance(data.get("assets"), list) else []
    setup = pick_setup_asset(assets)
    sums = _asset_by_name(assets, "SHA256SUMS.txt")
    vjson = _asset_by_name(assets, "version.json")
    return {
        "tag": tag,
        "version": tag[1:] if tag[:1] in ("v", "V") else tag,
        "name": str(data.get("name") or tag),
        "notes": str(data.get("body") or "").strip(),
        "page": str(data.get("html_url") or ""),
        "prerelease": bool(data.get("prerelease") or data.get("draft")),
        "setup_name": str(setup.get("name")) if setup else "",
        "setup_url": str(setup.get("browser_download_url") or "") if setup else "",
        "setup_size": int(setup.get("size") or 0) if setup else 0,
        "sums_url": str(sums.get("browser_download_url") or "") if sums else "",
        "version_json_url": str(vjson.get("browser_download_url") or "") if vjson else "",
        # GitHub сам публикует digest вида "sha256:..." у новых релизов — запасной источник
        "setup_digest": str(setup.get("digest") or "") if setup else "",
    }


def check_latest(repo: str, current: str, fetch: Callable[..., bytes] | None = None) -> dict:
    """Спросить GitHub о последнем релизе. Возвращает сведения + 'available' (есть ли новее)."""
    norm = normalize_repo(repo)
    if not norm:
        raise UpdateError("Непонятный репозиторий. Укажите в виде owner/repo, например Den4ik2442/pccleaner.")
    raw = (fetch or http_get_bytes)(API_LATEST.format(repo=norm), current)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise UpdateError("GitHub вернул непонятный ответ.") from exc
    info = parse_release(data)
    info["repo"] = norm
    info["newer"] = (not info["prerelease"]) and is_newer(info["version"], current)
    info["available"] = info["newer"] and bool(info["setup_url"])
    return info


# --------------------------------------------------------------------------- #
# Скачивание и проверка
# --------------------------------------------------------------------------- #
def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def update_dir() -> str:
    return os.path.join(tempfile.gettempdir(), "PCCleaner_update")


def expected_sha256(info: dict, current: str, fetch: Callable[..., bytes] | None = None) -> str | None:
    get = fetch or http_get_bytes
    name = info.get("setup_name") or ""
    if info.get("sums_url"):
        with contextlib.suppress(UpdateError):
            text = get(info["sums_url"], current, ALLOWED_DOWNLOAD_HOSTS).decode("utf-8", "replace")
            sha = parse_sha256sums(text, name)
            if sha:
                return sha
    if info.get("version_json_url"):
        with contextlib.suppress(UpdateError):
            text = get(info["version_json_url"], current, ALLOWED_DOWNLOAD_HOSTS).decode("utf-8", "replace")
            sha = parse_version_json(text, name)
            if sha:
                return sha
    digest = str(info.get("setup_digest") or "")
    if digest.lower().startswith("sha256:") and _SHA_RE.match(digest[7:]):
        return digest[7:].lower()
    return None


def download_update(info: dict, current: str, progress: Callable[[int, int], None] | None = None, cancel: Any = None,
                    fetch: Callable[..., bytes] | None = None, download: Callable[..., str] | None = None,
                    folder: str | None = None) -> str:  # fmt: skip
    """Скачать установщик и сверить SHA-256. Возвращает путь к проверенному файлу."""
    url, name = info.get("setup_url") or "", info.get("setup_name") or ""
    if not url or not name:
        raise UpdateError("В релизе нет установщика PCCleaner_*_Setup.exe.")
    if not url_allowed(url):
        raise UpdateError("Адрес установщика не принадлежит GitHub — обновление отменено.")
    if os.path.basename(name) != name or not name.lower().endswith(".exe"):
        raise UpdateError("Непонятное имя файла установщика.")
    expected = expected_sha256(info, current, fetch)
    if not expected:
        raise UpdateError(
            "В релизе нет контрольной суммы (SHA256SUMS.txt или version.json). "
            "Для безопасности обновление не устанавливается."
        )
    dest = os.path.join(folder or update_dir(), name)
    with contextlib.suppress(OSError):
        os.remove(dest)
    (download or http_download)(url, dest, current, progress, cancel)
    actual = sha256_file(dest)
    if actual != expected:
        with contextlib.suppress(OSError):
            os.remove(dest)
        raise UpdateError(
            "Контрольная сумма скачанного установщика не совпала с опубликованной. "
            "Файл удалён, обновление не установлено."
        )
    return dest


# --------------------------------------------------------------------------- #
# Запуск установщика
# --------------------------------------------------------------------------- #
def launch_setup(path: str, shell_execute: Callable[..., int] | None = None) -> tuple[bool, str]:
    """Запустить проверенный Setup.exe с запросом UAC в тихом режиме. (успех, причина)."""
    if not os.path.isfile(path) or not path.lower().endswith(".exe"):
        return False, "Файл установщика не найден."
    if sys.platform != "win32" and shell_execute is None:
        return False, "Установка обновления доступна только в Windows."
    try:
        if shell_execute is None:
            import ctypes

            shell_execute = ctypes.windll.shell32.ShellExecuteW  # type: ignore[attr-defined]
        res = int(shell_execute(None, "runas", os.path.abspath(path), SILENT_ARGS, os.path.dirname(path), 1))
    except Exception as exc:  # noqa: BLE001
        return False, f"Не удалось запустить установщик: {exc}"
    if res <= 32:
        return False, f"Не удалось запустить установщик или запрос прав администратора отклонён (код {res})."
    return True, ""


# --------------------------------------------------------------------------- #
# Когда проверять при запуске
# --------------------------------------------------------------------------- #
def due_for_check(settings: dict, now: datetime | None = None) -> bool:
    if not settings.get("auto_check_updates", True):
        return False
    last = settings.get("last_update_check") or ""
    if not last:
        return True
    try:
        prev = datetime.fromisoformat(str(last))
    except ValueError:
        return True
    now = now or datetime.now()
    if prev > now + timedelta(minutes=5):  # часы перевели назад
        return True
    return now - prev >= CHECK_INTERVAL


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Файлы для публикации релиза
# --------------------------------------------------------------------------- #
def generate_release_metadata(setup_exe_path: str, version: str, out_dir: str | None = None) -> tuple[str, str]:
    """Записать SHA256SUMS.txt и version.json рядом с установщиком. Возвращает пути к ним."""
    out_dir = out_dir or os.path.dirname(os.path.abspath(setup_exe_path))
    name = os.path.basename(setup_exe_path)
    sha = sha256_file(setup_exe_path)
    os.makedirs(out_dir, exist_ok=True)
    sums = os.path.join(out_dir, "SHA256SUMS.txt")
    with open(sums, "w", encoding="ascii", newline="\n") as fh:
        fh.write(f"{sha}  {name}\n")
    vj = os.path.join(out_dir, "version.json")
    with open(vj, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(
            {"version": version.lstrip("vV"), "file": name, "sha256": sha, "size": os.path.getsize(setup_exe_path)},
            fh,
            ensure_ascii=False,
            indent=2,
        )
        fh.write("\n")
    return sums, vj


def _say(text: str) -> None:
    """Вывод для build_installer.bat (print в коде программы запрещён: в exe нет консоли)."""
    stream = getattr(sys, "stdout", None)
    if stream is not None:
        with contextlib.suppress(Exception):
            stream.write(text + "\\n")


def _main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[0] == "--metadata":
        setup, version = argv[1], argv[2]
        out = argv[3] if len(argv) > 3 else None
        try:
            sums, vj = generate_release_metadata(setup, version, out)
        except OSError as exc:
            _say(f"metadata FAILED: {exc}")
            return 1
        _say(f"SHA-256: {sha256_file(setup)}")
        _say(f"written: {sums}")
        _say(f"written: {vj}")
        return 0
    _say("usage: python updater.py --metadata <Setup.exe> <version> [out_dir]")
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
