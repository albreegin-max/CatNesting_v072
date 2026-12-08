"""Раскладка деталей по реальным контурам (True Shape Nesting). Без зависимости от Qt.

Как это работает
1. Лист представлен растровой сеткой (шаг settings.resolution, мм). Занятые детали
   расширяются на зазор, и свободные клетки (включая отверстия и вырезы других деталей)
   ищутся быстрой корреляцией (FFT) маски детали с картой занятости.
2. Каждая найденная позиция проверяется ТОЧНО по контурам: расстояние между границами,
   отсутствие пересечений и вложений «в тело» детали, границы листа и отступ от края.
3. После проверки деталь «досдвигается» влево и вниз мелкими шагами до реального зазора.
4. Прогоняется несколько стратегий порядка деталей; возвращаются все варианты, лучший первым.
"""
from __future__ import annotations

import math
import multiprocessing
import os
import random
import time
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw
from scipy import fft as sfft
from scipy import ndimage
from scipy.spatial import cKDTree

from ..core.geometry import apply_mat, mat_rotate, mat_translate, point_in_poly
from ..core.model import Part, PartGroup
from ..core.project import SheetSettings


# ------------------------------------------------------------------ результат
@dataclass
class PlacedPart:
    group_index: int
    group: PartGroup
    part: Part
    angle: float
    matrix: np.ndarray      # исходная геометрия -> координаты листа (мм)
    bbox: tuple


@dataclass
class NestSheet:
    index: int
    width: float
    height: float
    margin: float
    placed: list = field(default_factory=list)

    @property
    def used_area(self) -> float:
        return sum(p.part.area for p in self.placed)

    @property
    def extent_area(self) -> float:
        """Площадь прямоугольника, занятого деталями (от угла поля раскладки)."""
        if not self.placed:
            return 0.0
        return \
            (max(p.bbox[2] for p in self.placed) - self.margin) * (max(p.bbox[3] for p in self.placed) - self.margin)


@dataclass
class NestResult:
    strategy: str
    sheets: list
    unplaced: list          # [(PartGroup, количество, причина)]
    settings: SheetSettings
    requested: int
    stats: dict = field(default_factory=dict)
    _verify: object = None
    manual_note: object = None      # после ручной правки проверка не пересчитывается

    @property
    def verify(self):
        """Независимая проверка раскладки. Считается лениво, при первом обращении (около секунды на лист):
        для вариантов, которые никто не открывал, она не нужна."""
        if self._verify is None and not self.manual_note:
            self._verify = verify_result(self)
        return self._verify

    @verify.setter
    def verify(self, value):
        self._verify = value

    @property
    def placed_count(self) -> int:
        return sum(len(s.placed) for s in self.sheets)


def compute_stats(sheets, settings: SheetSettings, requested: int) -> dict:
    n = len(sheets)
    placed = sum(len(s.placed) for s in sheets)
    used = sum(s.used_area for s in sheets)
    usable_total = n * settings.usable_w * settings.usable_h
    # плотность по занятой области: полные листы целиком + у последнего листа только занятый прямоугольник
    occupied = (n - 1) * settings.usable_w * settings.usable_h + (sheets[-1].extent_area if n else 0.0)
    return {
        "density": (100.0 * used / occupied) if occupied > 0 else 0.0,
        "sheets": n,
        "placed": placed,
        "requested": requested,
        "parts_area": used,
        "sheet_area": n * settings.width * settings.height,
        "usable_area": usable_total,
        "waste_area": max(0.0, usable_total - used),
        "utilization": (100.0 * used / usable_total) if usable_total > 0 else 0.0,
    }


