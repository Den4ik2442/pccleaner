"""История очисток в SQLite: %LOCALAPPDATA%\\PCCleaner\\history.db."""

from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mode TEXT NOT NULL,
    freed INTEGER NOT NULL DEFAULT 0,
    files INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS run_items (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    freed INTEGER NOT NULL DEFAULT 0,
    files INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_runs_ts ON runs(ts);
"""

MODES = {
    "manual": "Вручную",
    "auto": "По расписанию",
    "duplicates": "Дубликаты",
    "memory": "Память",
    "programs": "Программы",
    "drivers": "Драйверы",
    "check": "Проверка ПК",
}
DISK_MODES = frozenset({"manual", "auto", "duplicates", "programs"})
MEMORY_CATEGORIES = {
    "working_sets": "Сжатие рабочих наборов",
    "standby_list": "Кэш ожидания (standby)",
}


@dataclass
class Item:
    category: str
    freed: int
    files: int
    skipped: int


@dataclass
class Run:
    id: int
    ts: float
    mode: str
    freed: int
    files: int
    skipped: int
    note: str

    @property
    def when(self) -> str:
        return datetime.fromtimestamp(self.ts).strftime("%d.%m.%Y %H:%M")

    @property
    def mode_ru(self) -> str:
        return MODES.get(self.mode, self.mode)


def items_from_reports(reports: Iterable) -> list[Item]:
    """CleanReport → Item (без импорта cleaner_core, чтобы модуль был независимым)."""
    return [Item(r.category_id, r.freed, r.deleted, len(r.skipped)) for r in reports]


class History:
    def __init__(self, path: str | None):
        self.path = path
        if path:
            with contextlib.suppress(OSError):
                os.makedirs(os.path.dirname(path), exist_ok=True)

    @contextlib.contextmanager
    def _db(self):
        if not self.path:
            raise sqlite3.OperationalError("нет пути к базе")
        con = sqlite3.connect(self.path, timeout=10)
        try:
            con.executescript(SCHEMA)
            yield con
            con.commit()
        finally:
            con.close()

    def record(self, mode: str, items: list[Item], note: str = "", ts: float | None = None) -> int | None:
        try:
            with self._db() as con:
                cur = con.execute(
                    "INSERT INTO runs(ts, mode, freed, files, skipped, note) VALUES (?,?,?,?,?,?)",
                    (
                        time.time() if ts is None else ts,
                        mode,
                        sum(i.freed for i in items),
                        sum(i.files for i in items),
                        sum(i.skipped for i in items),
                        note,
                    ),
                )
                run_id = cur.lastrowid
                con.executemany(
                    "INSERT INTO run_items(run_id, category, freed, files, skipped) VALUES (?,?,?,?,?)",
                    [(run_id, i.category, i.freed, i.files, i.skipped) for i in items],
                )
                return run_id
        except sqlite3.Error:
            return None

    def set_note(self, run_id: int, note: str) -> None:
        with contextlib.suppress(sqlite3.Error), self._db() as con:
            con.execute("UPDATE runs SET note=? WHERE id=?", (note, run_id))

    def runs(self, limit: int = 200) -> list[Run]:
        try:
            with self._db() as con:
                rows = con.execute(
                    "SELECT id, ts, mode, freed, files, skipped, note FROM runs ORDER BY ts DESC LIMIT ?", (limit,)
                ).fetchall()
            return [Run(*r) for r in rows]
        except sqlite3.Error:
            return []

    def items(self, run_id: int) -> list[Item]:
        try:
            with self._db() as con:
                rows = con.execute(
                    "SELECT category, freed, files, skipped FROM run_items WHERE run_id=? ORDER BY freed DESC",
                    (run_id,),
                ).fetchall()
            return [Item(*r) for r in rows]
        except sqlite3.Error:
            return []

    def total_freed(self, disk_only: bool = True) -> int:
        """Сумма освобождённого. По умолчанию только диск (режим «память» не смешивается)."""
        try:
            with self._db() as con:
                if disk_only:
                    q = "SELECT COALESCE(SUM(freed),0) FROM runs WHERE mode != 'memory'"
                    return int(con.execute(q).fetchone()[0])
                return int(con.execute("SELECT COALESCE(SUM(freed),0) FROM runs").fetchone()[0])
        except sqlite3.Error:
            return 0

    def memory_stats(self) -> tuple[int, int]:
        """(число запусков режима «память», сумма прироста доступной ОЗУ)."""
        try:
            with self._db() as con:
                row = con.execute("SELECT COUNT(*), COALESCE(SUM(freed),0) FROM runs WHERE mode = 'memory'").fetchone()
            return int(row[0]), int(row[1])
        except sqlite3.Error:
            return 0, 0

    def _since(self, start_ts: float, disk_only: bool = True) -> list[tuple[float, int]]:
        try:
            with self._db() as con:
                if disk_only:
                    return con.execute(
                        "SELECT ts, freed FROM runs WHERE ts >= ? AND mode != 'memory'", (start_ts,)
                    ).fetchall()
                return con.execute("SELECT ts, freed FROM runs WHERE ts >= ?", (start_ts,)).fetchall()
        except sqlite3.Error:
            return []

    def by_day(self, days: int = 30, today: date | None = None) -> list[tuple[str, int]]:
        today = today or date.today()
        start = today - timedelta(days=days - 1)
        buckets = {start + timedelta(days=i): 0 for i in range(days)}
        for ts, freed in self._since(datetime.combine(start, datetime.min.time()).timestamp()):
            d = datetime.fromtimestamp(ts).date()
            if d in buckets:
                buckets[d] += freed
        return [(d.strftime("%d.%m"), v) for d, v in buckets.items()]

    def by_week(self, weeks: int = 12, today: date | None = None) -> list[tuple[str, int]]:
        today = today or date.today()
        monday = today - timedelta(days=today.weekday())
        start = monday - timedelta(weeks=weeks - 1)
        buckets = {start + timedelta(weeks=i): 0 for i in range(weeks)}
        for ts, freed in self._since(datetime.combine(start, datetime.min.time()).timestamp()):
            d = datetime.fromtimestamp(ts).date()
            wk = d - timedelta(days=d.weekday())
            if wk in buckets:
                buckets[wk] += freed
        return [(d.strftime("%d.%m"), v) for d, v in buckets.items()]


def history_path(log_dir: str | None) -> str | None:
    return os.path.join(log_dir, "history.db") if log_dir else None
