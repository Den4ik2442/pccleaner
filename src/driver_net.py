"""Единственный модуль раздела «Драйверы», который ходит в сеть.

Правила (проверяются тестами):
- только HTTPS;
- справочные запросы — только к официальным сервисам NVIDIA (`LOOKUP_HOSTS`);
- скачивание файлов — только с доменов производителя (`DOWNLOAD_SUFFIXES`), в том числе после каждого редиректа;
- никаких сторонних баз драйверов.
"""

from __future__ import annotations

import contextlib
import os
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable

LOOKUP_HOSTS = frozenset({"www.nvidia.com", "gfwsl.geforce.com"})  # официальный подбор драйвера NVIDIA
DOWNLOAD_SUFFIXES = (".nvidia.com",)  # файлы — только с доменов NVIDIA (us.download.nvidia.com и т. п.)
USER_AGENT = "PCCleaner/2.4 (+driver check; official sources only)"
MAX_LOOKUP_BYTES = 4 * 1024 * 1024


class NetError(Exception):
    pass


_SSL_MISSING = (
    "проверка NVIDIA недоступна: в этой сборке нет модуля SSL. "
    "Список драйверов и поиск в Windows Update работают. "
    "Пересоберите программу через build_exe.bat или запустите из исходников."
)


def ssl_problem() -> str:
    """Пусто, если HTTPS доступен; иначе понятный текст для раздела «Драйверы»."""
    try:
        import ssl as ssl_mod

        ssl_mod.create_default_context()
    except Exception as exc:
        return f"{_SSL_MISSING} ({exc})"
    return ""


def _ssl_context():
    try:
        import ssl as ssl_mod
    except ImportError as exc:
        raise NetError(f"{_SSL_MISSING} ({exc})") from exc
    return ssl_mod.create_default_context()  # проверка сертификата и имени хоста включена


def host_of(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def unquote(s: str) -> str:
    return urllib.parse.unquote(s)


def quote(s: str) -> str:
    return urllib.parse.quote(s)


def is_official_url(url: str, hosts) -> bool:
    """Ссылка для браузера: только HTTPS и только перечисленные официальные хосты."""
    p = urllib.parse.urlsplit(url or "")
    return p.scheme == "https" and (p.hostname or "").lower() in hosts


def is_lookup_url(url: str) -> bool:
    p = urllib.parse.urlsplit(url)
    return p.scheme == "https" and (p.hostname or "").lower() in LOOKUP_HOSTS


def is_download_url(url: str) -> bool:
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host.endswith(s) for s in DOWNLOAD_SUFFIXES) and p.port in (None, 443)


class _Guard(urllib.request.HTTPRedirectHandler):
    def __init__(self, check: Callable[[str], bool]) -> None:
        self.check = check

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        if not self.check(newurl):
            raise NetError(f"переадресация на неразрешённый адрес отклонена: {host_of(newurl) or newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener(check: Callable[[str], bool]) -> urllib.request.OpenerDirector:
    ctx = _ssl_context()
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), _Guard(check))


def get(url: str, timeout: float = 20) -> bytes:
    """GET к справочному сервису NVIDIA (только LOOKUP_HOSTS, только HTTPS)."""
    if not is_lookup_url(url):
        raise NetError(f"адрес не входит в список официальных сервисов: {host_of(url) or url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with _opener(is_lookup_url).open(req, timeout=timeout) as r:
            if not is_lookup_url(r.geturl()):
                raise NetError("ответ пришёл не с официального адреса")
            return r.read(MAX_LOOKUP_BYTES)
    except NetError:
        raise
    except Exception as exc:  # сеть, DNS, TLS
        raise NetError(f"нет ответа от {host_of(url)}: {exc}") from exc


def download(
    url: str,
    dest: str,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
    timeout: float = 30,
) -> int:
    """Скачать файл с домена производителя в dest (через .part). Возвращает размер."""
    if not is_download_url(url):
        raise NetError(f"скачивание разрешено только с доменов производителя по HTTPS: {host_of(url) or url}")
    part = dest + ".part"
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    done = 0
    try:
        with _opener(is_download_url).open(req, timeout=timeout) as r:
            if not is_download_url(r.geturl()):
                raise NetError("файл отдаёт неразрешённый адрес")
            total = int(r.headers.get("Content-Length") or 0)
            with open(part, "wb") as fh:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise NetError("скачивание отменено")
                    chunk = r.read(1024 * 256)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
            if total and done != total:
                raise NetError(f"файл скачан не полностью ({done} из {total} байт)")
        os.replace(part, dest)
        return done
    except NetError:
        _rm(part)
        raise
    except Exception as exc:
        _rm(part)
        raise NetError(f"ошибка скачивания: {exc}") from exc


def _rm(path: str) -> None:
    with contextlib.suppress(OSError):
        os.remove(path)
