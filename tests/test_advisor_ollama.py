"""Советы на правилах, обезличенная сводка и локальный клиент Ollama."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import advisor
import ollama_client
from cleaner_core import CategoryResult, LargeFile

GB = 1024**3


def _scan():
    return {
        "user_temp": CategoryResult("user_temp", total_size=3 * GB, count=100),
        "browser_chrome": CategoryResult("browser_chrome", total_size=2 * GB, count=50),
        "browser_edge": CategoryResult("browser_edge", blocked_reason="Закройте программу (msedge.exe)"),
    }


TITLES = {"user_temp": "Временные файлы", "browser_chrome": "Кэш Chrome", "browser_edge": "Кэш Edge"}


def _startup():
    def e(name, cmd, enabled=True, exists=True):
        return SimpleNamespace(display_name=name, command=cmd, enabled=enabled, target_exists=exists)

    return [
        e("Discord", r"C:\Users\danil\AppData\Local\Discord\Update.exe"),
        e("SecurityHealth", "SecurityHealthSystray.exe"),
        e("OldTool", r"C:\gone\tool.exe", exists=False),
        e("Spotify", "spotify.exe", enabled=False),
    ]


def test_scan_tips():
    tips = advisor.tips_for_scan(_scan(), TITLES)
    text = " ".join(t.title + t.text for t in tips)
    assert "5.0 ГБ" in text and "Кэш Chrome" in text
    assert any(t.level == "warn" and "Кэш Edge" in t.text for t in tips)
    assert advisor.tips_for_scan({"user_temp": CategoryResult("user_temp", total_size=10)}, TITLES)[0].level == "good"


def test_startup_kb():
    assert advisor.classify_startup("SecurityHealth")[0] == "keep"
    assert advisor.classify_startup("Discord")[0] == "off"
    assert advisor.classify_startup("Realtek HD Audio Manager")[0] == "keep"
    assert advisor.classify_startup("zzz-unknown")[0] == "unknown"
    tips = advisor.tips_for_startup(_startup())
    text = " ".join(t.text for t in tips)
    assert "Discord" in text and "OldTool" in text and "SecurityHealth" not in text


def test_large_and_disk_tips():
    files = [LargeFile(r"C:\Users\danil\Downloads\win.iso", 5 * GB, 0), LargeFile(r"C:\x\film.mkv", 3 * GB, 0)]
    tips = advisor.tips_for_large(files)
    assert "образ диска" in tips[0].title
    node = SimpleNamespace(
        sorted_children=lambda: [
            SimpleNamespace(name="SteamLibrary", size=200 * GB),
            SimpleNamespace(name="random", size=50 * GB),
        ]
    )
    dt = advisor.tips_for_disk(node, total=500 * GB, free=20 * GB)
    assert dt[0].level == "warn" and any("Steam" in t.title for t in dt)


def test_llm_summary_has_no_paths():
    files = [
        LargeFile(r"C:\Users\danil\Documents\secret plan.iso", 5 * GB, 0),
        LargeFile("/home/danil/private.mkv", 3 * GB, 0),
    ]
    node = SimpleNamespace(
        sorted_children=lambda: [
            SimpleNamespace(name="SteamLibrary", size=200 * GB),
            SimpleNamespace(name="Личный проект", size=50 * GB),
        ]
    )
    s = advisor.build_llm_summary(_scan(), TITLES, files, _startup(), 500 * GB, 20 * GB, node)
    assert "Discord" in s and "Кэш Chrome" in s and "образ диска" in s and "Игры Steam" in s
    for leak in ("danil", "secret", "private", "Documents", "C:\\", "/home", "Личный проект", "Update.exe"):
        assert leak not in s, leak
    assert not re.search(r"[A-Za-z]:\\", s)


# ------------------------------------------------------------------ ollama
def test_ollama_address_is_hardcoded_localhost():
    assert ollama_client.HOST == "127.0.0.1" and ollama_client.PORT == 11434
    src = Path(ollama_client.__file__).read_text(encoding="utf-8")
    hosts = set(re.findall(r"https?://([^/\s\"']+)", src)) | set(re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", src))
    assert hosts <= {"127.0.0.1"}, hosts
    assert "HTTPConnection(HOST, PORT" in src and "urlopen" not in src


class FakeConn:
    calls: list = []
    reply: dict = {}

    def __init__(self, host, port, timeout=None):
        FakeConn.calls.append(("connect", host, port))

    def request(self, method, path, body=None, headers=None):
        FakeConn.calls.append(("request", method, path, json.loads(body) if body else None))

    def getresponse(self):
        data = json.dumps(FakeConn.reply[self.calls[-1][2]]).encode()
        return SimpleNamespace(status=200, read=lambda: data)

    def close(self):
        pass


def test_ollama_flow_with_fake_connection(monkeypatch):
    FakeConn.calls = []
    FakeConn.reply = {
        "/api/tags": {"models": [{"name": "llama3:8b"}, {"name": "qwen2.5:1.5b"}]},
        "/api/generate": {"response": "Выключите Discord."},
    }
    monkeypatch.setattr(ollama_client.http.client, "HTTPConnection", FakeConn)
    models = ollama_client.list_models()
    model = ollama_client.pick_model(models)
    assert model == "qwen2.5:1.5b"
    assert ollama_client.ask("сводка", model) == "Выключите Discord."
    assert all(c[1:] == ("127.0.0.1", 11434) for c in FakeConn.calls if c[0] == "connect")
    gen = [c for c in FakeConn.calls if c[0] == "request" and c[2] == "/api/generate"][0][3]
    assert gen["model"] == "qwen2.5:1.5b" and gen["stream"] is False and gen["prompt"] == "сводка"


def test_ollama_unavailable(monkeypatch):
    def boom(*a, **k):
        raise ConnectionRefusedError("нет")

    monkeypatch.setattr(ollama_client.http.client, "HTTPConnection", boom)
    assert ollama_client.is_available() is False
    with pytest.raises(ollama_client.OllamaError):
        ollama_client.list_models()


def test_ollama_rejects_foreign_paths():
    with pytest.raises(ollama_client.OllamaError):
        ollama_client._request("GET", "http://evil.example/")
