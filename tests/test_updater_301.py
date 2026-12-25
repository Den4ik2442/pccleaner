"""3.0.1: запасные корни certifi, понятные сетевые ошибки и защита установщика от подмены."""

from __future__ import annotations

import hashlib
import os
import socket
import ssl
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import updater as up  # noqa: E402


def _cert_error():
    err = ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate")
    err.verify_message = "unable to get local issuer certificate"
    return urllib.error.URLError(err)


# ------------------------------------------------------------------ SSL
def test_ssl_context_keeps_verification_and_adds_certifi():
    ctx = up.ssl_context()
    assert ctx.check_hostname is True
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    base = ssl.create_default_context()
    if up.certifi_cafile():
        assert len(ctx.get_ca_certs()) >= len(base.get_ca_certs())
        assert len(ctx.get_ca_certs()) > 0


def test_ssl_context_loads_certifi_file(monkeypatch, tmp_path):
    import certifi

    loaded = []
    real = ssl.SSLContext.load_verify_locations

    def spy(self, cafile=None, capath=None, cadata=None):
        loaded.append(cafile)
        return real(self, cafile=cafile, capath=capath, cadata=cadata)

    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", spy)
    up.ssl_context()
    assert certifi.where() in loaded


def test_ssl_context_works_without_certifi(monkeypatch):
    monkeypatch.setitem(sys.modules, "certifi", None)  # import certifi -> ImportError
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert up.certifi_cafile() is None
    ctx = up.ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True


def test_certifi_found_in_frozen_bundle(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "certifi", None)
    d = tmp_path / "certifi"
    d.mkdir()
    (d / "cacert.pem").write_text("")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert up.certifi_cafile() == str(d / "cacert.pem")


def test_opener_uses_ssl_context(monkeypatch):
    seen = []
    monkeypatch.setattr(up, "ssl_context", lambda: seen.append(1) or ssl.create_default_context())
    up._opener(up.ALLOWED_API_HOSTS)
    assert seen == [1]


# ------------------------------------------------------------------ классификация ошибок
@pytest.mark.parametrize(
    "exc,kind,word",
    [
        (_cert_error(), "cert", "сертификат"),
        (urllib.error.URLError(TimeoutError("timed out")), "timeout", "тайм-аут"),
        (TimeoutError("timed out"), "timeout", "тайм-аут"),
        (urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), "dns", "DNS"),
        (urllib.error.URLError(ConnectionRefusedError(10061, "refused")), "refused", "брандмауэр"),
        (urllib.error.URLError(ConnectionResetError(10054, "reset")), "reset", "разорвано"),
        (urllib.error.URLError("Tunnel connection failed: 407 Proxy Authentication Required"), "proxy", "прокси"),
        (ssl.SSLError(1, "wrong version number"), "ssl", "SSL"),
        (OSError("something else"), "unknown", "Нет связи"),
    ],
)
def test_classify_network_error(exc, kind, word):
    assert up.classify_network_error(exc) == kind
    msg = up.network_error_message(exc)
    assert word in msg
    assert msg.endswith(")") and "(" in msg  # техническая деталь


def test_cert_message_mentions_time_and_antivirus():
    msg = up.network_error_message(_cert_error())
    assert "дата и время" in msg and "антивирус" in msg
    assert "SSLCertVerificationError" in msg
    assert msg != "Нет связи с GitHub. Проверьте интернет."


class _Opener:
    def __init__(self, exc):
        self.exc = exc

    def open(self, req, timeout=None):
        raise self.exc


def test_http_get_bytes_reports_certificate_problem():
    with pytest.raises(up.UpdateError, match="сертификат GitHub"):
        up.http_get_bytes("https://api.github.com/repos/a/b/releases/latest", "3.0.0", opener=_Opener(_cert_error()))


def test_http_download_reports_reason(tmp_path):
    with pytest.raises(up.UpdateError, match="DNS"):
        up.http_download(
            "https://github.com/a/b/releases/download/v1/PCCleaner_1_Setup.exe",
            str(tmp_path / "x.exe"),
            "3.0.0",
            opener=_Opener(urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))),
        )


def test_http_errors_keep_their_messages():
    err = urllib.error.HTTPError("https://api.github.com", 404, "nf", {}, None)
    with pytest.raises(up.UpdateError, match="не найдены"):
        up.http_get_bytes("https://api.github.com/repos/a/b/releases/latest", "3.0.0", opener=_Opener(err))


# ------------------------------------------------------------------ защита от подмены (S3)
SETUP = "PCCleaner_3_0_1_Setup.exe"
GH = "https://github.com/Den4ik2442/pccleaner/releases/download/v3.0.1/"


def _info():
    return up.parse_release(
        {
            "tag_name": "v3.0.1",
            "assets": [
                {"name": SETUP, "browser_download_url": GH + SETUP},
                {"name": "SHA256SUMS.txt", "browser_download_url": GH + "SHA256SUMS.txt"},
            ],
        }
    )


def _dl(content):
    def dl(url, dest, version, progress=None, cancel=None):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        Path(dest).write_bytes(content)
        return dest

    return dl


def _fetch_for(content):
    sha = hashlib.sha256(content).hexdigest()
    return lambda url, ver, hosts=None: f"{sha}  {SETUP}\n".encode()


def test_download_uses_fresh_private_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(up.tempfile, "gettempdir", lambda: str(tmp_path))
    content = b"setup"
    p1 = up.download_update(_info(), "3.0.0", fetch=_fetch_for(content), download=_dl(content))
    p2 = up.download_update(_info(), "3.0.0", fetch=_fetch_for(content), download=_dl(content))
    assert os.path.dirname(p1) != os.path.dirname(p2)
    assert os.path.basename(os.path.dirname(p1)).startswith("PCCleaner_update_")


def test_launch_reverifies_hash_and_refuses_swapped_file(tmp_path):
    content = b"good setup"
    path = up.download_update(_info(), "3.0.0", fetch=_fetch_for(content), download=_dl(content), folder=str(tmp_path))
    Path(path).write_bytes(b"evil setup")
    calls = []
    ok, why = up.launch_setup(path, shell_execute=lambda *a: calls.append(a) or 42)
    assert not ok and "подмен" in why
    assert not calls
    assert not os.path.exists(path)


def test_launch_runs_verified_file(tmp_path):
    content = b"good setup"
    path = up.download_update(_info(), "3.0.0", fetch=_fetch_for(content), download=_dl(content), folder=str(tmp_path))
    calls = []

    def shell(*a):
        # во время запуска файл должен быть открыт (на Windows — с запретом записи)
        calls.append(a[2])
        return 42

    ok, why = up.launch_setup(path, shell_execute=shell)
    assert ok and not why and len(calls) == 1


def test_launch_refuses_when_file_cannot_be_locked(tmp_path, monkeypatch):
    content = b"good setup"
    path = up.download_update(_info(), "3.0.0", fetch=_fetch_for(content), download=_dl(content), folder=str(tmp_path))

    def boom(p):
        raise OSError(32, "занят")

    monkeypatch.setattr(up, "_open_locked", boom)
    calls = []
    ok, why = up.launch_setup(path, shell_execute=lambda *a: calls.append(a) or 42)
    assert not ok and not calls


def test_build_installer_calls_src_updater():
    root = Path(__file__).resolve().parents[1]
    text = (root / "scripts" / "build_installer.bat").read_text(encoding="ascii", errors="replace")
    assert r"src\updater.py --metadata" in text
    assert (root / "src" / "updater.py").is_file()
