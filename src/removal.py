"""Удаление программ и остатков «по-взрослому»: службы, задачи, правила брандмауэра, реестр, папки.

Правила (проверяются тестами):
* файлы и папки — только в Корзину; разделы и значения реестра — только после экспорта в .reg;
  задачи планировщика — после сохранения XML; службы — после экспорта их раздела;
* перед удалением критичного — точка восстановления (если не создалась — спрашиваем, задание прерывается);
* абсолютный запрет (`forbidden_reason`) только для того, без чего Windows не загрузится или что технически
  удалить нельзя: папка Windows и System32 (кроме Temp, Prefetch и .sys небазовых драйверов), корни дисков,
  профилей и системных папок, загрузочные/критичные службы, системные кусты реестра (SYSTEM, SAM…),
  корневые разделы реестра, сам PC Cleaner;
* всё, что требует прав администратора, при запуске без них выполняет сам PC Cleaner в отдельном
  процессе с UAC (`--apply-removal job.json`) — тем же кодом и с теми же проверками.
"""

from __future__ import annotations

import contextlib
import json
import ntpath
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from fsutil import is_within, norm, path_is_link_like

Runner = Callable[[list[str], int], tuple[int, str]]
SELF_DIR = os.path.dirname(os.path.abspath(__file__))
SERVICES = r"SYSTEM\CurrentControlSet\Services"
FIREWALL_RULES = r"HKLM\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
ORDER = ("restore", "kill", "service", "task", "firewall", "regvalue", "regkey", "file", "folder")
KIND_RU = {
    "kill": "Процессы", "service": "Служба", "task": "Задача", "firewall": "Брандмауэр", "regvalue": "Значение",
    "regkey": "Реестр", "file": "Файл", "folder": "Папка", "shortcut": "Ярлык",
}  # fmt: skip


@dataclass
class Action:
    kind: str  # kill | service | task | firewall | regkey | regvalue | file | folder
    path: str  # папка / файл / «HKLM\\…» / имя службы / путь задачи / id правила
    value: str = ""  # regvalue: имя значения ("" — по умолчанию)
    label: str = ""


@dataclass
class Job:
    actions: list[Action] = field(default_factory=list)
    restore: bool = False
    restore_name: str = "PC Cleaner"
    force_without_restore: bool = False
    title: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> Job:
        d = json.loads(text)
        acts = [Action(**{k: str(v) for k, v in a.items() if k in ("kind", "path", "value", "label")})
                for a in d.get("actions", [])]  # fmt: skip
        return cls(acts, bool(d.get("restore")), str(d.get("restore_name") or "PC Cleaner"),
                   bool(d.get("force_without_restore")), str(d.get("title") or ""))  # fmt: skip


