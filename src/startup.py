"""Менеджер автозагрузки — обратимо, как в Диспетчере задач.

Записи Run и ярлыки в папках «Автозагрузка» НИКОГДА не удаляются и не меняются.
Включение/выключение — это только значение в ключах
``...\\Explorer\\StartupApproved\\{Run,Run32,StartupFolder}``:
первый байт 02 — включено, 03 — выключено (ровно так делает Диспетчер задач,
поэтому его вкладка «Автозагрузка» показывает тот же статус).

Работа с реестром спрятана за интерфейсом ``Registry``: на Windows — ``winreg``,
в тестах — словарь в памяти.
"""

from __future__ import annotations

import os
import re
import struct
import sys
import time
from dataclasses import dataclass
from typing import Protocol

HKCU, HKLM = "HKCU", "HKLM"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_WOW = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
USER_STARTUP = ("Microsoft", "Windows", "Start Menu", "Programs", "Startup")
COMMON_STARTUP = ("Microsoft", "Windows", "Start Menu", "Programs", "StartUp")

ENABLED_BYTES = bytes([0x02]) + bytes(11)

EXEC_EXT = (".exe", ".bat", ".cmd", ".com", ".lnk", ".vbs", ".ps1", ".url")


class Registry(Protocol):
    def values(self, hive: str, key: str) -> list[tuple[str, object]]: ...
    def get(self, hive: str, key: str, name: str) -> object | None: ...
    def set_binary(self, hive: str, key: str, name: str, data: bytes) -> None: ...


class FakeRegistry:
    """Реестр в памяти — для тестов и запуска на Linux."""

    def __init__(self, data: dict[tuple[str, str], dict[str, object]] | None = None):
        self.data = {(h, k.lower()): dict(v) for (h, k), v in (data or {}).items()}

    def values(self, hive: str, key: str) -> list[tuple[str, object]]:
        return list(self.data.get((hive, key.lower()), {}).items())

    def get(self, hive: str, key: str, name: str) -> object | None:
        return self.data.get((hive, key.lower()), {}).get(name)

    def set_binary(self, hive: str, key: str, name: str, data: bytes) -> None:
        self.data.setdefault((hive, key.lower()), {})[name] = bytes(data)


class WinRegistry:
    """Настоящий реестр. Пути с WOW6432Node открываются буквально (KEY_WOW64_64KEY)."""

    def __init__(self) -> None:
        import winreg  # только Windows

        self.w = winreg
        self.roots = {HKCU: winreg.HKEY_CURRENT_USER, HKLM: winreg.HKEY_LOCAL_MACHINE}

    def values(self, hive: str, key: str) -> list[tuple[str, object]]:
        w = self.w
        out: list[tuple[str, object]] = []
        try:
            with w.OpenKey(self.roots[hive], key, 0, w.KEY_READ | w.KEY_WOW64_64KEY) as k:
                i = 0
                while True:
                    try:
                        name, value, _t = w.EnumValue(k, i)
                    except OSError:
                        break
                    out.append((name, value))
                    i += 1
        except OSError:
            pass
        return out

    def get(self, hive: str, key: str, name: str) -> object | None:
        w = self.w
        try:
            with w.OpenKey(self.roots[hive], key, 0, w.KEY_READ | w.KEY_WOW64_64KEY) as k:
                return w.QueryValueEx(k, name)[0]
        except OSError:
            return None

    def set_binary(self, hive: str, key: str, name: str, data: bytes) -> None:
        w = self.w
        with w.CreateKeyEx(self.roots[hive], key, 0, w.KEY_SET_VALUE | w.KEY_WOW64_64KEY) as k:
            w.SetValueEx(k, name, 0, w.REG_BINARY, data)


def default_registry() -> Registry:
    if sys.platform == "win32":
        return WinRegistry()
    return FakeRegistry()


@dataclass(frozen=True)
class Source:
    id: str
    label: str
    hive: str
    kind: str  # "reg" | "folder"
    location: str  # ключ реестра или папка
    approved: str  # Run | Run32 | StartupFolder


