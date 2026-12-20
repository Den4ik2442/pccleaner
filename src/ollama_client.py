"""ЕДИНСТВЕННЫЙ модуль с сетевым кодом — и он ходит только на этот компьютер.

Необязательная функция: если у пользователя запущен Ollama (локальная нейросеть),
можно отправить ему обезличенную сводку и получить советы. Адрес жёстко задан:
127.0.0.1:11434 — запрос физически не уходит в интернет. Прокси не используются
(http.client подключается напрямую). Без Ollama программа полностью работает
на правилах (advisor.py).
"""

from __future__ import annotations

import http.client
import json

HOST = "127.0.0.1"
PORT = 11434
PREFERRED_MODELS = ("qwen2.5:1.5b", "qwen2.5:0.5b", "llama3.2:1b", "gemma2:2b", "qwen2.5:3b")

SYSTEM_PROMPT = (
    "Ты — помощник встроенного в программу PC Cleaner. Отвечай по-русски, коротко и понятно "
    "для обычного пользователя. Советуй только безопасные действия."
)


class OllamaError(Exception):
    pass


def _request(method: str, path: str, body: dict | None = None, timeout: float = 3.0) -> dict:
    if not path.startswith("/api/"):
        raise OllamaError("недопустимый путь")
    conn = None
    try:
        conn = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if payload else {}
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise OllamaError(f"Ollama ответила кодом {resp.status}")
        return json.loads(data.decode("utf-8") or "{}")
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise OllamaError(str(exc)) from exc
    finally:
        if conn is not None:
            conn.close()


def list_models(timeout: float = 1.5) -> list[str]:
    data = _request("GET", "/api/tags", timeout=timeout)
    return [m.get("name", "") for m in data.get("models", []) if m.get("name")]


def is_available(timeout: float = 1.0) -> bool:
    try:
        list_models(timeout)
        return True
    except OllamaError:
        return False


def pick_model(models: list[str], preferred: str = "") -> str | None:
    if preferred and preferred in models:
        return preferred
    for p in PREFERRED_MODELS:
        if p in models:
            return p
    return models[0] if models else None


def ask(summary: str, model: str, timeout: float = 180.0) -> str:
    body = {
        "model": model,
        "system": SYSTEM_PROMPT,
        "prompt": summary,
        "stream": False,
        "options": {"num_ctx": 2048, "temperature": 0.3},
    }
    data = _request("POST", "/api/generate", body, timeout=timeout)
    text = str(data.get("response", "")).strip()
    if not text:
        raise OllamaError("пустой ответ модели")
    return text
