"""Раздел «Драйверы»: список, проблемные устройства, поиск и установка обновлений из официальных источников.

Источники обновлений — только официальные:
- Windows Update Agent API (COM Microsoft.Update.Session, критерий IsInstalled=0 and Type='Driver') — основной;
- NVIDIA: официальный сервис подбора драйвера по модели видеокарты (nvidia.com / gfwsl.geforce.com),
  скачивание только с *.nvidia.com по HTTPS, перед запуском — проверка подписи Authenticode (издатель NVIDIA);
- Intel и AMD: надёжного открытого API нет, поэтому только честная подсказка и ссылка на официальную
  утилиту производителя (без автоустановки).

Всё, что меняет систему (точка восстановления, установка, экспорт и добавление драйверов), выполняется
одним заданием в PowerShell с правами администратора (UAC) и только по кнопке. В --auto раздел не входит.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import json
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import driver_net

Runner = Callable[[list, int], tuple]  # (args, timeout) -> (code, text)

# --------------------------------------------------------------------------- #
# Модели
# --------------------------------------------------------------------------- #
CLASS_RU = {
    "DISPLAY": "Видеоадаптер",
    "MEDIA": "Звук",
    "AUDIOENDPOINT": "Аудиовыход",
    "NET": "Сеть",
    "BLUETOOTH": "Bluetooth",
    "SYSTEM": "Системное устройство",
    "USB": "USB",
    "HIDCLASS": "Устройства ввода (HID)",
    "KEYBOARD": "Клавиатура",
    "MOUSE": "Мышь",
    "MONITOR": "Монитор",
    "DISKDRIVE": "Диск",
    "HDC": "Контроллер дисков",
    "SCSIADAPTER": "Контроллер хранения",
    "PROCESSOR": "Процессор",
    "CAMERA": "Камера",
    "IMAGE": "Камера/сканер",
    "PORTS": "Порты (COM/LPT)",
    "PRINTER": "Принтер",
    "SECURITYDEVICES": "Безопасность (TPM)",
    "FIRMWARE": "Микропрограмма",
    "SOFTWARECOMPONENT": "Программный компонент",
    "EXTENSION": "Расширение драйвера",
    "BIOMETRIC": "Биометрия",
    "SENSOR": "Датчики",
    "BATTERY": "Батарея",
    "MEDIUMCHANGER": "Привод",
    "CDROM": "Оптический привод",
    "WPD": "Переносное устройство",
    "AUDIOPROCESSINGOBJECT": "Обработка звука (APO)",
    "SMARTCARDREADER": "Считыватель смарт-карт",
    "UCMCLIENT": "USB Type-C",
    "NETSERVICE": "Сетевая служба",
    "NETTRANS": "Сетевой протокол",
    "NETCLIENT": "Сетевой клиент",
    "MULTIFUNCTION": "Многофункциональное устройство",
    "MEDIA_PROCESSOR": "Медиапроцессор",
}
# Настоящее «железо»: только у него важность выше обычной (виртуальные адаптеры WAN Miniport, VPN-туннели,
# отладочные и программные устройства — обычные).
HARDWARE_PREFIXES = (
    "PCI\\",
    "HDAUDIO\\",
    "USB\\",
    "ACPI\\",
    "INTELAUDIO\\",
    "BTH",
    "HID\\",
    "SCSI\\",
    "IDE\\",
    "NVME\\",
    "DISPLAY\\",
    "MONITOR\\",
)
SERVICE_CLASSES = frozenset(
    {"VOLUME", "VOLUMESNAPSHOT", "LEGACYDRIVER", "SOFTWAREDEVICE", "PRINTQUEUE", "COMPUTER", "SWD", "UCM"}
)
IMPORTANCE_BY_CLASS = {"DISPLAY": 3, "MEDIA": 3, "NET": 3, "BLUETOOTH": 2, "HDC": 2, "SCSIADAPTER": 2, "USB": 1}
CHIPSET_RE = re.compile(
    r"chipset|management engine|serial io|smbus|pci express root|lpc controller|\bsata\b|nvme", re.I
)  # noqa: E501
IMPORTANCE_RU = {3: "Важно", 2: "Рекомендуется", 1: "Обычное", 0: "Обычное"}
OLD_YEARS = 3


def importance_of(cls: str, name: str) -> int:
    cls = (cls or "").upper()
    if cls in ("DISPLAY", "MEDIA", "NET"):
        return 3
    if cls == "SYSTEM" and CHIPSET_RE.search(name or ""):
        return 2
    return IMPORTANCE_BY_CLASS.get(cls, 0)


def parse_date(s) -> _dt.date | None:
    """Дата драйвера. Даты до 1990 г. считаем неизвестными: Intel нарочно пишет в INF чипсета 18.07.1968,
    чтобы любой другой драйвер был «новее»."""
    d = _parse_date(s)
    return d if d is None or d.year >= 1990 else None


def _parse_date(s) -> _dt.date | None:
    if not s:
        return None
    s = str(s).strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%m/%d/%Y", "%d.%m.%Y"):
        try:
            return _dt.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    m = re.match(r"^(\d{4})(\d{2})(\d{2})", s)  # CIM: 20240709000000.000000-000
    if m:
        try:
            return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def version_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])


@dataclass
class Driver:
    device: str
    cls: str = ""
    manufacturer: str = ""
    provider: str = ""
    version: str = ""
    date: _dt.date | None = None
    signed: bool | None = None
    signer: str = ""
    inf: str = ""
    device_id: str = ""
    hardware_ids: list[str] = field(default_factory=list)

    @property
    def class_ru(self) -> str:
        return CLASS_RU.get(self.cls.upper(), self.cls.title() if self.cls else "Другое")

    @property
    def is_hardware(self) -> bool:
        ids = self.hardware_ids or [self.device_id]
        return any(i.upper().startswith(HARDWARE_PREFIXES) for i in ids if i)

    @property
    def importance(self) -> int:
        return importance_of(self.cls, self.device) if self.is_hardware else 0

    @property
    def is_inbox(self) -> bool:
        """Встроенный драйвер Windows (inf из поставки Windows, а не oemNN.inf)."""
        return bool(self.inf) and not self.inf.lower().startswith("oem")

    def age_days(self, today: _dt.date | None = None) -> int | None:
        return ((today or _dt.date.today()) - self.date).days if self.date else None

    def is_old(self, today: _dt.date | None = None) -> bool:
        age = self.age_days(today)
        return age is not None and age > OLD_YEARS * 365 and not self.is_inbox

    @property
    def vendor(self) -> str:
        ids = " ".join(self.hardware_ids + [self.device_id]).upper()
        if "VEN_10DE" in ids:
            return "nvidia"
        if "VEN_1002" in ids or "VEN_1022" in ids:
            return "amd"
        if "VEN_8086" in ids:
            return "intel"
        return ""


CM_PROBLEMS = {
    1: "устройство настроено неправильно",
    3: "драйвер повреждён или системе не хватает памяти",
    10: "устройство не может запуститься",
    12: "не хватает свободных ресурсов (конфликт с другим устройством)",
    14: "нужна перезагрузка компьютера",
    16: "Windows не может определить все ресурсы устройства",
    18: "драйвер нужно переустановить",
    19: "повреждены сведения о настройке в реестре",
    21: "Windows удаляет это устройство",
    22: "устройство отключено (вручную в диспетчере устройств)",
    24: "устройство отсутствует, не работает или установлены не все драйверы",
    28: "драйвер не установлен",
    29: "устройство отключено в BIOS/UEFI",
    31: "устройство работает неправильно — Windows не может загрузить драйвер",
    32: "служба драйвера отключена",
    33: "Windows не может определить нужные ресурсы",
    34: "нужна ручная настройка ресурсов",
    35: "в прошивке (BIOS) не хватает сведений об устройстве",
    36: "конфликт прерываний (IRQ) — проверьте настройки BIOS",
    37: "драйвер не смог инициализироваться",
    38: "предыдущая копия драйвера ещё в памяти — перезагрузите компьютер",
    39: "драйвер повреждён или отсутствует",
    40: "в реестре нет сведений о службе драйвера",
    41: "драйвер загружен, но устройство не найдено",
    42: "в системе уже есть такое же устройство",
    43: "устройство сообщило о сбое и было остановлено",
    44: "устройство остановлено программой или службой",
    45: "устройство сейчас не подключено",
    46: "Windows завершает работу — устройство недоступно",
    47: "подготовлено к безопасному извлечению",
    48: "драйвер заблокирован: известны проблемы совместимости",
    49: "реестр системы переполнен",
    50: "Windows не может применить свойства устройства",
    51: "устройство ждёт запуска другого устройства",
    52: "цифровая подпись драйвера не проверена",
    53: "устройство занято отладчиком ядра",
    54: "сбой, устройство перезапускается",
    56: "Windows ещё настраивает сетевой адаптер",
}
INFO_CODES = frozenset({22, 45, 47})  # не неисправность: отключено пользователем / не подключено


def problem_text(code: int) -> str:
    return CM_PROBLEMS.get(code, f"неизвестная ошибка (код {code})")


@dataclass
class ProblemDevice:
    name: str
    cls: str = ""
    device_id: str = ""
    code: int = 0
    hardware_ids: list[str] = field(default_factory=list)
    status: str = ""

    @property
    def description(self) -> str:
        return problem_text(self.code)

    @property
    def is_info(self) -> bool:
        return self.code in INFO_CODES

    @property
    def advice(self) -> str:
        if self.code == 28:
            return "Найдите драйвер в Windows Update (кнопка «Сканировать») или на сайте производителя по Hardware ID."
        if self.code == 22:
            return "Включить можно в свойствах устройства (диспетчер устройств)."
        if self.code in (14, 38):
            return "Перезагрузите компьютер."
        if self.code in (10, 31, 39, 43, 18, 37, 52):
            return "Попробуйте обновить драйвер или откатить его в свойствах устройства."
        if self.code == 45:
            return "Устройство когда-то подключали; если оно не нужно — ничего делать не надо."
        return "Откройте свойства устройства, там Windows покажет подробности."


@dataclass
class Update:
    source: str  # "wu" | "nvidia"
    key: str
    title: str
    device: str = ""
    driver_class: str = ""
    hardware_id: str = ""
    cur_version: str = ""
    cur_date: _dt.date | None = None
    new_version: str = ""
    new_date: _dt.date | None = None
    size: int = 0
    update_id: str = ""  # WU UpdateID
    url: str = ""  # NVIDIA: адрес файла на *.nvidia.com
    details_url: str = ""
    note: str = ""
    device_id: str = ""
    importance: int = 0
    publisher_re: str = ""  # ожидаемый издатель подписи (NVIDIA)

    @property
    def source_ru(self) -> str:
        return {"wu": "Windows Update", "nvidia": "NVIDIA (официальный сайт)"}.get(self.source, self.source)


@dataclass
class VendorTool:
    vendor: str
    title: str
    devices: list[str]
    url: str
    note: str


@dataclass
class Inventory:
    drivers: list[Driver]
    problems: list[ProblemDevice]
    hidden: int = 0
    protection: str = "unknown"  # on / off / unknown
    error: str = ""


@dataclass
class ScanResult:
    inventory: Inventory
    updates: list[Update]
    vendor_tools: list[VendorTool]
    wu_error: str = ""
    nvidia_note: str = ""
    nvidia_error: str = ""
    seconds: float = 0.0

    @property
    def outdated_keys(self) -> set[str]:
        return {u.device_id for u in self.updates if u.device_id}

    def up_to_date(self) -> list[Driver]:
        ids = self.outdated_keys
        return [d for d in self.inventory.drivers if d.device_id not in ids]


# --------------------------------------------------------------------------- #
# PowerShell: инвентаризация и поиск в Windows Update (только чтение)
# --------------------------------------------------------------------------- #
INVENTORY_PS = r"""
[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'
$ent=@{}; $probs=@()
foreach($e in Get-CimInstance Win32_PnPEntity){
  if($e.PNPDeviceID){ $ent[$e.PNPDeviceID]=$e }
  if($e.ConfigManagerErrorCode -ne 0 -and $e.ConfigManagerErrorCode -ne $null){
    $probs += [pscustomobject]@{Name=$e.Name; Class=$e.PNPClass; Id=$e.PNPDeviceID;
      Code=[int]$e.ConfigManagerErrorCode; Hw=@($e.HardwareID); Status=$e.Status}
  }
}
$drv=@()
foreach($d in Get-CimInstance Win32_PnPSignedDriver){
  $hw=@(); if($d.DeviceID -and $ent.ContainsKey($d.DeviceID)){ $hw=@($ent[$d.DeviceID].HardwareID) }
  if(-not $hw -and $d.HardWareID){ $hw=@($d.HardWareID) }
  $date=''; if($d.DriverDate){ $date=$d.DriverDate.ToString('yyyy-MM-dd') }
  $drv += [pscustomobject]@{Name=$d.DeviceName; Class=$d.DeviceClass; Mfr=$d.Manufacturer;
    Provider=$d.DriverProviderName; Ver=$d.DriverVersion; Date=$date; Signed=$d.IsSigned; Signer=$d.Signer;
    Inf=$d.InfName; Id=$d.DeviceID; Hw=$hw}
}
$sr='unknown'
try {
  $k=Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\SPP\Clients' -ErrorAction Stop
  $v=$k.'{09F7EDC5-294E-4180-AF6A-FB0E6A0E9513}'
  $sd=($env:SystemDrive).TrimEnd(':')
  if($v -and ((@($v) -join ' ') -match ('\(' + $sd + '%3A\)'))){ $sr='on' } else { $sr='off' }
} catch {
  try {
    $i=(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\SystemRestore' -ErrorAction Stop).RPSessionInterval
    if($i -eq 1){ $sr='on' } elseif($i -eq 0){ $sr='off' }
  } catch { $sr='unknown' }
}
[pscustomobject]@{Drivers=$drv; Problems=$probs; Protection=$sr} | ConvertTo-Json -Depth 4 -Compress
"""

WU_SEARCH_PS = r"""
[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'
$s=New-Object -ComObject Microsoft.Update.Session; $s.ClientApplicationID='PC Cleaner'
$q=$s.CreateUpdateSearcher(); $q.Online=$true
$r=$q.Search("IsInstalled=0 and Type='Driver'")
$out=@()
foreach($u in $r.Updates){
  $d=''; try { $d=$u.DriverVerDate.ToString('yyyy-MM-dd') } catch {}
  $out += [pscustomobject]@{Id=$u.Identity.UpdateID; Title=$u.Title; Model=$u.DriverModel;
    Mfr=$u.DriverManufacturer; Class=$u.DriverClass; Hw=$u.DriverHardwareID; Date=$d;
    Size=[int64]$u.MaxDownloadSize; Hidden=$u.IsHidden}
}
[pscustomobject]@{Result=[int]$r.ResultCode; Updates=$out} | ConvertTo-Json -Depth 3 -Compress
"""


def powershell_cmd(script: str) -> list[str]:
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]


def _json(text: str):
    text = (text or "").strip()
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        raise ValueError("пустой ответ")
    return json.loads(text[min(starts) :])


def _list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _strs(v) -> list[str]:
    return [str(x) for x in _list(v) if x]


def parse_inventory(text: str) -> Inventory:
    data = _json(text)
    drivers: list[Driver] = []
    hidden = 0
    seen: set[str] = set()
    for d in _list(data.get("Drivers")):
        if not isinstance(d, dict):
            continue
        name = str(d.get("Name") or "").strip()
        cls = str(d.get("Class") or "").strip().upper()
        dev_id = str(d.get("Id") or "")
        if not name or cls in SERVICE_CLASSES or (dev_id and dev_id in seen):
            hidden += 1
            continue
        seen.add(dev_id)
        signed = d.get("Signed")
        drivers.append(
            Driver(
                device=name,
                cls=cls,
                manufacturer=str(d.get("Mfr") or ""),
                provider=str(d.get("Provider") or ""),
                version=str(d.get("Ver") or ""),
                date=parse_date(d.get("Date")),
                signed=None if signed is None else bool(signed),
                signer=str(d.get("Signer") or ""),
                inf=str(d.get("Inf") or ""),
                device_id=dev_id,
                hardware_ids=_strs(d.get("Hw")),
            )
        )
    problems = [
        ProblemDevice(
            name=str(p.get("Name") or p.get("Id") or "Неизвестное устройство"),
            cls=str(p.get("Class") or ""),
            device_id=str(p.get("Id") or ""),
            code=int(p.get("Code") or 0),
            hardware_ids=_strs(p.get("Hw")),
            status=str(p.get("Status") or ""),
        )
        for p in _list(data.get("Problems"))
        if isinstance(p, dict)
    ]
    problems.sort(key=lambda p: (p.is_info, p.name.lower()))
    drivers.sort(key=lambda d: (-d.importance, d.class_ru.lower(), d.device.lower()))
    prot = str(data.get("Protection") or "unknown")
    return Inventory(drivers, problems, hidden, prot if prot in ("on", "off") else "unknown")


TITLE_VER_RE = re.compile(r"(\d+\.\d+\.\d+\.\d+)\)?\s*$")
GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def find_driver_for_hwid(drivers: list[Driver], hwid: str) -> Driver | None:
    h = (hwid or "").upper()
    if not h:
        return None
    for d in drivers:
        if any(x.upper() == h for x in d.hardware_ids):
            return d
    for d in drivers:  # обновление может быть на более общий ID (без SUBSYS/REV)
        if any(x.upper().startswith(h) for x in d.hardware_ids):
            return d
    return None


def parse_wu(text: str, drivers: list[Driver]) -> list[Update]:
    data = _json(text)
    out: list[Update] = []
    for u in _list(data.get("Updates")):
        if not isinstance(u, dict) or not GUID_RE.match(str(u.get("Id") or "")):
            continue
        if u.get("Hidden"):
            continue
        title = str(u.get("Title") or "")
        m = TITLE_VER_RE.search(title)
        drv = find_driver_for_hwid(drivers, str(u.get("Hw") or ""))
        cls = str(u.get("Class") or (drv.cls if drv else "")).upper()
        device = str(u.get("Model") or "") or (drv.device if drv else "") or title
        out.append(
            Update(
                source="wu",
                key="wu:" + str(u["Id"]),
                title=title,
                device=drv.device if drv else device,
                driver_class=cls,
                hardware_id=str(u.get("Hw") or ""),
                cur_version=drv.version if drv else "",
                cur_date=drv.date if drv else None,
                new_version=m.group(1) if m else "",
                new_date=parse_date(u.get("Date")),
                size=int(u.get("Size") or 0),
                update_id=str(u["Id"]),
                device_id=drv.device_id if drv else "",
                importance=drv.importance if drv else importance_of(cls, device),
                note="" if drv else "устройство не сопоставлено — Windows считает обновление подходящим",
            )
        )
    out.sort(key=lambda x: (-x.importance, x.device.lower()))
    return out


# --------------------------------------------------------------------------- #
# NVIDIA: официальный подбор драйвера
# --------------------------------------------------------------------------- #
NV_PRODUCTS_URL = "https://www.nvidia.com/Download/API/lookupValueSearch.aspx?TypeID=3"
NV_LOOKUP_URL = (
    "https://gfwsl.geforce.com/services_toolkit/services/com/nvidia/services/AjaxDriverService.php"
    "?func=DriverManualLookup&psid={psid}&pfid={pfid}&osID={os}&languageCode=1033&beta=0&isWHQL=1"
    "&dltype=-1&dch={dch}&upCRD=0&qnf=0&sort1=0&numberOfResults=1"
)
NV_OS_WIN10_64, NV_OS_WIN11 = 57, 135
NV_PUBLISHER_RE = r"CN=" "?NVIDIA Corporation" "?,"
NV_SILENT_ARGS = "-s -noreboot"


def nvidia_version(win_version: str) -> str:
    """31.0.15.3623 → 536.23 (последние 5 цифр третьей и четвёртой частей)."""
    parts = re.findall(r"\d+", win_version or "")
    if len(parts) < 4:
        return ""
    digits = (parts[2] + parts[3].zfill(4))[-5:]
    return f"{int(digits[:3])}.{digits[3:]}"


def nv_tuple(v: str) -> tuple[int, int]:
    m = re.match(r"^\s*(\d+)\.(\d+)", v or "")
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def parse_nv_products(xml: str) -> dict[str, tuple[int, int]]:
    """{имя модели (нижний регистр): (psid, pfid)}; первая запись выигрывает (обычно десктоп)."""
    out: dict[str, tuple[int, int]] = {}
    for m in re.finditer(r'<LookupValue ParentID="(\d+)"[^>]*>\s*<Name>([^<]+)</Name>\s*<Value>(\d+)</Value>', xml):
        out.setdefault(m.group(2).strip().lower(), (int(m.group(1)), int(m.group(3))))
    return out


def nv_model_name(device: str) -> str:
    return re.sub(r"^\s*nvidia\s+", "", device or "", flags=re.I).strip()


@dataclass
class NvDriver:
    version: str
    name: str
    date: _dt.date | None
    url: str
    details_url: str
    size_text: str
    whql: bool


def parse_nv_lookup(text: str) -> NvDriver | None:
    data = json.loads(text)
    for x in _list(data.get("IDS")):
        info = (x or {}).get("downloadInfo") or {}
        if str(info.get("Success")) != "1":
            continue
        q = driver_net.unquote
        date = None
        with contextlib.suppress(ValueError, TypeError):
            date = _dt.datetime.strptime(q(str(info.get("ReleaseDateTime") or "")), "%a %b %d, %Y").date()
        return NvDriver(
            version=q(str(info.get("Version") or "")),
            name=q(str(info.get("Name") or "")).replace("+", " "),
            date=date,
            url=q(str(info.get("DownloadURL") or "")),
            details_url=q(str(info.get("DetailsURL") or "")),
            size_text=q(str(info.get("DownloadURLFileSize") or "")),
            whql=str(info.get("IsWHQL")) == "1",
        )
    return None


def size_from_text(s: str) -> int:
    m = re.match(r"^\s*([\d.]+)\s*(KB|MB|GB)", s or "", re.I)
    if not m:
        return 0
    return int(float(m.group(1)) * {"KB": 1024, "MB": 1024**2, "GB": 1024**3}[m.group(2).upper()])


def check_nvidia(drivers: list[Driver], get: Callable[[str], bytes], win11: bool) -> tuple[list[Update], str, str]:
    """(обновления, пояснение, ошибка). get — только официальные адреса NVIDIA (driver_net.get)."""
    gpus = [d for d in drivers if d.cls == "DISPLAY" and d.vendor == "nvidia"]
    if not gpus:
        return [], "видеокарта NVIDIA не найдена", ""
    try:
        products = parse_nv_products(get(NV_PRODUCTS_URL).decode("utf-8", "replace"))
    except Exception as exc:
        return [], "", f"список моделей NVIDIA недоступен: {exc}"
    ups: list[Update] = []
    notes: list[str] = []
    for g in gpus:
        model = nv_model_name(g.device)
        ids = products.get(model.lower())
        if not ids:
            notes.append(f"{g.device}: модель не найдена в каталоге NVIDIA — проверьте на nvidia.com вручную")
            continue
        psid, pfid = ids
        url = NV_LOOKUP_URL.format(psid=psid, pfid=pfid, os=NV_OS_WIN11 if win11 else NV_OS_WIN10_64, dch=1)
        try:
            nv = parse_nv_lookup(get(url).decode("utf-8", "replace"))
        except Exception as exc:
            return ups, "; ".join(notes), f"сервис NVIDIA не ответил: {exc}"
        if nv is None:
            notes.append(f"{g.device}: NVIDIA не нашла драйвер для этой системы")
            continue
        if not driver_net.is_download_url(nv.url):
            notes.append(f"{g.device}: ссылка на файл не с домена nvidia.com — пропущено")
            continue
        cur = nvidia_version(g.version)
        legacy = ""
        if nv.date and (_dt.date.today() - nv.date).days > 365:
            legacy = (
                f"Для {model} NVIDIA выпускает только ветку поддержки {nv.version.split('.')[0]}.xx "
                "(обновления безопасности); новых игровых драйверов для неё нет."
            )
        if nv_tuple(nv.version) <= nv_tuple(cur):
            notes.append(
                f"{g.device}: установлен {cur}, новее у NVIDIA нет ({nv.version})" + (f". {legacy}" if legacy else "")
            )  # noqa: E501
            continue
        ups.append(
            Update(
                source="nvidia",
                key=f"nvidia:{pfid}:{nv.version}",
                title=f"{nv.name} {nv.version}" + (" (WHQL)" if nv.whql else ""),
                device=g.device,
                driver_class="DISPLAY",
                hardware_id=g.hardware_ids[0] if g.hardware_ids else "",
                cur_version=f"{cur} ({g.version})" if cur else g.version,
                cur_date=g.date,
                new_version=nv.version,
                new_date=nv.date,
                size=size_from_text(nv.size_text),
                url=nv.url,
                details_url=nv.details_url if nv.details_url.startswith("https://www.nvidia.com/") else "",
                note=legacy,
                device_id=g.device_id,
                importance=3,
                publisher_re=NV_PUBLISHER_RE,
            )
        )
    return ups, "; ".join(notes), ""


def merge_updates(wu: list[Update], nv: list[Update]) -> list[Update]:
    """Если Windows Update уже предлагает такой же или более новый драйвер NVIDIA — карточку NVIDIA не показываем."""
    out = list(wu)
    for n in nv:
        dup = False
        for w in wu:
            if w.device_id and w.device_id == n.device_id:
                if nv_tuple(nvidia_version(w.new_version)) >= nv_tuple(n.new_version):
                    dup = True
                else:
                    w.note = (w.note + "; " if w.note else "") + "у NVIDIA есть версия новее — см. карточку NVIDIA"
        if not dup:
            out.append(n)
    out.sort(key=lambda x: (-x.importance, x.device.lower(), x.source))
    return out


# --------------------------------------------------------------------------- #
# Intel / AMD: только официальная утилита производителя
# --------------------------------------------------------------------------- #
VENDOR_TOOLS = {
    "intel": (
        "Intel Driver & Support Assistant",
        "https://www.intel.com/content/www/us/en/support/detect.html",
        "У Intel нет открытого сервиса для сторонних программ. Официальная утилита Intel сама определит "
        "устройства и предложит драйверы. PC Cleaner ничего не скачивает за неё.",
    ),
    "amd": (
        "AMD Software: Adrenalin Edition (автоопределение)",
        "https://www.amd.com/en/support/download/drivers.html",
        "У AMD нет открытого сервиса для сторонних программ. На официальной странице есть "
        "автоопределение драйверов. PC Cleaner ничего не скачивает за неё.",
    ),
}
OFFICIAL_URL_HOSTS = (
    "www.intel.com",
    "www.amd.com",
    "www.nvidia.com",
    "www.catalog.update.microsoft.com",
)


def vendor_tools(drivers: list[Driver]) -> list[VendorTool]:
    out = []
    for vendor, (title, url, note) in VENDOR_TOOLS.items():
        devs = [d.device for d in drivers if d.vendor == vendor and not d.is_inbox and d.importance >= 1]
        if not devs:
            devs = [d.device for d in drivers if d.vendor == vendor and d.importance >= 2]
        if devs:
            out.append(VendorTool(vendor, title, sorted(set(devs))[:6], url, note))
    return out


def catalog_url(hwid: str) -> str:
    """Поиск в официальном каталоге Центра обновления Майкрософт по Hardware ID."""
    hw = re.sub(r"\\(SUBSYS|REV)_.*$", "", hwid or "", flags=re.I) if "&" in (hwid or "") else (hwid or "")
    hw = re.sub(r"&(SUBSYS|REV)_[0-9A-F]+", "", hw, flags=re.I)
    return "https://www.catalog.update.microsoft.com/Search.aspx?q=" + driver_net.quote(hw)


def is_official_url(url: str) -> bool:
    return driver_net.is_official_url(url, OFFICIAL_URL_HOSTS)


# --------------------------------------------------------------------------- #
# Задание с правами администратора: точка восстановления + установка
# --------------------------------------------------------------------------- #
JOB_PS = r"""
param([Parameter(Mandatory=$true)][string]$Job)
$ErrorActionPreference='Stop'
$j = Get-Content -Raw -LiteralPath $Job -Encoding UTF8 | ConvertFrom-Json
$status = $j.status
function S($o){ ($o | ConvertTo-Json -Compress) | Add-Content -LiteralPath $status -Encoding UTF8 }
try {
  if(-not $j.skip_restore){
    S @{stage='restore'; state='start'}
    try {
      $w=$null
      Checkpoint-Computer -Description $j.restore_name -RestorePointType 'MODIFY_SETTINGS' -WarningVariable w -WarningAction SilentlyContinue
      if($w){ S @{stage='restore'; state='recent'; msg=(($w | Out-String).Trim())} } else { S @{stage='restore'; state='ok'} }
    } catch { S @{stage='restore'; state='fail'; msg=$_.Exception.Message}; exit 3 }
  }
  if(@($j.wu).Count -gt 0){
    $session=New-Object -ComObject Microsoft.Update.Session; $session.ClientApplicationID='PC Cleaner'
    $res=$session.CreateUpdateSearcher().Search("IsInstalled=0 and Type='Driver'")
    foreach($id in @($j.wu)){
      $key="wu:$id"; $u=$null
      foreach($x in $res.Updates){ if($x.Identity.UpdateID -eq $id){ $u=$x } }
      if(-not $u){ S @{key=$key; stage='done'; ok=$false; msg='Windows Update больше не предлагает это обновление'}; continue }
      try {
        if(-not $u.EulaAccepted){ $u.AcceptEula() }
        $col=New-Object -ComObject Microsoft.Update.UpdateColl; [void]$col.Add($u)
        S @{key=$key; stage='download'}
        $d=$session.CreateUpdateDownloader(); $d.Updates=$col; $dr=$d.Download()
        if($dr.ResultCode -ne 2 -and $dr.ResultCode -ne 3){ S @{key=$key; stage='done'; ok=$false; code=[int]$dr.ResultCode; msg='скачивание не удалось'}; continue }
        S @{key=$key; stage='install'}
        $i=$session.CreateUpdateInstaller(); $i.Updates=$col; $ir=$i.Install()
        S @{key=$key; stage='done'; ok=($ir.ResultCode -eq 2 -or $ir.ResultCode -eq 3); code=[int]$ir.ResultCode; reboot=[bool]$ir.RebootRequired}
      } catch { S @{key=$key; stage='done'; ok=$false; msg=$_.Exception.Message} }
    }
  }
  foreach($v in @($j.vendor)){
    if(-not $v){ continue }
    S @{key=$v.key; stage='verify'}
    $h=(Get-FileHash -LiteralPath $v.path -Algorithm SHA256).Hash
    $sig=Get-AuthenticodeSignature -LiteralPath $v.path
    if($h -ne $v.sha256 -or $sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch $v.publisher_re){
      S @{key=$v.key; stage='done'; ok=$false; msg='файл изменён или подпись не прошла проверку — установка отменена'}; continue
    }
    S @{key=$v.key; stage='install'}
    $p=Start-Process -FilePath $v.path -ArgumentList $v.args -Wait -PassThru
    S @{key=$v.key; stage='done'; ok=($p.ExitCode -eq 0); code=[int]$p.ExitCode}
  }
  if($j.export_to){
    S @{stage='export'; state='start'}
    $out = & "$env:SystemRoot\System32\pnputil.exe" /export-driver * $j.export_to 2>&1 | Out-String
    S @{stage='export'; state=($(if($LASTEXITCODE -eq 0){'ok'}else{'fail'})); code=[int]$LASTEXITCODE; msg=$out.Trim()}
  }
  if($j.add_from){
    S @{stage='add'; state='start'}
    $out = & "$env:SystemRoot\System32\pnputil.exe" /add-driver (Join-Path $j.add_from '*.inf') /subdirs /install 2>&1 | Out-String
    S @{stage='add'; state=($(if($LASTEXITCODE -eq 0 -or $LASTEXITCODE -eq 3010){'ok'}else{'fail'})); code=[int]$LASTEXITCODE; msg=$out.Trim()}
  }
  S @{stage='end'}
} catch { S @{stage='error'; msg=$_.Exception.Message}; exit 1 }
"""

WU_RESULT = {2: "установлено", 3: "установлено с ошибками", 4: "не удалось", 5: "прервано"}


@dataclass
class VendorItem:
    key: str
    path: str
    sha256: str
    publisher_re: str
    args: str = NV_SILENT_ARGS


@dataclass
class Job:
    wu: list[str] = field(default_factory=list)
    vendor: list[VendorItem] = field(default_factory=list)
    skip_restore: bool = False
    restore_name: str = "PC Cleaner: перед обновлением драйверов"
    export_to: str = ""
    add_from: str = ""

    def validate(self) -> str | None:
        for i in self.wu:
            if not GUID_RE.match(i):
                return f"неожиданный идентификатор обновления: {i!r}"
        for v in self.vendor:
            if not re.fullmatch(r"[0-9A-F]{64}", v.sha256):
                return "нет контрольной суммы проверенного файла"
            if not os.path.isabs(v.path):
                return "путь к установщику должен быть полным"
        for p in (self.export_to, self.add_from):
            if p and (not os.path.isabs(p) or any(c in p for c in "\"'`$;|&<>\r\n")):
                return f"недопустимая папка: {p}"
        return None


@dataclass
class JobEvent:
    key: str = ""
    stage: str = ""
    state: str = ""
    ok: bool | None = None
    code: int | None = None
    reboot: bool = False
    msg: str = ""


def read_status(path: str, offset: int = 0) -> tuple[list[JobEvent], int]:
    """Новые события задания из status.jsonl начиная с offset. Возвращает (события, новый offset)."""
    try:
        with open(path, "rb") as fh:
            fh.seek(offset)
            data = fh.read()
    except OSError:
        return [], offset
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    events = []
    for raw in data[: end + 1].splitlines():
        line = raw.decode("utf-8-sig", "replace").strip().lstrip("\ufeff")
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        events.append(
            JobEvent(
                key=str(d.get("key") or ""),
                stage=str(d.get("stage") or ""),
                state=str(d.get("state") or ""),
                ok=d.get("ok") if isinstance(d.get("ok"), bool) else None,
                code=d.get("code") if isinstance(d.get("code"), int) else None,
                reboot=bool(d.get("reboot")),
                msg=str(d.get("msg") or ""),
            )
        )
    return events, offset + end + 1


def write_job(job: Job, base_dir: str) -> tuple[str, str, str]:
    """Создать папку задания: job.ps1, job.json, status.jsonl. Возвращает (ps1, json, status)."""
    err = job.validate()
    if err:
        raise ValueError(err)
    d = os.path.join(base_dir, "driver_jobs", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(d, exist_ok=True)
    ps1, js, st = os.path.join(d, "job.ps1"), os.path.join(d, "job.json"), os.path.join(d, "status.jsonl")
    with open(ps1, "w", encoding="utf-8-sig") as fh:
        fh.write(JOB_PS)
    with open(st, "w", encoding="utf-8"):
        pass
    payload = {
        "status": st,
        "skip_restore": job.skip_restore,
        "restore_name": job.restore_name,
        "wu": list(job.wu),
        "vendor": [v.__dict__ for v in job.vendor],
        "export_to": job.export_to,
        "add_from": job.add_from,
    }
    with open(js, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)
    return ps1, js, st


def job_command(ps1: str, js: str) -> tuple[str, str]:
    exe = os.path.join(
        os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe"
    )  # noqa: E501
    return exe, f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{ps1}" -Job "{js}"'


# --------------------------------------------------------------------------- #
# Бэкенд: всё общение с системой в одном месте (в тестах подменяется FakeDriverBackend)
# --------------------------------------------------------------------------- #
class SystemDriverBackend:
    def __init__(self, runner: Runner | None = None, http_get=None, downloader=None) -> None:
        import winapi

        self.winapi = winapi
        self.runner = runner or winapi.run_hidden
        if http_get is None or downloader is None:
            http_get = http_get or driver_net.get
            downloader = downloader or driver_net.download
        self.http_get, self.downloader = http_get, downloader

    # --- чтение
    def inventory(self) -> Inventory:
        if sys.platform != "win32":
            return Inventory([], [], error="список драйверов доступен только в Windows")
        code, out = self.runner(powershell_cmd(INVENTORY_PS), 180)
        if code != 0:
            return Inventory([], [], error=f"PowerShell вернул код {code}: {out.strip()[:300]}")
        try:
            return parse_inventory(out)
        except (ValueError, TypeError, AttributeError) as exc:
            return Inventory([], [], error=f"не удалось разобрать ответ: {exc}")

    def wu_search(self, drivers: list[Driver]) -> tuple[list[Update], str]:
        if sys.platform != "win32":
            return [], "Windows Update доступен только в Windows"
        code, out = self.runner(powershell_cmd(WU_SEARCH_PS), 600)
        if code != 0:
            return [], wu_error_text(out)
        try:
            return parse_wu(out, drivers), ""
        except (ValueError, TypeError, AttributeError) as exc:
            return [], f"не удалось разобрать ответ Windows Update: {exc}"

    def nvidia(self, drivers: list[Driver]) -> tuple[list[Update], str, str]:
        why = driver_net.ssl_problem()
        if why:
            return [], "", why
        return check_nvidia(drivers, self.http_get, is_win11())

    # --- скачивание и проверка
    def download(self, up: Update, dest: str, progress, cancel) -> int:
        return self.downloader(up.url, dest, progress, cancel)

    def verify(self, path: str, publisher_re: str) -> tuple[bool, str]:
        return verify_file(path, publisher_re, self.winapi.verify_authenticode, self.runner)

    # --- действия с правами администратора
    def run_job(self, job: Job, base_dir: str, cancel, on_start=None) -> tuple[str, int | None, str | None]:
        ps1, js, st = write_job(job, base_dir)
        if on_start:
            on_start(st)
        exe, params = job_command(ps1, js)
        code, err = self.winapi.shell_execute_wait(exe, params, "runas", cancel, None, show=0)
        return st, code, err

    def open_device(self, device_id: str) -> bool:
        return self.winapi.open_device_properties(device_id)

    def open_url(self, url: str) -> bool:
        if not is_official_url(url):
            return False
        import webbrowser

        return bool(webbrowser.open(url))

    def open_tool(self, name: str) -> bool:
        return self.winapi.open_system_tool(name)


def is_win11() -> bool:
    try:
        return sys.getwindowsversion().build >= 22000  # type: ignore[attr-defined]
    except AttributeError:
        return False


WU_HRESULTS = {
    "0x8024402C": "нет подключения к серверам Windows Update",
    "0x80072EE2": "истекло время ожидания ответа Windows Update",
    "0x80072EFD": "нет подключения к серверам Windows Update",
    "0x8024001E": "служба Windows Update остановлена",
    "0x80070422": "служба Windows Update отключена",
    "0x8024002E": "доступ к Windows Update запрещён политикой",
}


def wu_error_text(out: str) -> str:
    for code, txt in WU_HRESULTS.items():
        if code.lower() in (out or "").lower():
            return f"{txt} ({code})"
    return "Windows Update не ответил: " + ((out or "").strip().splitlines() or ["неизвестная ошибка"])[-1][:200]


SIG_PS = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $s=Get-AuthenticodeSignature -LiteralPath '{path}'; "
    "[pscustomobject]@{{Status=$s.Status.ToString(); Subject=$s.SignerCertificate.Subject}} | ConvertTo-Json -Compress"
)


def verify_file(path: str, publisher_re: str, wintrust, runner: Runner) -> tuple[bool, str]:
    """Подпись Authenticode действительна (WinVerifyTrust) и издатель совпадает (Get-AuthenticodeSignature)."""
    ok, err = wintrust(path)
    if not ok:
        return False, f"подпись недействительна: {err}"
    if "'" in path:
        return False, "недопустимый путь"
    code, out = runner(powershell_cmd(SIG_PS.format(path=path)), 120)
    try:
        d = _json(out) if code == 0 else {}
    except ValueError:
        d = {}
    if d.get("Status") != "Valid":
        return False, f"Windows не подтвердила подпись ({d.get('Status') or 'нет ответа'})"
    subject = str(d.get("Subject") or "")
    if not re.search(publisher_re, subject):
        return False, f"неожиданный издатель: {subject or 'нет'}"
    return True, subject


def sha256_file(path: str) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def downloads_dir(log_dir: str) -> str:
    return os.path.join(log_dir, "downloads")


# --------------------------------------------------------------------------- #
# Резервные копии
# --------------------------------------------------------------------------- #
def backups_index(log_dir: str) -> str:
    return os.path.join(log_dir, "driver_backups.json")


def load_backups(log_dir: str) -> list[dict]:
    try:
        with open(backups_index(log_dir), encoding="utf-8") as fh:
            data = json.load(fh)
        return [d for d in data if isinstance(d, dict) and d.get("path")]
    except (OSError, ValueError):
        return []


def add_backup(log_dir: str, path: str, count: int, ts: float | None = None) -> None:
    items = [b for b in load_backups(log_dir) if b.get("path") != path]
    items.insert(0, {"path": path, "count": count, "ts": ts or time.time()})
    os.makedirs(log_dir, exist_ok=True)
    with open(backups_index(log_dir), "w", encoding="utf-8") as fh:
        json.dump(items[:30], fh, ensure_ascii=False, indent=1)


def count_infs(folder: str) -> int:
    n = 0
    for _root, _dirs, files in os.walk(folder):
        n += sum(1 for f in files if f.lower().endswith(".inf"))
    return n


def export_folder_name(base: str) -> str:
    return os.path.join(base, "Драйверы " + time.strftime("%Y-%m-%d %H-%M"))


# --------------------------------------------------------------------------- #
# Фильтры
# --------------------------------------------------------------------------- #
def filter_drivers(drivers: list[Driver], query: str, flt: str, today: _dt.date | None = None) -> list[Driver]:
    q = (query or "").strip().lower()
    out = []
    for d in drivers:
        if q and not any(q in s.lower() for s in (d.device, d.provider, d.manufacturer, d.class_ru, d.version)):
            continue
        if flt == "old" and not d.is_old(today):
            continue
        if flt == "unsigned" and d.signed is not False:
            continue
        out.append(d)
    return out


# --------------------------------------------------------------------------- #
# Демо/тестовый бэкенд (без системы и сети)
# --------------------------------------------------------------------------- #
class FakeDriverBackend:
    def __init__(
        self,
        inventory: Inventory | None = None,
        wu: list[Update] | None = None,
        nv: list[Update] | None = None,
        wu_error: str = "",
        verify_ok: bool = True,
        job_events: Callable[[Job], list[dict]] | None = None,
        delay: float = 0.0,
    ) -> None:
        self.inv = inventory or Inventory([], [])
        self.wu, self.nv, self.wu_err = wu or [], nv or [], wu_error
        self.verify_ok = verify_ok
        self.job_events = job_events
        self.delay = delay
        self.jobs: list[Job] = []
        self.opened: list[str] = []
        self.downloads: list[str] = []

    def inventory(self) -> Inventory:
        time.sleep(self.delay)
        return self.inv

    def wu_search(self, drivers):
        time.sleep(self.delay)
        return list(self.wu), self.wu_err

    def nvidia(self, drivers):
        return list(self.nv), "", ""

    def download(self, up, dest, progress, cancel) -> int:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        data = b"MZ" + b"\0" * 1000
        for i in range(1, 5):
            progress(len(data) * i // 4, len(data))
        with open(dest, "wb") as fh:
            fh.write(data)
        self.downloads.append(up.url)
        return len(data)

    def verify(self, path, publisher_re):
        return (True, "CN=NVIDIA Corporation, O=NVIDIA Corporation") if self.verify_ok else (False, "подпись не та")

    def run_job(self, job: Job, base_dir: str, cancel, on_start=None):
        self.jobs.append(job)
        ps1, js, st = write_job(job, base_dir)
        if on_start:
            on_start(st)
        events = self.job_events(job) if self.job_events else default_events(job)
        with open(st, "a", encoding="utf-8") as fh:
            for e in events:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        code = 3 if any(e.get("stage") == "restore" and e.get("state") == "fail" for e in events) else 0
        return st, code, None

    def open_device(self, device_id):
        self.opened.append("device:" + device_id)
        return True

    def open_url(self, url):
        if not is_official_url(url):
            return False
        self.opened.append(url)
        return True

    def open_tool(self, name):
        self.opened.append("tool:" + name)
        return True


def default_events(job: Job) -> list[dict]:
    ev: list[dict] = []
    if not job.skip_restore:
        ev += [{"stage": "restore", "state": "start"}, {"stage": "restore", "state": "ok"}]
    for i in job.wu:
        ev += [{"key": f"wu:{i}", "stage": "download"}, {"key": f"wu:{i}", "stage": "install"}]
        ev.append({"key": f"wu:{i}", "stage": "done", "ok": True, "code": 2, "reboot": False})
    for v in job.vendor:
        ev += [{"key": v.key, "stage": "verify"}, {"key": v.key, "stage": "install"}]
        ev.append({"key": v.key, "stage": "done", "ok": True, "code": 0})
    if job.export_to:
        os.makedirs(os.path.join(job.export_to, "oem1.inf_x"), exist_ok=True)
        with open(os.path.join(job.export_to, "oem1.inf_x", "oem1.inf"), "w", encoding="utf-8") as fh:
            fh.write("[Version]\n")
        ev += [{"stage": "export", "state": "ok", "code": 0}]
    if job.add_from:
        ev += [{"stage": "add", "state": "ok", "code": 0}]
    ev.append({"stage": "end"})
    return ev


def default_backend() -> SystemDriverBackend | FakeDriverBackend:
    if sys.platform == "win32":
        return SystemDriverBackend()
    return FakeDriverBackend(Inventory([], [], error="список драйверов доступен только в Windows"),
                             wu_error="Windows Update доступен только в Windows")  # fmt: skip


def demo_backend(delay: float = 0.0, protection: str = "on") -> FakeDriverBackend:
    """Демо-данные для скриншотов и тестов интерфейса (похожи на ПК с GTX 650 Ti и Realtek)."""
    D = _dt.date  # noqa: N806
    drv = [
        Driver("NVIDIA GeForce GTX 650 Ti", "DISPLAY", "NVIDIA", "NVIDIA", "30.0.14.7212", D(2022, 9, 20), True,
               "Microsoft Windows Hardware Compatibility Publisher", "oem12.inf", "PCI\\VEN_10DE&DEV_11C6&SUBSYS_84E71043&REV_A1\\4&1",  # noqa: E501
               ["PCI\\VEN_10DE&DEV_11C6&SUBSYS_84E71043&REV_A1", "PCI\\VEN_10DE&DEV_11C6&SUBSYS_84E71043"]),
        Driver("Realtek High Definition Audio", "MEDIA", "Realtek", "Realtek Semiconductor Corp.", "6.0.9235.1", D(2021, 8, 2), True,  # noqa: E501
               "", "oem7.inf", "HDAUDIO\\FUNC_01&VEN_10EC&DEV_0887\\4&2", ["HDAUDIO\\FUNC_01&VEN_10EC&DEV_0887&SUBSYS_1462D817"]),  # noqa: E501
        Driver("Realtek PCIe GbE Family Controller", "NET", "Realtek", "Realtek", "10.50.511.2021", D(2021, 5, 11), True,
               "", "oem3.inf", "PCI\\VEN_10EC&DEV_8168\\01", ["PCI\\VEN_10EC&DEV_8168&SUBSYS_7D171462&REV_15"]),
        Driver("Intel(R) Management Engine Interface #1", "SYSTEM", "Intel", "Intel", "2306.4.3.0", D(2023, 2, 7), True,
               "", "oem20.inf", "PCI\\VEN_8086&DEV_A13A\\3", ["PCI\\VEN_8086&DEV_A13A&SUBSYS_7D171462&REV_31"]),
        Driver("Intel(R) 100 Series Chipset SMBus - A123", "SYSTEM", "INTEL", "INTEL", "10.1.1.38", D(2016, 7, 18), True,
               "", "oem5.inf", "PCI\\VEN_8086&DEV_A123\\3", ["PCI\\VEN_8086&DEV_A123&SUBSYS_7D171462&REV_31"]),
        Driver("Стандартный контроллер SATA AHCI", "HDC", "Стандартные контроллеры", "Microsoft", "10.0.22621.1", D(2006, 6, 21), True,  # noqa: E501
               "", "mshdc.inf", "PCI\\VEN_8086&DEV_A102\\3", ["PCI\\VEN_8086&DEV_A102"]),
        Driver("Корневой USB-концентратор (USB 3.0)", "USB", "(Стандартные USB-концентраторы)", "Microsoft", "10.0.22621.3672", D(2006, 6, 21), True,  # noqa: E501
               "", "usbhub3.inf", "USB\\ROOT_HUB30\\4&1", ["USB\\ROOT_HUB30"]),
        Driver("HID-совместимая мышь", "MOUSE", "Microsoft", "Microsoft", "10.0.22621.1", D(2006, 6, 21), True,
               "", "msmouse.inf", "HID\\VID_046D&PID_C08B\\7", ["HID\\VID_046D&PID_C08B"]),
        Driver("Generic PnP Monitor", "MONITOR", "(Стандартные мониторы)", "Microsoft", "10.0.22621.2506", D(2006, 6, 21), True,  # noqa: E501
               "", "monitor.inf", "DISPLAY\\SAM0F9E\\5", ["MONITOR\\SAM0F9E"]),
        Driver("USB Serial Device (CH340)", "PORTS", "wch.cn", "wch.cn", "3.5.2019.1", D(2019, 1, 30), False,
               "", "oem31.inf", "USB\\VID_1A86&PID_7523\\5", ["USB\\VID_1A86&PID_7523"]),
    ]  # fmt: skip
    probs = [
        ProblemDevice("Неизвестное устройство", "", "ACPI\\INT33A1\\0", 28, ["ACPI\\INT33A1", "*INT33A1"], "Error"),
        ProblemDevice("Bluetooth Device (RFCOMM Protocol TDI)", "Bluetooth", "BTH\\MS_RFCOMM\\7", 22, [], "Error"),
    ]
    wu = [
        Update(
            "wu",
            "wu:3f1b2c4d-1111-4a5b-9c8d-0123456789ab",
            "Realtek Semiconductor Corp. - MEDIA - 6.0.9600.1",
            "Realtek High Definition Audio",
            "MEDIA",
            "HDAUDIO\\FUNC_01&VEN_10EC&DEV_0887&SUBSYS_1462D817",
            "6.0.9235.1",
            D(2021, 8, 2),
            "6.0.9600.1",
            D(2024, 3, 14),
            24_800_000,
            update_id="3f1b2c4d-1111-4a5b-9c8d-0123456789ab",
            device_id="HDAUDIO\\FUNC_01&VEN_10EC&DEV_0887\\4&2",
            importance=3,
        ),  # noqa: E501
        Update(
            "wu",
            "wu:7aa0c3e2-2222-4b6c-8d9e-abcdef012345",
            "Realtek - Net - 10.68.815.2023",
            "Realtek PCIe GbE Family Controller",
            "NET",
            "PCI\\VEN_10EC&DEV_8168&SUBSYS_7D171462&REV_15",
            "10.50.511.2021",
            D(2021, 5, 11),
            "10.68.815.2023",
            D(2023, 8, 15),
            1_900_000,
            update_id="7aa0c3e2-2222-4b6c-8d9e-abcdef012345",
            device_id="PCI\\VEN_10EC&DEV_8168\\01",
            importance=3,
        ),
        Update(
            "wu",
            "wu:9c4d5e6f-3333-4c7d-9e0f-fedcba987654",
            "INTEL - System - 10.1.1.45",
            "Intel(R) 100 Series Chipset SMBus - A123",
            "SYSTEM",
            "PCI\\VEN_8086&DEV_A123&SUBSYS_7D171462&REV_31",
            "10.1.1.38",
            D(2016, 7, 18),
            "10.1.1.45",
            D(2019, 11, 4),
            52_000,
            update_id="9c4d5e6f-3333-4c7d-9e0f-fedcba987654",
            device_id="PCI\\VEN_8086&DEV_A123\\3",
            importance=2,
        ),
    ]
    nv = [
        Update("nvidia", "nvidia:666:475.14", "GeForce Security Update Driver 475.14 (WHQL)", "NVIDIA GeForce GTX 650 Ti",
               "DISPLAY", "PCI\\VEN_10DE&DEV_11C6&SUBSYS_84E71043&REV_A1", "472.12 (30.0.14.7212)", D(2022, 9, 20),
               "475.14", D(2024, 7, 9), 776_730_000,
               url="https://us.download.nvidia.com/Windows/475.14/475.14-desktop-win10-win11-64bit-international-dch-whql.exe",
               details_url="https://www.nvidia.com/Download/driverResults.aspx/228836/en-us",
               note="Для GeForce GTX 650 Ti NVIDIA выпускает только ветку поддержки 475.xx (обновления безопасности); "
                    "новых игровых драйверов для неё нет.",
               device_id="PCI\\VEN_10DE&DEV_11C6&SUBSYS_84E71043&REV_A1\\4&1", importance=3, publisher_re=NV_PUBLISHER_RE),
    ]  # fmt: skip
    inv = Inventory(drv, probs, hidden=94, protection=protection)
    return FakeDriverBackend(inv, wu=wu, nv=nv, delay=delay)