@dataclass
class Report:
    done: list[tuple[Action, str]] = field(default_factory=list)
    failed: list[tuple[Action, str]] = field(default_factory=list)
    backups: list[str] = field(default_factory=list)
    restore: str = ""  # "" не требовалась | ok | recent | fail: … | skipped
    aborted: bool = False  # прервано до удаления (не создалась точка восстановления)
    error: str = ""

    def to_json(self) -> str:
        d = asdict(self)
        return json.dumps(d, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> Report:
        d = json.loads(text)
        pairs = lambda xs: [(Action(**a), str(m)) for a, m in xs]  # noqa: E731
        return cls(pairs(d.get("done", [])), pairs(d.get("failed", [])), list(d.get("backups", [])),
                   str(d.get("restore", "")), bool(d.get("aborted")), str(d.get("error", "")))  # fmt: skip


# --------------------------------------------------------------------------- #
# Абсолютные запреты
# --------------------------------------------------------------------------- #
DRIVE_SYSTEM = {
    "system volume information", "$recycle.bin", "recovery", "boot", "efi", "bootmgr", "pagefile.sys",
    "hiberfil.sys", "swapfile.sys", "$windows.~bt", "$windows.~ws", "$winreagent", "config.msi", "documents and settings",
}  # fmt: skip
PROFILE_ROOTS = {
    "appdata", "desktop", "documents", "downloads", "pictures", "videos", "music", "onedrive", "saved games",
    "favorites", "links", "contacts", "searches", "3d objects", "ntuser.dat",
}  # fmt: skip
CRITICAL_SERVICES = {
    "rpcss", "dcomlaunch", "lsm", "plugplay", "power", "eventlog", "winmgmt", "bfe", "mpssvc", "windefend", "wuauserv",
    "trustedinstaller", "cryptsvc", "samss", "nsi", "dhcp", "dnscache", "audiosrv", "audioendpointbuilder", "profsvc",
    "schedule", "usermanager", "gpsvc", "msiserver", "vds", "volsnap", "disk", "partmgr", "volmgr", "volmgrx", "ntfs",
    "fltmgr", "acpi", "pci", "storahci", "stornvme", "iastorv", "iastora", "iastorac", "nvme", "mountmgr", "fvevol",
    "tcpip", "afd", "ndis", "netio", "ksecdd", "cng", "wdf01000", "msisadrv", "intelpep", "spaceport", "storport",
    "classpnp", "kbdclass", "mouclass", "i8042prt", "hidusb", "usbhub3", "usbxhci", "basicdisplay", "basicrender",
    "winlogon", "csrss", "lsass", "services", "smss", "wininit", "mup", "rdyboost", "ehstorclass", "volume",
}  # fmt: skip
REG_FORBIDDEN_TOP = ("system", "sam", "security", "hardware", "bcd00000000")
REG_CONTAINERS = [
    "software", "software\\wow6432node", "software\\classes", "software\\wow6432node\\classes",
    "software\\classes\\clsid", "software\\classes\\*", "software\\classes\\directory", "software\\classes\\folder",
    "software\\classes\\drive", "software\\classes\\allfilesystemobjects", "software\\classes\\directory\\background",
    "software\\classes\\local settings", "software\\classes\\interface", "software\\classes\\typelib",
    "software\\policies", "software\\registeredapplications", "software\\clients",
    "software\\microsoft\\windows\\currentversion\\run", "software\\microsoft\\windows\\currentversion\\runonce",
    "software\\microsoft\\windows\\currentversion\\uninstall", "software\\microsoft\\windows\\currentversion\\app paths",
    "software\\microsoft\\windows\\currentversion\\explorer", "software\\microsoft\\windows\\currentversion\\shareddlls",
    "software\\microsoft\\windows\\currentversion\\installer", "software\\microsoft\\windows nt\\currentversion\\winlogon",
    "software\\microsoft\\windows nt\\currentversion\\appcompatflags",
    "software\\microsoft\\windows\\currentversion\\component based servicing", "software\\microsoft\\cryptography",
    "software\\microsoft\\windows\\currentversion\\windowsupdate", "software\\microsoft\\windows defender",
]  # fmt: skip
REG_NO_DESCEND = (
    "software\\microsoft\\windows\\currentversion\\installer\\userdata",
    "software\\microsoft\\windows\\currentversion\\component based servicing",
)
REG_VALUE_FORBIDDEN = (
    "software\\microsoft\\windows nt\\currentversion\\winlogon",
    "software\\microsoft\\windows nt\\currentversion\\windows",
)
HIVES = {"HKLM": "HKLM", "HKEY_LOCAL_MACHINE": "HKLM", "HKCU": "HKCU", "HKEY_CURRENT_USER": "HKCU",
         "HKU": "HKU", "HKEY_USERS": "HKU", "HKCR": "HKCR", "HKEY_CLASSES_ROOT": "HKCR"}  # fmt: skip
SAFE_TEXT = re.compile(r"^[^\x00-\x1f\"`]{1,400}$")


def split_reg(path: str) -> tuple[str, str]:
    hive, _, rest = path.partition("\\")
    h = HIVES.get(hive.upper(), "")
    if h == "HKCR":
        return "HKLM", "SOFTWARE\\Classes" + ("\\" + rest if rest else "")
    return h, rest.strip("\\")


def _rel(hive: str, rest: str) -> str:
    low = rest.lower()
    if hive == "HKU":
        parts = low.split("\\", 1)
        return parts[1] if len(parts) > 1 else ""
    return low


def reg_forbidden(path: str, value_mode: bool = False) -> str | None:
    hive, rest = split_reg(path)
    if not hive or not SAFE_TEXT.match(path):
        return "непонятный путь реестра"
    rel = _rel(hive, rest)
    if not rel:
        return "корень куста реестра"
    top = rel.split("\\", 1)[0]
    if hive == "HKLM" and top in REG_FORBIDDEN_TOP or hive != "HKLM" and top == "system":
        return "системный куст реестра (загрузка Windows, драйверы, учётные записи)"
    if any(rel == p or rel.startswith(p + "\\") for p in REG_NO_DESCEND):
        return "служебная база установщика Windows"
    if value_mode:
        if any(rel == p for p in REG_VALUE_FORBIDDEN):
            return "параметры входа в Windows"
        return None
    for c in REG_CONTAINERS:
        if rel == c or c.startswith(rel + "\\"):
            return "корневой раздел, общий для многих программ"
    return None


def _profiles_root(env) -> str:
    return os.path.dirname(os.path.realpath(env.home)) if env.home else ""


def protected_roots(env, self_dir: str = SELF_DIR) -> list[str]:
    out = [env.home, env.appdata, env.localappdata, env.programdata, env.windir, env.downloads, env.pictures,
           env.videos, *env.program_files]  # fmt: skip
    if env.localappdata:
        out += [os.path.join(env.localappdata, x) for x in ("Programs", "Temp", "Microsoft", "Packages")]
    if env.appdata:
        out += [os.path.join(env.appdata, "Microsoft"), os.path.join(env.appdata, "Microsoft", "Windows", "Start Menu")]
        out.append(os.path.join(env.appdata, "Microsoft", "Windows", "Start Menu", "Programs"))
        out.append(os.path.join(env.appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup"))
    if env.programdata:
        sm = os.path.join(env.programdata, "Microsoft", "Windows", "Start Menu")
        out += [os.path.join(env.programdata, "Microsoft"), sm, os.path.join(sm, "Programs"),
                os.path.join(sm, "Programs", "Startup"), os.path.join(env.programdata, "Package Cache")]  # fmt: skip
    if env.home:
        out += [os.path.join(env.home, "AppData", "LocalLow"), _profiles_root(env)]
    out += [p for p in (env.log_dir, self_dir, os.path.dirname(os.path.abspath(sys.executable))) if p]
    return [os.path.realpath(p) for p in out if p]


def path_forbidden(path: str, env, self_dir: str = SELF_DIR, reg=None) -> str | None:
    """Почему файл/папку нельзя трогать даже по прямой просьбе (None — можно)."""
    if not path or not os.path.isabs(path) or not SAFE_TEXT.match(path):
        return "путь не абсолютный"
    if os.path.lexists(path) and path_is_link_like(path):
        return "это ссылка/junction — удаление может задеть чужие файлы"
    real = os.path.realpath(path)
    if os.path.dirname(real) == real:
        return "корень диска"
    parent = os.path.dirname(real)
    if os.path.dirname(parent) == parent and os.path.basename(real).lower() in DRIVE_SYSTEM:
        return "системная папка диска (загрузка, восстановление, Корзина)"
    for own in (self_dir, env.log_dir):
        if own:
            ro = os.path.realpath(own)
            if norm(ro) == norm(real) or is_within(ro, real) or is_within(real, ro):
                return "папка самого PC Cleaner"
    if env.windir:
        wd = os.path.realpath(env.windir)
        if norm(real) == norm(wd) or is_within(wd, real):
            return "папка Windows"
        if is_within(real, wd):
            low = os.path.relpath(real, wd).lower().replace("/", "\\")
            if low.startswith("temp\\"):
                return None
            if re.fullmatch(r"prefetch\\[^\\]+\.pf", low):
                return None
            m = re.fullmatch(r"system32\\drivers\\([^\\]+)\.sys", low)
            if m:
                return _boot_driver_reason(m.group(1), reg)
            return "папка Windows (System32, WinSxS, DriverStore и т. п.) — без неё Windows не загрузится"
    for p in protected_roots(env, self_dir):
        if norm(real) == norm(p) or is_within(p, real):
            return "корневая системная или пользовательская папка"
    users = _profiles_root(env)
    if users:
        if norm(parent) == norm(users):
            return "папка профиля пользователя"
        if norm(os.path.dirname(parent)) == norm(users) and os.path.basename(real).lower() in PROFILE_ROOTS:
            return "корневая папка профиля (Рабочий стол, Документы, AppData…)"
        if (
            norm(os.path.dirname(os.path.dirname(parent))) == norm(users)
            and os.path.basename(parent).lower() == "appdata"
        ):
            return "корневая папка AppData"
    return None


def _boot_driver_reason(stem: str, reg) -> str | None:
    if stem.lower() in CRITICAL_SERVICES:
        return "драйвер, без которого Windows не загрузится"
    if reg is None:
        return None
    for name in reg.subkeys("HKLM", SERVICES):
        vals = reg.values("HKLM", f"{SERVICES}\\{name}")
        img = str(vals.get("ImagePath") or "").lower()
        if img.endswith(f"\\{stem.lower()}.sys") and _int(vals.get("Start")) == 0:
            return "загрузочный драйвер (Start=0) — без него Windows не загрузится"
    return None


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def service_forbidden(name: str, reg=None) -> str | None:
    if not name or not re.fullmatch(r"[^\\/\x00-\x1f\"`]{1,256}", name):
        return "непонятное имя службы"
    if name.lower() in CRITICAL_SERVICES:
        return "служба/драйвер, без которых Windows не работает"
    if reg is not None:
        vals = reg.values("HKLM", f"{SERVICES}\\{name}")
        if _int(vals.get("Start")) == 0:
            return "загрузочный драйвер (Start=0): драйвер загрузочного диска и т. п."
        if "svchost.exe" in str(vals.get("ImagePath") or "").lower():
            return "встроенная служба Windows (svchost)"
    return None


def forbidden_reason(a: Action, env, self_dir: str = SELF_DIR, reg=None) -> str | None:
    if a.kind in ("folder", "file", "kill"):
        return path_forbidden(a.path, env, self_dir, reg)
    if a.kind == "regkey":
        return reg_forbidden(a.path)
    if a.kind == "regvalue":
        return reg_forbidden(a.path, value_mode=True) or (None if SAFE_TEXT.match(a.value or "x") else "имя значения")
    if a.kind == "service":
        return service_forbidden(a.path, reg)
    if a.kind == "task":
        return None if a.path.startswith("\\") and SAFE_TEXT.match(a.path) else "непонятный путь задачи"
    if a.kind == "firewall":
        return None if SAFE_TEXT.match(a.path) else "непонятный id правила"
    return f"неизвестное действие {a.kind}"


def needs_admin(a: Action, env) -> bool:
    if a.kind in ("service", "task", "firewall"):
        return True
    if a.kind in ("regkey", "regvalue"):
        return split_reg(a.path)[0] != "HKCU"
    if a.kind == "kill":
        return False  # свои процессы завершаются без UAC; чужие (служб) — останавливаются вместе со службой
    rp = os.path.realpath(a.path)
    home = os.path.realpath(env.home) if env.home else ""
    if home and is_within(rp, home):
        return False
    system = [env.windir, env.programdata, *env.program_files, os.path.dirname(home) if home else ""]
    # Windows, Program Files, ProgramData и чужие профили — только с правами администратора; D:\Games — нет
    return any(r and is_within(rp, os.path.realpath(r)) for r in system)


# --------------------------------------------------------------------------- #
# Выполнение
# --------------------------------------------------------------------------- #
def powershell_cmd(script: str) -> list[str]:
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]


def restore_ps(name: str) -> str:
    desc = re.sub(r"[^\w .:\-()]", "", name, flags=re.UNICODE)[:60] or "PC Cleaner"
    return (
        "$ErrorActionPreference='Stop'; try { Checkpoint-Computer -Description 'PC Cleaner: " + desc + "' "
        "-RestorePointType APPLICATION_UNINSTALL -WarningVariable w -WarningAction SilentlyContinue; "
        "if ($w) { 'RECENT ' + ($w -join ' ') } else { 'OK' } } catch { 'FAIL ' + $_.Exception.Message; exit 3 }"
    )


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _stamp(now: float | None) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(now))


def _safe(s: str) -> str:
    return re.sub(r"[^\w.-]+", "_", s, flags=re.UNICODE).strip("_")[-60:] or "x"


def apply_job(
    job: Job,
    env,
    platform,
    reg,
    runner: Runner,
    backup_dir: str | None,
    log=None,
    cancel=None,
    self_dir: str = SELF_DIR,
    procs: Callable[[], list] | None = None,
    terminate: Callable[[int], str | None] | None = None,
    now: float | None = None,
) -> Report:
    """Выполнить задание в текущем процессе. Каждое действие перед выполнением проверяется ещё раз."""
    rep = Report()
    stamp = _stamp(now)
    if job.restore:
        code, out = runner(powershell_cmd(restore_ps(job.restore_name)), 600)
        text = out.strip()
        rep.restore = "ok" if code == 0 and "OK" in text else "recent" if code == 0 and "RECENT" in text else (
            "fail: " + (text.replace("FAIL ", "")[:200] or f"код {code}"))  # fmt: skip
        if rep.restore.startswith("fail") and not job.force_without_restore:
            rep.aborted = True
            return rep
    acts = sorted(job.actions, key=lambda a: ORDER.index(a.kind) if a.kind in ORDER else 99)
    fw_backup = ""

    def backup_path(name: str, ext: str = ".reg") -> str | None:
        if not backup_dir:
            return None
        os.makedirs(backup_dir, exist_ok=True)
        return os.path.join(backup_dir, f"{stamp}_{_safe(name)}{ext}")

    def export(key: str, name: str) -> tuple[str | None, str]:
        dest = backup_path(name)
        if not dest:
            return None, "нет папки для резервной копии"
        code, out = runner(["reg", "export", key, dest, "/y"], 60)
        if code != 0 or not os.path.isfile(dest) or os.path.getsize(dest) == 0:
            return None, f"не удалось сохранить .reg ({out.strip()[:120]})"
        rep.backups.append(dest)
        return dest, ""

    for a in acts:
        if cancel is not None and cancel.is_set():
            rep.failed.append((a, "отменено"))
            continue
        why = forbidden_reason(a, env, self_dir, reg)
        if why:
            rep.failed.append((a, "запрещено: " + why))
            continue
        try:
            msg = _do(a, env, platform, reg, runner, export, backup_path, procs, terminate, fw_backup, rep)
        except Exception as exc:  # одно действие не должно ронять всё задание
            msg = f"!ошибка: {exc}"
        if a.kind == "firewall" and not msg.startswith("!"):
            fw_backup = "done"
        if msg.startswith("!"):
            rep.failed.append((a, msg[1:]))
        else:
            rep.done.append((a, msg))
        if log:
            log.write(f"REMOVE\t{a.kind}\t{'fail' if msg.startswith('!') else 'ok'}\t{a.path}\t{a.value}\t{msg}")
    return rep


def _do(a: Action, env, platform, reg, runner, export, backup_path, procs, terminate, fw_backup, rep: Report) -> str:
    if a.kind == "kill":
        if procs is None:
            import winapi

            procs, terminate = winapi.list_process_paths, winapi.terminate_process
        root = os.path.realpath(a.path)
        hits = [p for p in procs() if p.pid != os.getpid() and p.path and is_within(os.path.realpath(p.path), root)]
        errs = [f"{p.name}: {e}" for p in hits if (e := terminate(p.pid))]  # type: ignore[misc]
        if errs:
            return "!" + "; ".join(errs)[:300]
        return f"завершено процессов: {len(hits)}"
    if a.kind == "service":
        dest, err = export(f"HKLM\\{SERVICES}\\{a.path}", "service_" + a.path)
        if not dest:
            return "!" + err
        runner(["sc", "stop", a.path], 60)
        code, out = runner(["sc", "delete", a.path], 60)
        if code not in (0, 1072):  # 1072 — уже помечена к удалению
            return f"!sc delete: {out.strip()[:150] or code}"
        return "служба удалена (окончательно — после перезагрузки, если была запущена)"
    if a.kind == "task":
        dest = backup_path("task_" + a.path, ".xml")
        code, out = runner(["schtasks", "/Query", "/TN", a.path, "/XML"], 60)
        if code != 0 or not dest:
            return f"!не удалось сохранить XML задачи ({out.strip()[:120]})"
        with open(dest, "w", encoding="utf-8") as fh:
            fh.write(out)
        rep.backups.append(dest)
        code, out = runner(["schtasks", "/Delete", "/TN", a.path, "/F"], 60)
        return "задача удалена" if code == 0 else f"!schtasks: {out.strip()[:150] or code}"
    if a.kind == "firewall":
        if not fw_backup:
            dest, err = export(FIREWALL_RULES, "firewall_rules")
            if not dest:
                return "!" + err
        code, out = runner(powershell_cmd("Remove-NetFirewallRule -Name " + _ps_quote(a.path)), 60)
        return "правило удалено" if code == 0 else f"!{out.strip()[:150] or code}"
    if a.kind in ("regkey", "regvalue"):
        hive, rest = split_reg(a.path)
        key = f"{hive}\\{rest}"
        if not reg.exists(hive, rest):
            return "!раздела уже нет"
        dest, err = export(key, rest.rsplit("\\", 1)[-1] + ("_" + a.value if a.value else ""))
        if not dest:
            return "!" + err + " — раздел не тронут"
        if a.kind == "regkey":
            cmd = ["reg", "delete", key, "/f"]
        else:
            cmd = ["reg", "delete", key] + (["/v", a.value] if a.value else ["/ve"]) + ["/f"]
        code, out = runner(cmd, 60)
        return f"удалено, копия: {dest}" if code == 0 else f"!reg delete: {out.strip()[:150] or code}"
    if a.kind in ("file", "folder"):
        if not os.path.lexists(a.path):
            return "!уже удалено"
        err = platform.recycle_files([a.path]).get(a.path, "нет ответа от Корзины")
        return "!" + err if err else "в Корзину"
    return "!неизвестное действие"


# --------------------------------------------------------------------------- #
# Запуск с правами администратора (UAC): тот же код в отдельном процессе PC Cleaner
# --------------------------------------------------------------------------- #
def write_job(job: Job, base_dir: str, now: float | None = None) -> str:
    d = os.path.join(base_dir, "removal_jobs", _stamp(now))
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "job.json")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(job.to_json())
    return path


