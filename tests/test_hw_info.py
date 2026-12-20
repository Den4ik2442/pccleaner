"""«Здоровье и ПК» (2.8): разбор данных Windows о дисках и компьютере."""

from __future__ import annotations

import json

import hw_info as hw

DISKS = json.dumps(
    [
        {"name": "Samsung SSD 980", "media": "SSD", "bus": "NVMe", "health": "Healthy", "size": 500107862016,
         "temp": 38, "wear": 3, "hours": 5120, "rerr": 0, "werr": 0},
        {"name": "WDC WD10EZEX", "media": "HDD", "bus": "SATA", "health": "Warning", "size": 1000204886016,
         "temp": 0, "wear": None, "hours": None, "rerr": 2, "werr": None},
    ]
)  # fmt: skip

SYSTEM = json.dumps(
    {
        "os_name": "Майкрософт Windows 10 Pro", "os_version": "10.0.19045", "os_build": "19045", "os_arch": "64-разрядная",  # noqa: E501
        "pc_name": "PC", "pc_model": "MSI MS-7C96", "ram_total": 17179869184,
        "cpu": "Intel(R) Core(TM) i3-12100F", "cores": 4, "threads": 8,
        "board": "Micro-Star H610M-E", "bios": "American Megatrends 1.20", "bios_date": "01.02.2023",
        "gpu": {"name": "NVIDIA GeForce GTX 650 Ti", "driver": "23.21.13.9135", "date": "10.03.2019"},
        "ram": [
            {"maker": "Kingston", "part": "KHX", "speed": 3200, "size": 8589934592, "type": 26},
            {"maker": "Kingston", "part": "KHX", "speed": 3200, "size": 8589934592, "type": 26},
        ],
    },
    ensure_ascii=False,
)  # fmt: skip


def fake_runner(script, timeout=60):
    return 0, DISKS if "Get-PhysicalDisk" in script else SYSTEM


def test_parse_disks():
    disks = hw.parse_disks(DISKS)
    assert len(disks) == 2
    assert disks[0]["health"] == "Здоров" and disks[0]["type"] == "SSD (NVMe)"
    assert disks[0]["wear"] == 3 and disks[0]["hours"] == 5120 and disks[0]["temp"] == 38
    assert disks[1]["health"] == "Внимание" and disks[1]["type"] == "HDD"
    assert disks[1]["wear"] is None and disks[1]["temp"] is None and disks[1]["read_errors"] == 2
    single = hw.parse_disks(json.dumps({"name": "X", "media": "SSD", "health": "Unhealthy", "size": 1}))
    assert single[0]["health"] == "Проблема"
    assert hw.parse_disks("мусор") == []


def test_parse_system_and_rows():
    info = hw.parse_system(SYSTEM)
    rows = dict(hw.system_rows(info))
    assert rows["Операционная система"].startswith("Майкрософт Windows 10 Pro (сборка 19045)")
    assert "4 ядер / 8 потоков" in rows["Процессор"]
    assert rows["Видеокарта"].endswith("драйвер 23.21.13.9135 от 10.03.2019")
    assert rows["Планка 2"].startswith("8,0 ГБ · DDR4 · 3200 МГц")
    assert "планок: 2" in rows["Оперативная память"]


def test_collect_with_runner_and_summary():
    data = hw.collect_all(fake_runner)
    assert len(data["disks"]) == 2 and not data["disk_error"] and not data["system_error"]
    text = hw.summary_text(data)
    assert "Конфигурация компьютера" in text and "Samsung SSD 980" in text and "Процессор:" in text


def test_collect_failure_is_graceful():
    disks, err = hw.collect_disks(lambda s, t=60: (1, ""))
    assert disks == [] and err
    data = hw.collect_all(lambda s, t=60: (1, "ошибка"))
    assert data["system"] == {} and data["system_error"]
    if not hw.is_windows():
        assert hw.collect_disks()[0] == []


def test_queries_are_read_only():
    for script in (hw.DISKS_PS, hw.SYSTEM_PS):
        for bad in ("Set-", "Remove-", "Disable-", "Enable-", "Stop-", "Start-"):
            assert bad not in script
