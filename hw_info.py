"""«Здоровье и ПК»: состояние дисков (S.M.A.R.T.) и сведения о компьютере.

Без драйверов и сторонних библиотек: данные читаются штатными командами Windows
(Get-PhysicalDisk, Get-StorageReliabilityCounter, Get-CimInstance) через PowerShell.
На других системах и в тестах возвращаются пустые данные с понятным пояснением.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
from collections.abc import Callable
from typing import Any

Runner = Callable[[str, int], tuple[int, str]]

PS_PREFIX = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='SilentlyContinue'; "

DISKS_PS = (
    "Get-PhysicalDisk | ForEach-Object { $c = $_ | Get-StorageReliabilityCounter; "
    '[pscustomobject]@{name=$_.FriendlyName; media="$($_.MediaType)"; bus="$($_.BusType)"; '
    'health="$($_.HealthStatus)"; size=[int64]$_.Size; temp=$c.Temperature; wear=$c.Wear; '
    "hours=$c.PowerOnHours; rerr=$c.ReadErrorsTotal; werr=$c.WriteErrorsTotal} } | ConvertTo-Json -Compress"
)

SYSTEM_PS = (
    "$os = Get-CimInstance Win32_OperatingSystem; $cs = Get-CimInstance Win32_ComputerSystem; "
    "$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1; "
    "$bb = Get-CimInstance Win32_BaseBoard | Select-Object -First 1; "
    "$bios = Get-CimInstance Win32_BIOS | Select-Object -First 1; "
    "[pscustomobject]@{ os_name=$os.Caption; os_version=$os.Version; os_build=$os.BuildNumber; os_arch=$os.OSArchitecture; "  # noqa: E501
    "pc_name=$env:COMPUTERNAME; pc_model=(($cs.Manufacturer, $cs.Model) -join ' '); ram_total=[int64]$cs.TotalPhysicalMemory; "  # noqa: E501
    "cpu=$cpu.Name; cores=$cpu.NumberOfCores; threads=$cpu.NumberOfLogicalProcessors; "
    "board=(($bb.Manufacturer, $bb.Product) -join ' '); bios=(($bios.Manufacturer, $bios.SMBIOSBIOSVersion) -join ' '); "  # noqa: E501
    "bios_date=$(if ($bios.ReleaseDate) { $bios.ReleaseDate.ToString('dd.MM.yyyy') } else { '' }); "
    "gpu=@(Get-CimInstance Win32_VideoController | ForEach-Object { [pscustomobject]@{name=$_.Name; driver=$_.DriverVersion; "  # noqa: E501
    "date=$(if ($_.DriverDate) { $_.DriverDate.ToString('dd.MM.yyyy') } else { '' })} }); "
    "ram=@(Get-CimInstance Win32_PhysicalMemory | ForEach-Object { [pscustomobject]@{maker=$_.Manufacturer; "
    "part=$_.PartNumber; speed=$(if ($_.ConfiguredClockSpeed) { $_.ConfiguredClockSpeed } else { $_.Speed }); "
    "size=[int64]$_.Capacity; type=$_.SMBIOSMemoryType} }) } | ConvertTo-Json -Compress -Depth 4"
)

HEALTH_RU = {"healthy": "Здоров", "warning": "Внимание", "unhealthy": "Проблема"}
MEMORY_TYPES = {
    20: "DDR",
    21: "DDR2",
    22: "DDR2 FB-DIMM",
    24: "DDR3",
    26: "DDR4",
    27: "LPDDR",
    28: "LPDDR2",
    29: "LPDDR3",
    30: "LPDDR4",
    34: "DDR5",
    35: "LPDDR5",
}


def is_windows() -> bool:
    return os.name == "nt"


def run_powershell(script: str, timeout: int = 60) -> tuple[int, str]:
    import winapi

    return winapi.run_hidden(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", PS_PREFIX + script],
        timeout=timeout,
    )


def _json(text: str) -> Any:
    text = (text or "").strip().lstrip("\ufeff")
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


def format_size(n: int | float | None) -> str:
    if not n:
        return "—"
    gb = float(n) / 1024**3
    if gb >= 1000:
        return f"{gb / 1024:.1f} ТБ".replace(".", ",")
    return f"{gb:.0f} ГБ" if gb >= 10 else f"{gb:.1f} ГБ".replace(".", ",")


def health_ru(value: Any) -> str:
    text = str(value or "").strip()
    return HEALTH_RU.get(text.lower(), text or "Неизвестно")


def media_ru(media: Any, bus: Any = "") -> str:
    m = str(media or "").strip().upper()
    kind = m if m in ("SSD", "HDD", "SCM") else "Тип не определён"
    if str(bus or "").strip().upper() == "NVME":
        kind += " (NVMe)" if m in ("SSD", "SCM") else " NVMe"
    return kind


def parse_disks(text: str) -> list[dict]:
    out = []
    for row in _rows(_json(text)):
        temp = _int(row.get("temp"))
        out.append(
            {
                "name": str(row.get("name") or "Диск").strip(),
                "type": media_ru(row.get("media"), row.get("bus")),
                "size": _int(row.get("size")) or 0,
                "health": health_ru(row.get("health")),
                "wear": _int(row.get("wear")),
                "hours": _int(row.get("hours")),
                "read_errors": _int(row.get("rerr")),
                "write_errors": _int(row.get("werr")),
                "temp": temp if temp else None,
            }
        )
    return out


def _clean(text: Any) -> str:
    return " ".join(str(text or "").split())


def parse_system(text: str) -> dict:
    data = _json(text)
    if not isinstance(data, dict):
        return {}
    gpus = []
    for g in _rows(data.get("gpu")):
        name = _clean(g.get("name"))
        if name:
            gpus.append({"name": name, "driver": _clean(g.get("driver")), "date": _clean(g.get("date"))})
    sticks = []
    for s in _rows(data.get("ram")):
        sticks.append(
            {
                "maker": _clean(s.get("maker")),
                "part": _clean(s.get("part")),
                "speed": _int(s.get("speed")),
                "size": _int(s.get("size")) or 0,
                "type": MEMORY_TYPES.get(_int(s.get("type")) or 0, ""),
            }
        )
    os_name = _clean(data.get("os_name"))
    build = _clean(data.get("os_build"))
    return {
        "os": os_name + (f" (сборка {build})" if build else ""),
        "arch": _clean(data.get("os_arch")),
        "pc": _clean(data.get("pc_model")) or _clean(data.get("pc_name")),
        "cpu": _clean(data.get("cpu")),
        "cores": _int(data.get("cores")),
        "threads": _int(data.get("threads")),
        "board": _clean(data.get("board")),
        "bios": _clean(data.get("bios")) + (f" от {_clean(data.get('bios_date'))}" if data.get("bios_date") else ""),
        "ram_total": _int(data.get("ram_total")) or 0,
        "gpus": gpus,
        "sticks": sticks,
    }


def _runner(runner: Runner | None) -> Runner | None:
    if runner is not None:
        return runner
    return run_powershell if is_windows() else None


def collect_disks(runner: Runner | None = None) -> tuple[list[dict], str]:
    run = _runner(runner)
    if run is None:
        return [], "Здоровье дисков читается только в Windows."
    code, out = run(DISKS_PS, 60)
    disks = parse_disks(out) if code == 0 or out.strip() else []
    if not disks:
        return [], "Windows не отдала сведения о дисках. Попробуйте запустить программу от имени администратора."
    return disks, ""


def collect_system(runner: Runner | None = None) -> tuple[dict, str]:
    run = _runner(runner)
    if run is None:
        return {"os": f"{platform.system()} {platform.release()}", "cpu": platform.processor()}, (
            "Подробные сведения о компьютере читаются только в Windows."
        )
    code, out = run(SYSTEM_PS, 60)
    info = parse_system(out) if code == 0 or out.strip() else {}
    if not info:
        return {}, "Не удалось прочитать сведения о компьютере."
    return info, ""


def collect_all(runner: Runner | None = None) -> dict:
    disks, derr = collect_disks(runner)
    info, serr = collect_system(runner)
    return {"disks": disks, "disk_error": derr, "system": info, "system_error": serr}


def stick_text(s: dict) -> str:
    parts = [format_size(s.get("size"))]
    if s.get("type"):
        parts.append(s["type"])
    if s.get("speed"):
        parts.append(f"{s['speed']} МГц")
    maker = " ".join(x for x in (s.get("maker"), s.get("part")) if x)
    if maker:
        parts.append(maker)
    return " · ".join(parts)


def system_rows(info: dict) -> list[tuple[str, str]]:
    """Строки «О компьютере»: (подпись, значение)."""
    rows: list[tuple[str, str]] = []
    if info.get("os"):
        rows.append(("Операционная система", info["os"] + (f", {info['arch']}" if info.get("arch") else "")))
    if info.get("pc"):
        rows.append(("Компьютер", info["pc"]))
    if info.get("cpu"):
        cores = ""
        if info.get("cores"):
            cores = f" ({info['cores']} ядер / {info.get('threads') or info['cores']} потоков)"
        rows.append(("Процессор", info["cpu"] + cores))
    if info.get("board"):
        rows.append(("Материнская плата", info["board"]))
    if info.get("bios"):
        rows.append(("BIOS", info["bios"]))
    for i, g in enumerate(info.get("gpus") or []):
        drv = f" — драйвер {g['driver']}" if g.get("driver") else ""
        drv += f" от {g['date']}" if g.get("driver") and g.get("date") else ""
        rows.append(("Видеокарта" if i == 0 else "Видеокарта 2", g["name"] + drv))
    sticks = info.get("sticks") or []
    total = info.get("ram_total") or sum(s.get("size") or 0 for s in sticks)
    if total or sticks:
        rows.append(("Оперативная память", format_size(total) + (f", планок: {len(sticks)}" if sticks else "")))
        for i, s in enumerate(sticks, 1):
            rows.append((f"Планка {i}", stick_text(s)))
    return rows


def summary_text(data: dict) -> str:
    """Текст для кнопки «Скопировать конфиг»."""
    lines = ["Конфигурация компьютера", ""]
    for label, value in system_rows(data.get("system") or {}):
        lines.append(f"{label}: {value}")
    disks = data.get("disks") or []
    if disks:
        lines += ["", "Диски:"]
        for d in disks:
            extra = []
            if d.get("wear") is not None:
                extra.append(f"износ {d['wear']}%")
            if d.get("hours") is not None:
                extra.append(f"наработка {d['hours']} ч")
            tail = f" ({', '.join(extra)})" if extra else ""
            lines.append(f"- {d['name']}, {d['type']}, {format_size(d['size'])}, состояние: {d['health']}{tail}")
    try:
        usage = shutil.disk_usage(os.environ.get("SYSTEMDRIVE", "C:") + "\\")
        lines += ["", f"Системный диск: занято {format_size(usage.used)} из {format_size(usage.total)}"]
    except OSError:
        pass
    lines += ["", "Собрано в PC Cleaner."]
    return "\n".join(lines)
