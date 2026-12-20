"""Проверка на реальном Windows: ТОЛЬКО чтение и пробный прогон (dry-run).

Ничего не удаляет, не деинсталлирует, не пишет в реестр, автозагрузку и планировщик,
не пишет даже журнал очистки. Драйверы: только список, ПОИСК в Windows Update (без скачивания
и установки) и запрос версии у официального сервиса NVIDIA. Печатает, что программа нашла бы.

    py -3 tools\\check_windows.py                    (из папки программы)
    py -3 tools\\check_windows.py --only drivers,env (только выбранные разделы)
    py -3 tools\\check_windows.py --only s_full,s_found,s_deep [--deep "Telegram;NVIDIA"]  (2.5, dry-run)
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cleaner_core as core  # noqa: E402
import disk_analyzer  # noqa: E402
import programs as pr  # noqa: E402
import startup as su  # noqa: E402
import winapi  # noqa: E402
from cleaner_core import CATEGORIES  # noqa: E402
from fsutil import format_size, is_cloud_only, is_link_like  # noqa: E402

T0 = time.monotonic()


def h(title: str) -> None:
    print(f"\n=== {title} === (+{time.monotonic() - T0:.1f} c)", flush=True)


def timed_cancel(seconds: float) -> threading.Event:
    ev = threading.Event()
    t = threading.Timer(seconds, ev.set)
    t.daemon = True
    t.start()
    return ev


def section(fn):
    import functools

    @functools.wraps(fn)
    def run(*a):
        try:
            fn(*a)
        except Exception:
            print("!!! ОШИБКА в разделе", fn.__name__)
            traceback.print_exc(file=sys.stdout)

    return run


@section
def s_env(env, plat):
    h("Система")
    print(
        "Python",
        sys.version.split()[0],
        "| Windows" if winapi.IS_WINDOWS else "| НЕ Windows",
        "| admin:",
        plat.is_admin(),
    )
    for k in ("home", "temp", "localappdata", "appdata", "programdata", "windir", "steam", "program_files"):
        print(f"  {k}: {getattr(env, k)}")


@section
def s_junk(env, plat):
    h("Мусор: сканирование + пробная очистка (dry-run)")
    t = time.monotonic()
    res = core.scan_all(list(CATEGORIES), env, plat, cancel=timed_cancel(240))
    print(f"  скан за {time.monotonic() - t:.1f} c")
    total = 0
    sel = []
    for c in CATEGORIES:
        r = res.get(c.id)
        if r is None:
            continue
        size = r.total_size
        total += size if not r.blocked_reason else 0
        line = f"  {c.title:<42} {format_size(size):>10}  файлов {r.count:>6}"
        if r.young_count:
            line += f"  свежих не тронем: {r.young_count} ({format_size(r.young_size)})"
        if r.blocked_reason:
            line += f"  [ЗАБЛОКИРОВАНО: {r.blocked_reason}]"
        else:
            sel.append(c)
        print(line)
        for n in r.notes[:4]:
            print("      ℹ", n)
    print(f"  ИТОГО найдено: {format_size(total)}")
    t = time.monotonic()
    reps = core.clean_selected(sel, res, env, plat, dry_run=True, log_path="")
    freed = sum(r.freed for r in reps)
    skipped = [s for r in reps for s in r.skipped]
    print(
        f"  dry-run: можно освободить {format_size(freed)}, файлов {sum(r.deleted for r in reps)}, "
        f"пропущено {len(skipped)} (за {time.monotonic() - t:.1f} c)"
    )
    for reason, n in core.skip_summary(skipped)[:8]:
        print(f"      пропуск: {reason} — {n}")


@section
def s_programs(env, plat):
    h("Программы (реестр Uninstall)")
    reg = pr.default_registry()
    t = time.monotonic()
    progs, hidden = pr.list_programs(reg)
    print(f"  видимых: {len(progs)} (за {time.monotonic() - t:.2f} c); скрыто: {hidden}")
    t = time.monotonic()
    no_size = sum(1 for p in progs if p.size is None)
    pr.fill_folder_sizes(progs, budget=20)
    print(
        f"  без EstimatedSize: {no_size}; после подсчёта папок без размера: "
        f"{sum(1 for p in progs if p.size is None)} (за {time.monotonic() - t:.1f} c)"
    )
    errs = []
    kinds = {"msi": 0, "exe": 0}
    for p in progs:
        try:
            cmd = pr.build_uninstall_command(p)
            kinds["msi" if cmd.msi else "exe"] += 1
        except pr.UninstallError as e:
            errs.append((p, str(e)))
    print(f"  команды удаления: msi={kinds['msi']} exe={kinds['exe']}, не разобрано/запрещено: {len(errs)}")
    for p, e in errs:
        print(f"      ✗ {p.name}: {e}  [{p.uninstall[:90]}]")
    quiet = sum(1 for p in progs if p.has_quiet)
    print(
        f"  с тихим удалением: {quiet}; предупреждения (runtime): {sum(1 for p in progs if p.warn)}; "
        f"запрещены: {sum(1 for p in progs if p.block)}"
    )
    icons_ok = icons_try = 0
    t = time.monotonic()
    for p in progs[:60]:
        if p.display_icon:
            path, idx = pr.parse_icon_spec(p.display_icon)
            icons_try += 1
            if winapi.extract_icon_png(path, idx, 32):
                icons_ok += 1
    print(f"  иконки: {icons_ok}/{icons_try} извлечено (первые 60, {time.monotonic() - t:.1f} c)")
    print("  --- список (имя | издатель | версия | размер | дата | вид | флаги) ---")
    for p in progs:
        flags = ("БЛОК:" + p.block) if p.block else ("runtime" if p.warn else "")
        size = format_size(p.size) + ("*" if p.size_source == "folder" else "") if p.size else "—"
        print(
            f"  {p.name[:48]:<48} | {p.publisher[:24]:<24} | {p.version[:14]:<14} | {size:>9} | "
            f"{p.install_date or '—'} | {p.view} | {flags}"
        )
        try:
            c = pr.build_uninstall_command(p)
            print(f"      ↳ {'msi ' if c.msi else ''}{c.exe} {c.params}"[:150])
        except pr.UninstallError:
            print(f"      ↳ (не запускается) {p.uninstall}"[:150])
    big = pr.filter_programs(progs, flt="big")
    old = pr.filter_programs(progs, flt="old")
    print(f"  фильтр «большие» (≥1 ГБ): {len(big)}; «давно» (>1 года): {len(old)}")
    # остатки «как если бы удалили» для пары программ — только поиск
    picks = [p for p in progs if not p.block]  # все, кроме запрещённых — проверяем, что не предложим лишнего
    for p in picks:
        t = time.monotonic()
        others = [o for o in progs if o.uid != p.uid]
        los = pr.find_leftovers(p, env, reg, others, cancel=timed_cancel(60))
        print(f"  остатки для «{p.name}» (как если бы удалили; ничего не удаляется) за {time.monotonic() - t:.1f} c:")
        for lo in los:
            mark = ("[x]" if lo.checked_default else "[ ]") + (" admin" if lo.needs_admin else "")
            print(f"      {mark} {lo.kind:<6} {lo.path}  {format_size(lo.size) if lo.size else ''}  — {lo.why}")
        if not los:
            print("      (ничего)")


@section
def s_full(env, plat):
    h("2.5: ВСЕ программы (включая скрытые, системные, всех пользователей)")
    progs, stats = pr.list_all_programs(pr.default_registry(), timed_cancel(60), env.home)
    print("  записей всего:", len(progs), "| статистика:", stats)
    cats = {"обычные": 0, "системные/скрытые": 0, "с риском (красное предупреждение)": 0, "библиотеки (warn)": 0,
            "запрещены": 0, "других пользователей (HKU)": 0}  # fmt: skip
    hidden: dict[str, int] = {}
    for p in progs:
        cats["системные/скрытые" if p.is_system else "обычные"] += 1
        cats["с риском (красное предупреждение)"] += bool(p.risk)
        cats["библиотеки (warn)"] += bool(p.warn)
        cats["запрещены"] += bool(p.block)
        cats["других пользователей (HKU)"] += bool(p.user)
        if p.hidden:
            hidden[p.hidden] = hidden.get(p.hidden, 0) + 1
    for k, v in cats.items():
        print(f"  {k}: {v}")
    print("  скрытые по причине:", hidden)
    for p in [p for p in progs if p.block][:5]:
        print(f"    ЗАПРЕЩЕНО: {p.name}: {p.block}")
    for p in [p for p in progs if p.risk][:8]:
        print(f"    риск: {p.name}: {p.risk}")
    apps, err = pr.list_appx()
    print(f"  Магазин: {len(apps)} пакетов (ошибка: {err or 'нет'}); системных/фреймворков {sum(a.is_system for a in apps)}, "
          f"NonRemovable {sum(bool(a.block) for a in apps)}")  # fmt: skip
    prov, perr = pr.list_appx(provisioned=True)
    print(f"  provisioned (для новых пользователей): {len(prov)} ({perr or 'ok'})")


@section
def s_found(env, plat):
    import deep
    import discovery as dsc

    h("2.5: Portable и «сироты» на всех локальных дисках (только чтение)")
    progs, _s = pr.list_all_programs(pr.default_registry(), None, env.home)
    apps, _e = pr.list_appx()
    drives = winapi.local_drives()
    print("  локальные диски:", drives)
    t0 = time.monotonic()
    found, stats = dsc.scan_found(env, progs, apps, drives, deep.list_profiles(env), timed_cancel(240), None,
                                  winapi.exe_version_info, budget=200)  # fmt: skip
    print(f"  за {time.monotonic() - t0:.0f} c:", stats)
    for kind in ("portable", "orphan", "single", "system"):
        items = [f for f in found if f.kind == kind]
        print(f"  {dsc.KIND_RU[kind]}: {len(items)}")
        for f in sorted(items, key=lambda f: -f.size)[:8]:
            print(f"    {f.name} | {f.publisher or '—'} | {format_size(f.size)} | {f.root}")
    groups = dsc.group_by_publisher(found)
    print("  издателей:", len(groups), "| крупнейшие группы:",
          ", ".join(f"{k} ({len(v)})" for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:6]))  # fmt: skip
    rows, werr = dsc.winget_list(None)
    if rows:
        matched, unmatched = dsc.winget_compare(rows, progs, apps)
        print(f"  winget: {len(rows)} строк, совпало со списками {matched}, только у winget {len(unmatched)}:",
              ", ".join(r["name"] for r in unmatched[:10]))  # fmt: skip
    else:
        print("  winget:", werr)


DEEP_PICK = (("telegram", "discord", "steam", "7-zip", "obs studio", "notepad++", "vlc"),
             ("nvidia", "intel"), ("microsoft edge", "onedrive", "microsoft visual c++", "microsoft"))  # fmt: skip


@section
def s_deep(env, plat):
    import deep
    import discovery as dsc  # noqa: F401
    import removal as rm

    h("2.5: Остатки по всему ПК — DRY-RUN для 2–3 программ (ничего не удаляется)")
    reg = pr.default_registry()
    progs, _s = pr.list_all_programs(reg, None, env.home)
    want = sys.argv[sys.argv.index("--deep") + 1].lower().split(";") if "--deep" in sys.argv else None
    chosen = []
    if want:
        chosen = [p for w in want for p in progs[:] if w in p.name.lower()][:3]
    else:
        for group in DEEP_PICK:
            hit = next(
                (p for w in group for p in progs if w in p.name.lower() and not p.block and p not in chosen), None
            )
            if hit:
                chosen.append(hit)
    drives, profiles = winapi.local_drives(), deep.list_profiles(env)
    for p in chosen:
        others = [o for o in progs if o.uid != p.uid]
        t = deep.target_from_program(p, env, others)
        ctx = deep.DeepContext(env, reg, others, set(), drives, profiles, winapi.run_hidden)
        t0 = time.monotonic()
        los = deep.deep_leftovers(t, ctx, timed_cancel(150))
        lv = {k: sum(1 for lo in los if lo.level == k) for k in (pr.SURE, pr.LIKELY, pr.DOUBT)}
        checked = [lo for lo in los if lo.checked_default]
        print(f"\n  «{p.name}» ({p.publisher or '—'}; общий издатель: {t.shared}) — {len(los)} находок за "
              f"{time.monotonic() - t0:.0f} c: точно {lv[pr.SURE]}, вероятно {lv[pr.LIKELY]}, сомнительно {lv[pr.DOUBT]}; "
              f"отмечено по умолчанию {len(checked)}")  # fmt: skip
        for lo in sorted(los, key=lambda lo: (lo.level != pr.SURE, lo.level != pr.LIKELY))[:14]:
            mark = "[x]" if lo.checked_default else "[ ]"
            print(f"    {mark} {lo.level_ru:11} {rm.KIND_RU.get(lo.kind, lo.kind):10} {lo.path}"
                  + (f" → {lo.value}" if lo.value else "") + f"  ({lo.why}{', данные' if lo.data else ''})")  # fmt: skip
        bad = [
            lo
            for lo in checked
            if any(rm.forbidden_reason(a, env, pr.SELF_DIR, reg) for a in rm.actions_from_leftovers([lo]))
        ]
        print("    запрещённых среди отмеченных:", len(bad))
        if t.shared:
            print("    общий издатель → отмечены только находки с прямой ссылкой на папку программы:",
                  all("ссыл" in lo.why or "папк" in lo.why or "запись" in lo.why for lo in checked))  # fmt: skip


@section
def s_appx(env, plat):
    h("Приложения Microsoft Store")
    t = time.monotonic()
    apps, err = pr.list_appx()
    print(f"  {len(apps)} шт. за {time.monotonic() - t:.1f} c; ошибка: {err or 'нет'}")
    for a in apps:
        print(
            f"    {a.display_name[:34]:<34} {a.name[:44]:<44} {a.signature:<10} {a.install_date or '—'}"
            + (f"  БЛОК: {a.block}" if a.block else "")
        )


@section
def s_memory(env, plat):
    h("Память")
    m = plat.memory_info()
    print("  ", m)
    procs = plat.list_processes_memory()
    print(
        f"   процессов: {len(procs)}; топ-5:",
        ", ".join(f"{p.name} {p.working_set // 2**20} МБ" for p in sorted(procs, key=lambda p: -p.working_set)[:5]),
    )


@section
def s_disks(env, plat):
    h("Диски")
    for d in winapi.list_drives():
        try:
            u = shutil.disk_usage(d)
            print(f"  {d} всего {format_size(u.total)}, свободно {format_size(u.free)}")
        except OSError as e:
            print(f"  {d} недоступен: {e}")
    rq = plat.recycle_query()
    print("  Корзина:", f"{format_size(rq[0])}, {rq[1]} эл." if rq else "нет данных")
    t = time.monotonic()
    res = disk_analyzer.analyze(env.home, cancel=timed_cancel(45))
    print(
        f"  анализ {env.home}: {format_size(res.root.size)}, папок {res.dirs}, ссылок пропущено {res.links_skipped}, "
        f"облачных пропущено {res.cloud_skipped}, ошибок {res.errors}, отменён по таймеру: {res.cancelled} "
        f"({time.monotonic() - t:.1f} c)"
    )
    top = sorted(res.root.children, key=lambda n: -n.size)[:6]
    print("   крупнейшие:", ", ".join(f"{n.name} {format_size(n.size)}" for n in top))


@section
def s_startup(env, plat):
    h("Автозагрузка (только чтение)")
    entries = su.list_entries(env.appdata, env.programdata, su.default_registry())
    print(f"  записей: {len(entries)}, включено: {sum(1 for e in entries if e.enabled)}")
    for e in entries:
        print(
            f"    {'ВКЛ ' if e.enabled else 'выкл'} {e.display_name[:36]:<36} {e.source.id:<12} "
            f"{'' if e.target_exists else 'НЕТ ФАЙЛА '}{e.command[:70]}"
        )


@section
def s_onedrive(env, plat):
    h("Steam и OneDrive")
    print("  Steam:", env.steam, "| существует:", bool(env.steam and os.path.isdir(env.steam)))
    od = os.environ.get("ONEDRIVE") or os.environ.get("ONEDRIVECONSUMER")
    print("  OneDrive:", od)
    if not od or not os.path.isdir(od):
        return
    cloud = local = links = 0
    cloud_size = 0
    stack = [od]
    deadline = time.monotonic() + 30
    while stack and time.monotonic() < deadline:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if is_link_like(e):
                        links += 1
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                        continue
                    st = e.stat(follow_symlinks=False)
                    if is_cloud_only(st):
                        cloud += 1
                        cloud_size += st.st_size
                    else:
                        local += 1
                except OSError:
                    pass
    print(
        f"  файлов только в облаке (плейсхолдеры): {cloud} ({format_size(cloud_size)}, не скачиваются), "
        f"локальных: {local}, ссылок: {links}{' (обход прерван по таймеру)' if stack else ''}"
    )


@section
def s_drivers(env, plat):
    """Драйверы: список, проблемы, ПОИСК в Windows Update (без скачивания/установки), сверка с NVIDIA."""
    import collections

    import drivers as dr

    h("Драйверы: список и проблемные устройства")
    be = dr.SystemDriverBackend()
    t = time.monotonic()
    inv = be.inventory()
    print(f"  за {time.monotonic() - t:.1f} c; ошибка: {inv.error or 'нет'}")
    if inv.error:
        return
    drv = inv.drivers
    print(f"  драйверов (устройств): {len(drv)}; служебных скрыто: {inv.hidden}; защита системы: {inv.protection}")
    old = [d for d in drv if d.is_old()]
    unsigned = [d for d in drv if d.signed is False]
    inbox = [d for d in drv if d.is_inbox]
    print(
        f"  встроенных в Windows: {len(inbox)}; сторонних: {len(drv) - len(inbox)}; старше 3 лет (сторонние): {len(old)}; без подписи: {len(unsigned)}"
    )  # noqa: E501
    print("  по классам:", dict(collections.Counter(d.class_ru for d in drv).most_common(12)))
    print("  --- важные устройства (видео/звук/сеть/чипсет/контроллеры) ---")
    for d in drv:
        if d.importance >= 2:
            print(
                f"    [{dr.IMPORTANCE_RU[d.importance]}] {d.device} | {d.provider} | {d.version} | {d.date} | {d.inf} | {(d.hardware_ids or [''])[0]}"
            )  # noqa: E501
    for d in old[:15]:
        print(f"    старый: {d.device} | {d.provider} | {d.version} | {d.date}")
    for d in unsigned:
        print(f"    без подписи: {d.device} | {d.provider} | {d.version}")
    print(
        f"  проблемных устройств: {len(inv.problems)} (из них неисправных: {len([p for p in inv.problems if not p.is_info])})"
    )  # noqa: E501
    for p in inv.problems:
        print(f"    код {p.code}: {p.name} — {p.description} | {(p.hardware_ids or [''])[0]}")

    h("Драйверы: ПОИСК в Windows Update (только Search, без Download/Install)")
    t = time.monotonic()
    ups, err = be.wu_search(drv)
    print(f"  за {time.monotonic() - t:.1f} c; найдено: {len(ups)}; ошибка: {err or 'нет'}")
    for u in ups:
        print(
            f"    {u.title} | устройство: {u.device} | сейчас {u.cur_version} {u.cur_date} → {u.new_version} {u.new_date} | {format_size(u.size)} | {u.note}"
        )  # noqa: E501

    h("Драйверы: сверка с официальным сервисом NVIDIA (только запрос версии, без скачивания)")
    t = time.monotonic()
    nv, note, nerr = be.nvidia(drv)
    print(f"  за {time.monotonic() - t:.1f} c; Windows 11: {dr.is_win11()}; ошибка: {nerr or 'нет'}")
    print(f"  пояснение: {note or '—'}")
    for u in nv:
        print(f"    {u.device}: {u.cur_version} → {u.new_version} от {u.new_date} | {format_size(u.size)} | {u.url}")
        print(f"      {u.note}")
    merged = dr.merge_updates(ups, nv)
    print(f"  итого карточек «Устаревшие»: {len(merged)}")
    for vt in dr.vendor_tools(drv):
        print(f"  утилита производителя: {vt.title} → {vt.url} | устройства: {', '.join(vt.devices)}")

    h("Драйверы: проверка подписи файла (WinVerifyTrust + издатель), без запуска")
    ok, who = dr.verify_file(
        sys.executable, r"Python Software Foundation", winapi.verify_authenticode, winapi.run_hidden
    )  # noqa: E501
    print(f"  {sys.executable}: {'OK' if ok else 'НЕТ'} — {who}")
    me = os.path.abspath(__file__)
    print(f"  {os.path.basename(me)} (неподписанный файл): {winapi.verify_authenticode(me)}")


@section
def s_import(env, plat):
    h("Импорт интерфейса (без окна)")
    import importlib

    for m in ("ui.theme", "ui.kit", "ui.app", "ui.page_programs", "ui.page_drivers"):
        importlib.import_module(m)
    print("  ok: ui.* импортируется")


def main() -> None:
    env = core.Env.from_system()
    plat = core.CachedPlatform(winapi.default_platform())
    all_sections = (
        s_env,
        s_junk,
        s_programs,
        s_full,
        s_found,
        s_deep,
        s_appx,
        s_memory,
        s_disks,
        s_startup,
        s_onedrive,
        s_drivers,
        s_import,
    )
    only = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else None
    for fn in all_sections:
        name = fn.__wrapped__.__name__ if hasattr(fn, "__wrapped__") else ""
        if only and not any(o in (name or repr(fn)) for o in only):
            continue
        fn(env, plat)
    h("Готово")


if __name__ == "__main__":
    main()