@dataclass
class StartupEntry:
    name: str  # имя значения реестра или имя файла ярлыка
    command: str
    source: Source
    enabled: bool
    target: str
    target_exists: bool
    raw_state: bytes | None

    @property
    def requires_admin(self) -> bool:
        return self.source.hive == HKLM

    @property
    def display_name(self) -> str:
        if self.source.kind == "folder":
            return os.path.splitext(self.name)[0]
        return self.name

    @property
    def approved_key(self) -> str:
        return f"{APPROVED}\\{self.source.approved}"


def sources(appdata: str | None, programdata: str | None) -> list[Source]:
    out = [
        Source("hkcu_run", "Реестр: пользователь (HKCU Run)", HKCU, "reg", RUN, "Run"),
        Source("hkcu_run32", "Реестр: пользователь, 32-бит (HKCU WOW6432Node)", HKCU, "reg", RUN_WOW, "Run32"),
        Source("hklm_run", "Реестр: все пользователи (HKLM Run)", HKLM, "reg", RUN, "Run"),
        Source("hklm_run32", "Реестр: все пользователи, 32-бит (HKLM WOW6432Node)", HKLM, "reg", RUN_WOW, "Run32"),
    ]
    if appdata:
        out.append(
            Source(
                "user_folder",
                "Папка «Автозагрузка» пользователя",
                HKCU,
                "folder",
                os.path.join(appdata, *USER_STARTUP),
                "StartupFolder",
            )
        )
    if programdata:
        out.append(
            Source(
                "common_folder",
                "Общая папка «Автозагрузка»",
                HKLM,
                "folder",
                os.path.join(programdata, *COMMON_STARTUP),
                "StartupFolder",
            )
        )
    return out


