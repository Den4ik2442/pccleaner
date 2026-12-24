r"""«Загрузка системы»: реальное время запуска Windows (Diagnostics-Performance) и умный менеджер автозагрузки.

Читает журнал Microsoft-Windows-Diagnostics-Performance/Operational:
- Event ID 100 — общее время загрузки, ядро ОС (MainPathBootTime) и автозагрузка/рабочий стол (BootPostBootTime).
- Event ID 101–109 — конкретные приложения, службы и драйверы, замедлившие старт.
- BIOS POST (FwPOSTTime) из реестра Session Manager\Power.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import startup as su

Runner = Callable[[str, int], tuple[int, str]]

PS_PREFIX = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='SilentlyContinue'; "

BOOT_DATA_PS = (
    r"$bios = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power').FwPOSTTime; "
    "$os = Get-CimInstance Win32_OperatingSystem; "
    "$lastBoot = if ($os -and $os.LastBootUpTime) { $os.LastBootUpTime.ToString('dd.MM.yyyy HH:mm') } else { '' }; "
    "$ev100 = @(Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Diagnostics-Performance/Operational'; Id=100} -MaxEvents 10 | ForEach-Object { "
    "  $x = [xml]$_.ToXml(); $m = @{}; "
    "  foreach ($d in $x.Event.EventData.Data) { $m[$d.Name] = $d.'#text' }; "
    "  [pscustomobject]@{"
    "    time=$_.TimeCreated.ToString('dd.MM.yyyy HH:mm'); "
    "    boot_ms=[int64]$m['BootTime']; "
    "    main_ms=[int64]$m['MainPathBootTime']; "
    "    post_ms=[int64]$m['BootPostBootTime']"
    "  } }); "
    "$evSlow = @(Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Diagnostics-Performance/Operational'; Id=101,102,103,104,105,106,107,108,109} -MaxEvents 35 | ForEach-Object { "
    "  $x = [xml]$_.ToXml(); $m = @{}; "
    "  foreach ($d in $x.Event.EventData.Data) { $m[$d.Name] = $d.'#text' }; "
    "  $nm = $m['FriendlyName']; if (-not $nm) { $nm = $m['Name'] }; if (-not $nm) { $nm = $m['FileName'] }; "
    "  [pscustomobject]@{"
    "    event_id=[int]$_.Id; "
    "    time=$_.TimeCreated.ToString('dd.MM.yyyy HH:mm'); "
    "    name=$nm; "
    "    file=$m['FileName']; "
    "    total_ms=[int64]$m['TotalTime']; "
    "    degradation_ms=[int64]$m['DegradationTime']"
    "  } }); "
    "[pscustomobject]@{bios_ms=$bios; last_boot=$lastBoot; boots=$ev100; slowdowns=$evSlow} | ConvertTo-Json -Compress -Depth 4"
)

RECOMMEND_RU = {
    "keep": "Системное — лучше оставить",
    "optional": "Можно отключить",
    "review": "Проверить",
}

KEEP_PATTERNS = (
    "securityhealth",
    "windowsdefender",
    "windefend",
    "realtek",
    "rtkaud",
    "ravcpl",
    "nvbackend",
    "nvidia",
    "igfx",
    "hkcmd",
    "amd",
    "radeon",
    "intel",
    "ctfmon",
    "syntpenh",
    "etdctrl",
    "audio",
    "bluetooth",
    "touchpad",
)

OPTIONAL_PATTERNS = (
    "discord",
    "onedrive",
    "steam",
    "roblox",
    "msedge",
    "edge",
    "telegram",
    "spotify",
    "epicgames",
    "battle.net",
    "skype",
    "zoom",
    "teams",
    "utorrent",
    "qbittorrent",
    "bittorrent",
    "viber",
    "whatsapp",
    "yandex",
    "chrome",
    "opera",
    "ccleaner",
    "overwolf",
    "riot",
    "origin",
    "ea desktop",
    "ubisoft",
    "gog",
    "vanguard",
    "wallpaper",
    "lightshot",
    "sharex",
    "dropbox",
    "googledrive",
)


@dataclass
class BootRecord:
    time: str
    total_ms: int
    main_ms: int
    post_ms: int

    @property
    def total_sec(self) -> float:
        return self.total_ms / 1000.0

    @property
    def main_sec(self) -> float:
        return self.main_ms / 1000.0

    @property
    def post_sec(self) -> float:
        return self.post_ms / 1000.0


@dataclass
class BootSlowdown:
    event_id: int
    time: str
    name: str
    file: str
    total_ms: int
    degradation_ms: int

    @property
    def kind_label(self) -> str:
        if self.event_id == 101:
            return "Приложение"
        if self.event_id == 102:
            return "Драйвер"
        if self.event_id == 103:
            return "Служба"
        if self.event_id in (106, 107, 108, 109):
            return "Система / фон"
        return "Компонент"

    @property
    def impact_ms(self) -> int:
        return self.degradation_ms if self.degradation_ms > 0 else self.total_ms


@dataclass
class StartupAdviceRow:
    entry: su.StartupEntry
    recommendation: str  # "keep" | "optional" | "review"
    recommendation_label: str
    slowdown_ms: int | None = None


def is_windows() -> bool:
    return os.name == "nt"


def run_powershell(script: str, timeout: int = 30) -> tuple[int, str]:
    import winapi

    return winapi.run_hidden(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", PS_PREFIX + script],
        timeout=timeout,
    )


def _json(text: str) -> Any:
    text = (text or "").strip().lstrip("﻿")
    start = min([i for i in (text.find("["), text.find("{")) if i >= 0], default=-1)
    if start < 0:
        return None
    try:
        return json.loads(text[start:])
    except ValueError:
        return None


def _rows(data: Any) -> list[dict]:
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    return []


def _int(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def format_seconds(sec: float | None) -> str:
    if sec is None:
        return "—"
    return f"{sec:.1f} с".replace(".", ",")


def format_ms(ms: int | None) -> str:
    if ms is None or ms <= 0:
        return "—"
    if ms >= 1000:
        return f"{ms / 1000.0:.1f} с".replace(".", ",")
    return f"{ms} мс"


def rate_boot_time(total_sec: float | None) -> tuple[str, str]:
    """Возвращает (подпись, тон: ok|accent|warn|danger)."""
    if total_sec is None:
        return "Нет данных", "muted"
    if total_sec <= 20.0:
        return "Быстро", "ok"
    if total_sec <= 45.0:
        return "Нормально", "accent"
    if total_sec <= 75.0:
        return "Медленно", "warn"
    return "Очень медленно", "danger"


def boot_delta_text(boots: list[BootRecord]) -> tuple[str, str]:
    """Сравнение последней загрузки с предыдущей: (текст, тон)."""
    if len(boots) < 2:
        return "", "muted"
    diff = boots[0].total_sec - boots[1].total_sec
    if abs(diff) < 0.2:
        return "Без изменений vs прошлый запуск", "muted"
    if diff < 0:
        return f"−{abs(diff):.1f} с быстрее прошлого запуска".replace(".", ","), "ok"
    return f"+{diff:.1f} с медленнее прошлого запуска".replace(".", ","), "warn"


def parse_boot_data(data: dict | None) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {
            "bios_ms": None,
            "last_boot": "",
            "boots": [],
            "slowdowns": [],
            "error": "Журнал Diagnostics-Performance недоступен.",
        }
    bios_ms = _int(data.get("bios_ms"))
    if bios_ms is not None and bios_ms <= 0:
        bios_ms = None
    last_boot = str(data.get("last_boot") or "").strip()

    boots: list[BootRecord] = []
    for row in _rows(data.get("boots")):
        boot_ms = _int(row.get("boot_ms")) or 0
        main_ms = _int(row.get("main_ms")) or 0
        post_ms = _int(row.get("post_ms")) or 0
        if boot_ms <= 0 and (main_ms > 0 or post_ms > 0):
            boot_ms = main_ms + post_ms
        if boot_ms > 0:
            boots.append(BootRecord(time=str(row.get("time") or ""), total_ms=boot_ms, main_ms=main_ms, post_ms=post_ms))

    # Группируем замедления по имени, сохраняя наибольшее влияние
    slow_map: dict[str, BootSlowdown] = {}
    for row in _rows(data.get("slowdowns")):
        name = str(row.get("name") or row.get("file") or "").strip()
        if not name:
            continue
        item = BootSlowdown(
            event_id=_int(row.get("event_id")) or 101,
            time=str(row.get("time") or ""),
            name=name,
            file=str(row.get("file") or "").strip(),
            total_ms=_int(row.get("total_ms")) or 0,
            degradation_ms=_int(row.get("degradation_ms")) or 0,
        )
        key = name.lower()
        prev = slow_map.get(key)
        if prev is None or item.impact_ms > prev.impact_ms:
            slow_map[key] = item

    slowdowns = sorted(slow_map.values(), key=lambda s: s.impact_ms, reverse=True)
    return {
        "bios_ms": bios_ms,
        "last_boot": last_boot,
        "boots": boots,
        "slowdowns": slowdowns,
        "error": "",
    }


def _norm_token(text: str) -> str:
    base = os.path.basename((text or "").strip().strip('"'))
    base = re.sub(r"\.(exe|lnk|bat|cmd|dll)$", "", base, flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9а-яё]+", "", base.lower())


def recommend_startup(entry: su.StartupEntry) -> tuple[str, str]:
    hay = f"{entry.display_name} {entry.command} {entry.target}".lower()
    for pat in KEEP_PATTERNS:
        if pat in hay:
            return "keep", RECOMMEND_RU["keep"]
    for pat in OPTIONAL_PATTERNS:
        if pat in hay:
            return "optional", RECOMMEND_RU["optional"]
    return "review", RECOMMEND_RU["review"]


def match_slowdown_ms(entry: su.StartupEntry, slowdowns: list[BootSlowdown]) -> int | None:
    if not slowdowns:
        return None
    tokens = {t for t in (_norm_token(entry.display_name), _norm_token(entry.target), _norm_token(entry.name)) if len(t) >= 3}
    if not tokens:
        return None
    best: int | None = None
    for s in slowdowns:
        s_tokens = {t for t in (_norm_token(s.name), _norm_token(s.file)) if len(t) >= 3}
        if any(a == b or (len(a) >= 4 and (a in b or b in a)) for a in tokens for b in s_tokens):
            ms = s.impact_ms
            if ms > 0 and (best is None or ms > best):
                best = ms
    return best


def build_startup_rows(entries: list[su.StartupEntry], slowdowns: list[BootSlowdown]) -> list[StartupAdviceRow]:
    rows: list[StartupAdviceRow] = []
    for e in entries:
        rec, label = recommend_startup(e)
        slow_ms = match_slowdown_ms(e, slowdowns)
        rows.append(StartupAdviceRow(entry=e, recommendation=rec, recommendation_label=label, slowdown_ms=slow_ms))
    # Сначала включённые, внутри — по замедлению и рекомендации
    rec_order = {"optional": 0, "review": 1, "keep": 2}
    rows.sort(
        key=lambda r: (
            0 if r.entry.enabled else 1,
            -(r.slowdown_ms or 0),
            rec_order.get(r.recommendation, 9),
            r.entry.display_name.lower(),
        )
    )
    return rows


def collect_boot_analysis(
    appdata: str | None = None,
    programdata: str | None = None,
    registry: su.Registry | None = None,
    runner: Runner | None = None,
    path_exists: Callable[[str], bool] = os.path.exists,
) -> dict[str, Any]:
    if runner is None and not is_windows():
        boot_info = parse_boot_data(None)
        boot_info["error"] = "Журнал загрузки Windows доступен только в Windows."
    else:
        run = runner or run_powershell
        _rc, out = run(BOOT_DATA_PS, 25)
        boot_info = parse_boot_data(_json(out))

    reg = registry if registry is not None else su.default_registry()
    entries = su.list_entries(appdata, programdata, reg, path_exists)
    startup_rows = build_startup_rows(entries, boot_info["slowdowns"])
    boot_info["startup_rows"] = startup_rows
    boot_info["entries"] = entries
    return boot_info


def toggle_startup_entry(
    entry: su.StartupEntry, registry: su.Registry | None = None, is_admin: bool = False
) -> bool:
    reg = registry if registry is not None else su.default_registry()
    new_state = not entry.enabled
    su.set_enabled(entry, new_state, reg, is_admin)
    return new_state
