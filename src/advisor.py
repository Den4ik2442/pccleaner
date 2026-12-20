"""Локальный помощник: объяснения и советы по-русски на правилах и встроенной базе знаний.

Полностью офлайн. Модуль ничего не удаляет и ничего не отправляет: он только
читает результаты скана, анализа диска, больших файлов и автозагрузки.
``build_llm_summary`` готовит обезличенную сводку (без путей к личным файлам)
для необязательного вопроса локальной нейросети (см. ollama_client.py).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from fsutil import format_size

GB = 1024**3
MB = 1024**2


@dataclass
class Tip:
    level: str  # "good" | "info" | "warn"
    title: str
    text: str
    source: str = ""  # scan | large | disk | startup | memory | general


# --------------------------------------------------------------------------- #
# База знаний
# --------------------------------------------------------------------------- #
EXTENSIONS: dict[str, tuple[str, str]] = {
    ".iso": (
        "образ диска",
        "Образы ОС и игр обычно нужны один раз. Если система/игра уже установлена — можно удалить.",
    ),
    ".img": ("образ диска", "Проверьте, нужен ли он ещё (например, для записи флешки)."),
    ".vhd": ("виртуальный диск", "Диск виртуальной машины. Удаляйте, только если машина больше не нужна."),
    ".vhdx": ("виртуальный диск", "Диск виртуальной машины/WSL. Удаляйте только через саму программу."),
    ".vmdk": ("виртуальный диск", "Диск VMware/VirtualBox. Удаляйте только вместе с машиной."),
    ".zip": ("архив", "Часто архив уже распакован — тогда сам архив можно удалить."),
    ".rar": ("архив", "Часто архив уже распакован — тогда сам архив можно удалить."),
    ".7z": ("архив", "Часто архив уже распакован — тогда сам архив можно удалить."),
    ".exe": ("установщик/программа", "Если это установщик уже установленной программы — его можно удалить."),
    ".msi": ("установщик", "Установщик уже установленной программы обычно не нужен."),
    ".mkv": ("видео", "Фильмы и записи — личные файлы. Можно перенести на внешний диск."),
    ".mp4": ("видео", "Видео — личные файлы. Можно перенести на внешний диск или в облако."),
    ".avi": ("видео", "Видео — личные файлы. Можно перенести на внешний диск."),
    ".mov": ("видео", "Видео — личные файлы. Можно сжать или перенести."),
    ".torrent": ("торрент-файл", "Маленький файл; после скачивания не нужен."),
    ".dmp": ("дамп памяти", "Нужен только для разбора падений. Обычно можно удалить (категория «Отчёты об ошибках»)."),
    ".log": ("журнал", "Журналы растут со временем; старые обычно не нужны."),
    ".bak": ("резервная копия", "Старая резервная копия. Убедитесь, что есть более свежая."),
    ".tmp": ("временный файл", "Временный файл, скорее всего забытый программой."),
    ".pst": ("почтовый архив Outlook", "Почта! Не удаляйте без резервной копии."),
    ".psd": ("проект Photoshop", "Рабочий проект — личный файл."),
    ".wim": ("образ Windows", "Образ установки Windows. Нужен только для переустановки."),
    ".esd": ("образ Windows", "Образ установки Windows. Нужен только для переустановки."),
    ".pak": ("данные игры", "Файл игры. Удаляйте игру через Steam/лаунчер, а не вручную."),
    ".vpk": ("данные игры", "Файл игры Steam. Удаляйте игру через Steam."),
}

# (подстрока в имени папки, нижний регистр) → (метка, совет)
KNOWN_FOLDERS: list[tuple[str, str, str]] = [
    ("steamapps", "Игры Steam", "Удаляйте ненужные игры в Steam: Библиотека → Управление → Удалить."),
    ("steamlibrary", "Игры Steam", "Удаляйте ненужные игры в Steam: Библиотека → Управление → Удалить."),
    ("epic games", "Игры Epic Games", "Удаляйте игры через Epic Games Launcher."),
    ("riot games", "Игры Riot", "Удаляйте через Riot Client или «Приложения» Windows."),
    ("battle.net", "Battle.net", "Удаляйте игры через Battle.net."),
    ("ubisoft", "Игры Ubisoft", "Удаляйте игры через Ubisoft Connect."),
    ("ea games", "Игры EA", "Удаляйте игры через EA app."),
    (
        "telegram desktop",
        "Telegram",
        "Медиа Telegram можно чистить категорией «Кэш Telegram» или в настройках Telegram.",
    ),
    (
        "downloads",
        "Загрузки",
        "В «Загрузках» часто копятся установщики и архивы — посмотрите вкладку «Дубликаты» и категорию «Старые установщики».",
    ),
    ("загрузки", "Загрузки", "В «Загрузках» часто копятся установщики и архивы."),
    ("videos", "Видео", "Личные видео: можно перенести на внешний диск."),
    ("onedrive", "OneDrive", "Файлы OneDrive можно сделать «только в облаке»: ПКМ → «Освободить место»."),
    (
        "node_modules",
        "Зависимости Node.js",
        "Папки node_modules восстанавливаются командой npm install — старые проекты можно чистить.",
    ),
    ("pip", "Кэш pip", "Кэш pip можно очистить командой: pip cache purge."),
    ("npm-cache", "Кэш npm", "Кэш npm можно очистить командой: npm cache clean --force."),
    (".gradle", "Кэш Gradle", "Кэш сборки Android/Java, восстановится при следующей сборке."),
    (
        "windows.old",
        "Старая Windows",
        "Остатки прошлой версии Windows. Удаляйте через «Очистка диска» → «Очистить системные файлы».",
    ),
    ("hiberfil", "Гибернация", "Файл гибернации. Отключается командой powercfg /h off (от администратора)."),
    ("pagefile", "Файл подкачки", "Файл подкачки — не трогайте вручную."),
    ("$recycle.bin", "Корзина", "Корзина — очищается в категории «Корзина»."),
    ("system volume information", "Точки восстановления", "Настраивается в «Защите системы»; вручную не трогайте."),
    ("program files", "Программы", "Удаляйте программы через «Параметры → Приложения»."),
    ("appdata", "Данные программ", "Кэши программ чистятся во вкладке «Очистка»; остальное лучше не трогать вручную."),
]

# (регулярка по имени/команде, вердикт, пояснение). Вердикты: off — можно выключить, keep — лучше оставить, any — на ваше усмотрение
STARTUP_KB: list[tuple[str, str, str]] = [
    (r"securityhealth|windows defender|msmpeng", "keep", "Защитник Windows — оставьте включённым."),
    (
        r"realtek|rtkaud|rtkngui|rthdvcpl|nahimic|audio",
        "keep",
        "Звуковой драйвер/панель. Без него могут пропасть эффекты звука.",
    ),
    (
        r"nvidia|nvbackend|nvcplui|geforce",
        "any",
        "Компонент NVIDIA. Драйвер работает и без автозапуска панели; GeForce Experience можно выключить.",
    ),
    (r"amd|radeon|cnext", "any", "Компонент AMD Radeon. Драйвер работает и без автозапуска панели."),
    (r"synaptics|elan|touchpad", "keep", "Тачпад — оставьте, иначе жесты могут не работать."),
    (
        r"onedrive",
        "any",
        "OneDrive. Если не пользуетесь синхронизацией — выключите. Рабочий стол у вас в OneDrive — тогда лучше оставить.",
    ),
    (r"discord", "off", "Discord запустится, когда откроете его сам. Выключение ускорит загрузку."),
    (r"steam", "off", "Steam можно открывать вручную — загрузка станет быстрее."),
    (r"epicgames|epic games", "off", "Epic Games Launcher — можно выключить."),
    (r"telegram", "any", "Telegram. Если хотите сразу получать сообщения — оставьте."),
    (r"spotify", "off", "Spotify — можно выключить, откроете когда нужно."),
    (r"skype", "off", "Skype — можно выключить."),
    (r"teams", "off", "Microsoft Teams — можно выключить, если не нужен для работы/учёбы."),
    (r"zoom", "off", "Zoom — можно выключить."),
    (r"yandex|яндекс", "off", "Компонент Яндекса (браузер/обновлятор/Алиса) — обычно можно выключить."),
    (r"opera|browser_assistant", "off", "Помощник Opera — можно выключить."),
    (
        r"googleupdate|google update|edgeupdate|microsoftedgeautolaunch",
        "off",
        "Обновлятор/автозапуск браузера. Браузер обновится и без него при запуске.",
    ),
    (r"adobe|acrobat|creative cloud|ccxprocess", "off", "Компоненты Adobe — можно выключить."),
    (r"jusched|java update", "off", "Обновление Java — можно выключить."),
    (
        r"utorrent|bittorrent|qbittorrent",
        "off",
        "Торрент-клиент — выключите, если не нужна раздача сразу после включения.",
    ),
    (
        r"ccleaner|avast|avg|driverpack|iobit|advanced systemcare|mail\.ru|amigo",
        "off",
        "Сомнительная/рекламная утилита — лучше выключить и подумать об удалении.",
    ),
    (
        r"logitech|lghub|razer|steelseries|corsair|icue",
        "any",
        "ПО для мыши/клавиатуры. Нужно для подсветки и макросов.",
    ),
    (
        r"happ|v2ray|nekoray|hiddify|amnezia|wireguard|outline",
        "any",
        "VPN-клиент. Оставьте, если VPN нужен сразу после включения.",
    ),
    (r"pc ?cleaner|pccleaner", "keep", "Это наш PC Cleaner."),
]

VERDICT_RU = {
    "off": "можно выключить",
    "keep": "лучше оставить",
    "any": "на ваше усмотрение",
    "unknown": "неизвестная программа",
}


def classify_extension(name: str) -> tuple[str, str] | None:
    return EXTENSIONS.get(os.path.splitext(name)[1].lower())


def classify_folder(name: str) -> tuple[str, str] | None:
    n = name.lower()
    for key, label, advice in KNOWN_FOLDERS:
        if key in n:
            return label, advice
    return None


def classify_startup(name: str, command: str = "") -> tuple[str, str]:
    text = f"{name} {command}".lower()
    for pattern, verdict, expl in STARTUP_KB:
        if re.search(pattern, text):
            return verdict, expl
    return "unknown", "Нет в базе знаний. Поищите имя файла в интернете, прежде чем выключать."


# --------------------------------------------------------------------------- #
# Советы
# --------------------------------------------------------------------------- #
def tips_for_scan(results: dict, titles: dict[str, str]) -> list[Tip]:
    tips: list[Tip] = []
    if not results:
        return tips
    total = sum(r.total_size for r in results.values())
    blocked = [cid for cid, r in results.items() if r.blocked_reason]
    big = sorted(results.items(), key=lambda kv: kv[1].total_size, reverse=True)[:3]
    if total < 200 * MB:
        tips.append(Tip("good", "Мусора мало", f"Найдено всего {format_size(total)} — система чистая.", "scan"))
    else:
        top = ", ".join(f"{titles.get(c, c)} ({format_size(r.total_size)})" for c, r in big if r.total_size)
        tips.append(Tip("info", f"Можно освободить около {format_size(total)}", f"Больше всего: {top}.", "scan"))
    for cid, r in results.items():
        if cid.startswith("browser_") and r.total_size > 1 * GB:
            tips.append(
                Tip(
                    "info",
                    f"{titles.get(cid, cid)}: {format_size(r.total_size)}",
                    "Большой кэш браузера — это нормально, он ускоряет сайты. Чистить раз в месяц достаточно.",
                    "scan",
                )
            )
        if cid == "wu_download" and r.total_size > 2 * GB:
            tips.append(
                Tip(
                    "warn",
                    "Большой кэш обновлений Windows",
                    "Чистите его, только когда обновления уже установлены и перезагрузка выполнена.",
                    "scan",
                )
            )
        if cid == "recycle" and r.total_size > 1 * GB:
            tips.append(
                Tip(
                    "info",
                    f"В корзине {format_size(r.total_size)}",
                    "Загляните в корзину и очистите её, если там ничего нужного.",
                    "scan",
                )
            )
        if cid == "shader_cache" and r.total_size:
            tips.append(
                Tip(
                    "info",
                    "Кэш шейдеров",
                    "Помогает играм грузиться быстрее. Чистите, если игры стали глючить после обновления драйвера.",
                    "scan",
                )
            )
    if blocked:
        names = ", ".join(titles.get(c, c) for c in blocked[:5])
        tips.append(
            Tip(
                "warn",
                "Часть категорий пропущена",
                f"{names}: закройте программы или перезапустите от администратора.",
                "scan",
            )
        )
    return tips


def tips_for_large(files: list) -> list[Tip]:
    if not files:
        return []
    by_kind: dict[str, list] = {}
    for f in files:
        info = classify_extension(f.path)
        by_kind.setdefault(info[0] if info else "прочее", []).append(f)
    tips = []
    for kind, items in sorted(by_kind.items(), key=lambda kv: -sum(x.size for x in kv[1])):
        size = sum(x.size for x in items)
        advice = classify_extension(items[0].path)
        text = advice[1] if advice else "Посмотрите, нужны ли эти файлы."
        tips.append(Tip("info", f"Большие файлы — {kind}: {len(items)} шт., {format_size(size)}", text, "large"))
    return tips[:6]


def tips_for_disk(node, total: int | None = None, free: int | None = None) -> list[Tip]:
    tips: list[Tip] = []
    if total and free is not None:
        pct = 100 * free / total if total else 0
        if pct < 10:
            tips.append(
                Tip(
                    "warn",
                    f"Мало места: свободно {pct:.0f}%",
                    "Windows работает медленнее, когда свободно меньше 10–15%. Начните с самых больших папок.",
                    "disk",
                )
            )
        else:
            tips.append(Tip("good", f"Свободно {format_size(free)} ({pct:.0f}%)", "Места достаточно.", "disk"))
    if node is None:
        return tips
    for child in node.sorted_children()[:8]:
        info = classify_folder(child.name)
        if info and child.size > 1 * GB:
            tips.append(Tip("info", f"{info[0]}: {format_size(child.size)}", info[1], "disk"))
    return tips


def tips_for_startup(entries: list) -> list[Tip]:
    if not entries:
        return []
    enabled = [e for e in entries if e.enabled]
    off = []
    missing = []
    for e in enabled:
        verdict, _ = classify_startup(e.display_name, e.command)
        if verdict == "off":
            off.append(e.display_name)
        if not e.target_exists:
            missing.append(e.display_name)
    tips = [
        Tip(
            "info",
            f"В автозагрузке включено: {len(enabled)} из {len(entries)}",
            "Чем меньше программ стартует вместе с Windows, тем быстрее загрузка.",
            "startup",
        )
    ]
    if off:
        tips.append(
            Tip(
                "good",
                "Можно выключить без вреда",
                ", ".join(off[:10]) + ". Это обратимо: включить можно в любой момент здесь или в Диспетчере задач.",
                "startup",
            )
        )
    if missing:
        tips.append(
            Tip(
                "warn",
                "Запись есть, а файла нет",
                ", ".join(missing[:10]) + " — программа, видимо, удалена. Такую запись можно спокойно выключить.",
                "startup",
            )
        )
    return tips


def tips_for_memory(snapshot, top_processes: list | None = None) -> list[Tip]:
    """Совет по ОЗУ. При высокой загрузке — закрыть программы / автозагрузку, а не «чистить» память."""
    if snapshot is None:
        return []
    total = getattr(snapshot, "total", 0) or 0
    used = getattr(snapshot, "used", 0) or 0
    load = getattr(snapshot, "load_pct", None)
    if load is None and total:
        load = int(100 * used / total)
    load = int(load or 0)
    names = []
    for p in (top_processes or [])[:5]:
        name = getattr(p, "name", "") or ""
        if name:
            names.append(name)
    top_txt = (", ".join(names) + ". ") if names else ""
    if load > 85:
        return [
            Tip(
                "warn",
                f"Память загружена на {load}%",
                (f"Больше всего занимают: {top_txt}" if top_txt else "")
                + "Закройте лишние программы или уберите их из автозагрузки. "
                "Принудительная «очистка» ОЗУ почти не помогает: Windows сама использует "
                "свободную память под кэш, а через минуту всё вернётся.",
                "memory",
            )
        ]
    return [
        Tip(
            "good",
            f"Память: занято {load}%",
            "Запас есть. Не стоит очищать кэш «на всякий случай» — Windows использует "
            "свободную память, чтобы программы открывались быстрее.",
            "memory",
        )
    ]


# --------------------------------------------------------------------------- #
# Обезличенная сводка для локальной нейросети
# --------------------------------------------------------------------------- #
def build_llm_summary(
    scan: dict | None,
    titles: dict[str, str],
    large: list | None = None,
    startup: list | None = None,
    disk_total: int | None = None,
    disk_free: int | None = None,
    disk_node=None,
    memory_snapshot=None,
    memory_top: list | None = None,
) -> str:
    """Без путей и имён личных файлов: только категории, размеры, типы файлов и имена программ автозагрузки."""
    lines = ["Сводка состояния компьютера (Windows):"]
    if disk_total and disk_free is not None:
        lines.append(f"- Системный диск: всего {format_size(disk_total)}, свободно {format_size(disk_free)}.")
    if scan:
        lines.append("- Найденный мусор по категориям:")
        for cid, r in sorted(scan.items(), key=lambda kv: -kv[1].total_size):
            if r.total_size or r.blocked_reason:
                extra = " (пропущено: программа запущена или нужен админ)" if r.blocked_reason else ""
                lines.append(f"  * {titles.get(cid, cid)}: {format_size(r.total_size)}{extra}")
    if large:
        kinds: dict[str, int] = {}
        for f in large:
            info = classify_extension(f.path)
            k = info[0] if info else "прочее"
            kinds[k] = kinds.get(k, 0) + f.size
        lines.append(
            "- Большие файлы (>500 МБ) по типам: "
            + ", ".join(f"{k} {format_size(v)}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1]))
        )
    if disk_node is not None:
        known = []
        for child in disk_node.sorted_children()[:10]:
            info = classify_folder(child.name)
            if info:
                known.append(f"{info[0]} {format_size(child.size)}")
        if known:
            lines.append("- Крупные известные папки: " + ", ".join(known))
    if startup:
        on = [e.display_name for e in startup if e.enabled]
        lines.append("- Программы в автозагрузке (включены): " + (", ".join(on[:25]) or "нет"))
    if memory_snapshot is not None:
        load = getattr(memory_snapshot, "load_pct", 0) or 0
        total = getattr(memory_snapshot, "total", 0) or 0
        used = getattr(memory_snapshot, "used", 0) or 0
        avail = getattr(memory_snapshot, "avail", 0) or 0
        lines.append(
            f"- Оперативная память: загрузка {int(load)}%, всего {format_size(total)}, "
            f"занято {format_size(used)}, доступно {format_size(avail)}."
        )
        names = [getattr(p, "name", "") for p in (memory_top or [])[:8] if getattr(p, "name", "")]
        if names:
            lines.append("- Топ процессов по памяти: " + ", ".join(names) + ".")
        if load > 85:
            lines.append(
                "- Памяти мало: советуй закрыть тяжёлые программы или убрать их из автозагрузки, а не «чистить» ОЗУ."
            )
    lines.append(
        "Дай 3–6 коротких практических советов по-русски, что почистить или выключить. "
        "Не советуй сторонние чистильщики и не трогай системные файлы."
    )
    return _scrub("\n".join(lines))


_PATH_RE = re.compile(r"([A-Za-z]:\\[^\s,]*|\\\\[^\s,]+|/(?:home|Users|tmp)/[^\s,]*)")


def _scrub(text: str) -> str:
    """Страховка: вырезать всё, что похоже на путь."""
    return _PATH_RE.sub("[путь скрыт]", text)