# ------------------------------------------------------------ вспомогательное
def auto_angles(part: Part, limit: int = 20) -> list[float]:
    """Углы для свободного вращения: 0/90/180/270 и углы, при которых самые длинные стороны
    выпуклой оболочки детали ложатся вдоль осей листа (так косые и наклонные детали встают ровно)."""
    cached = getattr(part, "_auto_angles", None)
    if cached is not None:
        return cached
    angles = [0.0, 90.0, 180.0, 270.0]
    try:
        from scipy.spatial import ConvexHull
        pts = part.outer.polygon
        hp = pts[ConvexHull(pts).vertices]
        e = np.roll(hp, -1, axis=0) - hp
        length = np.hypot(e[:, 0], e[:, 1])
        theta = np.degrees(np.arctan2(e[:, 1], e[:, 0]))
        for i in np.argsort(-length)[:4]:
            if length[i] < 1e-6:
                continue
            for k in range(4):
                a = float((-theta[i] + 90.0 * k) % 360.0)
                if all(min(abs(a - b), 360.0 - abs(a - b)) > 1.0 for b in angles):
                    angles.append(round(a, 3))
    except Exception:  # noqa: BLE001 — вырожденная оболочка: остаются углы, кратные 90°
        pass
    angles = angles[:limit]
    part._auto_angles = angles
    return angles


def allowed_angles(g: PartGroup, settings: SheetSettings, step: float = 15.0) -> list[float]:
    mode = 3 if settings.free_rotation else g.rotation
    if mode <= 0:
        return [0.0]
    if settings.keep_texture and g.grain:
        return [0.0, 180.0]          # направление волокон сохраняется
    if mode == 1:
        return [0.0, 180.0]
    if mode == 2:
        return [0.0, 90.0, 180.0, 270.0]
    base = list(auto_angles(g.sample))
    k = 0.0
    while k < 360.0 - 1e-6:           # равномерная сетка углов: дуги и скобы сцепляются под любым наклоном
        if all(min(abs(k - b), 360.0 - abs(k - b)) > 1.0 for b in base):
            base.append(k)
        k += step
    return base


def _densify(poly: np.ndarray, step: float) -> np.ndarray:
    q = np.roll(poly, -1, axis=0)
    seg = q - poly
    length = np.hypot(seg[:, 0], seg[:, 1])
    n = np.maximum(1, np.ceil(length / step)).astype(int)
    idx = np.repeat(np.arange(len(poly)), n)
    start = np.cumsum(n) - n
    t = (np.arange(n.sum()) - np.repeat(start, n)) / np.repeat(n, n)
    return poly[idx] + seg[idx] * t[:, None]


def _raster(loops, extent_w: float, extent_h: float, r: float, ox: float = 0.0, oy: float = 0.0,
            sup: int = 4) -> np.ndarray:
    """Консервативная маска: клетка занята, если до неё дотрагивается деталь."""
    w = max(1, int(math.ceil((extent_w) / r - 1e-9)))
    h = max(1, int(math.ceil((extent_h) / r - 1e-9)))
    img = Image.new("L", (w * sup, h * sup), 0)
    d = ImageDraw.Draw(img)
    k = sup / r

    def pts(p):
        return [((float(x) + ox) * k, (float(y) + oy) * k) for x, y in p]

    d.polygon(pts(loops[0]), fill=255, outline=255)
    for hole in loops[1:]:
        d.polygon(pts(hole), fill=0, outline=255)
    arr = np.asarray(img) > 0
    return arr.reshape(h, sup, w, sup).any(axis=(1, 3))


def _in_solid(pt, loops) -> bool:
    if not point_in_poly(pt, loops[0]):
        return False
    return not any(point_in_poly(pt, h) for h in loops[1:])


class Orient:
    """Деталь, повёрнутая на угол: локальные контуры (bbox в нуле), маска, образцы границы."""

    def __init__(self, part: Part, angle: float, r: float, sample_step: float):
        R = mat_rotate(math.radians(angle))
        loops = [part.outer.polygon] + [h.polygon for h in part.holes]
        rot = [apply_mat(R, p) for p in loops]
        mn = rot[0].min(axis=0)
        mx = rot[0].max(axis=0)
        self.loops = [p - mn for p in rot]
        self.bw = float(mx[0] - mn[0])
        self.bh = float(mx[1] - mn[1])
        self.base = mat_translate(-mn[0], -mn[1]) @ R
        self.angle = angle
        self.r = r
        self.mask = _raster(self.loops, self.bw, self.bh, r)
        self.samples = np.vstack([_densify(p, sample_step) for p in self.loops])
        self.first_pts = [p[0] for p in self.loops]
        self.mf = None          # (ключ размера, спектр маски) — кэш для быстрого поиска позиций


