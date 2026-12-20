"""Базовый класс страницы: заголовок слева, кнопки действий справа, ниже — содержимое."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ui import kit
from ui.theme import S

if TYPE_CHECKING:
    from ui.app import App


class Page(kit.Frame):
    title = "Страница"
    subtitle = ""
    icon = "overview"
    group = ""

    def __init__(self, app: App, parent) -> None:
        super().__init__(parent, bg="bg")
        self.app = app
        top = kit.Frame(self, bg="bg")
        top.pack(fill="x")
        kit.Label(top, self.title, font="title").pack(side="left", anchor="s")
        self.actions = kit.Frame(top, bg="bg")
        self.actions.pack(side="right", anchor="s")
        self.subtitle_lbl = kit.Label(self, self.subtitle, font="body", fg="muted", justify="left", anchor="w")
        self.subtitle_lbl.pack(fill="x", anchor="w", pady=(S(10), S(18)))
        autowrap(self.subtitle_lbl)
        self.content = kit.Frame(self, bg="bg")
        self.content.pack(fill="both", expand=True)
        self.build()

    def build(self) -> None:  # переопределяется
        pass

    def busy_widgets(self) -> list:
        """Кнопки, которые блокируются, пока идёт фоновая операция."""
        return []

    def refresh_state(self) -> None:
        """Обновить доступность кнопок (вызывается после смены busy)."""

    def on_show(self) -> None:
        """Страницу открыли."""

    def on_hide(self) -> None:
        """Страницу закрыли (ушли на другую)."""

    def on_data(self, kind: str) -> None:
        """Общие данные приложения изменились (scan, large, disk, startup, memory, history)."""

    def on_theme(self) -> None:
        """Тема сменилась: перерисовать то, что рисуется вручную."""


def table_card(parent, columns, tree_col=None, selectmode="browse"):
    """Карточка с таблицей внутри. Возвращает (card, table)."""
    card = kit.Card(parent, pad=6, radius=14)
    table = kit.Table(card.body, columns, tree_col, selectmode)
    table.pack(fill="both", expand=True)
    return card, table


def autowrap(label, pad: int = 0) -> None:
    """Переносить текст подписи по ширине её контейнера."""
    last = [-1, -1]

    def on_configure(e) -> None:
        want = max(120, e.width - pad)
        if want in last:
            return
        last[0], last[1] = last[1], want
        label.configure(wraplength=want)

    label.bind("<Configure>", on_configure, add="+")
