# -*- mode: python ; coding: utf-8 -*-
# Сборка: build_exe.bat  (или: py -3 -m PyInstaller --noconfirm --clean scripts\PCCleaner.spec)
# onedir, без консоли, без UPX (UPX часто вызывает ложные срабатывания антивирусов).
#
# ssl/_ssl нельзя исключать: раздел «Драйверы» ходит к официальным сервисам NVIDIA по HTTPS.
# В 2.4.0 они стояли в excludes (с тех пор, когда сеть была только у локального Ollama) —
# из-за этого собранный exe падал при старте (import driver_net → import ssl).

import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))


def _r(*p):
    return os.path.join(ROOT, *p)


def _ssl_binaries():
    """_ssl.pyd, libssl и libcrypto: в Python 3.15 они лежат в DLLs\\ рядом с python.exe."""
    roots = [os.path.dirname(sys.executable)]
    for base in dict.fromkeys([sys.prefix, getattr(sys, "base_prefix", sys.prefix)]):
        roots.append(base)
        roots.append(os.path.join(base, "DLLs"))
    roots.append(os.path.join(os.path.dirname(sys.executable), "DLLs"))
    names = (
        "_ssl.pyd",
        "libssl-3.dll",
        "libcrypto-3.dll",
        "libssl-3-x64.dll",
        "libcrypto-3-x64.dll",
    )
    found, seen = [], set()
    for root in roots:
        if not os.path.isdir(root):
            continue
        for name in names:
            path = os.path.join(root, name)
            key = name.lower()
            if key not in seen and os.path.isfile(path):
                seen.add(key)
                found.append((path, "."))
    return found


def _certifi_datas():
    """cacert.pem из certifi: запасные корневые сертификаты для автообновления (updater.ssl_context)."""
    try:
        import certifi

        path = certifi.where()
        if os.path.isfile(path):
            return [(path, "certifi")]
    except Exception:
        pass
    return []


a = Analysis(
    [_r("pc_cleaner.py")],
    pathex=[ROOT, _r("src")],
    binaries=_ssl_binaries(),
    datas=[
        (_r("assets", "icon.ico"), "assets"),
        (_r("assets", "icon.png"), "assets"),
        (_r("assets", "logo-36.png"), "assets"),
        (_r("assets", "logo-48.png"), "assets"),
        (_r("assets", "logo-72.png"), "assets"),
        (_r("VERSION"), "."),
    ] + _certifi_datas(),
    hiddenimports=["ssl", "_ssl", "certifi"],
    hookspath=[],
    runtime_hooks=[],
    # Почта, xmlrpc, тесты и PIL программе не нужны. ssl/_ssl — нужны, не исключать.
    excludes=["xmlrpc", "ftplib", "smtplib", "unittest", "pydoc", "pytest", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PCCleaner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # --noconsole
    version=_r("scripts", "version_info.txt"),
    icon=_r("assets", "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="PCCleaner",
)
