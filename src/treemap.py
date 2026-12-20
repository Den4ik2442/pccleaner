"""Раскладка treemap по алгоритму squarified (Bruls, Huizing, van Wijk, 2000). Чистая математика."""

from __future__ import annotations

Rect = tuple[float, float, float, float]  # x, y, w, h


def _worst(row: list[float], side: float) -> float:
    s = sum(row)
    if s <= 0 or side <= 0:
        return float("inf")
    side2, s2 = side * side, s * s
    return max(max(side2 * r / s2, s2 / (side2 * r)) for r in row)


def squarify(values: list[float], x: float, y: float, w: float, h: float) -> list[Rect]:
    """Прямоугольники для values (в том же порядке). Площадь пропорциональна значению."""
    rects: list[Rect] = [(x, y, 0.0, 0.0)] * len(values)
    items = sorted(((v, i) for i, v in enumerate(values) if v > 0), reverse=True)
    total = sum(v for v, _ in items)
    if total <= 0 or w <= 0 or h <= 0:
        return rects
    scale = w * h / total
    queue = [(v * scale, i) for v, i in items]
    while queue:
        side = min(w, h)
        row = [queue[0]]
        k = 1
        while k < len(queue):
            cand = row + [queue[k]]
            if _worst([a for a, _ in cand], side) <= _worst([a for a, _ in row], side):
                row = cand
                k += 1
            else:
                break
        queue = queue[k:]
        s = sum(a for a, _ in row)
        if w >= h:  # столбец слева
            col_w = s / h
            cy = y
            for a, i in row:
                rh = a / col_w
                rects[i] = (x, cy, col_w, rh)
                cy += rh
            x += col_w
            w -= col_w
        else:  # строка сверху
            row_h = s / w
            cx = x
            for a, i in row:
                rw = a / row_h
                rects[i] = (cx, y, rw, row_h)
                cx += rw
            y += row_h
            h -= row_h
        if w <= 1e-9 or h <= 1e-9:
            break
    return rects
