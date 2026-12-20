"""Скриншоты всех вкладок на демо-данных (для README). Только для разработки.

Запуск на Linux:  xvfb-run -s "-screen 0 1280x800x24" python tools/make_screenshots.py
Нужен Pillow. Создаёт демо-папки во временном каталоге; реальные файлы не трогает.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import history as hist  # noqa: E402
import startup as su  # noqa: E402
from cleaner_core import Env  # noqa: E402
from winapi import MemorySnapshot, NullPlatform, ProcessMem  # noqa: E402

OUT = Path(os.environ.get("PCC_SHOTS") or ROOT / "docs" / "screenshots")
OLD = time.time() - 5 * 86400
MB = 1024 * 1024


class DemoPlatform(NullPlatform):
    def is_admin(self):
        return False

    def running_processes(self):
        return {"msedge.exe", "explorer.exe"}

    def recycle_query(self):
        return (1_350 * MB, 37)

    def memory_info(self):
        total = 16 * 1024 * MB
        used = int(total * 0.88)
        avail = total - used
        standby = int(1.5 * 1024 * MB)
        return MemorySnapshot(
            total=total,
            avail=avail,
            used=used,
            load_pct=88,
            free=avail - standby,
            standby=standby,
            commit=int(18.4 * 1024 * MB),
            commit_limit=24 * 1024 * MB,
        )

    def list_processes_memory(self):
        return [
            ProcessMem(4120, "chrome.exe", 2200 * MB),
            ProcessMem(1880, "Telegram.exe", 680 * MB),
            ProcessMem(2500, "msedge.exe", 540 * MB),
            ProcessMem(900, "steam.exe", 410 * MB),
            ProcessMem(3100, "Discord.exe", 320 * MB),
            ProcessMem(1200, "explorer.exe", 180 * MB),
            ProcessMem(880, "dwm.exe", 95 * MB),
            ProcessMem(9001, "MsMpEng.exe", 210 * MB),
            ProcessMem(1000, "svchost.exe", 140 * MB),
            ProcessMem(4, "System", 8 * MB),
            ProcessMem(3000, "PCCleaner.exe", 45 * MB),
        ]

    def foreground_pid(self):
        return 1880


def mk(p: Path, size: int, mtime: float = OLD, fill: bytes | None = None) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as fh:
        if fill is not None:
            fh.write(fill)
        else:
            fh.truncate(size)  # разреженный файл: размер есть, места не занимает
    os.utime(p, (mtime, mtime))


def build_demo(base: Path) -> Env:
    home = base / "Users" / "danil"
    local, roaming = home / "AppData" / "Local", home / "AppData" / "Roaming"
    for i in range(120):
        mk(local / "Temp" / f"tmp{i:03}.tmp", (i % 17 + 1) * 900_000)
    mk(local / "Temp" / "Setup Log" / "install.log", 40 * MB)
    for i in range(30):
        mk(local / "Google" / "Chrome" / "User Data" / "Default" / "Cache" / "Cache_Data" / f"f_{i:06}", 9 * MB)
    mk(local / "Microsoft" / "Edge" / "User Data" / "Default" / "Cache" / "x", 300 * MB)
    mk(local / "D3DSCache" / "a" / "b.idx", 180 * MB)
    mk(local / "NVIDIA" / "DXCache" / "c.bin", 95 * MB)
    mk(local / "CrashDumps" / "game.exe.4120.dmp", 260 * MB)
    mk(local / "Microsoft" / "Windows" / "Explorer" / "thumbcache_256.db", 64 * MB)
    mk(roaming / "Telegram Desktop" / "tdata" / "user_data" / "cache" / "0" / "a", 410 * MB)
    mk(roaming / "Telegram Desktop" / "tdata" / "user_data" / "media_cache" / "0" / "b", 220 * MB)
    mk(roaming / "Telegram Desktop" / "tdata" / "key_datas", 1000)
    mk(roaming / "discord" / "Cache" / "Cache_Data" / "d", 150 * MB)
    steam = base / "Program Files (x86)" / "Steam"
    mk(steam / "htmlcache" / "Cache" / "h", 120 * MB)
    mk(steam / "logs" / "content_log.txt", 12 * MB, mtime=time.time() - 9 * 86400)
    mk(steam / "steamapps" / "shadercache" / "730" / "s.bin", 700 * MB)
    mk(steam / "steamapps" / "common" / "Counter-Strike 2" / "game.vpk", 32_000 * MB)
    mk(steam / "steamapps" / "common" / "Dota 2" / "pak01.vpk", 21_000 * MB)
    dl = home / "Downloads"
    mk(dl / "ChromeSetup.exe", 9 * MB, mtime=time.time() - 90 * 86400)
    mk(dl / "python-3.13.0-amd64.exe", 27 * MB, mtime=time.time() - 60 * 86400)
    mk(dl / "Win11_23H2_Russian_x64.iso", 6_200 * MB)
    mk(dl / "film.mkv", 2_300 * MB)
    same = b"PHOTO" * 300_000
    for name in ("IMG_2041.jpg", "IMG_2041 (1).jpg", "copy of IMG_2041.jpg"):
        mk(dl / name, 0, fill=same, mtime=time.time() - 200 * 86400 + len(name))
    pics = home / "Pictures"
    mk(pics / "Отпуск" / "IMG_2041.jpg", 0, fill=same, mtime=time.time() - 300 * 86400)
    vid = b"VIDEO" * 600_000
    mk(home / "Videos" / "clip.mp4", 0, fill=vid)
    mk(dl / "clip.mp4", 0, fill=vid, mtime=time.time() - 3600)
    mk(home / "OneDrive" / "Рабочий стол" / "Тест" / "dist" / "PCMonitor.exe", 18 * MB)
    (base / "Windows" / "Temp").mkdir(parents=True, exist_ok=True)
    (base / "ProgramData").mkdir(exist_ok=True)
    startup_dir = roaming.joinpath(*su.USER_STARTUP)
    startup_dir.mkdir(parents=True, exist_ok=True)
    (startup_dir / "Telegram.lnk").write_bytes(b"x")
    return Env(
        home=str(home),
        temp=str(local / "Temp"),
        windir=str(base / "Windows"),
        localappdata=str(local),
        appdata=str(roaming),
        programdata=str(base / "ProgramData"),
        log_dir=str(local / "PCCleaner"),
        downloads=str(dl),
        pictures=str(pics),
        videos=str(home / "Videos"),
        steam=str(steam),
        program_files=(str(base / "Program Files"), str(base / "Program Files (x86)")),
    )


def demo_registry() -> su.FakeRegistry:
    return su.FakeRegistry(
        {
            (su.HKCU, su.RUN): {
                "Discord": r'"C:\Users\danil\AppData\Local\Discord\Update.exe" --processStart Discord.exe',
                "Steam": r'"C:\Program Files (x86)\Steam\steam.exe" -silent',
                "OneDrive": r'"C:\Program Files\Microsoft OneDrive\OneDrive.exe" /background',
                "Happ": r'"C:\Program Files\Happ\Happ.exe" --minimized',
                "YandexBrowserAutoLaunch": r'"C:\Users\danil\AppData\Local\Yandex\YandexBrowser\browser.exe" --auto',
            },
            (su.HKLM, su.RUN): {
                "SecurityHealth": r"%windir%\system32\SecurityHealthSystray.exe",
                "RtkAudUService": r'"C:\Windows\System32\DriverStore\RtkAudUService64.exe" -background',
            },
            (su.HKLM, su.RUN_WOW): {"Adobe Updater": r"C:\Program Files (x86)\Adobe\ARM\AdobeARM.exe"},
            (su.HKCU, su.APPROVED + r"\Run"): {"Steam": bytes([3]) + bytes(11)},
        }
    )


TASK_XML = """<?xml version="1.0"?><Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
<Triggers><CalendarTrigger><StartBoundary>2026-12-06T12:00:00</StartBoundary><ScheduleByWeek><DaysOfWeek><Sunday/>
</DaysOfWeek></ScheduleByWeek></CalendarTrigger></Triggers><Settings><Enabled>true</Enabled></Settings>
<Actions><Exec><Command>"C:\\Apps\\PCCleaner\\PCCleaner.exe"</Command><Arguments>--auto</Arguments></Exec></Actions>
</Task>"""


def fill_history(env: Env) -> None:
    h = hist.History(hist.history_path(env.log_dir))
    now = datetime.now()
    import random

    rnd = random.Random(7)
    for d in range(70, -1, -1):
        if rnd.random() < 0.25 or d % 7 == 0:
            ts = (now - timedelta(days=d, hours=rnd.randint(0, 5))).timestamp()
            mode = "auto" if d % 7 == 0 else rnd.choice(["manual", "manual", "duplicates"])
            freed = rnd.randint(150, 2500) * MB
            h.record(
                mode,
                [
                    hist.Item("user_temp", freed // 2, rnd.randint(50, 900), rnd.randint(0, 6)),
                    hist.Item("browser_chrome", freed - freed // 2, rnd.randint(100, 2000), 0),
                ],
                ts=ts,
            )
    # отдельные записи по памяти: в графике диска не должны учитываться
    h.record(
        "memory",
        [hist.Item("working_sets", 1800 * MB, 24, 12)],
        note="Сжатие рабочих наборов",
        ts=(now - timedelta(days=2, hours=3)).timestamp(),
    )
    h.record(
        "memory",
        [hist.Item("standby_list", 0, 0, 0)],
        note="Кэш ожидания (standby)",
        ts=(now - timedelta(days=1, hours=1)).timestamp(),
    )


DEMO_PROGRAMS = [  # noqa: E501
    # (ключ, имя, издатель, версия, КБ, дата, вид, цвет значка)
    ("7-Zip", "7-Zip 24.08 (x64)", "Igor Pavlov", "24.08", 5_800, "20240812", "HKLM", (60, 110, 170)),
    ("Discord", "Discord", "Discord Inc.", "1.0.9270", 156_000, "20230305", "HKCU", (88, 101, 242)),
    ("Telegram Desktop_is1", "Telegram Desktop", "Telegram FZ-LLC", "5.8.3", 252_000, "20251129", "HKCU", (42, 171, 238)),  # noqa: E501
    ("Steam", "Steam", "Valve Corporation", "2.10.91.91", 0, "20210114", "HKLM", (27, 40, 56)),
    ("Google Chrome", "Google Chrome", "Google LLC", "131.0.6778.86", 812_000, "20220610", "HKLM", (234, 67, 53)),
    ("OBS Studio", "OBS Studio", "OBS Project", "30.2.3", 498_000, "20240116", "HKLM", (54, 57, 63)),
    ("VLC media player", "VLC media player", "VideoLAN", "3.0.21", 172_000, "20211002", "HKLM", (255, 136, 0)),
    ("Epic Games Launcher", "Epic Games Launcher", "Epic Games, Inc.", "1.3.128", 3_200_000, "20230721", "HKLM", (90, 90, 96)),  # noqa: E501
    ("WinRAR archiver", "WinRAR 7.01 (64-разрядная)", "win.rar GmbH", "7.01.0", 8_300, "20240620", "HKLM", (122, 52, 160)),  # noqa: E501
    ("Notepad++", "Notepad++ (64-bit x64)", "Notepad++ Team", "8.7.1", 15_000, "20241105", "HKLM", (128, 188, 64)),
    ("Spotify", "Spotify", "Spotify AB", "1.2.50", 389_000, "20250303", "HKCU", (30, 215, 96)),
    ("Roblox Player", "Roblox Player", "Roblox Corporation", "", 0, "20251112", "HKCU", (226, 35, 26)),
    ("{2E2D7B7E-0001}", "Microsoft Visual C++ 2015-2022 Redistributable (x64) - 14.40.33810", "Microsoft Corporation",
     "14.40.33810.0", 20_500, "20240901", "HKLM", (104, 33, 122)),
    ("Edge", "Microsoft Edge", "Microsoft Corporation", "131.0.2903.70", 2_900_000, "20251205", "HKLM", (14, 125, 200)),
    ("NVIDIA Display Driver", "NVIDIA Graphics Driver 566.14", "NVIDIA Corporation", "566.14", 1_400_000, "20241020",
     "HKLM", (118, 185, 0)),
    ("qBittorrent", "qBittorrent", "The qBittorrent project", "5.0.1", 112_000, "20200214", "HKLM", (44, 103, 189)),
]  # fmt: skip


def demo_programs():
    import programs as pr

    data = {
        ("HKLM", pr.UNINSTALL + "\\Hidden1"): {"DisplayName": "Intel(R) Wireless", "SystemComponent": 1},
        ("HKLM", pr.UNINSTALL + "\\KB1"): {"DisplayName": "Update for Windows (KB5044384)", "UninstallString": "x"},
    }
    for key, name, pub, ver, kb, date, hive, _c in DEMO_PROGRAMS:
        folder = key.split("_")[0]
        vals = {
            "DisplayName": name,
            "Publisher": pub,
            "DisplayVersion": ver,
            "UninstallString": f'"C:\\Program Files\\{folder}\\uninstall.exe"',
            "InstallDate": date,
            "InstallLocation": f"C:\\Program Files\\{folder}",
        }
        if kb:
            vals["EstimatedSize"] = kb
        if name == "OBS Studio":
            vals["QuietUninstallString"] = vals["UninstallString"] + " /S"
        data[(hive, pr.UNINSTALL + "\\" + key)] = vals
    return pr.FakeProgRegistry(data)


def demo_icons(page, size: int) -> None:
    """Значки-заглушки (на Linux настоящие иконки из exe не извлечь)."""
    from ui import raster

    for p in page.programs:
        color = next((c for _k, n, *_r, c in DEMO_PROGRAMS if n == p.name), (90, 90, 90))
        img = raster.Img(size, size)
        r = size * 0.22
        for y in range(size):
            for x in range(size):
                img.blend(x, y, color, raster._cov(raster._rr(x + 0.5, y + 0.5, 0.5, 0.5, size - 1, size - 1, r)))
                d = ((x + 0.5 - size / 2) ** 2 + (y + 0.5 - size / 2) ** 2) ** 0.5 - size * 0.2
                img.blend(x, y, (255, 255, 255), raster._cov(abs(d) - size * 0.06) * 0.95)
        page._icon_png[p.uid] = img.png()
    page._icons.clear()
    page.fill()


DEMO_APPX = """[
{"Name":"SpotifyAB.SpotifyMusic","PackageFullName":"SpotifyAB.SpotifyMusic_1.250.0.0_x64__zpdnekdrzrea0",
 "Publisher":"CN=Spotify AB","Version":"1.250.0.0","SignatureKind":"Store","Date":"2025-03-03"},
{"Name":"Microsoft.WindowsCalculator","PackageFullName":"Microsoft.WindowsCalculator_11.2410.0.0_x64__8wekyb3d8bbwe",
 "Publisher":"CN=Microsoft Corporation","Version":"11.2410.0.0","SignatureKind":"Store","Date":"2024-10-21"},
{"Name":"Microsoft.BingWeather","PackageFullName":"Microsoft.BingWeather_4.53.0.0_x64__8wekyb3d8bbwe",
 "Publisher":"CN=Microsoft Corporation","Version":"4.53.0.0","SignatureKind":"Store","Date":"2023-02-11"},
{"Name":"Microsoft.MicrosoftSolitaireCollection","PackageFullName":"Microsoft.MicrosoftSolitaireCollection_4.21.0.0_x64__8wekyb3d8bbwe",
 "Publisher":"CN=Microsoft Corporation","Version":"4.21.0.0","SignatureKind":"Store","Date":"2022-05-30"},
{"Name":"Microsoft.WindowsStore","PackageFullName":"Microsoft.WindowsStore_22410.1401.5.0_x64__8wekyb3d8bbwe",
 "Publisher":"CN=Microsoft Corporation","Version":"22410.1401.5.0","SignatureKind":"Store","Date":"2024-12-04"},
{"Name":"A025C540.Yandex.Music","PackageFullName":"A025C540.Yandex.Music_5.30.0.0_x64__vfvw9svesycw6",
 "Publisher":"CN=Yandex","Version":"5.30.0.0","SignatureKind":"Store","Date":"2025-10-21"},
{"Name":"Microsoft.ZuneVideo","PackageFullName":"Microsoft.ZuneVideo_10.22091.0.0_x64__8wekyb3d8bbwe",
 "Publisher":"CN=Microsoft Corporation","Version":"10.22091.0.0","SignatureKind":"Store","Date":"2021-10-24"},
{"Name":"Microsoft.YourPhone","PackageFullName":"Microsoft.YourPhone_1.24102.0.0_x64__8wekyb3d8bbwe",
 "Publisher":"CN=Microsoft Corporation","Version":"1.24102.0.0","SignatureKind":"Store","Date":"2025-12-02"}
]"""  # noqa: E501


def main() -> None:
    import sys

    from PIL import ImageGrab

    import programs as pr_mod
    import winapi
    from ui import dialogs, theme
    from ui.app import App
    from ui.page_advice import AdvicePage
    from ui.page_clean import CleanPage
    from ui.page_disk import DiskPage
    from ui.page_dups import DupPage
    from ui.page_history import HistoryPage
    from ui.page_memory import MemoryPage
    from ui.page_overview import OverviewPage
    from ui.page_programs import ProgramsPage
    from ui.page_schedule import SchedulePage
    from ui.page_startup import StartupPage

    mode = sys.argv[1] if len(sys.argv) > 1 else "dark"
    # PCC_SCALING=2.0 имитирует экран 150% (проверка масштабирования интерфейса)
    k = float(os.environ.get("PCC_SCALING", "0") or 0)
    if k:
        orig_init = theme.init

        def init(root):
            root.tk.call("tk", "scaling", k)
            orig_init(root)

        theme.init = init
    suffix = ("" if mode == "dark" else "-light") + ("-150" if os.environ.get("PCC_SCALING") else "")
    gb = 1024**3
    # демо-путь как у собранного exe на Windows (на Linux тут был бы путь к python)
    winapi.self_command = lambda gui=True: (r"C:\Apps\PCCleaner\PCCleaner.exe", [])
    base = Path(tempfile.mkdtemp(prefix="pcc-demo-"))
    env = build_demo(base)
    fill_history(env)
    app = App(
        env,
        DemoPlatform(),
        demo_registry(),
        schtasks_runner=lambda a: (0, TASK_XML),
        path_exists=lambda p: "Adobe" not in p,
        drives=lambda: [("C:\\", 476 * gb, 112 * gb), ("D:\\", 931 * gb, 640 * gb), ("E:\\", 238 * gb, 9 * gb)],
        theme_mode=mode,
        prog_registry=demo_programs(),
        prog_runner=lambda a, t: (1, "демо"),
        uninstall_executor=lambda *a: (0, None),
        driver_backend=__import__("drivers").demo_backend(delay=0.9),
    )
    zoom = k * 0.75 if k else 1.0
    app.geometry(f"{int(1280 * zoom)}x{int(860 * zoom)}+0+0")
    OUT.mkdir(parents=True, exist_ok=True)

    def pump(sec: float) -> None:
        end = time.time() + sec
        while time.time() < end:
            app.update()
            time.sleep(0.02)
        while app.busy:
            app.update()
            time.sleep(0.02)
        for _ in range(10):
            app.update()
            time.sleep(0.02)

    def grab(widget, name: str) -> None:
        x, y = widget.winfo_rootx(), widget.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + widget.winfo_width(), y + widget.winfo_height())).save(
            OUT / f"{name}{suffix}.png"
        )

    def shot(name: str) -> None:
        pump(0.4)
        grab(app, name)

    def dialog_shot(name: str, action) -> None:
        def take() -> None:
            dlgs = [w for w in app.winfo_children() if isinstance(w, (dialogs.Dialog, dialogs.Checklist))]
            if dlgs:
                dlgs[0].update()
                grab(dlgs[0], name)
                dlgs[0]._close(None)

        app.after(900, take)
        action()

    pump(0.6)
    shot("01-overview-empty")
    clean = app.tab(CleanPage)
    clean.scan()
    pump(0.5)
    app.notify_data("scan")
    shot("02-overview")
    app.select_tab(CleanPage)
    clean.tree.selection_set("app_telegram")
    shot("03-clean")
    app.select_tab(DupPage)
    dt = app.tab(DupPage)
    dt.min_var.set("0.5")
    dt.find()
    pump(0.3)
    dt._auto()
    shot("05-duplicates")
    app.select_tab(DiskPage)
    dk = app.tab(DiskPage)
    dk.target.set(str(base))
    dk.analyze()
    pump(0.3)
    users = next(c for c in dk.current.children if c.name == "Users")
    dk.current = next(c for c in users.children if c.name == "danil")
    dk.render()
    shot("06-disk")
    dk.current = dk.result.root
    dk.render()
    app.select_tab(MemoryPage)
    app.tab(MemoryPage).refresh()
    shot("07-memory")
    app.select_tab(ProgramsPage)
    pump(0.3)
    pg = app.tab(ProgramsPage)
    from ui.theme import S

    demo_icons(pg, S(20))
    orig_build = pr_mod.build_uninstall_command
    pr_mod.build_uninstall_command = lambda p, quiet=False, environ=None, exists=None: orig_build(
        p, quiet, environ, lambda _x: True
    )
    obs = next(i for i, p in enumerate(pg.shown) if p.name == "OBS Studio")
    pg.tree.selection_set(str(obs))
    pg.tree.see(str(obs))
    shot("16-programs")
    pg.cat.set("system")
    pg.fill()
    nv = next(i for i, p in enumerate(pg.shown) if p.name.startswith("NVIDIA"))
    pg.tree.selection_set(str(nv))
    pg.tree.see(str(nv))
    shot("16-programs-system")
    dialog_shot("17-programs-confirm", pg.uninstall)
    pg.cat.set("normal")
    pg.fill()
    obs_p = next(p for p in pg.programs if p.name == "OBS Studio")
    pg.pending = [obs_p]
    pg._show_pending()

    def leftovers() -> None:
        import deep

        L = pr_mod.Leftover
        S_, LK, DB = pr_mod.SURE, pr_mod.LIKELY, pr_mod.DOUBT
        los = [
            L(
                "folder",
                r"C:\Program Files\obs-studio",
                True,
                "папка установки программы (InstallLocation)",
                61 * 2**20,
                True,
                S_,
            ),
            L(
                "folder",
                r"C:\Users\danil\AppData\Roaming\obs-studio",
                True,
                "AppData\\Roaming: имя программы",
                38 * 2**20,
                confidence=S_,
                data=True,
            ),
            L("file", r"C:\Users\danil\Desktop\OBS Studio.lnk", True, "ярлык на файл программы", 2048, confidence=S_),
            L("regkey", r"HKCU\Software\OBS Studio", True, "раздел настроек с именем программы", confidence=S_),
            L(
                "regkey",
                r"HKLM\SOFTWARE\Classes\CLSID\{A3B1C2D4-OBS}",
                True,
                "COM-объект из папки программы (виртуальная камера)",
                0,
                True,
                S_,
            ),
            L("service", "OBSVirtualCam", True, "служба запускает файл из папки программы", 0, True, S_),
            L(
                "regvalue",
                r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
                True,
                "автозагрузка из папки программы",
                confidence=S_,
                value="OBS",
            ),
            L("firewall", "{7F1E-OBS}", True, "правило брандмауэра для exe программы", 0, True, S_),
            L(
                "folder",
                r"D:\Записи\obs-studio",
                False,
                "другой диск: имя совпадает",
                2_400 * 2**20,
                confidence=LK,
                data=True,
            ),
            L("task", "\\OBS Update", False, "задача с именем программы", 0, True, LK),
            L("folder", r"C:\ProgramData\obs-studio-hook", False, "похожее имя", 2 * 2**20, True, DB),
        ]
        t = deep.Target("OBS Studio", "OBS Project", program=obs_p)
        pg._leftovers_found(([(obs_p, t, los)], []), False)

    dialog_shot("18-programs-leftovers", leftovers)
    import discovery as dsc

    pg.kind.set("found")
    pg.found = [
        dsc.FoundApp(r"D:\Games\Hollow Knight", "portable", "Диск D:", [r"D:\Games\Hollow Knight\hollow_knight.exe"], 9 * 2**30 // 10, "Team Cherry", "Hollow Knight", "1.5.78"),
        dsc.FoundApp(r"D:\Soft\Rufus", "portable", "Диск D:", [r"D:\Soft\Rufus\rufus-4.6.exe"], 1_500_000, "Akeo Consulting", "Rufus", "4.6"),
        dsc.FoundApp(r"C:\Users\danil\Desktop\PCMonitor", "portable", "Рабочий стол", [r"C:\Users\danil\Desktop\PCMonitor\PCMonitor.exe"], 18 * 2**20, "", "", ""),
        dsc.FoundApp(r"C:\Program Files\OldVPN", "orphan", "Program Files", [r"C:\Program Files\OldVPN\vpn.exe"], 74 * 2**20, "OldVPN Ltd", "OldVPN Client", "2.3"),
        dsc.FoundApp(r"C:\Users\danil\AppData\Local\Yandex Music Old", "orphan", "AppData\\Local", [r"C:\x\ym.exe"], 312 * 2**20, "Яндекс", "Яндекс Музыка", "5.12"),
        dsc.FoundApp(r"C:\Users\danil\Downloads\CrystalDiskInfo.exe", "single", "Загрузки", [r"C:\Users\danil\Downloads\CrystalDiskInfo.exe"], 5_200_000, "Crystal Dew World", "CrystalDiskInfo", "9.4"),
        dsc.FoundApp(r"D:\Soft\Rufus Old", "portable", "Диск D:", [r"D:\Soft\Rufus Old\rufus-3.exe"], 1_200_000, "Akeo Consulting", "Rufus 3", "3.22"),
    ]  # fmt: skip
    pg.found_stats = {"папок просмотрено": 184_230, "portable": 4, "сирота": 2, "файл": 1}
    pg.winget_note = "winget знает 61 программу, из них 58 есть в списках; только у winget: Git, Python 3.12, PowerToys"
    pg.by_pub.set(True)
    pg.fill()
    pg.tree.selection_set("0")
    shot("19-programs-portable")
    pg.by_pub.set(False)
    pg.kind.set("store")
    import programs as pr

    pg.appx = pr.parse_appx_json(DEMO_APPX)
    pg.appx_error = ""
    pg.fill()
    pg.tree.selection_set("3")
    shot("19-programs-store")
    pg.kind.set("win32")
    pg.cat.set("normal")
    pg.fill()
    # --- «Драйверы»
    from ui.page_drivers import DriversPage

    app.select_tab(DriversPage)
    dpg = app.tab(DriversPage)
    shot("20-drivers-start")
    dpg.scan()
    end = time.time() + 1.25
    while time.time() < end:
        app.update()
        time.sleep(0.02)
    grab(app, "21-drivers-scanning")
    pump(0.3)
    dpg.view.set("outdated")
    dpg._show_view()
    shot("22-drivers-outdated")
    cards = list(dpg.cards.values())
    cards[0].show_state("ok", "Установлено", tone="ok")
    cards[1].show_state("install", "Устанавливается…")
    cards[2].show_state("download", "Скачивается через Windows Update…")
    cards[3].show_state("download", "Скачиваю с nvidia.com… 312.4 МБ из 740.8 МБ", 0.42)
    app.set_status("Создаю точку восстановления… Обновляю драйверы (4).")
    pump(0.2)
    grab(app, "23-drivers-installing")
    for c in cards:
        c.bar.stop()
    dpg.card_states.clear()
    dpg._render_result()
    dpg.view.set("problems")
    dpg._show_view()
    dpg.prob_tree.selection_set("0")
    dpg._prob_selected()
    shot("24-drivers-problems")
    __import__("drivers").add_backup(
        env.log_dir, r"D:\Backup\Драйверы 2026-12-01 21-40", 23, ts=time.time() - 6 * 86400
    )
    dpg._fill_backup()
    dpg.view.set("backup")
    dpg._show_view()
    shot("25-drivers-backup")
    dpg.view.set("current")
    dpg._show_view()
    dpg.cur_tree.selection_set("0")
    dpg._cur_selected()
    shot("26-drivers-current")
    app.select_tab(StartupPage)
    pump(0.3)
    st = app.tab(StartupPage)
    st.tree.selection_set("0")
    shot("08-startup")
    app.select_tab(SchedulePage)
    shot("09-schedule")
    app.select_tab(HistoryPage)
    shot("10-history")
    app.select_tab(AdvicePage)
    app.tab(AdvicePage).refresh()
    shot("11-advice")
    app.select_tab(CleanPage)
    pump(0.2)
    dialog_shot("12-dialog-confirm", clean.clean)
    body = "\n".join(
        [
            "Временные файлы пользователя: 960.1 МБ, элементов: 121",
            "    ℹ не тронуты свежие файлы (моложе часа — могут быть нужны работающим программам): 26, 1.7 МБ",
            "Кэш эскизов Проводника: 64.0 МБ, элементов: 1",
            "Кэш Google Chrome: 270.0 МБ, элементов: 30",
            "Кэш Telegram Desktop: 630.0 МБ, элементов: 14",
            "",
            "Почему пропущены файлы:",
            "    • файл занят другой программой — 2",
            "    • нет доступа (файл занят или защищён) — 1",
            "    Занятые файлы обычно освобождаются после закрытия программы или перезагрузки.",
            "",
            "Пропущено (подробно):",
            r"    C:\Users\danil\AppData\Local\Temp\chrome_installer.log",
            "        причина: файл занят другой программой",
        ]
    )

    def report() -> None:
        dialogs.Dialog(
            app,
            "Отчёт об очистке",
            body,
            [("Закрыть", True, "primary")],
            kind="ok",
            sub="Освобождено: 1.9 ГБ · пропущено: 3 · свежих не тронуто: 26",
            sub_tone="warn",
            mono=True,
            scroll=True,
            width=720,
        ).run()

    dialog_shot("14-dialog-report", report)
    app.select_tab(OverviewPage)
    shot("13-overview-after")

    def slow(cancel, progress):
        for i in range(0, 101, 4):
            progress(i, 100, f"Сканирую… {i}%")
            time.sleep(0.05)
            if cancel.is_set():
                break

    app.select_tab(CleanPage)
    app.run_task(slow, lambda _r: None, "Сканирую…")
    end = time.time() + 0.9
    while time.time() < end:
        app.update()
        time.sleep(0.02)
    grab(app, "15-progress")
    pump(0.1)

    if os.environ.get("PCC_TOGGLE"):
        app.set_theme("light" if mode == "dark" else "dark")
        suffix = "-toggled"
        for cls, name in (
            (OverviewPage, "a-overview"),
            (CleanPage, "b-clean"),
            (DiskPage, "c-disk"),
            (HistoryPage, "d-history"),
            (AdvicePage, "e-advice"),
            (MemoryPage, "f-memory"),
            (SchedulePage, "g-schedule"),
        ):
            app.select_tab(cls)
            shot(name)
    app.destroy()


if __name__ == "__main__":
    main()
