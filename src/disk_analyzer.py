"""Анализ занятого места: дерево папок по размеру. Только чтение, ничего не удаляет.

По junction, симлинкам и другим точкам повторного анализа не ходит (кроме облачных
папок OneDrive, которые являются обычными папками с файлами). Облачные файлы
«только в облаке» место на диске не занимают и в размер не входят.
"""

from __future__ import annotations

import heapq
import os
import threading
from dataclasses import dataclass, field

from fsutil import Cancelled, ProgressCb, check_cancel, is_cloud_only, is_link_like

TOP_FILES_PER_DIR = 25


@dataclass
class Node:
    name: str
    path: str
    is_dir: bool = True
    size: int = 0
    files: int = 0  # число файлов внутри (рекурсивно)
    children: list[Node] = field(default_factory=list)
    parent: Node | None = field(default=None, repr=False)
    other_files: int = 0  # мелкие файлы, не показанные отдельными узлами
    other_size: int = 0

    def sorted_children(self) -> list[Node]:
        return sorted(self.children, key=lambda n: n.size, reverse=True)

    def percent_of_parent(self) -> float:
        if self.parent is None or self.parent.size <= 0:
            return 100.0
        return 100.0 * self.size / self.parent.size


@dataclass
class AnalyzeResult:
    root: Node
    dirs: int = 0
    links_skipped: int = 0
    cloud_skipped: int = 0
    errors: int = 0
    cancelled: bool = False


def analyze(
    root: str,
    cancel: threading.Event | None = None,
    progress: ProgressCb | None = None,
    top_files: int = TOP_FILES_PER_DIR,
) -> AnalyzeResult:
    top = Node(os.path.basename(root.rstrip("\\/")) or root, root)
    res = AnalyzeResult(top)
    order: list[Node] = []
    stack = [top]
    try:
        while stack:
            check_cancel(cancel)
            node = stack.pop()
            order.append(node)
            res.dirs += 1
            if progress and res.dirs % 200 == 0:
                progress(res.dirs, 0, f"Папок просмотрено: {res.dirs}")
            try:
                it = os.scandir(node.path)
            except OSError:
                res.errors += 1
                continue
            heap: list[tuple[int, str, str]] = []
            own = 0
            nfiles = 0
            with it:
                for e in it:
                    try:
                        if is_link_like(e):
                            res.links_skipped += 1
                            continue
                        if e.is_dir(follow_symlinks=False):
                            child = Node(e.name, e.path, parent=node)
                            node.children.append(child)
                            stack.append(child)
                            continue
                        if not e.is_file(follow_symlinks=False):
                            continue
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        res.errors += 1
                        continue
                    if is_cloud_only(st):
                        res.cloud_skipped += 1
                        continue
                    own += st.st_size
                    nfiles += 1
                    item = (st.st_size, e.name, e.path)
                    if len(heap) < top_files:
                        heapq.heappush(heap, item)
                    elif item > heap[0]:
                        heapq.heapreplace(heap, item)
            shown = 0
            for size, name, path in heap:
                node.children.append(Node(name, path, is_dir=False, size=size, files=1, parent=node))
                shown += size
            node.other_files = nfiles - len(heap)
            node.other_size = own - shown
            node.size = own
            node.files = nfiles
    except Cancelled:
        res.cancelled = True
    for node in reversed(order):  # снизу вверх
        if node.parent is not None:
            node.parent.size += node.size
            node.parent.files += node.files
    return res


def path_to(node: Node) -> list[Node]:
    out = []
    cur: Node | None = node
    while cur is not None:
        out.append(cur)
        cur = cur.parent
    return list(reversed(out))
