"""Раскладка treemap и анализ папок."""

from __future__ import annotations

import itertools
import os
import random
import threading

import pytest
from helpers import mk

import disk_analyzer as da
from treemap import squarify


def _overlap(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return min(ax + aw, bx + bw) - max(ax, bx) > 1e-6 and min(ay + ah, by + bh) - max(ay, by) > 1e-6


@pytest.mark.parametrize("seed", range(5))
def test_squarify_areas_bounds_no_overlap(seed):
    rnd = random.Random(seed)
    values = [rnd.randint(1, 1000) for _ in range(rnd.randint(1, 40))]
    W, H = 800, 500
    rects = squarify(values, 10, 20, W, H)
    assert len(rects) == len(values)
    total = sum(values)
    for v, (x, y, w, h) in zip(values, rects, strict=True):
        assert w * h == pytest.approx(v / total * W * H, rel=1e-6)
        assert x >= 10 - 1e-6 and y >= 20 - 1e-6 and x + w <= 10 + W + 1e-6 and y + h <= 20 + H + 1e-6
    for a, b in itertools.combinations(rects, 2):
        assert not _overlap(a, b)
    assert sum(w * h for _, _, w, h in rects) == pytest.approx(W * H)


def test_squarify_is_squarish():
    rects = squarify([6, 6, 4, 3, 2, 2, 1], 0, 0, 600, 400)  # пример из статьи
    ratios = [max(w / h, h / w) for _, _, w, h in rects]
    assert max(ratios) < 3.5


def test_squarify_zeros_and_empty():
    assert squarify([], 0, 0, 10, 10) == []
    r = squarify([0, 5, 0], 0, 0, 10, 10)
    assert r[0][2] == 0 and r[2][2] == 0 and r[1][2] * r[1][3] == pytest.approx(100)


def test_analyze_sizes_and_percent(tmp_path):
    root = tmp_path / "C"
    mk(root / "Games" / "g1.pak", b"0" * 6000)
    mk(root / "Games" / "sub" / "g2.pak", b"0" * 3000)
    mk(root / "Docs" / "a.txt", b"0" * 1000)
    mk(root / "top.bin", b"0" * 500)
    res = da.analyze(str(root))
    r = res.root
    assert r.size == 10500 and r.files == 4
    games = next(c for c in r.children if c.name == "Games")
    assert games.size == 9000 and games.files == 2
    assert games.percent_of_parent() == pytest.approx(9000 / 10500 * 100)
    assert r.sorted_children()[0] is games
    assert any(not c.is_dir and c.name == "top.bin" for c in r.children)
    assert da.path_to(next(c for c in games.children if c.name == "sub"))[0] is r


def test_analyze_does_not_follow_links(tmp_path):
    root = tmp_path / "C"
    mk(root / "a.bin", b"0" * 100)
    outside = mk(tmp_path / "huge" / "big.bin", b"0" * 100_000)
    try:
        os.symlink(outside.parent, root / "junction", target_is_directory=True)
        os.symlink(outside, root / "link.bin")
    except OSError:
        pytest.skip("нет симлинков")
    res = da.analyze(str(root))
    assert res.root.size == 100 and res.links_skipped == 2


def test_analyze_top_files_and_other(tmp_path):
    root = tmp_path / "C"
    for i in range(10):
        mk(root / f"f{i}.bin", b"0" * (i + 1))
    res = da.analyze(str(root), top_files=3)
    shown = [c for c in res.root.children if not c.is_dir]
    assert sorted(c.size for c in shown) == [8, 9, 10]
    assert res.root.other_files == 7 and res.root.other_size == sum(range(1, 8))
    assert res.root.size == sum(range(1, 11))


def test_analyze_cancel(tmp_path):
    ev = threading.Event()
    ev.set()
    assert da.analyze(str(tmp_path), cancel=ev).cancelled