class _Item:
    __slots__ = ("gi", "orient", "x", "y", "bbox", "pts", "loops")

    def __init__(self, gi, orient: Orient, x, y):
        self.gi = gi
        self.orient = orient
        self.x, self.y = x, y
        self.bbox = (x, y, x + orient.bw, y + orient.bh)
        self.pts = orient.samples + (x, y)
        self.loops = [p + (x, y) for p in orient.loops]


class _Sheet:
    def __init__(self, H: int, W: int):
        self.blocked = np.zeros((H, W), dtype=np.float32)
        self.fcache: dict = {}  # спектры карты занятости по размерам окна (общие для всех углов детали)
        self.items: list[_Item] = []
        self.fail: set = set()
        self.cur_r = 0          # правая граница занятой области, клеток
        self.cur_t = 0          # верхняя граница занятой области, клеток


# ------------------------------------------------------------------- движок
class _Engine:
    def __init__(self, groups: list[PartGroup], settings: SheetSettings):
        self.groups = groups
        self.s = settings
        self.r = max(0.5, settings.resolution)
        self.need = max(settings.eff_gap, 0.05)
        self.rad = self.need / self.r + 0.9           # радиус блокировки в клетках (с запасом)
        self.uw, self.uh = settings.usable_w, settings.usable_h
        self.W = int(math.ceil(self.uw / self.r - 1e-9))
        self.H = int(math.ceil(self.uh / self.r - 1e-9))
        self.sample_step = min(1.5, max(0.4, self.need / 3.0))
        self.orients: dict = {}
        self._mf_lru: dict = {}           # ограничение памяти под спектры масок
        pieces = sum(g.qty for g in groups if g.enabled)
        self.angle_step = 15.0 if pieces <= 40 else 30.0 if pieces <= 120 else 45.0

    def orient(self, gi: int, angle: float) -> Orient:
        key = (gi, angle)
        o = self.orients.get(key)
        if o is None:
            o = Orient(self.groups[gi].sample, angle, self.r, self.sample_step)
            smp = self.groups[gi].sample
            o.maxdim = int(math.ceil(math.hypot(smp.width, smp.height) / self.r)) + 3   # любой угол влезает
            self.orients[key] = o
        return o

    # ---- точная проверка
    def _neighbors(self, sh: _Sheet, box, infl):
        if not sh.items:
            return None, []
        bb = np.array([it.bbox for it in sh.items])
        m = ((bb[:, 0] <= box[2] + infl) & (bb[:, 2] >= box[0] - infl) &
             (bb[:, 1] <= box[3] + infl) & (bb[:, 3] >= box[1] - infl))
        ids = np.flatnonzero(m)
        if len(ids) == 0:
            return None, []
        items = [sh.items[i] for i in ids]
        tree = cKDTree(np.vstack([it.pts for it in items]))
        return tree, items

    def _exact_ok(self, o: Orient, x: float, y: float, tree, items) -> bool:
        eps = 1e-6
        if x < -eps or y < -eps or x + o.bw > self.uw + eps or y + o.bh > self.uh + eps:
            return False
        if tree is None:
            return True
        d, _ = tree.query(o.samples + (x, y), distance_upper_bound=self.need)
        if np.isfinite(d).any():
            return False
        box = (x, y, x + o.bw, y + o.bh)
        new_loops = None
        for it in items:
            b = it.bbox
            if b[0] > box[2] or b[2] < box[0] or b[1] > box[3] or b[3] < box[1]:
                continue
            if new_loops is None:
                new_loops = [p + (x, y) for p in o.loops]
            for pt in o.first_pts:
                if _in_solid(pt + (x, y), it.loops):
                    return False
            for lp in it.loops:
                if _in_solid(lp[0], new_loops):
                    return False
        return True

    # ---- размещение одной детали на одном листе
    def _candidates(self, sh: _Sheet, o: Orient, limit: int = 10):
        h, w = o.mask.shape
        if h > self.H or w > self.W:
            return []
        imax = min(self.H - h, int(math.floor((self.uh - o.bh) / self.r + 1e-9)))
        jmax = min(self.W - w, int(math.floor((self.uw - o.bw) / self.r + 1e-9)))
        if imax < 0 or jmax < 0:
            return []
        # Справа и выше уже занятой области позиции только хуже (прямоугольник раскладки растёт),
        # поэтому сначала ищем лишь рядом с ней — это в разы быстрее; если не нашлось, ищем по всему листу.
        pad = int(math.ceil(self.rad)) + 2
        sub = None
        near = (min(imax, sh.cur_t + pad), min(jmax, sh.cur_r + pad))
        # окно поиска округляется вверх кратно 32 клеткам: один и тот же спектр карты служит всем углам детали,
        # а спектр маски повторно используется, пока окно не вырастет до следующего шага
        B = 32
        win_near = (min(self.H, -(-(sh.cur_t + pad + o.maxdim) // B) * B),
                    min(self.W, -(-(sh.cur_r + pad + o.maxdim) // B) * B))
        for (ilim, jlim), (R, C) in ((near, win_near), ((imax, jmax), (self.H, self.W))):
            corr = self._correlate(sh, o, R, C)
            sub = corr[:ilim + 1, :jlim + 1] < 0.5
            if sub.any() or (ilim, jlim) == (imax, jmax):
                break
        idx = np.flatnonzero(sub)
        if idx.size == 0:
            return []
        ii, jj = np.unravel_index(idx, sub.shape)
        # цель — как можно меньший прямоугольник, занятый раскладкой (плотная компоновка)
        nr = np.maximum(sh.cur_r, jj + w).astype(np.float64)
        nt = np.maximum(sh.cur_t, ii + h).astype(np.float64)
        score = nr * nt + 1e-3 * (jj + 0.5 * ii)
        k = min(limit, len(score))
        sel = np.argpartition(score, k - 1)[:k]
        sel = sel[np.argsort(score[sel])]
        return [(float(score[s]), int(ii[s]), int(jj[s])) for s in sel]

    def _correlate(self, sh: _Sheet, o: Orient, R: int, C: int) -> np.ndarray:
        """Корреляция маски детали с картой занятости в окне R x C (FFT, float32). Возвращает значения для
        всех допустимых смещений (i <= R-h, j <= C-w): 0 — деталь целиком в свободном месте."""
        fr, fc = sfft.next_fast_len(R, real=True), sfft.next_fast_len(C, real=True)
        key = (R, C)
        fb = sh.fcache.get(key)
        if fb is None:
            if len(sh.fcache) > 6:
                sh.fcache.clear()
            fb = sfft.rfft2(sh.blocked[:R, :C], s=(fr, fc))
            sh.fcache[key] = fb
        if o.mf is None or o.mf[0] != key:
            fm = np.conj(sfft.rfft2(o.mask.astype(np.float32), s=(fr, fc)))
            o.mf = (key, fm)
            self._mf_lru.pop(id(o), None)
            self._mf_lru[id(o)] = o
            while len(self._mf_lru) > 80:
                old = self._mf_lru.pop(next(iter(self._mf_lru)))
                old.mf = None
        h, w = o.mask.shape
        return sfft.irfft2(fb * o.mf[1], s=(fr, fc))[:R - h + 1, :C - w + 1]

    def _compact(self, sh: _Sheet, o: Orient, x: float, y: float):
        """Досдвиг влево и вниз до реального зазора. Путь ограничен cap, и соседи выбираются
        с запасом на весь этот путь — иначе деталь могла бы проскочить мимо непроверенной соседки."""
        cap = 8.0 * self.r
        box = (x, y, x + o.bw, y + o.bh)
        tree, items = self._neighbors(sh, box, self.need + cap + 2.0 * self.r)
        steps = [self.r / (2 ** k) for k in range(0, 5)]
        moved = {0: 0.0, 1: 0.0}
        for _ in range(2):
            for dx, dy, ax in ((-1, 0, 0), (0, -1, 1)):
                for st in steps:
                    for _n in range(12):
                        if moved[ax] + st > cap + 1e-9:
                            break
                        nx, ny = x + dx * st, y + dy * st
                        if self._exact_ok(o, nx, ny, tree, items):
                            x, y = nx, ny
                            moved[ax] += st
                        else:
                            break
        return x, y

    def _commit(self, sh: _Sheet, gi: int, o: Orient, x: float, y: float):
        sh.items.append(_Item(gi, o, x, y))
        sh.fcache.clear()                       # карта занятости изменилась
        sh.cur_r = max(sh.cur_r, int(math.ceil((x + o.bw) / self.r - 1e-9)))
        sh.cur_t = max(sh.cur_t, int(math.ceil((y + o.bh) / self.r - 1e-9)))
        j0, i0 = int(math.floor(x / self.r)), int(math.floor(y / self.r))
        fx, fy = x - j0 * self.r, y - i0 * self.r
        mask = _raster(o.loops, o.bw + fx, o.bh + fy, self.r, fx, fy)
        h, w = mask.shape
        pad = int(math.ceil(self.rad)) + 1
        patch = np.zeros((h + 2 * pad, w + 2 * pad), dtype=bool)
        patch[pad:pad + h, pad:pad + w] = mask
        blocked = ndimage.distance_transform_edt(~patch) <= self.rad
        ys, xs = i0 - pad, j0 - pad
        y0, x0 = max(0, ys), max(0, xs)
        y1, x1 = min(self.H, ys + blocked.shape[0]), min(self.W, xs + blocked.shape[1])
        if y1 > y0 and x1 > x0:
            part = blocked[y0 - ys:y1 - ys, x0 - xs:x1 - xs]
            region = sh.blocked[y0:y1, x0:x1]
            np.maximum(region, part.astype(np.float32), out=region)

    def try_place(self, sh: _Sheet, gi: int) -> bool:
        key = gi
        if key in sh.fail:
            return False
        g = self.groups[gi]
        found = []
        for ang in allowed_angles(g, self.s, self.angle_step):
            o = self.orient(gi, ang)
            cands = self._candidates(sh, o)
            if cands:
                found.append((cands[0][0], ang, o, cands))
        found.sort(key=lambda t: t[0])
        for _, ang, o, cands in found:
            for _score, i, j in cands:
                x, y = j * self.r, i * self.r
                tree, items = self._neighbors(sh, (x, y, x + o.bw, y + o.bh), self.need + 1.0)
                if not self._exact_ok(o, x, y, tree, items):
                    continue
                x, y = self._compact(sh, o, x, y)
                self._commit(sh, gi, o, x, y)
                return True
        sh.fail.add(key)
        return False

    # ---- один прогон
    def run(self, order: list[int], name: str, progress=None, cancel=None) -> NestResult:
        s = self.s
        sheets: list[_Sheet] = []
        unplaced: dict[int, list] = {}
        too_big: set[int] = set()
        total = sum(self.groups[gi].qty for gi in order)
        done = 0
        for gi in order:
            g = self.groups[gi]
            for _ in range(g.qty):
                if cancel and cancel():
                    raise InterruptedError
                done += 1
                if progress and done % 3 == 0:
                    progress(done / max(1, total))
                if gi in too_big:
                    unplaced[gi][0] += 1
                    continue
                placed = False
                for sh in sheets:
                    if self.try_place(sh, gi):
                        placed = True
                        break
                if placed:
                    continue
                if s.count > 0 and len(sheets) >= s.count:
                    unplaced.setdefault(gi, [0, "не хватило листов"])[0] += 1
                    continue
                sh = _Sheet(self.H, self.W)
                if self.try_place(sh, gi):
                    sheets.append(sh)
                else:
                    too_big.add(gi)
                    unplaced[gi] = [1, "деталь не помещается на лист"]
        return self._finish(sheets, unplaced, name)

    def _finish(self, sheets, unplaced, name) -> NestResult:
        s = self.s
        out = []
        requested = sum(g.qty for g in self.groups)
        for k, sh in enumerate(sheets, 1):
            ns = NestSheet(k, s.width, s.height, s.margin)
            for it in sh.items:
                g = self.groups[it.gi]
                m = mat_translate(s.margin + it.x, s.margin + it.y) @ it.orient.base
                bb = (s.margin + it.x, s.margin + it.y, s.margin + it.x + it.orient.bw, s.margin + it.y + it.orient.bh)
                ns.placed.append(PlacedPart(it.gi, g, g.sample, it.orient.angle, m, bb))
            out.append(ns)
        un = [(self.groups[gi], n, why) for gi, (n, why) in unplaced.items()]
        res = NestResult(name, out, un, s, requested)
        res.stats = compute_stats(out, s, requested)
        return res


# --------------------------------------------------------------- стратегии
def _strategies(groups: list[PartGroup], count: int):
    idx = list(range(len(groups)))

    def by(keyf):
        return sorted(idx, key=keyf)

    st = [
        ("по площади", by(lambda i: -groups[i].sample.outer.area)),
        ("по длинной стороне", by(lambda i: -max(groups[i].width, groups[i].height))),
        ("по периметру", by(lambda i: -groups[i].sample.perimeter)),
        ("по ширине", by(lambda i: -groups[i].width)),
        ("по высоте", by(lambda i: -groups[i].height)),
    ]
    rng = random.Random(12345)
    k = 1
    while len(st) < count:
        order = by(lambda i: -groups[i].sample.outer.area * rng.uniform(0.55, 1.45))
        st.append((f"случайный порядок {k}", order))
        k += 1
    return st[:max(1, count)]


def nest(entries: list[PartGroup], settings: SheetSettings, progress=None, cancel=None) -> list[NestResult]:
    """Возвращает список вариантов раскладки, лучший первым.

    entries — позиции (PartGroup); индекс в списке = номер позиции на чертеже.
    Позиции с qty=0 или enabled=False пропускаются.
    """
    groups = list(entries)
    active = [i for i, g in enumerate(groups) if g.enabled and g.qty > 0]
    strategies = _strategies([groups[i] for i in active], settings.variants)
    jobs = [(name, [active[i] for i in order_local]) for name, order_local in strategies]
    nv = len(jobs)
    workers = settings.workers if settings.workers > 0 else (os.cpu_count() or 1)
    workers = max(1, min(workers, nv))
    results = None
    if workers > 1:
        try:
            results = _nest_parallel(groups, settings, jobs, workers, progress, cancel)
        except InterruptedError:
            raise
        except Exception:  # noqa: BLE001 — нет процессов/ограничения системы: считаем в одном
            results = None
    if results is None:
        eng = _Engine(groups, settings)
        results = []
        for v, (name, order) in enumerate(jobs):
            def cb(f, v=v, name=name):
                if progress:
                    progress((v + f) / nv, f"Вариант {v + 1} из {nv}: {name}")

            res = eng.run(order, name, cb, cancel)
            results.append(res)
            if progress:
                progress((v + 1) / nv, f"Вариант {v + 1} из {nv} готов")
    results.sort(key=lambda r: (sum(n for _, n, _ in r.unplaced), r.stats["sheets"],
                                r.sheets[-1].extent_area if r.sheets else 0.0))
    return results


# ------------------------------------------------------ параллельный расчёт
_W: dict = {}


def _w_init(groups, settings, prog, cancel):
    _W["eng"] = _Engine(groups, settings)
    _W["prog"] = prog
    _W["cancel"] = cancel


def _w_run(v: int, name: str, order: list):
    prog, cancel = _W["prog"], _W["cancel"]

    def cb(f):
        prog[v] = f

    res = _W["eng"].run(order, name, cb, lambda: cancel.value == 1)
    prog[v] = 1.0
    return res


def _nest_parallel(groups, settings, jobs, workers, progress, cancel):
    """Варианты раскладки считаются одновременно в отдельных процессах (по одному на ядро)."""
    from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
    ctx = multiprocessing.get_context("spawn")
    nv = len(jobs)
    prog = ctx.Array("d", nv, lock=False)
    flag = ctx.Value("i", 0, lock=False)
    ex = ProcessPoolExecutor(max_workers=workers, mp_context=ctx, initializer=_w_init,
                             initargs=(groups, settings, prog, flag))
    try:
        futs = [ex.submit(_w_run, v, name, order) for v, (name, order) in enumerate(jobs)]
        pending = set(futs)
        while pending:
            done, pending = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
            for f in done:
                f.result()                      # ошибка в процессе -> исключение, сработает запасной путь
            if cancel and cancel():
                flag.value = 1
                for f in pending:
                    f.cancel()
                raise InterruptedError
            if progress:
                finished = sum(1 for f in futs if f.done())
                progress(sum(prog) / nv, f"Готово вариантов: {finished} из {nv} (процессов: {workers})")
        results = [f.result() for f in futs]
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    for r in results:                           # вернуть ссылки на исходные объекты позиций
        for sh in r.sheets:
            for p in sh.placed:
                p.group = groups[p.group_index]
                p.part = p.group.sample
        r.unplaced = [(groups[groups.index(g)] if g in groups else g, n, why) for g, n, why in r.unplaced]
    return results


# -------------------------------------------------------- независимая проверка
def verify_result(res: NestResult) -> dict:
    """Независимая проверка: выход за границы, пересечения, минимальное расстояние.

    Использует свою растеризацию (0,5 мм) и плотные точки границ, а не данные движка.
    """
    s = res.settings
    problems = []
    min_dist = math.inf
    for sh in res.sheets:
        polys = []
        for p in sh.placed:
            loops = [apply_mat(p.matrix, lp.polygon) for lp in [p.part.outer] + p.part.holes]
            polys.append((p, loops))
            allp = loops[0]
            if (allp[:, 0].min() < s.margin - 0.01 or allp[:, 1].min() < s.margin - 0.01 or
                    allp[:, 0].max() > s.width - s.margin + 0.01 or allp[:, 1].max() > s.height - s.margin + 0.01):
                problems.append(f"лист {sh.index}: деталь {p.group_index + 1} выходит за поле раскладки")
        # перекрытия по растру
        res_mm = 0.5
        OFF = 4                                   # запас пикселей, чтобы деталь у края листа не выходила за растр
        W, H = int(sh.width / res_mm) + 2 * OFF, int(sh.height / res_mm) + 2 * OFF
        canvas = np.zeros((H, W), dtype=np.uint8)
        for p, loops in polys:
            x0, y0 = loops[0].min(axis=0)
            x1, y1 = loops[0].max(axis=0)
            gx, gy = int(x0 / res_mm) + OFF - 1, int(y0 / res_mm) + OFF - 1
            w, h = int((x1 - x0) / res_mm) + 4, int((y1 - y0) / res_mm) + 4
            img = Image.new("L", (w, h), 0)
            d = ImageDraw.Draw(img)
            sc = lambda q: [((float(a) / res_mm + OFF - gx), (float(b) / res_mm + OFF - gy)) for a, b in q]
            d.polygon(sc(loops[0]), fill=1)
            for hole in loops[1:]:
                d.polygon(sc(hole), fill=0)
            arr = np.asarray(img)
            canvas[gy:gy + h, gx:gx + w] += arr
        if (canvas > 1).any():
            problems.append(f"лист {sh.index}: пересечение деталей ({int((canvas > 1).sum())} пикс.)")
        # расстояния
        dense = [np.vstack([_densify(lp, 0.5) for lp in loops]) for _, loops in polys]
        bbs = np.array([p.bbox for p, _ in polys]) if polys else np.zeros((0, 4))
        need = s.eff_gap
        for a in range(len(polys)):
            for b in range(a + 1, len(polys)):
                A, B = bbs[a], bbs[b]
                if A[0] > B[2] + need + 1 or B[0] > A[2] + need + 1 or A[1] > B[3] + need + 1 or B[1] > A[3] + need + 1:
                    continue
                d, _ = cKDTree(dense[b]).query(dense[a])
                m = float(d.min())
                min_dist = min(min_dist, m)
                if m < need - 0.15:
                    problems.append(f"лист {sh.index}: зазор {m:.2f} мм между позициями "
                                    f"{polys[a][0].group_index + 1} и {polys[b][0].group_index + 1} (нужно {need:g})")
    return {"ok": not problems, "problems": problems, "min_distance": None if math.isinf(min_dist) else min_dist}
