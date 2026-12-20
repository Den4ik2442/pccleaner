"""Обнаружение программ без записи в реестре: portable-папки на всех дисках и «сироты» (только чтение).

* portable — папки с exe вне стандартных мест (D:\\Games\\X, Загрузки, Рабочий стол…);
* сироты — папки в Program Files / ProgramData / AppData, о которых не знает ни одна запись Uninstall
  и ни одно приложение Магазина;
* компоненты Windows без записи (Windows Defender, Internet Explorer…) показываются отдельно и помечены;
* winget list — дополнительный источник (если winget есть): сверка с реестром и Магазином.
Скан идёт в фоне, с прогрессом, отменой и лимитом времени.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import ntpath
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import programs as pr
from fsutil import is_cloud_only, is_link_like, is_within, norm

SKIP_TOP = {"windows", "$recycle.bin", "system volume information", "recovery", "perflogs", "$winreagent", "boot",
            "efi", "$windows.~bt", "$windows.~ws", "config.msi", "msocache", "onedrivetemp", "$sysreset",
            "windows.old", "documents and settings"}  # fmt: skip
SKIP_ANY = {"winsxs", "node_modules", ".git", "__pycache__", "site-packages", "windowsapps", "$recycle.bin",
            ".venv", "venv", ".cache", "driverstore"}  # fmt: skip
SKIP_REL = {  # относительно «контейнера»
    "microsoft", "packages", "temp", "package cache", "common files", "crashdumps", "d3dscache", "pccleaner",
    "connecteddevicesplatform", "comms", "windowspowershell", "reference assemblies", "msbuild",
}  # fmt: skip
COLLECTION = {"games", "apps", "programs", "soft", "software", "portable", "tools", "utils", "utilities", "prog",
              "игры", "программы", "софт", "steamlibrary", "steamapps", "common", "epic games", "gog games",
              "downloads", "загрузки", "desktop", "documents", "my games", "xboxgames", "program files",
              "portableapps", "apps64", "bin"}  # fmt: skip
WIN_DIRS = {"windowsdefender", "windowsdefenderadvancedthreatprotection", "windowsmail", "windowsmediaplayer",
            "windowsnt", "windowsphotoviewer", "windowsportabledevices", "windowssidebar", "internetexplorer",
            "modifiablewindowsapps", "windowspowershell", "uninstallinformation", "microsoftupdatehealthtools",
            "windowssecurity", "microsoftnet", "msbuild", "referenceassemblies", "windowskits", "dotnet",
            "microsoft", "microsoftoffice", "commonfiles"}  # fmt: skip
UNINSTALLER_RE = re.compile(r"^(unins\d*|uninst(all)?\w*|au_|setup|install(er)?|update(r)?|crashreporter)\.exe$", re.I)
KIND_RU = {"portable": "portable", "orphan": "сирота", "single": "файл", "system": "компонент Windows"}


@dataclass
class FoundApp:
    root: str
    kind: str  # portable | orphan | single | system
    where: str
    exes: list[str] = field(default_factory=list)
    size: int = 0
    publisher: str = ""
    product: str = ""
    version: str = ""
    main_exe: str = ""
    modified: _dt.date | None = None

    @property
    def name(self) -> str:
        base = os.path.basename(self.root.rstrip("\\/"))
        if self.kind == "single":
            base = os.path.splitext(base)[0]
        prod = self.product.strip()
        return prod if prod and len(prod) <= 60 and compact_ok(prod) else base

    @property
    def kind_ru(self) -> str:
        return KIND_RU.get(self.kind, self.kind)

    @property
    def install_location(self) -> str:  # для кнопки «Папка»
        return self.root if self.kind != "single" else os.path.dirname(self.root)


def compact_ok(s: str) -> bool:
    return bool(pr.compact(s)) and not pr.compact(s).isdigit()


@dataclass
class Container:
    path: str
    label: str
    orphan: bool  # папка без записи здесь — «сирота»


def containers(env, profiles: list[str], drives: list[str]) -> list[Container]:
    out: list[Container] = []
    for pf in dict.fromkeys(env.program_files):
        out.append(Container(pf, "Program Files", True))
    if env.programdata:
        out.append(Container(env.programdata, "ProgramData", True))
    for prof in profiles or ([env.home] if env.home else []):
        u = os.path.basename(prof)
        for sub, label, orph in ((r"AppData\Local\Programs", "AppData\\Local\\Programs", True),
                                 (r"AppData\Local", "AppData\\Local", True), (r"AppData\Roaming", "AppData\\Roaming", True),
                                 (r"AppData\LocalLow", "AppData\\LocalLow", True), ("Desktop", "Рабочий стол", False),
                                 ("Downloads", "Загрузки", False), ("Documents", "Документы", False),
                                 (r"OneDrive\Desktop", "Рабочий стол (OneDrive)", False), ("", "профиль", False)):  # fmt: skip
            path = os.path.join(prof, *sub.split("\\")) if sub else prof
            out.append(Container(path, f"{label} ({u})" if len(profiles) > 1 else label, orph))
    if env.home:
        out.append(Container(os.path.dirname(env.home), "Users", False))
    for d in drives:
        out.append(Container(d, f"Диск {d[:2]}", False))
    seen, uniq = set(), []
    for c in out:
        k = norm(c.path)
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    uniq.sort(key=lambda c: -len(norm(c.path)))
    return uniq


def registered_locations(programs: list, appx: list, env) -> list[str]:
    out = []
    for p in programs:
        for c in (p.install_location, ntpath.dirname(pr.parse_icon_spec(p.display_icon)[0]) if p.display_icon else "",
                  _uninst_dir(p.uninstall)):  # fmt: skip
            if c and os.path.isabs(c) and not pr._too_broad(c):
                out.append(os.path.realpath(c))
    for a in appx or []:
        if getattr(a, "location", ""):
            out.append(os.path.realpath(a.location))
    return out


def _uninst_dir(cmd: str) -> str:
    try:
        exe, _ = pr.split_command(pr.expand_vars(cmd)) if cmd else ("", "")
    except pr.UninstallError:
        return ""
    exe = exe.strip('"')
    return ntpath.dirname(exe) if pr.is_abs(exe) and ntpath.basename(exe).lower() not in pr.KNOWN_SYSTEM_EXE else ""


def _root_for(path: str, conts: list[Container]) -> tuple[str, Container] | None:
    rp = path
    for c in conts:
        if is_within(rp, c.path):
            rel = os.path.relpath(rp, c.path)
            parts = [x for x in re.split(r"[\\/]+", rel) if x]
            if len(parts) == 1:
                return rp, c  # exe прямо в контейнере
            i = 0
            while i < len(parts) - 2 and parts[i].lower() in COLLECTION:
                i += 1
            return os.path.join(c.path, *parts[: i + 1]), c
    return None


def scan_found(
    env,
    programs: list,
    appx: list | None,
    drives: list[str],
    profiles: list[str],
    cancel=None,
    progress: Callable[[int, int, str], None] | None = None,
    version_info: Callable[[str], dict] | None = None,
    budget: float = 150.0,
    max_dirs: int = 600_000,
    self_dir: str = pr.SELF_DIR,
) -> tuple[list[FoundApp], dict[str, int]]:
    deadline = time.monotonic() + budget
    conts = containers(env, profiles, drives)
    reg_locs = registered_locations(programs, appx or [], env)
    wd = os.path.realpath(env.windir) if env.windir else ""
    stats = {"папок просмотрено": 0, "exe найдено": 0, "уже установлены": 0}
    exes_by_root: dict[str, tuple[Container, list[str]]] = {}
    skip_abs = {norm(os.path.realpath(p)) for p in (self_dir, env.log_dir) if p}
    for drv in drives:
        stack = [(drv, 0)]
        while stack:
            pr.check_cancel(cancel)
            if time.monotonic() > deadline or stats["папок просмотрено"] >= max_dirs:
                stats["остановлено по лимиту"] = 1
                break
            d, lv = stack.pop()
            stats["папок просмотрено"] += 1
            if progress and stats["папок просмотрено"] % 2000 == 0:
                progress(0, 0, f"Ищу программы: {drv[:2]} · просмотрено папок: {stats['папок просмотрено']}")
            try:
                it = os.scandir(d)
            except OSError:
                continue
            with it:
                for e in it:
                    try:
                        if is_link_like(e):
                            continue
                        low = e.name.lower()
                        if e.is_dir(follow_symlinks=False):
                            if lv == 0 and low in SKIP_TOP or low in SKIP_ANY or lv > 9:
                                continue
                            if norm(e.path) in skip_abs or (wd and norm(e.path) == norm(wd)):
                                continue
                            par = next((c for c in conts if norm(c.path) == norm(d)), None)
                            if par is not None and low in SKIP_REL:
                                continue
                            stack.append((e.path, lv + 1))
                        elif low.endswith(".exe"):
                            st = e.stat(follow_symlinks=False)
                            if is_cloud_only(st):
                                continue
                            stats["exe найдено"] += 1
                            hit = _root_for(e.path, conts)
                            if hit:
                                root, c = hit
                                exes_by_root.setdefault(root, (c, []))[1].append(e.path)
                    except OSError:
                        continue
    out: list[FoundApp] = []
    size_deadline = time.monotonic() + max(10.0, deadline - time.monotonic())
    for root, (c, exes) in exes_by_root.items():
        pr.check_cancel(cancel)
        rr = os.path.realpath(root)
        if any(norm(rr) == norm(loc) or is_within(loc, rr) or is_within(rr, loc) for loc in reg_locs):
            stats["уже установлены"] += 1
            continue
        single = os.path.isfile(root)
        kind = "single" if single else "orphan" if c.orphan else "portable"
        base = pr.compact(os.path.basename(root))
        if (
            kind == "orphan"
            and c.label.startswith(("Program Files", "ProgramData"))
            and (base in WIN_DIRS or base.startswith("windows"))
        ):
            kind = "system"
        fa = FoundApp(root, kind, c.label, sorted(exes)[:50])
        fa.main_exe = _main_exe(root, exes)
        if version_info and fa.main_exe:
            vi = version_info(fa.main_exe) or {}
            fa.publisher, fa.product = vi.get("CompanyName", ""), vi.get("ProductName") or vi.get("FileDescription", "")
            fa.version = vi.get("ProductVersion") or vi.get("FileVersion", "")
        if kind == "orphan" and pr.compact(fa.publisher).startswith("microsoft") and base.startswith("windows"):
            fa.kind = "system"
        with contextlib.suppress(OSError, ValueError):
            fa.modified = _dt.date.fromtimestamp(os.path.getmtime(fa.main_exe or root))
        if single:
            fa.size = os.path.getsize(root)
        elif time.monotonic() < size_deadline:
            fa.size = pr.folder_size(root, cancel, max_files=60_000, deadline=min(size_deadline, time.monotonic() + 3))
        out.append(fa)
    order = {"portable": 0, "orphan": 1, "single": 2, "system": 3}
    out.sort(key=lambda f: (order[f.kind], f.name.lower()))
    for f in out:
        stats[f.kind_ru] = stats.get(f.kind_ru, 0) + 1
    return out, stats


def _main_exe(root: str, exes: list[str]) -> str:
    if os.path.isfile(root):
        return root
    base = pr.compact(os.path.basename(root))
    good = [e for e in exes if not UNINSTALLER_RE.match(os.path.basename(e))] or exes
    for e in good:
        if pr.compact(os.path.splitext(os.path.basename(e))[0]) == base:
            return e

    def size(e: str) -> int:
        try:
            return os.path.getsize(e)
        except OSError:
            return 0

    shallow = min(e.count(os.sep) for e in good)
    return max((e for e in good if e.count(os.sep) <= shallow + 1), key=size, default="")


def group_by_publisher(items: list[FoundApp]) -> dict[str, list[FoundApp]]:
    out: dict[str, list[FoundApp]] = {}
    for f in items:
        out.setdefault(f.publisher.strip() or "Издатель неизвестен", []).append(f)
    return dict(sorted(out.items(), key=lambda kv: (kv[0] == "Издатель неизвестен", kv[0].lower())))


# --------------------------------------------------------------------------- #
# winget — дополнительный источник (необязательный)
# --------------------------------------------------------------------------- #
def parse_winget(text: str) -> list[dict[str, str]]:
    lines = [ln.rstrip("\r") for ln in text.splitlines()]
    hdr = next((i for i, ln in enumerate(lines) if re.match(r"^\s*-{10,}\s*$", ln)), -1)
    if hdr < 1:
        return []
    head = lines[hdr - 1]
    head = head[head.rfind("\r") + 1 :]
    cols = [(m.start(), m.group(0).strip()) for m in re.finditer(r"\S+", head)]
    if len(cols) < 3:
        return []
    out = []
    for ln in lines[hdr + 1 :]:
        if not ln.strip() or len(ln) < cols[1][0]:
            continue
        row = {}
        for i, (start, _name) in enumerate(cols):
            end = cols[i + 1][0] if i + 1 < len(cols) else None
            row[i] = ln[start:end].strip()
        out.append({"name": row.get(0, ""), "id": row.get(1, ""), "version": row.get(2, ""),
                    "source": row.get(len(cols) - 1, "") if len(cols) >= 5 else ""})  # fmt: skip
    return out


def winget_list(runner) -> tuple[list[dict[str, str]], str]:
    if runner is None:
        import sys

        if sys.platform != "win32":
            return [], "winget есть только в Windows"
        import winapi

        runner = winapi.run_hidden
    code, out = runner(["winget", "list", "--accept-source-agreements", "--disable-interactivity"], 90)
    rows = parse_winget(out)
    if code != 0 and not rows:
        return [], "winget недоступен" if code == -1 else f"winget вернул код {code}"
    return rows, ""


def winget_compare(rows: list[dict[str, str]], programs: list, appx: list | None) -> tuple[int, list[dict[str, str]]]:
    known = {pr.compact(p.name)[:20] for p in programs} | {pr.compact(a.display_name)[:20] for a in appx or []}
    known |= {pr.compact(a.name)[:20] for a in appx or []}
    unmatched = []
    for r in rows:
        n = pr.compact(r["name"].rstrip("…"))[:20]
        if n and not any(n.startswith(k[: len(n)]) or k.startswith(n) for k in known if k):
            unmatched.append(r)
    return len(rows) - len(unmatched), unmatched