def result_path(job_path: str) -> str:
    return os.path.join(os.path.dirname(job_path), "result.json")


def run_elevated(job: Job, base_dir: str, cancel=None, executor=None, now: float | None = None) -> Report:
    import subprocess

    import winapi

    job_path = write_job(job, base_dir, now)
    exe, args = winapi.self_command(gui=True)
    params = subprocess.list2cmdline([*args, "--apply-removal", job_path])
    executor = executor or winapi.shell_execute_wait
    code, err = executor(exe, params, "runas", cancel, None, 0)
    rp = result_path(job_path)
    if os.path.isfile(rp):
        with open(rp, encoding="utf-8") as fh:
            return Report.from_json(fh.read())
    return Report(error=err or f"процесс с правами администратора завершился (код {code}) без отчёта")


def main_apply(job_path: str) -> int:
    """Точка входа `PCCleaner.exe --apply-removal job.json` (запускается с UAC)."""
    import programs as pr
    import winapi
    from cleaner_core import CleanupLog, Env

    env = Env.from_system()
    rep = Report()
    try:
        with open(job_path, encoding="utf-8") as fh:
            job = Job.from_json(fh.read())
        backup = os.path.join(env.log_dir, "backups") if env.log_dir else None
        log_path = os.path.join(env.log_dir, "cleanup.log") if env.log_dir else None
        with CleanupLog(log_path) as log:
            rep = apply_job(job, env, winapi.default_platform(), pr.default_registry(), winapi.run_hidden, backup, log)
    except Exception as exc:
        rep.error = f"{type(exc).__name__}: {exc}"
    with contextlib.suppress(OSError), open(result_path(job_path), "w", encoding="utf-8") as fh:
        fh.write(rep.to_json())
    return 0 if not rep.error else 1


