"""Дубликаты: группировка, симлинки, выбор, удаление только в корзину с перепроверкой хеша."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from helpers import FakePlatform, mk

import duplicates as dup

A = b"A" * 5000
B = b"B" * 5000


def _setup(tmp_path):
    root = tmp_path / "dl"
    files = {
        "a1": mk(root / "a1.bin", A, mtime=time.time() - 300),
        "a2": mk(root / "sub" / "a2.bin", A, mtime=time.time() - 100),
        "a3": mk(root / "a3 copy.bin", A, mtime=time.time() - 200),
        "b1": mk(root / "b1.bin", B),
        "c1": mk(root / "c1.bin", b"A" * 4999 + b"Z"),  # тот же размер и начало, другое содержимое
        "small": mk(root / "s1.txt", b"x"),
        "small2": mk(root / "s2.txt", b"x"),
    }
    return root, files


def test_groups_by_content(tmp_path):
    root, f = _setup(tmp_path)
    res = dup.find_duplicates([str(root)], min_size=100)
    assert len(res.groups) == 1
    g = res.groups[0]
    assert {Path(x.path).name for x in g.files} == {"a1.bin", "a2.bin", "a3 copy.bin"}
    assert g.wasted == 2 * len(A)
    assert g.files[0].path == str(f["a1"])  # самый старый первым


def test_min_size_respected(tmp_path):
    root, _ = _setup(tmp_path)
    res = dup.find_duplicates([str(root)], min_size=1)
    assert any(Path(x.path).name == "s1.txt" for g in res.groups for x in g.files)
    res = dup.find_duplicates([str(root)], min_size=10_000)
    assert res.groups == []


def test_partial_hash_differs_at_end(tmp_path):
    big1 = mk(tmp_path / "x1", b"Q" * 300_000 + b"1")
    big2 = mk(tmp_path / "x2", b"Q" * 300_000 + b"2")
    assert dup.partial_hash(str(big1)) != dup.partial_hash(str(big2))
    assert dup.find_duplicates([str(tmp_path)], min_size=1).groups == []


def test_symlinks_skipped_and_overlapping_roots(tmp_path):
    root, f = _setup(tmp_path)
    outside = mk(tmp_path / "outside" / "o.bin", A)
    try:
        os.symlink(outside, root / "link.bin")
        os.symlink(outside.parent, root / "linkdir", target_is_directory=True)
    except OSError:
        pytest.skip("нет симлинков")
    res = dup.find_duplicates([str(root), str(root / "sub")], min_size=100)
    paths = {x.path for g in res.groups for x in g.files}
    assert str(outside) not in paths and not any("link" in Path(p).name for p in paths)
    assert res.links_skipped >= 2
    assert len(res.groups[0].files) == 3  # пересечение папок не удваивает файлы


def test_auto_select_keeps_oldest_and_never_all(tmp_path):
    root, f = _setup(tmp_path)
    groups = dup.find_duplicates([str(root)], min_size=100).groups
    sel = dup.auto_select_keep_oldest(groups)
    assert str(f["a1"]) not in sel and len(sel) == 2
    assert dup.invalid_groups(groups, sel) == []
    # отметить последний оставшийся нельзя
    assert dup.toggle(groups, sel, str(f["a1"])) is False
    assert str(f["a1"]) not in sel
    assert dup.toggle(groups, sel, str(f["a2"])) is True and str(f["a2"]) not in sel
    assert dup.toggle(groups, sel, str(f["a1"])) is True  # теперь можно: a2 остаётся
    assert dup.invalid_groups(groups, sel) == []


def test_recycle_moves_only_selected_to_trash(tmp_path):
    root, f = _setup(tmp_path)
    groups = dup.find_duplicates([str(root)], min_size=100).groups
    sel = dup.auto_select_keep_oldest(groups)
    plat = FakePlatform(trash=tmp_path / "trash")
    rep = dup.recycle_duplicates(groups, sel, plat)
    assert rep.moved == 2 and rep.freed == 2 * len(A)
    assert f["a1"].exists() and not f["a2"].exists() and not f["a3"].exists()
    assert len(list((tmp_path / "trash").iterdir())) == 2  # в корзине, не удалены насовсем


def test_recycle_refuses_whole_group(tmp_path):
    root, f = _setup(tmp_path)
    groups = dup.find_duplicates([str(root)], min_size=100).groups
    all_files = {x.path for x in groups[0].files}
    plat = FakePlatform(trash=tmp_path / "trash")
    rep = dup.recycle_duplicates(groups, all_files, plat)
    assert rep.moved == 0 and all(Path(p).exists() for p in all_files)


def test_rehash_before_delete(tmp_path):
    root, f = _setup(tmp_path)
    groups = dup.find_duplicates([str(root)], min_size=100).groups
    sel = dup.auto_select_keep_oldest(groups)
    f["a2"].write_bytes(b"C" * len(A))  # файл изменили после поиска
    plat = FakePlatform(trash=tmp_path / "trash")
    rep = dup.recycle_duplicates(groups, sel, plat)
    assert f["a2"].exists() and rep.moved == 1
    assert any("изменил" in why for _p, why in rep.skipped)


def test_keeper_changed_skips_group(tmp_path):
    root, f = _setup(tmp_path)
    groups = dup.find_duplicates([str(root)], min_size=100).groups
    sel = dup.auto_select_keep_oldest(groups)
    f["a1"].write_bytes(b"D" * len(A))  # оставляемый файл изменился — удалять копии нельзя
    rep = dup.recycle_duplicates(groups, sel, FakePlatform(trash=tmp_path / "trash"))
    assert rep.moved == 0 and f["a2"].exists() and f["a3"].exists()


def test_no_recycle_bin_means_nothing_deleted(tmp_path):
    root, f = _setup(tmp_path)
    groups = dup.find_duplicates([str(root)], min_size=100).groups
    sel = dup.auto_select_keep_oldest(groups)
    rep = dup.recycle_duplicates(groups, sel, FakePlatform(trash=None))
    assert rep.moved == 0 and all(p.exists() for p in f.values())


def test_cancel(tmp_path):
    import threading

    root, _ = _setup(tmp_path)
    ev = threading.Event()
    ev.set()
    assert dup.find_duplicates([str(root)], min_size=1, cancel=ev).cancelled
