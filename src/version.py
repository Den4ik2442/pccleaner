"""Единственный источник номера версии — файл VERSION в корне проекта (вшивается в exe)."""

from __future__ import annotations

import os
import sys

FALLBACK = "0.0.0"


def _candidates() -> list[str]:
    here = os.path.dirname(os.path.abspath(__file__))
    out = []
    base = getattr(sys, "_MEIPASS", None)
    if base:
        out.append(os.path.join(base, "VERSION"))
    out.append(os.path.join(here, "VERSION"))
    out.append(os.path.join(os.path.dirname(here), "VERSION"))
    out.append(os.path.join(os.path.dirname(sys.executable), "VERSION"))
    return out


def read_version() -> str:
    for path in _candidates():
        try:
            with open(path, encoding="utf-8-sig") as fh:
                text = fh.read().strip()
        except OSError:
            continue
        if text:
            return text.split()[0]
    return FALLBACK


VERSION = read_version()