def actions_from_leftovers(items) -> list[Action]:
    out = []
    for lo in items:
        kind = "file" if lo.kind == "shortcut" else lo.kind
        out.append(Action(kind, lo.target or lo.path, lo.value, lo.path))
    return out


def report_text(rep: Report) -> str:
    lines = []
    if rep.restore:
        lines.append({"ok": "Точка восстановления создана.", "recent": "Точка восстановления: Windows использует "
                      "созданную недавно (не чаще раза в сутки)."}.get(rep.restore, f"Точка восстановления: {rep.restore}"))  # fmt: skip
    if rep.error:
        lines.append(f"Ошибка: {rep.error}")
    if rep.done:
        lines.append("Сделано:")
        lines += [f"    {KIND_RU.get(a.kind, a.kind)}: {a.label or a.path}{(' [' + a.value + ']') if a.value else ''} — {m}"
                  for a, m in rep.done]  # fmt: skip
    if rep.failed:
        lines.append("\nНе сделано:")
        lines += [
            f"    {KIND_RU.get(a.kind, a.kind)}: {a.label or a.path}\n        причина: {m}" for a, m in rep.failed
        ]
    if rep.backups:
        lines.append("\nРезервные копии (.reg — двойной клик или «Восстановить реестр»; .xml — задачи):")
        lines += [f"    {b}" for b in rep.backups]
    return "\n".join(lines) or "Нечего делать."


def reg_file_needs_admin(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            raw = fh.read(4 * 1024 * 1024)
    except OSError:
        return True
    text = raw.decode("utf-16", "ignore") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "ignore")
    return bool(re.search(r"^\[-?HKEY_(LOCAL_MACHINE|USERS|CLASSES_ROOT)", text, re.M | re.I))


def import_reg(path: str, runner: Runner, is_admin: bool, executor=None) -> str | None:
    """Восстановить раздел из .reg (reg import). None — успех, иначе причина."""
    if not path.lower().endswith(".reg") or not os.path.isfile(path):
        return "это не файл .reg"
    if reg_file_needs_admin(path) and not is_admin:
        import winapi

        executor = executor or winapi.shell_execute_wait
        exe = ntpath.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "reg.exe")
        code, err = executor(exe, f'import "{path}"', "runas", None, 120, 0)
        return err or (None if code == 0 else f"reg import вернул код {code}")
    code, out = runner(["reg", "import", path], 120)
    return None if code == 0 else (out.strip()[:200] or f"код {code}")
