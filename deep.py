"""Поиск остатков программы по всему компьютеру (только чтение — ничего не удаляет).

Где ищем: Program Files / ProgramData / AppData всех профилей, все локальные диски (по имени), Temp,
Prefetch, ярлыки (Рабочий стол, Пуск, панель задач, автозагрузка), реестр (HKCU, HKLM, WOW6432Node,
загруженные HKU: разделы по имени и издателю, запись Uninstall, App Paths, Run/RunOnce, ассоциации файлов,
COM-классы, контекстное меню, SharedDLLs, MuiCache, AppCompat), службы и драйверы, задачи планировщика,
правила брандмауэра; по желанию — значения во всём HKCU\\Software и HKLM\\SOFTWARE, ссылающиеся на папку программы.

Уровни уверенности:
* «точно» — ссылается на папку программы или совпадает имя в её «личном» месте;
* «вероятно» — совпадает имя, но место общее (другой диск, Temp, служба по имени);
* «сомнительно» — папка издателя, системные задачи/правила, общие имена.
По умолчанию отмечены только «точно» (кроме данных, больших папок и системного).
"""

from __future__ import annotations

import ntpath
import os
import re
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import programs as pr
from fsutil import is_link_like, is_within, norm
from programs import DOUBT, LIKELY, SURE, Leftover, compact

GENERIC = {
    "app", "apps", "update", "updater", "helper", "service", "services", "launcher", "client", "tools", "tool",
    "driver", "drivers", "audio", "video", "sound", "display", "graphics", "control", "center", "manager", "setup",
    "installer", "uninstall", "runtime", "common", "shared", "plugin", "plugins", "assistant", "support", "agent",
    "host", "system", "utility", "utilities", "software", "studio", "player", "browser", "edge", "office", "cloud",
    "sync", "link", "connect", "game", "games", "hub", "bridge", "core", "engine", "framework", "sdk", "bin", "data",
    "cache", "temp", "user", "users", "windows", "microsoft", "intel", "nvidia", "amd", "realtek", "google", "steam",
    "music", "media", "files", "file", "desktop", "web", "online", "mobile", "portable", "free", "pro", "lite",
}  # fmt: skip
GENERIC_EXES = {
    "setup.exe", "uninstall.exe", "unins000.exe", "unins001.exe", "update.exe", "updater.exe", "launcher.exe",
    "helper.exe", "install.exe", "uninst.exe", "au_.exe", "crashreporter.exe", "elevate.exe", "service.exe",
    "app.exe", "main.exe", "start.exe", "run.exe", "game.exe", "client.exe", "msiexec.exe", "rundll32.exe",
    "python.exe", "pythonw.exe", "java.exe", "javaw.exe", "node.exe", "cmd.exe", "powershell.exe", "explorer.exe",
    "svchost.exe", "dllhost.exe", "conhost.exe", "notification_helper.exe", "crashpad_handler.exe", "squirrel.exe",
}  # fmt: skip
DATA_NAMES = {"tdata", "userdata", "user data", "profiles", "profile", "saves", "save", "savedgames", "backups",
              "backup", "worlds", "screenshots", "recordings", "models", "library", "documents"}  # fmt: skip
SKIP_DRIVE_TOP = {"windows", "program files", "program files (x86)", "programdata", "users", "$recycle.bin",
                  "system volume information", "recovery", "perflogs", "$winreagent", "$windows.~bt", "windows.old",
                  "$windows.~ws", "config.msi", "boot", "efi", "msocache", "onedrivetemp", "$sysreset"}  # fmt: skip
