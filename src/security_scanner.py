"""«Безопасность» (антивирус ±): Windows Defender, исключения, сеть, файл, статусы защиты и эвристика.

Без сторонних библиотек: работает со штатными средствами Windows через PowerShell
и прямым чтением файлов/реестра. На Linux и в тестах все вызовы подменяются через runner/registry.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import startup as su

Runner = Callable[[str, int], tuple[int, str]]

PS_PREFIX = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='SilentlyContinue'; "

SEVERITY_RU = {
    "safe": "Безопасно",
    "review": "Проверить",
    "suspicious": "Подозрительно",
}

SEVERITY_ORDER = {"suspicious": 0, "review": 1, "safe": 2}

SUSPICIOUS_DIR_PATTERNS = (
    r"\\temp\\",
    r"\\tmp\\",
    r"\\downloads\\",
    r"\\users\\public\\",
    r"\\appdata\\local\\temp\\",
    r"\\recycle\.bin\\",
)

USER_WRITABLE_NET_PATTERNS = (
    r"\\temp\\",
    r"\\tmp\\",
    r"\\downloads\\",
    r"\\users\\public\\",
    r"\\appdata\\",
    r"\\programdata\\",
)

SUSPICIOUS_CMD_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(?i)powershell(?:\.exe)?\s+.*(?:-enc|-encodedcommand|\s-e\s|\s-ec\s)", "Закодированная команда PowerShell (-enc)"),
    (r"(?i)powershell(?:\.exe)?\s+.*(?:downloadstring|iwr\s|invoke-webrequest|invoke-expression|\biex\b)", "Загрузка и выполнение скрипта через PowerShell"),
    (r"(?i)\bmshta(?:\.exe)?\b", "Запуск скрипта через mshta.exe"),
    (r"(?i)\b(?:wscript|cscript)(?:\.exe)?\b.*\.(?:vbs|vbe|js|jse|wsf)", "Запуск скрипта через wscript/cscript"),
    (r"(?i)\bcertutil(?:\.exe)?\b.*(?:-urlcache|-decode)", "Использование certutil для загрузки/декодирования"),
    (r"(?i)\bbitsadmin(?:\.exe)?\b.*/transfer", "Скрытая загрузка файла через bitsadmin"),
    (r"(?i)\bregsvr32(?:\.exe)?\b.*/i:http", "Удалённый запуск сценария через regsvr32"),
    (r"(?i)\brundll32(?:\.exe)?\b.*javascript:", "Запуск сценария через rundll32"),
)

SUSPICIOUS_EXCLUSION_EXTS = {".exe", ".dll", ".ps1", ".bat", ".cmd", ".vbs", ".js", ".scr", ".msi", "exe", "dll", "ps1", "bat", "cmd"}
SUSPICIOUS_EXCLUSION_PATH_RE = re.compile(
    r"(?i)^(?:[a-z]:\\?$|.*\\(?:temp|tmp|downloads|appdata|programdata|users\\public)(?:\\|$)|%temp%|%appdata%|%localappdata%)"
)

SENSITIVE_HOST_DOMAINS = (
    "windowsupdate.com",
    "microsoft.com",
    "kaspersky",
    "drweb",
    "virustotal.com",
    "malwarebytes",
    "avast",
    "eset",
    "sberbank",
    "tinkoff",
    "tbank",
    "gosuslugi",
    "google.com",
)

DEFENDER_STATUS_PS = (
    "$s = Get-MpComputerStatus; "
    "$avs = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | "
    "ForEach-Object { [pscustomobject]@{name=$_.displayName; state=$_.productState} }); "
    "[pscustomobject]@{"
    "available=($null -ne $s); "
    "av_enabled=$s.AntivirusEnabled; "
    "rt_enabled=$s.RealTimeProtectionEnabled; "
    "antispyware=$s.AntispywareEnabled; "
    "am_service=$s.AMServiceEnabled; "
    "behavior_monitor=$s.BehaviorMonitorEnabled; "
    "sig_version=$s.AntivirusSignatureVersion; "
    "sig_updated=$(if ($s.AntivirusSignatureLastUpdated) { $s.AntivirusSignatureLastUpdated.ToString('dd.MM.yyyy HH:mm') } else { '' }); "
    "sig_age=$s.AntivirusSignatureAge; "
    "quick_scan_age=$s.QuickScanAge; "
    "quick_scan_end=$(if ($s.QuickScanEndTime) { $s.QuickScanEndTime.ToString('dd.MM.yyyy HH:mm') } else { '' }); "
    "products=$avs"
    "} | ConvertTo-Json -Compress -Depth 4"
)

DEFENDER_EXCLUSIONS_PS = (
    "$p = Get-MpPreference; "
    "[pscustomobject]@{"
    "available=($null -ne $p); "
    "paths=@($p.ExclusionPath | Where-Object { $_ }); "
    "processes=@($p.ExclusionProcess | Where-Object { $_ }); "
    "extensions=@($p.ExclusionExtension | Where-Object { $_ })"
    "} | ConvertTo-Json -Compress -Depth 3"
)

DEFENDER_THREATS_PS = (
    "$cat = @{}; Get-MpThreat | ForEach-Object { $cat[[string]$_.ThreatID] = $_.ThreatName }; "
    "@(Get-MpThreatDetection | Sort-Object InitialDetectionTime -Descending | Select-Object -First 20 | ForEach-Object { "
    "$tid = [string]$_.ThreatID; "
    "[pscustomobject]@{"
    "threat_id=$tid; "
    'name=$(if ($cat.ContainsKey($tid)) { $cat[$tid] } else { "Threat #$tid" }); '
    "time=$(if ($_.InitialDetectionTime) { $_.InitialDetectionTime.ToString('dd.MM.yyyy HH:mm') } else { '' }); "
    "resources=@($_.Resources | Where-Object { $_ }); "
    "action_success=$_.ActionSuccess"
    "} }) | ConvertTo-Json -Compress -Depth 3"
)

HARDENING_PS = (
    '$fw = @(Get-NetFirewallProfile | ForEach-Object { [pscustomobject]@{name="$($_.Name)"; enabled=[bool]$_.Enabled} }); '
    r"$uac = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'; "
    r"$ss1 = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer').SmartScreenEnabled; "
    r"$ss2 = (Get-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\System').EnableSmartScreen; "
    r"$rdp = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server').fDenyTSConnections; "
    "[pscustomobject]@{"
    "firewall=$fw; "
    "uac_lua=$uac.EnableLUA; "
    "uac_prompt=$uac.ConsentPromptBehaviorAdmin; "
    "smartscreen_explorer=$ss1; "
    "smartscreen_policy=$ss2; "
    "rdp_deny=$rdp"
    "} | ConvertTo-Json -Compress -Depth 4"
)

NETWORK_AUDIT_PS = (
    "$conns = @(Get-NetTCPConnection -State Established | Where-Object { "
    "$_.RemoteAddress -notin @('127.0.0.1','::1','0.0.0.0','::') -and "
    "$_.RemoteAddress -notlike 'fe80:*' }); "
    "$pmap = @{}; Get-CimInstance Win32_Process | ForEach-Object { $pmap[[int]$_.ProcessId] = $_ }; "
    "$sigCache = @{}; "
    "$out = @(); "
    "foreach ($c in $conns) { "
    "$pid0 = [int]$c.OwningProcess; $proc = $pmap[$pid0]; "
    "$pname = if ($proc) { $proc.Name } else { (Get-Process -Id $pid0).ProcessName }; "
    "$ppath = if ($proc -and $proc.ExecutablePath) { $proc.ExecutablePath } else { '' }; "
    "$sigStatus = 'Unknown'; $signer = ''; "
    "if ($ppath) { "
    "  if (-not $sigCache.ContainsKey($ppath)) { "
    "    $sg = Get-AuthenticodeSignature -LiteralPath $ppath; "
    "    $subj = if ($sg.SignerCertificate) { $sg.SignerCertificate.Subject } else { '' }; "
    '    $sigCache[$ppath] = @{status="$($sg.Status)"; signer=$subj}; '
    "  } "
    "  $sigStatus = $sigCache[$ppath].status; $signer = $sigCache[$ppath].signer; "
    "} "
    "$out += [pscustomobject]@{"
    "pid=$pid0; process=$pname; path=$ppath; "
    "remote_ip=$c.RemoteAddress; remote_port=[int]$c.RemotePort; local_port=[int]$c.LocalPort; "
    "sig_status=$sigStatus; signer=$signer"
    "} }; "
    "$out | ConvertTo-Json -Compress -Depth 3"
)

HEURISTIC_PS = (
    r"$tasks = @(Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' -and $_.State -ne 'Disabled' } | ForEach-Object { "
    "$acts = @($_.Actions | ForEach-Object { (($_.Execute, $_.Arguments) -join ' ').Trim() }); "
    "[pscustomobject]@{name=$_.TaskName; path=$_.TaskPath; command=($acts -join ' ; ')} }); "
    "$procs = @(Get-CimInstance Win32_Process | Select-Object Name, ProcessId, ExecutablePath, CommandLine | ForEach-Object { "
    "[pscustomobject]@{name=$_.Name; pid=[int]$_.ProcessId; path=$_.ExecutablePath; cmd=$_.CommandLine} }); "
    "[pscustomobject]@{tasks=$tasks; processes=$procs} | ConvertTo-Json -Compress -Depth 4"
)


@dataclass
class DefenderStatus:
    available: bool = False
    av_enabled: bool = False
    rt_enabled: bool = False
    antispyware: bool = False
    am_service: bool = False
    behavior_monitor: bool = False
    sig_version: str = ""
    sig_updated: str = ""
    sig_age: int | None = None
    quick_scan_age: int | None = None
    quick_scan_end: str = ""
    third_party_av: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def summary_tone(self) -> str:
        if self.available and self.av_enabled and self.rt_enabled:
            if self.sig_age is not None and self.sig_age > 7:
                return "warn"
            return "ok"
        if self.third_party_av:
            return "accent"
        return "danger" if self.available else "warn"

    @property
    def summary_label(self) -> str:
        if self.available and self.av_enabled and self.rt_enabled:
            if self.sig_age is not None and self.sig_age > 7:
                return "Базы устарели"
            return "Защита активна"
        if self.third_party_av:
            return f"Сторонний АВ: {self.third_party_av[0]}"
        if self.available:
            return "Защита отключена"
        return "Недоступен"


@dataclass
class HardeningItem:
    key: str
    title: str
    status: str  # "ok" | "warn" | "danger" | "unknown"
    value: str
    detail: str


@dataclass
class SecurityFinding:
    category: str  # "Исключения Defender" | "Автозагрузка" | "Планировщик" | "Процессы" | "Файл hosts"
    severity: str  # "safe" | "review" | "suspicious"
    title: str
    target: str
    reason: str

    @property
    def severity_label(self) -> str:
        return SEVERITY_RU.get(self.severity, self.severity)


@dataclass
class NetworkConnection:
    pid: int
    process: str
    path: str
    remote_ip: str
    remote_port: int
    local_port: int
    sig_status: str  # Valid | NotSigned | HashMismatch | Unknown ...
    signer: str
    severity: str  # "safe" | "review" | "suspicious"
    reason: str

    @property
    def severity_label(self) -> str:
        return SEVERITY_RU.get(self.severity, self.severity)


@dataclass
class ThreatRecord:
    threat_id: str
    name: str
    time: str
    resources: list[str]
    action_success: bool | None


@dataclass
class FileInspection:
    path: str
    exists: bool
    size: int = 0
    sha256: str = ""
    sig_status: str = "Unknown"
    signer: str = ""
    severity: str = "review"
    reasons: list[str] = field(default_factory=list)
    virustotal_url: str = ""
    error: str = ""

    @property
    def severity_label(self) -> str:
        return SEVERITY_RU.get(self.severity, self.severity)


def is_windows() -> bool:
    return os.name == "nt"


def run_powershell(script: str, timeout: int = 60) -> tuple[int, str]:
    import winapi

    return winapi.run_hidden(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", PS_PREFIX + script],
        timeout=timeout,
    )


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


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


def extract_signer_cn(subject: str) -> str:
    if not subject:
        return ""
    m = re.search(r'CN=(?:"([^"]+)"|([^,]+))', subject)
    if m:
        return (m.group(1) or m.group(2) or "").strip()
    return subject.strip()


def _is_private_ip(ip: str) -> bool:
    if not ip:
        return True
    ip_l = ip.lower()
    if ip_l in ("127.0.0.1", "::1", "0.0.0.0", "::"):
        return True
    if ip_l.startswith(("10.", "192.168.", "169.254.", "fe80:", "fc", "fd")):
        return True
    if ip_l.startswith("172."):
        parts = ip_l.split(".")
        if len(parts) >= 2 and parts[1].isdigit() and 16 <= int(parts[1]) <= 31:
            return True
    return False


# --------------------------------------------------------------------------- #
# 1. Windows Defender: статус, действия, угрозы, исключения
# --------------------------------------------------------------------------- #
def parse_defender_status(data: dict | None) -> DefenderStatus:
    if not isinstance(data, dict):
        return DefenderStatus(available=False, error="Не удалось получить статус Windows Defender.")
    products_raw = _rows(data.get("products"))
    third_party = [
        str(p.get("name", "")).strip()
        for p in products_raw
        if p.get("name") and "windows defender" not in str(p.get("name", "")).lower()
    ]
    return DefenderStatus(
        available=bool(data.get("available")),
        av_enabled=bool(data.get("av_enabled")),
        rt_enabled=bool(data.get("rt_enabled")),
        antispyware=bool(data.get("antispyware")),
        am_service=bool(data.get("am_service")),
        behavior_monitor=bool(data.get("behavior_monitor")),
        sig_version=str(data.get("sig_version") or "").strip(),
        sig_updated=str(data.get("sig_updated") or "").strip(),
        sig_age=_int(data.get("sig_age")),
        quick_scan_age=_int(data.get("quick_scan_age")),
        quick_scan_end=str(data.get("quick_scan_end") or "").strip(),
        third_party_av=third_party,
    )


def get_defender_status(runner: Runner | None = None) -> DefenderStatus:
    if runner is None and not is_windows():
        return DefenderStatus(available=False, error="Windows Defender доступен только в Windows.")
    run = runner or run_powershell
    rc, out = run(DEFENDER_STATUS_PS, 25)
    data = _json(out)
    if not isinstance(data, dict):
        return DefenderStatus(
            available=False,
            error="Служба Windows Defender не отвечает или отключена." if rc else "Пустой ответ Windows Defender.",
        )
    return parse_defender_status(data)


def _is_admin_na(val: str) -> bool:
    low = val.lower()
    return low.startswith("n/a:") or "must be an administrator" in low


def parse_defender_exclusions(data: dict | None) -> list[SecurityFinding]:
    if not isinstance(data, dict) or not data.get("available"):
        return []
    raw_all = [str(x).strip() for k in ("paths", "processes", "extensions") for x in (data.get(k) or []) if str(x).strip()]
    if raw_all and all(_is_admin_na(x) for x in raw_all):
        return [
            SecurityFinding(
                "Исключения Defender",
                "review",
                "Нужны права администратора",
                "Windows Defender (Get-MpPreference)",
                "Windows скрывает список исключений от обычного пользователя. Запустите PC Cleaner от имени администратора для полной проверки.",
            )
        ]
    findings: list[SecurityFinding] = []
    for p in data.get("paths") or []:
        path = str(p).strip()
        if not path or _is_admin_na(path):
            continue
        if SUSPICIOUS_EXCLUSION_PATH_RE.search(path):
            findings.append(
                SecurityFinding(
                    "Исключения Defender",
                    "suspicious",
                    "Опасный путь в исключениях Defender",
                    path,
                    "Папка часто используется майнерами и загрузчиками для скрытия от антивируса.",
                )
            )
        else:
            findings.append(
                SecurityFinding(
                    "Исключения Defender",
                    "review",
                    "Папка в исключениях Defender",
                    path,
                    "Убедитесь, что вы сами добавляли это исключение.",
                )
            )
    for proc in data.get("processes") or []:
        name = str(proc).strip()
        if not name or _is_admin_na(name):
            continue
        low = name.lower()
        is_bad = any(x in low for x in ("powershell", "cmd.exe", "wscript", "mshta", "temp", "downloads"))
        findings.append(
            SecurityFinding(
                "Исключения Defender",
                "suspicious" if is_bad else "review",
                "Процесс в исключениях Defender",
                name,
                "Исключение системного интерпретатора или процесса из Temp — частый признак скрытой угрозы."
                if is_bad
                else "Убедитесь, что это доверенный процесс.",
            )
        )
    for ext in data.get("extensions") or []:
        e = str(ext).strip()
        if not e or _is_admin_na(e):
            continue
        is_bad = e.lower() in SUSPICIOUS_EXCLUSION_EXTS
        findings.append(
            SecurityFinding(
                "Исключения Defender",
                "suspicious" if is_bad else "review",
                "Расширение в исключениях Defender",
                e,
                "Исключение исполняемых файлов/скриптов отключает проверку угроз для этого типа файлов."
                if is_bad
                else "Проверьте, нужно ли это исключение.",
            )
        )
    return findings


def check_defender_exclusions(runner: Runner | None = None) -> list[SecurityFinding]:
    if runner is None and not is_windows():
        return []
    run = runner or run_powershell
    _rc, out = run(DEFENDER_EXCLUSIONS_PS, 20)
    return parse_defender_exclusions(_json(out))


def parse_threats(data: Any) -> list[ThreatRecord]:
    out: list[ThreatRecord] = []
    for row in _rows(data):
        res = row.get("resources")
        if isinstance(res, str):
            resources = [res] if res else []
        elif isinstance(res, list):
            resources = [str(r) for r in res if r]
        else:
            resources = []
        out.append(
            ThreatRecord(
                threat_id=str(row.get("threat_id") or ""),
                name=str(row.get("name") or "Неизвестная угроза"),
                time=str(row.get("time") or ""),
                resources=resources,
                action_success=row.get("action_success") if isinstance(row.get("action_success"), bool) else None,
            )
        )
    return out


def get_recent_threats(runner: Runner | None = None) -> list[ThreatRecord]:
    if runner is None and not is_windows():
        return []
    run = runner or run_powershell
    _rc, out = run(DEFENDER_THREATS_PS, 20)
    return parse_threats(_json(out))


def run_quick_scan(runner: Runner | None = None) -> tuple[bool, str]:
    if runner is None and not is_windows():
        return False, "Быстрая проверка Windows Defender доступна только в Windows."
    run = runner or run_powershell
    rc, out = run("Start-MpScan -ScanType QuickScan; if ($?) { 'OK' }", 600)
    if rc == 0:
        return True, "Быстрая проверка Windows Defender завершена."
    return False, (out.strip() or "Не удалось запустить быструю проверку (проверьте службу Defender).")


def run_custom_scan(path: str, runner: Runner | None = None) -> tuple[bool, str]:
    if not path:
        return False, "Путь для проверки не выбран."
    if runner is None and not is_windows():
        return False, "Выборочная проверка доступна только в Windows."
    run = runner or run_powershell
    rc, out = run(f"Start-MpScan -ScanType CustomScan -ScanPath {_ps_quote(path)}; if ($?) {{ 'OK' }}", 600)
    if rc == 0:
        return True, f"Проверка завершена: {path}"
    return False, (out.strip() or "Не удалось выполнить выборочную проверку.")


def update_signatures(runner: Runner | None = None) -> tuple[bool, str]:
    if runner is None and not is_windows():
        return False, "Обновление баз Windows Defender доступно только в Windows."
    run = runner or run_powershell
    rc, out = run("Update-MpSignature; if ($?) { 'OK' }", 180)
    if rc == 0:
        return True, "Антивирусные базы Windows Defender обновлены."
    return False, (out.strip() or "Не удалось обновить базы (проверьте интернет и службу Defender).")


# --------------------------------------------------------------------------- #
# 2. Статус базовой защиты системы (Firewall, UAC, SmartScreen, RDP)
# --------------------------------------------------------------------------- #
def parse_hardening_status(data: dict | None) -> list[HardeningItem]:
    if not isinstance(data, dict):
        return [
            HardeningItem("firewall", "Брандмауэр", "unknown", "Нет данных", "Не удалось прочитать профили."),
            HardeningItem("uac", "UAC", "unknown", "Нет данных", "Не удалось прочитать настройки UAC."),
            HardeningItem("smartscreen", "SmartScreen", "unknown", "Нет данных", "Не удалось прочитать статус."),
            HardeningItem("rdp", "Удалённый стол (RDP)", "unknown", "Нет данных", "Не удалось прочитать статус."),
        ]
    items: list[HardeningItem] = []

    # Брандмауэр Windows
    fw_rows = _rows(data.get("firewall"))
    if fw_rows:
        enabled = [r.get("name", "") for r in fw_rows if r.get("enabled")]
        disabled = [r.get("name", "") for r in fw_rows if not r.get("enabled")]
        if not disabled:
            items.append(HardeningItem("firewall", "Брандмауэр", "ok", f"Вкл ({len(enabled)}/3)", "Все профили сети защищены."))
        elif enabled:
            items.append(
                HardeningItem("firewall", "Брандмауэр", "warn", f"Частично ({len(enabled)}/{len(fw_rows)})", f"Отключён: {', '.join(disabled)}")
            )
        else:
            items.append(HardeningItem("firewall", "Брандмауэр", "danger", "Отключён", "Все профили брандмауэра выключены."))
    else:
        items.append(HardeningItem("firewall", "Брандмауэр", "unknown", "Нет данных", "Профили не получены."))

    # UAC
    lua = _int(data.get("uac_lua"))
    prompt = _int(data.get("uac_prompt"))
    if lua == 1:
        if prompt == 0:
            items.append(HardeningItem("uac", "UAC", "warn", "Без запроса", "EnableLUA включён, но запросы отключены."))
        else:
            items.append(HardeningItem("uac", "UAC", "ok", "Включён", "Контроль учётных записей защищает систему."))
    elif lua == 0:
        items.append(HardeningItem("uac", "UAC", "danger", "Отключён", "Программы получают права администратора без запроса."))
    else:
        items.append(HardeningItem("uac", "UAC", "unknown", "Нет данных", "Ключ UAC не найден."))

    # SmartScreen
    ss_pol = _int(data.get("smartscreen_policy"))
    ss_exp = str(data.get("smartscreen_explorer") or "").strip().lower()
    if ss_pol == 0 or ss_exp == "off":
        items.append(HardeningItem("smartscreen", "SmartScreen", "warn", "Отключён", "Фильтр неизвестных exe из интернета выключен."))
    elif ss_pol == 1 or ss_exp in ("warn", "requireadmin", "block", "on"):
        items.append(HardeningItem("smartscreen", "SmartScreen", "ok", "Включён", "Предупреждает о подозрительных скачанных файлах."))
    else:
        items.append(HardeningItem("smartscreen", "SmartScreen", "ok", "По умолчанию", "Используется стандартная политика Windows."))

    # RDP
    rdp_deny = _int(data.get("rdp_deny"))
    if rdp_deny == 1:
        items.append(HardeningItem("rdp", "RDP", "ok", "Закрыт", "Удалённый рабочий стол отключён (безопасно)."))
    elif rdp_deny == 0:
        items.append(HardeningItem("rdp", "RDP", "warn", "Открыт", "Удалённый доступ к ПК включён — проверьте, нужен ли он."))
    else:
        items.append(HardeningItem("rdp", "RDP", "unknown", "Нет данных", "Параметр RDP не прочитан."))

    return items


def get_hardening_status(runner: Runner | None = None) -> list[HardeningItem]:
    if runner is None and not is_windows():
        return parse_hardening_status(None)
    run = runner or run_powershell
    _rc, out = run(HARDENING_PS, 20)
    return parse_hardening_status(_json(out))


# 3. Активные внешние сетевые соединения и проверка подписей
# --------------------------------------------------------------------------- #
def classify_network_connection(row: dict) -> NetworkConnection:
    pid = _int(row.get("pid")) or 0
    proc = str(row.get("process") or "unknown").strip()
    path = str(row.get("path") or "").strip()
    remote_ip = str(row.get("remote_ip") or "").strip()
    remote_port = _int(row.get("remote_port")) or 0
    local_port = _int(row.get("local_port")) or 0
    sig_status = str(row.get("sig_status") or "Unknown").strip()
    signer = extract_signer_cn(str(row.get("signer") or ""))

    low_path = path.lower()
    in_temp_dl = any(re.search(p, low_path) for p in SUSPICIOUS_DIR_PATTERNS)
    in_user_dir = any(re.search(p, low_path) for p in USER_WRITABLE_NET_PATTERNS)

    if sig_status in ("HashMismatch", "NotTrusted"):
        sev = "suspicious"
        reason = f"Повреждённая или недоверенная цифровая подпись ({sig_status})."
    elif in_temp_dl and sig_status != "Valid":
        sev = "suspicious"
        reason = "Неподписанный процесс из Temp/Downloads/Public выходит в интернет."
    elif in_temp_dl:
        sev = "review"
        reason = "Процесс запущен из Temp/Downloads/Public и держит внешнее соединение."
    elif path and sig_status != "Valid" and in_user_dir:
        sev = "suspicious"
        reason = "Неподписанный процесс из AppData/ProgramData выходит в сеть."
    elif path and sig_status != "Valid":
        sev = "review"
        reason = f"Нет валидной цифровой подписи ({sig_status})."
    elif in_user_dir and sig_status == "Valid":
        sev = "safe"
        reason = f"Подписан: {signer or 'доверенный издатель'}."
    else:
        sev = "safe"
        reason = f"Подписан: {signer}" if signer else ("Системный процесс." if not path else "Валидная подпись.")

    return NetworkConnection(
        pid=pid,
        process=proc,
        path=path,
        remote_ip=remote_ip,
        remote_port=remote_port,
        local_port=local_port,
        sig_status=sig_status,
        signer=signer,
        severity=sev,
        reason=reason,
    )


def parse_network_connections(data: Any) -> list[NetworkConnection]:
    conns: list[NetworkConnection] = []
    seen: set[tuple[int, str, int]] = set()
    for row in _rows(data):
        ip = str(row.get("remote_ip") or "").strip()
        if _is_private_ip(ip):
            continue
        item = classify_network_connection(row)
        key = (item.pid, item.remote_ip, item.remote_port)
        if key in seen:
            continue
        seen.add(key)
        conns.append(item)
    conns.sort(key=lambda c: (SEVERITY_ORDER.get(c.severity, 9), c.process.lower(), c.remote_ip))
    return conns


def audit_network_connections(runner: Runner | None = None) -> list[NetworkConnection]:
    if runner is None and not is_windows():
        return []
    run = runner or run_powershell
    _rc, out = run(NETWORK_AUDIT_PS, 30)
    return parse_network_connections(_json(out))


# --------------------------------------------------------------------------- #
# 4. Локальный эвристический аудит («± антивирус»)
# --------------------------------------------------------------------------- #
def _check_command_heuristics(command: str, target_path: str = "") -> tuple[str, str] | None:
    cmd = (command or "").strip()
    combined = f"{cmd} {target_path}".lower()
    for pat, reason in SUSPICIOUS_CMD_PATTERNS:
        if re.search(pat, cmd):
            return "suspicious", reason
    for dpat in SUSPICIOUS_DIR_PATTERNS:
        if re.search(dpat, combined):
            return "suspicious", "Запуск из временной папки, Загрузок или Users\\Public."
    return None


def audit_hosts_file(hosts_path: str | None = None) -> list[SecurityFinding]:
    path = hosts_path or r"C:\Windows\System32\drivers\etc\hosts"
    if not os.path.isfile(path):
        return []
    findings: list[SecurityFinding] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for lineno, raw in enumerate(fh, 1):
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) < 2:
                    continue
                ip, hosts = parts[0], parts[1:]
                if ip in ("127.0.0.1", "::1") and all(h.lower() in ("localhost", "ip6-localhost", "ip6-loopback") for h in hosts):
                    continue
                joined = ", ".join(hosts)
                low_joined = joined.lower()
                if any(dom in low_joined for dom in SENSITIVE_HOST_DOMAINS):
                    findings.append(
                        SecurityFinding(
                            "Файл hosts",
                            "suspicious",
                            f"Перенаправление важного домена (строка {lineno})",
                            f"{ip} → {joined}",
                            "Блокировка или подмена антивирусных, банковских или системных доменов в hosts.",
                        )
                    )
                else:
                    findings.append(
                        SecurityFinding(
                            "Файл hosts",
                            "review",
                            f"Нестандартная запись в hosts (строка {lineno})",
                            f"{ip} → {joined}",
                            "Проверьте, добавляли ли вы это правило вручную.",
                        )
                    )
    except OSError:
        return []
    return findings


def audit_heuristics(
    appdata: str | None = None,
    programdata: str | None = None,
    registry: su.Registry | None = None,
    runner: Runner | None = None,
    hosts_path: str | None = None,
) -> list[SecurityFinding]:
    findings: list[SecurityFinding] = []

    reg = registry if registry is not None else su.default_registry()
    try:
        entries = su.list_entries(appdata, programdata, reg, os.path.exists)
    except Exception:
        entries = []
    for e in entries:
        hit = _check_command_heuristics(e.command, e.target)
        if hit:
            sev, reason = hit
            findings.append(
                SecurityFinding(
                    "Автозагрузка",
                    sev,
                    f"{e.display_name}" + ("" if e.enabled else " (отключено)"),
                    e.command or e.target,
                    reason,
                )
            )

    if runner is not None or is_windows():
        run = runner or run_powershell
        _rc, out = run(HEURISTIC_PS, 25)
        data = _json(out)
        if isinstance(data, dict):
            for t in _rows(data.get("tasks")):
                cmd = str(t.get("command") or "").strip()
                hit = _check_command_heuristics(cmd)
                if hit:
                    sev, reason = hit
                    findings.append(
                        SecurityFinding(
                            "Планировщик",
                            sev,
                            f"{t.get('path', '')}{t.get('name', 'Задача')}",
                            cmd,
                            reason,
                        )
                    )
            seen_proc: set[str] = set()
            for p in _rows(data.get("processes")):
                ppath = str(p.get("path") or "").strip()
                cmd = str(p.get("cmd") or "").strip()
                if "Get-CimInstance Win32_Process" in cmd or "ps-script-" in cmd.lower():
                    continue
                # Для запущенных процессов проверяем подозрительные флаги в cmd,
                # а запуск из Temp/Downloads/Public — только по фактическому пути exe (ppath).
                hit = None
                for pat, reason in SUSPICIOUS_CMD_PATTERNS:
                    if re.search(pat, cmd):
                        hit = ("suspicious", reason)
                        break
                if hit is None and ppath:
                    low_p = ppath.lower()
                    for dpat in SUSPICIOUS_DIR_PATTERNS:
                        if re.search(dpat, low_p):
                            hit = ("suspicious", "Запуск из временной папки, Загрузок или Users\\Public.")
                            break
                if hit:
                    key = (ppath or cmd).lower()
                    if key in seen_proc:
                        continue
                    seen_proc.add(key)
                    sev, reason = hit
                    findings.append(
                        SecurityFinding(
                            "Процессы",
                            sev,
                            f"{p.get('name') or 'Процесс'} (PID {p.get('pid') or '?'})",
                            ppath or cmd,
                            reason,
                        )
                    )

    findings.extend(audit_hosts_file(hosts_path))
    findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.category, f.title.lower()))
    return findings


# --------------------------------------------------------------------------- #
# 5. Инспектор одного файла: SHA-256 + Authenticode + VirusTotal
# --------------------------------------------------------------------------- #
def compute_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def virustotal_file_url(sha256: str) -> str:
    return f"https://www.virustotal.com/gui/file/{sha256.lower()}"


def inspect_file(path: str, runner: Runner | None = None) -> FileInspection:
    if not path or not os.path.isfile(path):
        return FileInspection(path=path or "", exists=False, severity="review", error="Файл не найден.")
    try:
        size = os.path.getsize(path)
        sha = compute_sha256(path)
    except OSError as exc:
        return FileInspection(path=path, exists=True, severity="review", error=f"Не удалось прочитать файл: {exc}")

    sig_status = "Unknown"
    signer = ""
    if runner is not None or is_windows():
        run = runner or run_powershell
        ps = (
            f"$sg = Get-AuthenticodeSignature -LiteralPath {_ps_quote(path)}; "
            '[pscustomobject]@{status="$($sg.Status)"; '
            "signer=$(if ($sg.SignerCertificate) { $sg.SignerCertificate.Subject } else { '' })} | ConvertTo-Json -Compress"
        )
        _rc, out = run(ps, 15)
        data = _json(out)
        if isinstance(data, dict):
            sig_status = str(data.get("status") or "Unknown")
            signer = extract_signer_cn(str(data.get("signer") or ""))

    reasons: list[str] = []
    severity = "safe"
    low_path = path.lower()
    in_suspicious_dir = any(re.search(p, low_path) for p in SUSPICIOUS_DIR_PATTERNS)
    ext = os.path.splitext(low_path)[1]
    is_exec = ext in (".exe", ".dll", ".msi", ".scr", ".ps1", ".bat", ".cmd", ".vbs", ".js")

    if sig_status in ("HashMismatch", "NotTrusted"):
        severity = "suspicious"
        reasons.append(f"Цифровая подпись повреждена или не вызывает доверия ({sig_status}).")
    elif sig_status == "Valid":
        reasons.append(f"Цифровая подпись валидна: {signer or 'подтверждена'}.")
    elif is_exec and sig_status == "NotSigned":
        severity = "suspicious" if in_suspicious_dir else "review"
        reasons.append("Исполняемый файл не имеет цифровой подписи.")
    elif sig_status == "NotSigned":
        severity = "review"
        reasons.append("Файл не подписан цифровой подписью.")

    if in_suspicious_dir:
        if severity == "safe" and sig_status != "Valid":
            severity = "review"
        reasons.append("Файл находится в Temp, Загрузках или Users\\Public.")

    if size == 0:
        if severity == "safe":
            severity = "review"
        reasons.append("Нулевой размер файла (0 Б).")

    if not reasons:
        reasons.append("Явных локальных признаков угрозы не обнаружено. Проверьте хэш на VirusTotal для 100% уверенности.")

    return FileInspection(
        path=path,
        exists=True,
        size=size,
        sha256=sha,
        sig_status=sig_status,
        signer=signer,
        severity=severity,
        reasons=reasons,
        virustotal_url=virustotal_file_url(sha),
    )


# --------------------------------------------------------------------------- #
# Полный сбор данных для страницы «Безопасность»
# --------------------------------------------------------------------------- #
def collect_security_overview(
    appdata: str | None = None,
    programdata: str | None = None,
    registry: su.Registry | None = None,
    runner: Runner | None = None,
    hosts_path: str | None = None,
) -> dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=5) as pool:
        f_def = pool.submit(get_defender_status, runner)
        f_hard = pool.submit(get_hardening_status, runner)
        f_excl = pool.submit(check_defender_exclusions, runner)
        f_heur = pool.submit(audit_heuristics, appdata, programdata, registry, runner, hosts_path)
        f_net = pool.submit(audit_network_connections, runner)
        f_thr = pool.submit(get_recent_threats, runner)
        defender = f_def.result()
        hardening = f_hard.result()
        exclusions = f_excl.result()
        heuristics = f_heur.result()
        network = f_net.result()
        threats = f_thr.result()

    findings = exclusions + heuristics
    findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.category, f.title.lower()))
    return {
        "defender": defender,
        "hardening": hardening,
        "exclusions": exclusions,
        "findings": findings,
        "network": network,
        "threats": threats,
    }
