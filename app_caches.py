"""Кэши популярных программ: Telegram, Discord, Steam, Microsoft Store, старые установщики.

Правила те же, что и для системных категорий: только конкретные папки кэша,
программа должна быть закрыта. Данные входа (сессии, ключи, настройки) не входят
ни в один корень — их удалить невозможно.
"""

from __future__ import annotations

from categories import DAY, HOUR, Category, RootSpec

_CHROMIUM_CACHES = ("Cache", "Code Cache", "GPUCache")

# Telegram Desktop: tdata\user_data\cache и media_cache. Для нескольких аккаунтов — user_data#2 и т.д.
# НИКОГДА: tdata\key_datas, tdata\D877F783D5D3EF8C (сессия), settings*, папки *s с картами.
TELEGRAM_ROOTS = tuple(
    RootSpec("appdata", ("Telegram Desktop", "tdata", ud, cache), required_names=(cache.lower(),))
    for ud in ("user_data", "user_data#*")
    for cache in ("cache", "media_cache")
)

STEAM_ROOTS = (
    RootSpec("steam", ("htmlcache",)),
    RootSpec("localappdata", ("Steam", "htmlcache")),
    RootSpec("steam", ("logs",), min_age=DAY),
    RootSpec("steam", ("appcache", "httpcache")),
    RootSpec("steam", ("dumps",)),
)

APP_CATEGORIES: tuple[Category, ...] = (
    Category(
        "app_telegram",
        "Кэш Telegram Desktop",
        "Только tdata\\user_data\\cache и media_cache (картинки, видео, стикеры — скачаются снова). "
        "Ключи и сессия входа не затрагиваются, выходить из аккаунта не придётся.",
        roots=TELEGRAM_ROOTS,
        processes=("telegram.exe",),
        group="Программы",
    ),
    Category(
        "app_discord",
        "Кэш Discord",
        "Только Cache, Code Cache и GPUCache. Вход в аккаунт и настройки не затрагиваются.",
        roots=tuple(
            RootSpec("appdata", (app, c))
            for app in ("discord", "discordptb", "discordcanary")
            for c in _CHROMIUM_CACHES
        ),
        processes=("discord.exe", "discordptb.exe", "discordcanary.exe"),
        group="Программы",
    ),
    Category(
        "app_steam",
        "Кэш и журналы Steam",
        "htmlcache (встроенный браузер), logs старше суток, appcache\\httpcache, dumps. "
        "Игры и сохранения не затрагиваются.",
        roots=STEAM_ROOTS,
        processes=("steam.exe", "steamwebhelper.exe"),
        group="Программы",
    ),
    Category(
        "app_steam_shader",
        "Кэш шейдеров игр Steam",
        "steamapps\\shadercache. Steam пересоберёт его, первый запуск игр может быть дольше.",
        roots=(RootSpec("steam", ("steamapps", "shadercache")),),
        processes=("steam.exe", "steamwebhelper.exe"),
        default_checked=False,
        warning="После очистки первые запуски игр могут подтормаживать, пока кэш не соберётся заново.",
        group="Программы",
    ),
    Category(
        "app_store",
        "Кэш Microsoft Store",
        "LocalCache пакета Microsoft Store — то же, что безопасная часть wsreset. Покупки и вход не затрагиваются.",
        roots=(RootSpec("localappdata", ("Packages", "Microsoft.WindowsStore_8wekyb3d8bbwe", "LocalCache")),),
        processes=("winstore.app.exe",),
        min_age=HOUR,
        group="Программы",
    ),
    Category(
        "old_installers",
        "Старые установщики в Загрузках",
        "Файлы *.exe и *.msi прямо в папке «Загрузки», старше 30 дней. Удаляются ТОЛЬКО в Корзину — "
        "можно восстановить. Раскройте категорию и проверьте список.",
        roots=(
            RootSpec(
                "downloads",
                (),
                patterns=("*.exe", "*.msi"),
                recursive=False,
                required_names=("downloads", "загрузки"),
            ),
        ),
        min_age=30 * DAY,
        default_checked=False,
        recycle_only=True,
        warning="Проверьте список: вдруг среди установщиков есть нужный (драйвер, редкая программа).",
        group="Программы",
    ),
)