CLASSES = [("HKLM", r"SOFTWARE\Classes"), ("HKCU", r"Software\Classes"), ("HKLM", r"SOFTWARE\WOW6432Node\Classes")]
SHELL_BASES = (
    "*",
    "Directory",
    r"Directory\Background",
    "Folder",
    "Drive",
    "AllFilesystemObjects",
    "DesktopBackground",
)
APP_PATHS = r"Microsoft\Windows\CurrentVersion\App Paths"
RUN_KEYS = [
    ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"), ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\RunOnce"),
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"), ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce"),
    ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"),
    ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"),
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"),
]  # fmt: skip
PATH_NAMED = [  # значения, имя которых — путь к файлу
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\SharedDLLs"),
    ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\SharedDLLs"),
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Installer\Folders"),
    ("HKCU", r"Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\MuiCache"),
    ("HKCU", r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Compatibility Assistant\Store"),
    ("HKCU", r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"),
    ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"),
]  # fmt: skip
SERVICES = r"SYSTEM\CurrentControlSet\Services"
FW = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
DEEP_SKIP = ("classes", "wow6432node\\classes", "microsoft\\windows\\currentversion\\installer",
             "microsoft\\windows nt\\currentversion\\appcompatflags", "microsoft\\windows\\currentversion\\explorer")  # fmt: skip
TASKS_PS = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-ScheduledTask | ForEach-Object { [pscustomobject]@{ "
    "Path=$_.TaskPath; Name=$_.TaskName; Author=$_.Author; Exec=(($_.Actions | ForEach-Object { "
    "[string]$_.Execute + ' ' + [string]$_.Arguments }) -join ' | ') } } | ConvertTo-Json -Compress"
)


@dataclass
class Target:
    name: str
    publisher: str = ""
    folders: list[str] = field(default_factory=list)  # «личные» папки программы: ссылка на них = «точно»
    exes: set[str] = field(default_factory=set)  # имена exe в нижнем регистре
    names: set[str] = field(default_factory=set)
    pubs: set[str] = field(default_factory=set)
    uninstall_keys: list[str] = field(default_factory=list)
    program: pr.Program | None = None
    shared: bool = False  # общий издатель (Microsoft, Intel, NVIDIA…): по одному имени — не выше «вероятно»


@dataclass
class DeepContext:
    env: object
    reg: object
    installed: list = field(default_factory=list)  # оставшиеся установленные программы
    extra_names: set[str] = field(default_factory=set)  # имена приложений Магазина и т. п.
    drives: list[str] = field(default_factory=list)
    profiles: list[str] = field(default_factory=list)
    runner: Callable | None = None
    full_registry: bool = True
    budget: float = 120.0
    self_dir: str = pr.SELF_DIR


def _ok_name(n: str) -> bool:
    return len(n) >= 4 and n not in GENERIC and n not in pr.FORBIDDEN_FOLDERS


def dedicated(path: str, env, others: list) -> bool:
    """Папку можно считать «личной» для программы: не корень, не общая, не содержит чужие программы."""
    if not path or not os.path.isabs(path) or pr._too_broad(path):
        return False
    import removal

    if removal.path_forbidden(path, env):
        return False
    if compact(os.path.basename(path.rstrip("\\/"))) in pr.FORBIDDEN_FOLDERS:
        return False
    rp = os.path.realpath(path)
    for o in others:
        loc = getattr(o, "install_location", "")
        if loc and os.path.isabs(loc):
            rl = os.path.realpath(loc)
            if norm(rl) == norm(rp) or is_within(rl, rp):
                return False
    return True


def _exe_dir(cmd: str) -> str:
    if not cmd:
        return ""
    with_args = pr.expand_vars(cmd)
    try:
        exe, _ = pr.split_command(with_args)
    except pr.UninstallError:
        return ""
    exe = exe.strip().strip('"')
    if ntpath.basename(exe).lower() in pr.KNOWN_SYSTEM_EXE or not pr.is_abs(exe):
        return ""
    return ntpath.dirname(exe)


def exes_in(folder: str, limit: int = 300, depth: int = 3) -> set[str]:
    out: set[str] = set()
    stack = [(folder, 0)]
    while stack and len(out) < limit:
        d, lv = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if is_link_like(e):
                        continue
                    if e.is_dir(follow_symlinks=False) and lv < depth:
                        stack.append((e.path, lv + 1))
                    elif e.name.lower().endswith(".exe"):
                        out.add(e.name.lower())
        except OSError:
            continue
    return out


def target_from_program(p: pr.Program, env, others: list) -> Target:
    t = Target(p.name, p.publisher, program=p)
    t.names = {n for n in pr.name_variants(p) if _ok_name(n)}
    t.pubs = pr.publisher_variants(p)
    t.shared = bool(t.pubs & pr.SHARED_PUBLISHERS) or compact(p.publisher).startswith("microsoft")
    cands = [p.install_location]
    if p.display_icon:
        cands.append(ntpath.dirname(pr.parse_icon_spec(p.display_icon)[0]))
    cands.append(_exe_dir(p.uninstall))
    for c in cands:
        if c and dedicated(c, env, others) and all(norm(c) != norm(f) for f in t.folders):
            t.folders.append(c.rstrip("\\/"))
    for f in t.folders:
        t.exes |= exes_in(f)
    if p.display_icon:
        t.exes.add(ntpath.basename(pr.parse_icon_spec(p.display_icon)[0]).lower())
    t.exes = {e for e in t.exes if e.endswith(".exe")}
    t.uninstall_keys = [f"{p.hive}\\{p.reg_path}"]
    return t


def target_from_folder(root: str, name: str = "", publisher: str = "", exes: set[str] | None = None) -> Target:
    base = os.path.basename(root.rstrip("\\/"))
    t = Target(name or base, publisher, folders=[root] if os.path.isdir(root) else [])
    for n in (base, name, os.path.splitext(base)[0]):
        if n:
            t.names |= {compact(n), pr.norm_name(n)}
    t.names = {n for n in t.names if _ok_name(n)}
    t.pubs = {v for v in (compact(publisher), pr.norm_publisher(publisher)) if len(v) >= 2}
    t.shared = bool(t.pubs & pr.SHARED_PUBLISHERS) or compact(publisher).startswith("microsoft")
    t.exes = set(exes or ()) | (exes_in(root) if os.path.isdir(root) else {base.lower()})
    return t


class _Finder:
    def __init__(self, t: Target, ctx: DeepContext, cancel, progress) -> None:
        self.t, self.ctx, self.cancel, self.progress = t, ctx, cancel, progress
        self.env, self.reg = ctx.env, ctx.reg
        self.found: dict[tuple[str, str, str], Leftover] = {}
        self.deadline = time.monotonic() + ctx.budget
        others = [o for o in ctx.installed if not t.program or o.uid != t.program.uid]
        self.others = others
        self.other_names = {compact(n) for n in ctx.extra_names}
        for o in others:
            self.other_names |= {compact(o.name), pr.norm_name(o.name)}
        self.other_pubs = set()
        for o in others:
            self.other_pubs |= pr.publisher_variants(o)
        self.fl = [norm(os.path.realpath(f)) for f in t.folders]
        self.fl_low = [f.lower().replace("/", "\\").rstrip("\\") for f in t.folders]
        self.exes_ok = {e for e in t.exes if e not in GENERIC_EXES and len(e) > 6}

    # ---------- помощники
    def tick(self, text: str) -> None:
        pr.check_cancel(self.cancel)
        if self.progress:
            self.progress(0, 0, text)

    def late(self) -> bool:
        return time.monotonic() > self.deadline

    def path_in(self, s: object) -> bool:
        if not isinstance(s, str) or not s or not self.fl_low:
            return False
        low = pr.expand_vars(s).lower().replace("/", "\\")
        for f in self.fl_low:
            i = low.find(f)
            while i >= 0:
                end = i + len(f)
                if end == len(low) or low[end] in "\\\"', ;":
                    return True
                i = low.find(f, i + 1)
        return False

    def name_hit(self, s: str) -> bool:
        c = compact(s)
        return c in self.t.names and c not in self.other_names

    def cap(self, conf: str) -> str:
        return LIKELY if conf == SURE and self.t.shared else conf

    def add(self, lo: Leftover) -> None:
        key = (lo.kind, lo.path.lower(), lo.value.lower())
        old = self.found.get(key)
        rank = {SURE: 2, LIKELY: 1, DOUBT: 0}
        if old is None or rank[lo.level] > rank[old.level]:
            self.found[key] = lo

    def reg_left(self, hive: str, key: str, conf: str, why: str, value: str | None = None, critical: str = "") -> None:
        kind = "regvalue" if value is not None else "regkey"
        self.add(Leftover(kind, f"{hive}\\{key}", conf == SURE, why, needs_admin=hive != "HKCU", confidence=conf,
                          value=value or "", critical=critical))  # fmt: skip

    def fs_left(self, path: str, conf: str, why: str, kind: str = "folder", data: bool = False) -> None:
        import removal

        if removal.path_forbidden(path, self.env, self.ctx.self_dir, self.reg):
            return
        rp = os.path.realpath(path)
        for o in self.others:
            loc = getattr(o, "install_location", "")
            if loc and os.path.isabs(loc):
                rl = os.path.realpath(loc)
                if norm(rl) == norm(rp) or is_within(rl, rp) or is_within(rp, rl):
                    return
        admin = removal.needs_admin(removal.Action(kind, path), self.env)
        if kind == "folder" and not data:
            data = _looks_like_data(path)
        self.add(Leftover(kind, path, conf == SURE, why, needs_admin=admin, confidence=conf, data=data))

    # ---------- источники
    def run(self) -> list[Leftover]:
        steps = [
            ("Папки программы и AppData", self.standard), ("Другие учётные записи", self.other_profiles),
            ("Временные файлы и Prefetch", self.temp_prefetch), ("Ярлыки", self.shortcuts),
            ("Реестр: разделы программы", self.reg_names), ("Реестр: App Paths и автозагрузка", self.reg_paths),
            ("Реестр: ассоциации, COM, контекстное меню", self.classes), ("Службы и драйверы", self.services),
            ("Планировщик заданий", self.tasks), ("Брандмауэр", self.firewall), ("Все диски", self.drives),
            ("Реестр: ссылки на папку программы", self.full_registry),
        ]  # fmt: skip
        for title, fn in steps:
            self.tick(f"Остатки «{self.t.name}»: {title}…")
            fn()
        out = list(self.found.values())
        for lo in out:
            if lo.kind == "folder" and not lo.size and os.path.isdir(lo.path):
                lo.size = pr.folder_size(lo.path, self.cancel, max_files=100_000, deadline=time.monotonic() + 8)
            if lo.kind == "folder" and lo.size >= pr.BIG_DATA and lo.level == SURE and not self._is_install(lo.path):
                lo.why += " · большая папка — возможно, ваши данные"
                lo.data = True
        order = {
            "folder": 0,
            "file": 1,
            "shortcut": 1,
            "service": 2,
            "task": 3,
            "firewall": 4,
            "regkey": 5,
            "regvalue": 6,
        }
        out.sort(key=lambda lo: ({SURE: 0, LIKELY: 1, DOUBT: 2}[lo.level], order.get(lo.kind, 9), lo.path.lower()))
        return out

    def _is_install(self, path: str) -> bool:
        p = self.t.program
        roots = [r for r in (*self.env.program_files, os.path.join(self.env.localappdata or "", "Programs")) if r]
        return any(norm(os.path.realpath(path)) == f for f in self.fl) and any(
            is_within(os.path.realpath(path), os.path.realpath(r)) for r in roots
        ) or bool(p and p.install_location and norm(path) == norm(p.install_location) and any(
            is_within(os.path.realpath(path), os.path.realpath(r)) for r in roots))  # fmt: skip

    def standard(self) -> None:
        t = self.t
        if t.program is not None:
            for lo in pr.find_leftovers(t.program, self.env, self.reg, self.others, self.cancel, self.ctx.self_dir,
                                        frozenset(self.ctx.extra_names)):  # fmt: skip
                conf = SURE if lo.exact else LIKELY
                if lo.kind == "folder":
                    if "папка издателя" in lo.why:
                        conf = DOUBT
                    self.fs_left(lo.path, self.cap(conf) if "InstallLocation" not in lo.why else conf, lo.why)
                else:
                    self.reg_left("HKCU", lo.path.split("\\", 1)[1], self.cap(conf), lo.why)
        for f in t.folders:
            if os.path.isdir(f):
                self.fs_left(f, SURE, "папка программы")
        for k in t.uninstall_keys:
            hive, _, rest = k.partition("\\")
            if self.reg.exists(hive, rest):
                self.reg_left(hive, rest, SURE, "запись программы в списке установленных (Uninstall)")
        if t.program is None:
            for base, label in pr.leftover_bases(self.env):
                for e in pr._listdir(base):
                    if self.name_hit(e.name):
                        self.fs_left(e.path, self.cap(SURE), f"{label}: имя совпадает")

    def other_profiles(self) -> None:
        home = norm(os.path.realpath(self.env.home)) if self.env.home else ""
        for prof in self.ctx.profiles:
            if norm(os.path.realpath(prof)) == home:
                continue
            for sub in (r"AppData\Local", r"AppData\Roaming", r"AppData\LocalLow", r"AppData\Local\Programs"):
                base = os.path.join(prof, *sub.split("\\"))
                for e in pr._listdir(base):
                    if self.name_hit(e.name):
                        self.fs_left(e.path, self.cap(SURE), f"профиль {os.path.basename(prof)}\\{sub}: имя совпадает")

    def temp_prefetch(self) -> None:
        for base in (self.env.temp, os.path.join(self.env.windir or "", "Temp") if self.env.windir else None):
            if not base or not os.path.isdir(base):
                continue
            try:
                entries = list(os.scandir(base))
            except OSError:
                continue
            for e in entries:
                if is_link_like(e):
                    continue
                stem = os.path.splitext(e.name)[0] if e.is_file(follow_symlinks=False) else e.name
                if self.name_hit(stem):
                    self.fs_left(e.path, SURE, "временные файлы программы (Temp)",
                                 "folder" if e.is_dir(follow_symlinks=False) else "file")  # fmt: skip
        pf = os.path.join(self.env.windir or "", "Prefetch")
        if not self.env.windir or not os.path.isdir(pf) or not self.t.exes:
            return
        try:
            names = os.listdir(pf)
        except OSError:
            return
        for n in names:
            m = re.fullmatch(r"(.+)-[0-9A-F]{8}\.pf", n, re.I)
            if not m:
                continue
            exe = m.group(1).lower()
            if exe in self.t.exes:
                conf = SURE if exe in self.exes_ok else DOUBT
                self.fs_left(os.path.join(pf, n), conf, f"Prefetch: след запуска {exe}", "file")

    def shortcut_dirs(self) -> list[tuple[str, int]]:
        env, out = self.env, []
        profs = self.ctx.profiles or ([env.home] if env.home else [])
        for prof in profs:
            out += [(os.path.join(prof, "Desktop"), 0), (os.path.join(prof, "OneDrive", "Desktop"), 0)]
            rm = os.path.join(prof, "AppData", "Roaming", "Microsoft")
            out += [(os.path.join(rm, "Windows", "Start Menu", "Programs"), 3),
                    (os.path.join(rm, "Internet Explorer", "Quick Launch", "User Pinned", "TaskBar"), 0)]  # fmt: skip
        if env.programdata:
            out.append((os.path.join(env.programdata, "Microsoft", "Windows", "Start Menu", "Programs"), 3))
        if env.home:
            out.append((os.path.join(os.path.dirname(env.home), "Public", "Desktop"), 0))
        return out

    def shortcuts(self) -> None:
        for base, depth in self.shortcut_dirs():
            stack = [(base, 0)]
            while stack:
                d, lv = stack.pop()
                try:
                    entries = list(os.scandir(d))
                except OSError:
                    continue
                for e in entries:
                    if is_link_like(e):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if lv < depth:
                            if self.name_hit(e.name) and lv >= 0 and _all_links_match(e.path, self):
                                self.fs_left(e.path, SURE, "папка ярлыков программы в меню Пуск")
                            else:
                                stack.append((e.path, lv + 1))
                        continue
                    if not e.name.lower().endswith(".lnk"):
                        continue
                    conf, why = self.link_match(e.path)
                    if conf:
                        self.fs_left(e.path, conf, why, "file")

    def link_match(self, path: str) -> tuple[str, str]:
        tgt = read_lnk(path)
        if tgt and self.path_in(tgt):
            return SURE, f"ярлык на файл программы ({tgt})"
        if tgt and ntpath.basename(tgt).lower() in self.exes_ok and not os.path.exists(tgt):
            return LIKELY, f"ярлык на удалённый {ntpath.basename(tgt)}"
        if self.name_hit(os.path.splitext(os.path.basename(path))[0]) and (not tgt or not os.path.exists(tgt)):
            return self.cap(LIKELY), "ярлык с именем программы"
        return "", ""

    def reg_names(self) -> None:
        bases = [("HKLM", "SOFTWARE"), ("HKLM", r"SOFTWARE\WOW6432Node"), ("HKCU", "Software")]
        for sid in self.reg.subkeys("HKU", ""):
            if not sid.lower().endswith("_classes") and sid.lower() != ".default":
                bases.append(("HKU", f"{sid}\\Software"))
        for hive, base in bases:
            for top in self.reg.subkeys(hive, base):
                c = compact(top)
                if c in pr.FORBIDDEN_REG or len(c) < 3:
                    continue
                if self.name_hit(top):
                    self.reg_left(hive, f"{base}\\{top}", self.cap(SURE), "раздел настроек с именем программы")
                    continue
                if c in self.t.pubs or pr.norm_publisher(top) in self.t.pubs:
                    subs = self.reg.subkeys(hive, f"{base}\\{top}")
                    hit = [s for s in subs if self.name_hit(s) or pr.norm_name(s) in self.t.names]
                    for s in hit:
                        self.reg_left(hive, f"{base}\\{top}\\{s}", self.cap(SURE), "раздел издатель\\программа")
                    if hit and len(hit) == len(subs) and not self.t.shared and not (self.t.pubs & self.other_pubs):
                        self.reg_left(hive, f"{base}\\{top}", DOUBT, f"раздел издателя «{top}» (других программ нет)")

    def reg_paths(self) -> None:
        for hive, sw in (("HKLM", "SOFTWARE"), ("HKCU", "Software"), ("HKLM", r"SOFTWARE\WOW6432Node")):
            base = f"{sw}\\{APP_PATHS}"
            for sub in self.reg.subkeys(hive, base):
                vals = self.reg.values(hive, f"{base}\\{sub}")
                default = str(vals.get("") or "").strip('"')
                if self.path_in(default) or self.path_in(vals.get("Path")):
                    self.reg_left(hive, f"{base}\\{sub}", SURE, f"App Paths: {sub} → папка программы")
                elif sub.lower() in self.exes_ok and default and not os.path.exists(pr.expand_vars(default)):
                    self.reg_left(hive, f"{base}\\{sub}", LIKELY, f"App Paths: {sub} → файла больше нет")
        for hive, key in RUN_KEYS:
            for name, data in self.reg.values(hive, key).items():
                if self.path_in(data):
                    self.reg_left(hive, key, SURE, f"автозагрузка: {name}", value=name)
                elif name and self.name_hit(name):
                    self.reg_left(hive, key, self.cap(LIKELY), f"автозагрузка с именем программы: {name}", value=name)
        for hive, key in PATH_NAMED:
            for name in self.reg.values(hive, key):
                if self.path_in(name):
                    self.reg_left(
                        hive, key, SURE, f"ссылка на файл программы ({key.rsplit(chr(92), 1)[-1]})", value=name
                    )

    def classes(self) -> None:
        progids: set[str] = set()
        clsids: set[str] = set()
        for hive, root in CLASSES:
            keys = self.reg.subkeys(hive, root)
            for k in keys:
                if self.late():
                    break
                if k.startswith(".") or k.lower() in (
                    "clsid",
                    "*",
                    "directory",
                    "folder",
                    "drive",
                    "interface",
                    "typelib",
                ):
                    continue
                cmd = self.reg.values(hive, f"{root}\\{k}\\shell\\open\\command").get("")
                if self.path_in(cmd):
                    progids.add(k.lower())
                    self.reg_left(hive, f"{root}\\{k}", SURE, f"тип файлов {k}: открывается программой")
                elif self.path_in(self.reg.values(hive, f"{root}\\{k}\\DefaultIcon").get("")):
                    progids.add(k.lower())
                    self.reg_left(hive, f"{root}\\{k}", LIKELY, f"тип файлов {k}: значок из папки программы")
            for g in self.reg.subkeys(hive, f"{root}\\CLSID"):
                if self.late():
                    break
                for srv in ("InprocServer32", "LocalServer32"):
                    if self.path_in(self.reg.values(hive, f"{root}\\CLSID\\{g}\\{srv}").get("")):
                        clsids.add(g.lower())
                        self.reg_left(hive, f"{root}\\CLSID\\{g}", SURE, f"COM-класс {g} из папки программы")
                        break
            for b in SHELL_BASES:
                hk = f"{root}\\{b}\\shellex\\ContextMenuHandlers"
                for h in self.reg.subkeys(hive, hk):
                    val = str(self.reg.values(hive, f"{hk}\\{h}").get("") or "").lower()
                    if val in clsids or h.lower() in clsids:
                        self.reg_left(hive, f"{hk}\\{h}", SURE, f"пункт контекстного меню ({b}): {h}")
                    elif self.name_hit(h):
                        self.reg_left(
                            hive, f"{hk}\\{h}", self.cap(LIKELY), f"пункт контекстного меню с именем программы: {h}"
                        )
                sk = f"{root}\\{b}\\shell"
                for verb in self.reg.subkeys(hive, sk):
                    if self.path_in(self.reg.values(hive, f"{sk}\\{verb}\\command").get("")):
                        self.reg_left(hive, f"{sk}\\{verb}", SURE, f"команда контекстного меню ({b}): {verb}")
            if progids:
                for k in keys:
                    if not k.startswith("."):
                        continue
                    for v in self.reg.values(hive, f"{root}\\{k}\\OpenWithProgids"):
                        if v.lower() in progids:
                            self.reg_left(
                                hive, f"{root}\\{k}\\OpenWithProgids", SURE, f"«Открыть с помощью» для {k}", value=v
                            )
                    if str(self.reg.values(hive, f"{root}\\{k}").get("") or "").lower() in progids:
                        self.reg_left(hive, f"{root}\\{k}", LIKELY, f"расширение {k} привязано к программе", value="")

    def services(self) -> None:
        import removal

        for name in self.reg.subkeys("HKLM", SERVICES):
            vals = self.reg.values("HKLM", f"{SERVICES}\\{name}")
            img = clean_image(str(vals.get("ImagePath") or ""), self.env.windir)
            dll = str(self.reg.values("HKLM", f"{SERVICES}\\{name}\\Parameters").get("ServiceDll") or "")
            typ = pr._int(vals.get("Type")) or 0
            disp = str(vals.get("DisplayName") or "")
            conf, why = "", ""
            if self.path_in(img) or self.path_in(dll):
                conf, why = SURE, f"служба {name}: файл в папке программы ({img or dll})"
            elif typ in (1, 2) and (self.name_hit(name) or self.name_hit(os.path.splitext(ntpath.basename(img))[0])):
                conf, why = self.cap(LIKELY), f"драйвер {name} с именем программы ({img})"
            elif self.name_hit(name) or (disp and not disp.startswith("@") and self.name_hit(disp)):
                conf, why = self.cap(LIKELY), f"служба с именем программы: {disp or name}"
            if not conf or removal.service_forbidden(name, self.reg):
                continue
            start = pr._int(vals.get("Start"))
            crit = "драйвер загружается вместе с Windows (Start=1)" if start == 1 and typ in (1, 2) else ""
            self.add(Leftover("service", name, conf == SURE, why, needs_admin=True, confidence=conf, target=name,
                              critical=crit))  # fmt: skip
            if typ in (1, 2) and img.lower().endswith(".sys") and os.path.isfile(img):
                self.fs_left(img, conf, f"файл драйвера службы {name}", "file")

    def tasks(self) -> None:
        if self.ctx.runner is None:
            return
        code, out = self.ctx.runner(pr.powershell_cmd(TASKS_PS), 120)
        if code != 0:
            return
        try:
            import json

            text = out[min([i for i in (out.find("["), out.find("{")) if i >= 0], default=0) :]
            data = json.loads(text) if text.strip() else []
        except ValueError:
            return
        for d in data if isinstance(data, list) else [data]:
            if not isinstance(d, dict):
                continue
            path = f"{d.get('Path') or chr(92)}{d.get('Name') or ''}"
            system = path.lower().startswith("\\microsoft\\")
            if self.path_in(d.get("Exec")):
                conf, why = SURE, f"задача запускает файл программы: {str(d.get('Exec'))[:120]}"
            elif any(n in compact(str(d.get("Name"))) for n in self.t.names if len(n) >= 5):
                conf, why = (DOUBT if system else self.cap(LIKELY)), "задача с именем программы"
            else:
                continue
            self.add(Leftover("task", path, conf == SURE, why, needs_admin=True, confidence=conf, target=path,
                              critical="системная задача Windows" if system else ""))  # fmt: skip

    def firewall(self) -> None:
        for rid, raw in self.reg.values("HKLM", FW).items():
            if not isinstance(raw, str):
                continue
            f = dict(x.split("=", 1) for x in raw.split("|") if "=" in x)
            app, name = f.get("App", ""), f.get("Name", "")
            if self.path_in(app):
                conf, why = SURE, f"правило брандмауэра для {app}"
            elif name and not name.startswith("@") and any(n in compact(name) for n in self.t.names if len(n) >= 5):
                conf, why = self.cap(LIKELY), f"правило брандмауэра «{name}»"
            else:
                continue
            self.add(Leftover("firewall", rid, conf == SURE, why, needs_admin=True, confidence=conf, target=rid,
                              critical="встроенное правило Windows" if name.startswith("@") else ""))  # fmt: skip

    def drives(self) -> None:
        if not self.t.names:
            return
        users = os.path.dirname(os.path.realpath(self.env.home)) if self.env.home else ""
        for drv in self.ctx.drives:
            stack = [(drv, 0)]
            while stack and not self.late():
                d, lv = stack.pop()
                pr.check_cancel(self.cancel)
                try:
                    entries = list(os.scandir(d))
                except OSError:
                    continue
                for e in entries:
                    if is_link_like(e) or not e.is_dir(follow_symlinks=False):
                        continue
                    if lv == 0 and e.name.lower() in SKIP_DRIVE_TOP:
                        continue
                    if self.name_hit(e.name):
                        self.fs_left(
                            e.path,
                            self.cap(LIKELY),
                            f"диск {drv[:2]}: папка с именем программы — проверьте, не ваши ли это файлы",
                        )
                    elif lv < 2:
                        stack.append((e.path, lv + 1))
        for prof in self.ctx.profiles or ([self.env.home] if self.env.home else []):
            for sub in ("Documents", r"Documents\My Games", "Saved Games"):
                for e in pr._listdir(os.path.join(prof, *sub.split("\\"))):
                    if self.name_hit(e.name):
                        self.fs_left(
                            e.path, LIKELY, f"{sub}: папка с именем программы (сохранения/документы)", data=True
                        )
        _ = users

    def full_registry(self) -> None:
        if not self.ctx.full_registry or not self.fl_low:
            return
        covered = [lo.path.lower() for lo in self.found.values() if lo.kind == "regkey"]
        n = 0
        for hive, root in (("HKCU", "Software"), ("HKLM", "SOFTWARE")):
            stack = [root]
            while stack and not self.late() and n < 200:
                k = stack.pop()
                rel = k.lower()[len(root) + 1 :]
                if any(rel == s or rel.startswith(s + "\\") for s in DEEP_SKIP):
                    continue
                full = f"{hive}\\{k}".lower()
                if any(full == c or full.startswith(c + "\\") for c in covered):
                    continue
                for name, data in self.reg.values(hive, k).items():
                    if self.path_in(data) or self.path_in(name):
                        self.reg_left(hive, k, LIKELY, "значение ссылается на папку программы", value=name)
                        n += 1
                stack.extend(f"{k}\\{s}" for s in self.reg.subkeys(hive, k))


def _all_links_match(folder: str, f: _Finder) -> bool:
    try:
        names = [e for e in os.scandir(folder) if e.is_file(follow_symlinks=False)]
    except OSError:
        return False
    return bool(names) and all(e.name.lower().endswith((".lnk", ".url", ".ini")) for e in names)


def _looks_like_data(path: str) -> bool:
    try:
        with os.scandir(path) as it:
            return any(e.name.lower() in DATA_NAMES for e in it)
    except OSError:
        return False


def clean_image(img: str, windir: str | None = None) -> str:
    """ImagePath службы → путь к файлу: убираем кавычки, аргументы, \\SystemRoot\\, \\??\\."""
    s = pr.expand_vars(img.strip())
    if not s:
        return ""
    if s.startswith('"'):
        s = s[1:].split('"', 1)[0]
    else:
        m = re.match(r"(.+?\.(exe|sys|dll))\b", s, re.I)
        s = m.group(1) if m else s.split(" ", 1)[0]
    s = re.sub(r"^\\\?\?\\", "", s)
    wd = windir or r"C:\Windows"
    if s.lower().startswith("\\systemroot\\"):
        s = ntpath.join(wd, s[12:])
    elif s.lower().startswith("system32\\"):
        s = ntpath.join(wd, s)
    return s


def read_lnk(path: str) -> str:
    """Путь, на который указывает ярлык .lnk (без COM): LinkInfo или RELATIVE_PATH. "" — не разобрать."""
    try:
        with open(path, "rb") as fh:
            b = fh.read(1 << 16)
    except OSError:
        return ""
    if len(b) < 0x4C or b[:4] != b"\x4c\x00\x00\x00":
        return ""
    flags = struct.unpack_from("<I", b, 0x14)[0]
    pos = 0x4C
    if flags & 0x1:  # HasLinkTargetIDList
        pos += 2 + struct.unpack_from("<H", b, pos)[0]
    if flags & 0x2 and pos + 0x1C <= len(b):  # HasLinkInfo
        size, hsize, li_flags = struct.unpack_from("<III", b, pos)
        if li_flags & 1:
            if hsize >= 0x24:
                off = struct.unpack_from("<I", b, pos + 0x1C)[0]
                end = b.find(b"\x00\x00", pos + off)
                while end >= 0 and (end - pos - off) % 2:
                    end = b.find(b"\x00\x00", end + 1)
                if end > 0:
                    return b[pos + off : end].decode("utf-16-le", "ignore")
            off = struct.unpack_from("<I", b, pos + 0x10)[0]
            end = b.find(b"\x00", pos + off)
            if end > 0:
                return b[pos + off : end].decode("mbcs" if os.name == "nt" else "latin-1", "ignore")
        pos += size
    # StringData: NAME, RELATIVE_PATH, WORKING_DIR, ARGUMENTS, ICON
    uni = bool(flags & 0x80)
    strs = {}
    for bit, nm in ((0x4, "name"), (0x8, "rel"), (0x10, "wd")):
        if flags & bit and pos + 2 <= len(b):
            n = struct.unpack_from("<H", b, pos)[0]
            pos += 2
            raw = b[pos : pos + (n * 2 if uni else n)]
            pos += n * 2 if uni else n
            strs[nm] = raw.decode("utf-16-le" if uni else "latin-1", "ignore")
    if strs.get("rel"):
        return os.path.normpath(os.path.join(os.path.dirname(path), strs["rel"]))
    return ""


def list_profiles(env) -> list[str]:
    if not env.home:
        return []
    users = os.path.dirname(os.path.realpath(env.home))
    out = []
    for e in pr._listdir(users):
        if e.name.lower() not in ("public", "default", "default user", "all users") and os.path.isdir(
            os.path.join(e.path, "AppData")
        ):
            out.append(e.path)
    return out or [env.home]


def deep_leftovers(t: Target, ctx: DeepContext, cancel=None, progress=None) -> list[Leftover]:
    return _Finder(t, ctx, cancel, progress).run()
