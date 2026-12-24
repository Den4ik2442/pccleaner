"""Тесты модуля «Загрузка системы» (boot_analyzer.py)."""

from __future__ import annotations

import json

import boot_analyzer as ba
import startup as su


def test_parse_boot_data_and_delta():
    raw = {
        "bios_ms": 3400,
        "last_boot": "24.12.2026 08:30",
        "boots": [
            {"time": "24.12.2026 08:30", "boot_ms": 18200, "main_ms": 10500, "post_ms": 7700},
            {"time": "23.12.2026 19:10", "boot_ms": 22500, "main_ms": 11000, "post_ms": 11500},
        ],
        "slowdowns": [
            {"event_id": 101, "time": "24.12.2026 08:30", "name": "Discord.exe", "file": "Discord.exe", "total_ms": 2100, "degradation_ms": 1400},
            {"event_id": 103, "time": "24.12.2026 08:30", "name": "SysMain", "file": "sysmain.dll", "total_ms": 900, "degradation_ms": 600},
        ],
    }
    parsed = ba.parse_boot_data(raw)
    assert parsed["bios_ms"] == 3400
    assert len(parsed["boots"]) == 2
    assert parsed["boots"][0].total_sec == 18.2
    assert parsed["slowdowns"][0].name == "Discord.exe"
    assert parsed["slowdowns"][0].kind_label == "Приложение"
    assert parsed["slowdowns"][1].kind_label == "Служба"

    rating, tone = ba.rate_boot_time(parsed["boots"][0].total_sec)
    assert rating == "Быстро" and tone == "ok"

    delta_txt, delta_tone = ba.boot_delta_text(parsed["boots"])
    assert delta_tone == "ok" and "быстрее" in delta_txt


def test_rate_boot_time_bands():
    assert ba.rate_boot_time(None)[0] == "Нет данных"
    assert ba.rate_boot_time(15.0) == ("Быстро", "ok")
    assert ba.rate_boot_time(32.0) == ("Нормально", "accent")
    assert ba.rate_boot_time(55.0) == ("Медленно", "warn")
    assert ba.rate_boot_time(95.0) == ("Очень медленно", "danger")


def test_startup_recommendations_slowdown_matching_and_toggle():
    reg = su.FakeRegistry(
        {
            (su.HKCU, su.RUN): {
                "Discord": r'"C:\Users\danil\AppData\Local\Discord\Update.exe" --processStart Discord.exe',
                "CustomTool": r'"C:\Tools\MyHelper.exe"',
            },
            (su.HKCU, f"{su.APPROVED}\\Run"): {
                "Discord": bytes([0x02]) + bytes(11),  # включено
            },
            (su.HKLM, su.RUN): {
                "SecurityHealth": r"%windir%\system32\SecurityHealthSystray.exe",
            },
        }
    )

    def fake_runner(_s, _t):
        return 0, json.dumps(
            {
                "bios_ms": 2800,
                "last_boot": "24.12.2026 09:00",
                "boots": [{"time": "24.12.2026 09:00", "boot_ms": 24000, "main_ms": 14000, "post_ms": 10000}],
                "slowdowns": [
                    {"event_id": 101, "time": "24.12.2026 09:00", "name": "Discord", "file": "Discord.exe", "total_ms": 3000, "degradation_ms": 1800}
                ],
            }
        )

    res = ba.collect_boot_analysis(registry=reg, runner=fake_runner, path_exists=lambda _p: True)
    by_name = {r.entry.name: r for r in res["startup_rows"]}

    assert by_name["Discord"].recommendation == "optional"
    assert by_name["Discord"].slowdown_ms == 1800
    assert by_name["SecurityHealth"].recommendation == "keep"
    assert by_name["CustomTool"].recommendation == "review"

    # Переключаем Discord через StartupApproved -> становится выключено (первый байт 0x03)
    new_state = ba.toggle_startup_entry(by_name["Discord"].entry, registry=reg)
    assert new_state is False
    raw = reg.get(su.HKCU, f"{su.APPROVED}\\Run", "Discord")
    assert isinstance(raw, bytes) and raw[0] == 0x03

    # Обратно включаем -> 0x02
    by_name["Discord"].entry.enabled = False
    new_state2 = ba.toggle_startup_entry(by_name["Discord"].entry, registry=reg)
    assert new_state2 is True
    raw2 = reg.get(su.HKCU, f"{su.APPROVED}\\Run", "Discord")
    assert isinstance(raw2, bytes) and raw2[0] == 0x02


def test_parse_boot_data_empty_fallback():
    res = ba.parse_boot_data({"bios_ms": None, "last_boot": "24.12.2026 07:00", "boots": [], "slowdowns": []})
    assert res["boots"] == []
    assert res["last_boot"] == "24.12.2026 07:00"
