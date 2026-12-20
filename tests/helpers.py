"""Общие помощники тестов: фейковая платформа и создание файлов."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from winapi import NullPlatform

OLD = time.time() - 3 * 24 * 3600
VERY_OLD = time.time() - 60 * 24 * 3600


class FakePlatform(NullPlatform):
    def __init__(self, admin=False, procs=None, recycle=(0, 0), trash: Path | None = None):
        self.admin = admin
        self.procs = set() if procs is None else procs
        self.recycle = recycle
        self.empty_calls = 0
        self.trash = trash
        self.recycled: list[str] = []

    def is_admin(self):
        return self.admin

    def running_processes(self):
        return self.procs

    def recycle_query(self):
        return self.recycle

    def recycle_empty(self):
        self.empty_calls += 1
        self.recycle = (0, 0)
        return True

    def recycle_files(self, paths):
        out = {}
        for p in paths:
            if self.trash is None:
                out[p] = "нет корзины"
                continue
            self.trash.mkdir(parents=True, exist_ok=True)
            shutil.move(p, self.trash / f"{len(self.recycled)}_{os.path.basename(p)}")
            self.recycled.append(p)
            out[p] = None
        return out


def mk(path: Path, data: bytes = b"x" * 100, mtime: float = OLD) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path
