"""Службы Windows: список, вердикт «нужен / лишний / неизвестный» и обратимое действие.

Отключаются только службы из короткого списка заведомо лишних сторонних (обновляторы, телеметрия).
Их не удаляют: меняется тип запуска на «вручную», и это можно вернуть.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass

import winapi

NEEDED, EXTRA, UNKNOWN = "needed", "extra", "unknown"
VERDICT_RU = {NEEDED: "нужен", EXTRA: "лишний", UNKNOWN: "неизвестный"}

# (шаблон имени службы, объяснение)
EXTRA_RULES: tuple[tuple[str, str], ...] = (
    (r"^(gupdate|gupdatem)$|^googleupdater", "Обновление Google в фоне. Chrome обновится и при запуске."),
    (r"^mozillamaintenance$", "Тихое обновление Firefox. Без службы браузер спросит разрешение сам."),
    (r"^adobearmservice$|^adobeupdateservice$", "Фоновое обновление программ Adobe."),
    (r"^(agsservice|agmservice)$", "Проверка подлинности Adobe в фоне."),
    (r"^yandexbrowserservice$|^yandex.*update", "Фоновое обновление программ Яндекса."),
    (r"^brave(update|updatem)?$|^braveelevationservice$", "Фоновое обновление Brave."),
    (r"^nvtelemetrycontainer$", "Телеметрия NVIDIA: отправляет статистику, на работу видеокарты не влияет."),
    (r"^esrv_svc|^systemusagereportsvc|^userenergyreport", "Сбор статистики использования Intel."),
    (r"^ccleanerperformanceoptimizer", "Фоновый «ускоритель» CCleaner."),
)
SECURITY_RE = re.compile(r"defender|antivirus|антивирус|kaspersky|касперск|dr\.?web|eset|avast|avg\b|firewall", re.I)
DRIVER_RE = re.compile(r"nvidia|amd |radeon|intel|realtek|audio|dolby|synaptics|touchpad|bluetooth|wlan|wifi", re.I)

PS_LIST = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_Service | "
    "Select-Object Name,DisplayName,State,StartMode,PathName | ConvertTo-Json -Compress"
)
START_RU = {"auto": "авто", "manual": "вручную", "disabled": "отключена"}
SAFE_NAME = re.compile(r"^[A-Za-z0-9_.\- ${}]{1,128}$")


@dataclass
class Service:
    name: str
    title: str
    running: bool
    start: str  # auto | manual | disabled
    path: str = ""

    @property
    def status_ru(self) -> str:
        return f"{'работает' if self.running else 'остановлена'} · запуск: {START_RU.get(self.start, self.start)}"


def verdict(s: Service, windir: str = r"C:\Windows") -> tuple[str, str]:
    name = s.name.lower()
    for rx, why in EXTRA_RULES:
        if re.search(rx, name):
            return EXTRA, why
    path = s.path.strip().strip('"').lower()
    win = (windir or r"C:\Windows").lower().rstrip("\\")
    if path.startswith((win + "\\", "%systemroot%", "\\systemroot")):
        return NEEDED, "Часть Windows или драйвера. Не трогаем."
    text = f"{s.name} {s.title} {s.path}"
    if SECURITY_RE.search(text):
        return NEEDED, "Защита компьютера. Не трогаем."
    if DRIVER_RE.search(text):
        return NEEDED, "Обслуживает устройство (звук, видео, сеть). Не трогаем."
    return UNKNOWN, "Сторонняя служба. Если не знаете, чья она, посмотрите, где лежит файл."


def parse(output: str) -> list[Service]:
    start = min((i for i in (output.find("["), output.find("{")) if i >= 0), default=-1)
    if start < 0:
        return []
    try:
        data = json.loads(output[start:])
    except ValueError:
        return []
    out = []
    for d in data if isinstance(data, list) else [data]:
        if not isinstance(d, dict) or not d.get("Name"):
            continue
        mode = str(d.get("StartMode") or "").lower()
        out.append(
            Service(
                name=str(d["Name"]),
                title=str(d.get("DisplayName") or d["Name"]),
                running=str(d.get("State") or "").lower() == "running",
                start="auto" if mode == "auto" else "disabled" if mode == "disabled" else "manual",
                path=str(d.get("PathName") or ""),
            )
        )
    return out


def list_services(runner: Callable | None = None) -> tuple[list[Service], str]:
    run = runner or winapi.run_hidden
    code, out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_LIST], 60)
    services = parse(out)
    if not services:
        return [], "Не удалось получить список служб Windows." + (f" Код {code}." if code else "")
    return services, ""


def exe_path(s: Service) -> str:
    p = s.path.strip()
    if p.startswith('"'):
        return p[1:].split('"', 1)[0]
    m = re.match(r"(.+?\.exe)", p, re.I)
    return m.group(1) if m else p


def start_mode_args(name: str, mode: str) -> str:
    """Параметры sc.exe. Только имя из белого списка символов — чтобы в команду ничего не подставили."""
    if not SAFE_NAME.match(name):
        raise ValueError("непонятное имя службы")
    value = {"auto": "auto", "manual": "demand", "disabled": "disabled"}[mode]
    return f'config "{name}" start= {value}'


def set_start(s: Service, mode: str, is_admin: bool, execute: Callable | None = None) -> str | None:
    """Поменять тип запуска. None — успех, иначе причина."""
    if mode == "manual" and verdict(s)[0] != EXTRA:
        return "эта служба не из списка лишних"
    execute = execute or winapi.shell_execute_wait
    code, err = execute("sc.exe", start_mode_args(s.name, mode), "open" if is_admin else "runas", show=0)
    if err:
        return err
    return None if code == 0 else f"sc.exe вернул код {code}"