def is_enabled_state(data: object | None) -> bool:
    """Нет значения — включено. Иначе чётный первый байт (02, 06) — включено, нечётный (03, 07) — выключено."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        return True
    return data[0] % 2 == 0


def filetime_now(now: float | None = None) -> bytes:
    t = time.time() if now is None else now
    return struct.pack("<Q", int((t + 11644473600) * 10_000_000))


def state_bytes(enabled: bool, now: float | None = None) -> bytes:
    """12 байт, как пишет Диспетчер задач: 02 00.. или 03 00 00 00 + FILETIME выключения."""
    if enabled:
        return ENABLED_BYTES
    return bytes([0x03, 0, 0, 0]) + filetime_now(now)


# --------------------------------------------------------------------------- #
# Разбор команды и ярлыков
# --------------------------------------------------------------------------- #
_ENV_RE = re.compile(r"%([^%]+)%")


def expand_win_vars(s: str, environ: dict[str, str] | None = None) -> str:
    env = {k.lower(): v for k, v in (environ if environ is not None else os.environ).items()}
    return _ENV_RE.sub(lambda m: env.get(m.group(1).lower(), m.group(0)), s)


def extract_target(command: str, exists=os.path.exists, environ: dict[str, str] | None = None) -> str:
    """Путь к исполняемому файлу из командной строки автозапуска."""
    cmd = expand_win_vars(command.strip(), environ)
    if not cmd:
        return ""
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        return cmd[1:end] if end > 0 else cmd[1:]
    tokens = cmd.split(" ")
    for i in range(1, len(tokens) + 1):
        cand = " ".join(tokens[:i])
        if cand.lower().endswith(EXEC_EXT) and exists(cand):
            return cand
    for i in range(1, len(tokens) + 1):
        cand = " ".join(tokens[:i])
        if cand.lower().endswith(EXEC_EXT):
            return cand
    return tokens[0]


def parse_lnk(data: bytes) -> tuple[str, str]:
    """Минимальный разбор .lnk (MS-SHLLINK): (путь к цели, аргументы). Без COM и без запуска."""
    if len(data) < 0x4C or struct.unpack_from("<I", data, 0)[0] != 0x4C:
        return "", ""
    flags = struct.unpack_from("<I", data, 0x14)[0]
    pos = 0x4C
    target = ""
    try:
        if flags & 0x1:  # HasLinkTargetIDList
            pos += 2 + struct.unpack_from("<H", data, pos)[0]
        if flags & 0x2:  # HasLinkInfo
            li = pos
            size, hsize, liflags = struct.unpack_from("<III", data, li)
            base_off, _net, suffix_off = struct.unpack_from("<III", data, li + 16)
            if liflags & 0x1:
                if hsize >= 0x24:
                    uoff = struct.unpack_from("<I", data, li + 28)[0]
                    target = _read_wstr(data, li + uoff)
                if not target:
                    target = _read_astr(data, li + base_off)
                suffix = _read_astr(data, li + suffix_off) if suffix_off else ""
                if suffix:
                    target = target.rstrip("\\") + "\\" + suffix
            pos += size
        unicode = bool(flags & 0x80)
        args = ""
        for bit in (0x4, 0x8, 0x10, 0x20):  # NAME, RELATIVE_PATH, WORKING_DIR, ARGUMENTS
            if flags & bit:
                n = struct.unpack_from("<H", data, pos)[0]
                pos += 2
                raw = data[pos : pos + (n * 2 if unicode else n)]
                pos += n * 2 if unicode else n
                text = raw.decode("utf-16-le" if unicode else "cp1251", "replace")
                if bit == 0x20:
                    args = text
                elif bit == 0x8 and not target:
                    target = text
        return target, args
    except struct.error:
        return target, ""


def _read_astr(data: bytes, off: int) -> str:
    end = data.find(b"\0", off)
    return data[off:end].decode("mbcs" if sys.platform == "win32" else "cp1251", "replace") if end > off else ""


def _read_wstr(data: bytes, off: int) -> str:
    end = off
    while end + 1 < len(data) and data[end : end + 2] != b"\0\0":
        end += 2
    return data[off:end].decode("utf-16-le", "replace")


# --------------------------------------------------------------------------- #
# Список и переключение
# --------------------------------------------------------------------------- #
def list_entries(
    appdata: str | None, programdata: str | None, registry: Registry, exists=os.path.exists
) -> list[StartupEntry]:
    out: list[StartupEntry] = []
    for src in sources(appdata, programdata):
        approved = f"{APPROVED}\\{src.approved}"
        if src.kind == "reg":
            for name, value in registry.values(src.hive, src.location):
                if not name or not isinstance(value, str):
                    continue
                state = registry.get(src.hive, approved, name)
                target = extract_target(value, exists)
                out.append(
                    StartupEntry(
                        name,
                        value,
                        src,
                        is_enabled_state(state),
                        target,
                        bool(target) and exists(target),
                        _as_bytes(state),
                    )
                )
        else:
            try:
                names = sorted(os.listdir(src.location))
            except OSError:
                continue
            for fname in names:
                if fname.lower() == "desktop.ini":
                    continue
                full = os.path.join(src.location, fname)
                if not os.path.isfile(full):
                    continue
                command, target = full, full
                if fname.lower().endswith(".lnk"):
                    try:
                        with open(full, "rb") as fh:
                            t, a = parse_lnk(fh.read(65536))
                    except OSError:
                        t, a = "", ""
                    if t:
                        target = t
                        command = f'"{t}" {a}'.strip()
                state = registry.get(src.hive, approved, fname)
                out.append(
                    StartupEntry(fname, command, src, is_enabled_state(state), target, exists(target), _as_bytes(state))
                )
    return out


def _as_bytes(v: object | None) -> bytes | None:
    return bytes(v) if isinstance(v, (bytes, bytearray)) else None


def set_enabled(
    entry: StartupEntry, enabled: bool, registry: Registry, is_admin: bool, log=None, now: float | None = None
) -> None:
    """Включить/выключить запись. Меняется ТОЛЬКО StartupApproved; сама запись остаётся."""
    if entry.requires_admin and not is_admin:
        raise PermissionError("Для записей «для всех пользователей» нужны права администратора")
    new = state_bytes(enabled, now)
    old = entry.raw_state
    registry.set_binary(entry.source.hive, entry.approved_key, entry.name, new)
    if log is not None:
        log.write(
            f"STARTUP\t{'enable' if enabled else 'disable'}\t{entry.source.id}\t{entry.name}\t"
            f"old={old.hex() if old else '-'}\tnew={new.hex()}"
        )
    entry.enabled = enabled
    entry.raw_state = new
