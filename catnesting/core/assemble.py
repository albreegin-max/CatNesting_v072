"""Сборка деталей: стыковка отрезков, вложенность контуров, группировка."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

from .geometry import point_in_poly
from .model import (ImportOptions, ImportResult, Loop, Part, PartGroup, Path,
                    RawDrawing)


# ------------------------------------------------------------ стыковка отрезков
class _Nodes:
    """Группировка близких точек в узлы (сетка с шагом tol)."""

    def __init__(self, tol: float):
        self.tol = max(tol, 1e-9)
        self.cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        self.pts: list[np.ndarray] = []

    def node(self, p) -> int:
        cx, cy = int(math.floor(p[0] / self.tol)), int(math.floor(p[1] / self.tol))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for nid in self.cells.get((cx + dx, cy + dy), ()):
                    q = self.pts[nid]
                    if math.hypot(q[0] - p[0], q[1] - p[1]) <= self.tol:
                        return nid
        nid = len(self.pts)
        self.pts.append(np.asarray(p, float))
        self.cells[(cx, cy)].append(nid)
        return nid


def join_paths(paths: list[Path], tol: float):
    """Склеивает открытые пути в замкнутые контуры.

    Возвращает (замкнутые пути, незамкнутые цепочки, число узлов с ветвлением).
    """
    closed = [p for p in paths if p.closed]
    open_paths = [p for p in paths if not p.closed]
    n = len(open_paths)
    nodes = _Nodes(tol)
    ends = [(nodes.node(p.start()), nodes.node(p.end())) for p in open_paths]
    incident: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for i, (a, b) in enumerate(ends):
        incident[a].append((i, 0))
        incident[b].append((i, 1))

    used = [False] * n
    dangling: list[Path] = []
    branches = 0
    for i0 in range(n):
        if used[i0]:
            continue
        used[i0] = True
        chain = [open_paths[i0]]
        head, tail = ends[i0]
        is_closed = head == tail
        while not is_closed:
            cand = [(j, e) for (j, e) in incident[tail] if not used[j]]
            if not cand:
                break
            if len(incident[tail]) > 2:
                branches += 1
            j, e = cand[0]
            used[j] = True
            if e == 0:
                chain.append(open_paths[j])
                tail = ends[j][1]
            else:
                chain.append(open_paths[j].reversed())
                tail = ends[j][0]
            if tail == head:
                is_closed = True
        if not is_closed:
            while True:
                cand = [(j, e) for (j, e) in incident[head] if not used[j]]
                if not cand:
                    break
                j, e = cand[0]
                used[j] = True
                if e == 1:
                    chain.insert(0, open_paths[j])
                    head = ends[j][0]
                else:
                    chain.insert(0, open_paths[j].reversed())
                    head = ends[j][1]
                if head == tail:
                    is_closed = True
                    break
        segs = [s for p in chain for s in p.segments]
        merged = Path(segs, is_closed, chain[0].layer, min(p.order for p in chain))
        (closed if is_closed else dangling).append(merged)
    return closed, dangling, branches


# --------------------------------------------------------------------- контуры
def build_loops(paths: list[Path], opts: ImportOptions):
    closed, dangling, branches = join_paths(paths, opts.join_tol)
    loops: list[Loop] = []
    tiny = 0
    for p in closed:
        try:
            lp = Loop(p.segments, p.layer, opts.flatten_tol, p.order)
        except ValueError:
            tiny += 1
            continue
        if len(lp.polygon) < 3 or lp.area < opts.min_area:
            tiny += 1
            continue
        loops.append(lp)
    # дубликаты (одна и та же фигура нарисована дважды)
    seen: set = set()
    unique: list[Loop] = []
    dups = 0
    for lp in sorted(loops, key=lambda l: l.order):
        key = (tuple(round(v, 1) for v in lp.bbox), round(lp.area, 1))
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        unique.append(lp)
    return unique, dangling, branches, tiny, dups


def _contains(outer: Loop, inner: Loop) -> bool:
    poly = inner.polygon
    m = min(7, len(poly))
    idx = np.linspace(0, len(poly) - 1, m).astype(int)
    inside = sum(1 for i in idx if point_in_poly(poly[i], outer.polygon))
    return inside * 2 > m


def build_hierarchy(loops: list[Loop]):
    """parent[i] — наименьший контур, содержащий контур i (или -1)."""
    n = len(loops)
    if n == 0:
        return [], []
    box = np.array([l.bbox for l in loops])
    area = np.array([l.area for l in loops])
    eps = 1e-6
    order = np.argsort(-area, kind="stable")
    parent = [-1] * n
    depth = [0] * n
    for rank, i in enumerate(order):
        mask = ((box[:, 0] <= box[i, 0] + eps) & (box[:, 1] <= box[i, 1] + eps) &
                (box[:, 2] >= box[i, 2] - eps) & (box[:, 3] >= box[i, 3] - eps) &
                (area > area[i]))
        cands = np.nonzero(mask)[0]
        best, best_area = -1, math.inf
        for j in cands:
            if area[j] < best_area and _contains(loops[j], loops[i]):
                best, best_area = int(j), float(area[j])
        parent[i] = best
        depth[i] = 0 if best < 0 else depth[best] + 1
    return parent, depth


def _drop_containers(loops: list[Loop]):
    """Убирает внешние рамки: контуры, внутри которых есть вложенность глубины 2."""
    dropped = 0
    for _ in range(3):
        parent, depth = build_hierarchy(loops)
        bad = set()
        for i, d in enumerate(depth):
            if d == 2:
                bad.add(parent[parent[i]])
        if not bad:
            break
        loops = [l for i, l in enumerate(loops) if i not in bad]
        dropped += len(bad)
    return loops, dropped


# ---------------------------------------------------------------------- детали
def build_parts(raw: RawDrawing, opts: ImportOptions | None = None) -> ImportResult:
    opts = opts or ImportOptions()
    paths = raw.paths
    if opts.layers is not None:
        paths = [p for p in paths if p.layer in opts.layers]
    warnings = list(raw.warnings)

    loops, dangling, branches, tiny, dups = build_loops(paths, opts)
    dropped = 0
    if opts.drop_container:
        loops, dropped = _drop_containers(loops)
    parent, depth = build_hierarchy(loops)

    children: dict[int, list[int]] = defaultdict(list)
    for i, p in enumerate(parent):
        if p >= 0:
            children[p].append(i)

    # Гравировка: «вырез», внутри которого лежит островок с вложенными контурами (кольца, лепестки),
    # на деле не вырезается. Такой вырез и всё внутри него остаются рисунком на детали.
    # (Простая рамка с вырезом и деталью внутри выреза остаётся как есть: две детали.)
    engraved: set[int] = set()
    extras_of: dict[int, list] = defaultdict(list)
    if opts.engrave:
        def collect(i: int) -> list[int]:
            out = []
            for c in children[i]:
                out.append(c)
                out += collect(c)
            return out
        for i in range(len(loops)):
            if depth[i] % 2 == 1 and any(children[c] for c in children[i]):
                if i in engraved:
                    continue
                grp = [i] + collect(i)
                engraved.update(grp)
                extras_of[parent[i]] += [(loops[k].segments, True) for k in sorted(grp, key=lambda k: loops[k].order)]

    parts: list[Part] = []
    part_of_loop: dict[int, Part] = {}
    for i in sorted(range(len(loops)), key=lambda k: loops[k].order):
        if depth[i] % 2 == 0 and i not in engraved:
            holes = [loops[c] for c in sorted(children[i], key=lambda k: loops[k].order) if c not in engraved]
            part = Part(len(parts) + 1, loops[i], holes, list(extras_of.get(i, [])))
            parts.append(part)
            part_of_loop[i] = part

    # открытые линии внутри детали (не в вырезе) — тоже гравировка
    kept_dangling = 0
    if opts.engrave and dangling:
        rest = []
        for d in dangling:
            pts = np.vstack([s.flatten(opts.flatten_tol) for s in d.segments])
            sample = pts[np.linspace(0, len(pts) - 1, min(5, len(pts))).astype(int)]
            owner = None
            for part in parts:
                if all(point_in_poly(q, part.outer.polygon) and
                       not any(point_in_poly(q, h.polygon) for h in part.holes) for q in sample):
                    if owner is None or part.outer.area < owner.outer.area:
                        owner = part
            if owner is None:
                rest.append(d)
            else:
                owner.extras.append((d.segments, False))
                kept_dangling += 1
        dangling = rest

    # подозрение на рамку листа
    if not opts.drop_container:
        for i, d in enumerate(depth):
            if d == 0 and len(children[i]) >= 3 and sum(1 for c in children[i] if children[c]) >= 2:
                warnings.append("Найден контур, внутри которого лежат другие детали (возможно, рамка листа "
                                "или страницы). Включите «Игнорировать внешнюю рамку».")
                break

    eng_total = sum(len(p.extras) for p in parts)
    if eng_total:
        warnings.append(f"Гравировка и линии внутри деталей сохранены: {eng_total} "
                        f"(не вырезаются, идут на слой ENGRAVE).")
    if dangling:
        warnings.append(f"Незамкнутых цепочек линий: {len(dangling)} — они не стали деталями. "
                        f"Увеличьте допуск стыковки или проверьте чертёж.")
    if branches:
        warnings.append(f"Узлов, где сходятся более двух линий: {branches} — контур мог собраться неверно.")
    if dups:
        warnings.append(f"Удалено повторяющихся контуров: {dups}.")
    if dropped:
        warnings.append(f"Исключено внешних рамок: {dropped}.")
    if raw.skipped:
        sk = ", ".join(f"{k}: {v}" for k, v in sorted(raw.skipped.items()))
        warnings.append(f"Пропущены объекты, не влияющие на контуры ({sk}).")

    groups: dict[tuple, list[Part]] = {}
    for p in parts:
        groups.setdefault(p.signature(), []).append(p)
    group_list = [PartGroup(f"Деталь {i + 1}", ps) for i, ps in enumerate(groups.values())]
    for g in group_list:
        for k, p in enumerate(g.parts, 1):
            p.name = f"{g.name}.{k}"

    info = {
        "paths": len(paths),
        "loops": len(loops),
        "parts": len(parts),
        "holes": sum(len(p.holes) for p in parts),
        "groups": len(group_list),
        "dangling": len(dangling),
        "duplicates": dups,
        "tiny": tiny,
        "units": raw.unit_note,
        "layers": raw.layers,
    }
    return ImportResult(raw.path, parts, group_list, warnings, info)
