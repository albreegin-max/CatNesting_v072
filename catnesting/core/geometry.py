"""Геометрические примитивы CatNesting (без зависимости от Qt).

Все сегменты точные: дуги, эллипсы, кубические кривые и NURBS-сплайны хранятся
математически, а в ломаную переводятся только методом flatten(tol) с заданной
погрешностью (мм).
"""
from __future__ import annotations

import math

import numpy as np

TWO_PI = 2.0 * math.pi


# ----------------------------------------------------------------- матрицы 3x3
def mat_identity() -> np.ndarray:
    return np.eye(3)


def mat_translate(tx: float, ty: float) -> np.ndarray:
    m = np.eye(3)
    m[0, 2] = tx
    m[1, 2] = ty
    return m


def mat_scale(sx: float, sy: float | None = None) -> np.ndarray:
    sy = sx if sy is None else sy
    m = np.eye(3)
    m[0, 0] = sx
    m[1, 1] = sy
    return m


def mat_rotate(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def apply_mat(m: np.ndarray, pts) -> np.ndarray:
    pts = np.asarray(pts, float)
    return pts @ m[:2, :2].T + m[:2, 2]


# -------------------------------------------------------------------- сегменты
class Segment:
    """Базовый класс: непрерывный кусок контура от start() до end()."""

    def start(self) -> np.ndarray:
        raise NotImplementedError

    def end(self) -> np.ndarray:
        raise NotImplementedError

    def flatten(self, tol: float) -> np.ndarray:
        """Точки (N,2) от начала до конца включительно; отклонение не более tol."""
        raise NotImplementedError

    def reversed(self) -> "Segment":
        raise NotImplementedError

    def transformed(self, m: np.ndarray) -> "Segment":
        raise NotImplementedError

    def bbox(self) -> tuple[float, float, float, float]:
        raise NotImplementedError

    def length(self) -> float:
        p = self.flatten(0.01)
        return float(np.sum(np.hypot(*np.diff(p, axis=0).T)))


class LineSeg(Segment):
    __slots__ = ("p0", "p1")

    def __init__(self, p0, p1):
        self.p0 = np.asarray(p0, float)
        self.p1 = np.asarray(p1, float)

    def start(self):
        return self.p0

    def end(self):
        return self.p1

    def flatten(self, tol):
        return np.array([self.p0, self.p1])

    def reversed(self):
        return LineSeg(self.p1, self.p0)

    def transformed(self, m):
        return LineSeg(apply_mat(m, self.p0), apply_mat(m, self.p1))

    def bbox(self):
        return (min(self.p0[0], self.p1[0]), min(self.p0[1], self.p1[1]),
                max(self.p0[0], self.p1[0]), max(self.p0[1], self.p1[1]))

    def length(self):
        return float(np.hypot(*(self.p1 - self.p0)))


class EllipseSeg(Segment):
    """Дуга/окружность/эллипс: P(t) = c + u*cos t + v*sin t, t от t0 до t1.

    Для окружности u=(r,0), v=(0,r). Знак (t1 - t0) задаёт направление обхода.
    Любое аффинное преобразование сохраняет эту форму точно.
    """

    __slots__ = ("c", "u", "v", "t0", "t1")

    def __init__(self, c, u, v, t0: float, t1: float):
        self.c = np.asarray(c, float)
        self.u = np.asarray(u, float)
        self.v = np.asarray(v, float)
        self.t0 = float(t0)
        self.t1 = float(t1)

    def point(self, t) -> np.ndarray:
        t = np.atleast_1d(np.asarray(t, float))
        return self.c + np.cos(t)[:, None] * self.u + np.sin(t)[:, None] * self.v

    def start(self):
        return self.point(self.t0)[0]

    def end(self):
        return self.point(self.t1)[0]

    def is_full(self) -> bool:
        return abs(abs(self.t1 - self.t0) - TWO_PI) < 1e-9

    def flatten(self, tol):
        r = max(float(np.hypot(*self.u)), float(np.hypot(*self.v)))
        sweep = abs(self.t1 - self.t0)
        if r <= tol:
            step = math.pi / 2
        else:
            step = 2.0 * math.acos(1.0 - tol / r)
        n = int(math.ceil(sweep / step))
        n = max(n, int(math.ceil(sweep / (math.pi / 4))), 2)
        pts = self.point(np.linspace(self.t0, self.t1, n + 1))
        if self.is_full():
            pts[-1] = pts[0]
        return pts

    def reversed(self):
        return EllipseSeg(self.c, self.u, self.v, self.t1, self.t0)

    def transformed(self, m):
        lin = m[:2, :2]
        return EllipseSeg(apply_mat(m, self.c), lin @ self.u, lin @ self.v, self.t0, self.t1)

    def _in_sweep(self, t: float) -> bool:
        if self.t1 >= self.t0:
            return (t - self.t0) % TWO_PI <= (self.t1 - self.t0) + 1e-12
        return (self.t0 - t) % TWO_PI <= (self.t0 - self.t1) + 1e-12

    def bbox(self):
        cand = [self.t0, self.t1]
        for k in (0, 1):
            t = math.atan2(self.v[k], self.u[k])
            for tt in (t, t + math.pi):
                if self._in_sweep(tt):
                    cand.append(tt)
        pts = self.point(np.array(cand))
        return (float(pts[:, 0].min()), float(pts[:, 1].min()),
                float(pts[:, 0].max()), float(pts[:, 1].max()))


class CubicSeg(Segment):
    __slots__ = ("p0", "p1", "p2", "p3")

    def __init__(self, p0, p1, p2, p3):
        self.p0, self.p1, self.p2, self.p3 = (np.asarray(p, float) for p in (p0, p1, p2, p3))

    def start(self):
        return self.p0

    def end(self):
        return self.p3

    def point(self, t) -> np.ndarray:
        t = np.atleast_1d(np.asarray(t, float))[:, None]
        mt = 1.0 - t
        return (mt ** 3) * self.p0 + 3 * mt * mt * t * self.p1 + 3 * mt * t * t * self.p2 + (t ** 3) * self.p3

    def flatten(self, tol):
        d1 = self.p0 - 2 * self.p1 + self.p2
        d2 = self.p1 - 2 * self.p2 + self.p3
        m = max(float(np.hypot(*d1)), float(np.hypot(*d2)))
        n = max(2, int(math.ceil(math.sqrt(0.75 * m / max(tol, 1e-9)))))
        return self.point(np.linspace(0.0, 1.0, n + 1))

    def reversed(self):
        return CubicSeg(self.p3, self.p2, self.p1, self.p0)

    def transformed(self, m):
        return CubicSeg(*(apply_mat(m, p) for p in (self.p0, self.p1, self.p2, self.p3)))

    def bbox(self):
        ts = [0.0, 1.0]
        d0, d1, d2 = self.p1 - self.p0, self.p2 - self.p1, self.p3 - self.p2
        qa, qb, qc = d0 - 2 * d1 + d2, 2 * (d1 - d0), d0
        for k in (0, 1):
            a, b, c = qa[k], qb[k], qc[k]
            if abs(a) < 1e-14:
                if abs(b) > 1e-14:
                    ts.append(-c / b)
            else:
                disc = b * b - 4 * a * c
                if disc >= 0:
                    s = math.sqrt(disc)
                    ts += [(-b + s) / (2 * a), (-b - s) / (2 * a)]
        ts = [t for t in ts if 0.0 <= t <= 1.0]
        pts = self.point(np.array(ts))
        return (float(pts[:, 0].min()), float(pts[:, 1].min()),
                float(pts[:, 0].max()), float(pts[:, 1].max()))


# ---------------------------------------------------------------- NURBS-сплайн
def _find_span(n: int, p: int, u: float, knots) -> int:
    if u >= knots[n + 1]:
        return n
    if u <= knots[p]:
        return p
    lo, hi = p, n + 1
    mid = (lo + hi) // 2
    while u < knots[mid] or u >= knots[mid + 1]:
        if u < knots[mid]:
            hi = mid
        else:
            lo = mid
        mid = (lo + hi) // 2
    return mid


def _basis(span: int, u: float, p: int, knots) -> list[float]:
    nb = [0.0] * (p + 1)
    nb[0] = 1.0
    left = [0.0] * (p + 1)
    right = [0.0] * (p + 1)
    for j in range(1, p + 1):
        left[j] = u - knots[span + 1 - j]
        right[j] = knots[span + j] - u
        saved = 0.0
        for r in range(j):
            denom = right[r + 1] + left[j - r]
            temp = nb[r] / denom if denom != 0.0 else 0.0
            nb[r] = saved + right[r + 1] * temp
            saved = left[j - r] * temp
        nb[j] = saved
    return nb


def clamped_uniform_knots(n_ctrl: int, degree: int) -> np.ndarray:
    inner = n_ctrl - degree - 1
    mid = np.arange(1, inner + 1, dtype=float) if inner > 0 else np.array([])
    return np.concatenate([np.zeros(degree + 1), mid, np.full(degree + 1, float(max(inner + 1, 1)))])


class SplineSeg(Segment):
    """NURBS-кривая (DXF SPLINE, рациональная при наличии весов)."""

    def __init__(self, degree: int, ctrl, knots, weights=None):
        self.degree = int(degree)
        self.ctrl = np.asarray(ctrl, float)
        self.knots = np.asarray(knots, float)
        self.weights = None if weights is None else np.asarray(weights, float)

    @property
    def domain(self) -> tuple[float, float]:
        return float(self.knots[self.degree]), float(self.knots[len(self.ctrl)])

    def point(self, u: float) -> np.ndarray:
        n = len(self.ctrl) - 1
        p = self.degree
        span = _find_span(n, p, u, self.knots)
        nb = _basis(span, u, p, self.knots)
        x = y = w = 0.0
        for i in range(p + 1):
            idx = span - p + i
            wt = 1.0 if self.weights is None else self.weights[idx]
            c = nb[i] * wt
            x += c * self.ctrl[idx][0]
            y += c * self.ctrl[idx][1]
            w += c
        return np.array([x / w, y / w])

    def start(self):
        return self.point(self.domain[0])

    def end(self):
        return self.point(self.domain[1])

    def flatten(self, tol):
        u0, u1 = self.domain
        nseg = max(8, 4 * len(self.ctrl))
        while True:
            ts = np.linspace(u0, u1, nseg + 1)
            pts = np.array([self.point(t) for t in ts])
            mids = np.array([self.point(t) for t in (ts[:-1] + ts[1:]) / 2.0])
            chord_mid = (pts[:-1] + pts[1:]) / 2.0
            dev = float(np.max(np.hypot(*(mids - chord_mid).T)))
            if dev <= tol or nseg >= 8192:
                return pts
            nseg *= 2

    def reversed(self):
        u0, u1 = float(self.knots[0]), float(self.knots[-1])
        knots = (u0 + u1) - self.knots[::-1]
        w = None if self.weights is None else self.weights[::-1]
        return SplineSeg(self.degree, self.ctrl[::-1], knots, w)

    def transformed(self, m):
        return SplineSeg(self.degree, apply_mat(m, self.ctrl), self.knots, self.weights)

    def bbox(self):
        pts = self.flatten(1e-3)
        return (float(pts[:, 0].min()), float(pts[:, 1].min()),
                float(pts[:, 0].max()), float(pts[:, 1].max()))


# ----------------------------------------------------------- построение сегментов
def circle_seg(c, r: float) -> EllipseSeg:
    return EllipseSeg(c, (r, 0.0), (0.0, r), 0.0, TWO_PI)


def arc_seg(c, r: float, a0_deg: float, a1_deg: float) -> EllipseSeg:
    """Дуга DXF: от a0 к a1 против часовой стрелки."""
    t0 = math.radians(a0_deg)
    t1 = math.radians(a1_deg)
    while t1 <= t0:
        t1 += TWO_PI
    return EllipseSeg(c, (r, 0.0), (0.0, r), t0, t1)


def bulge_seg(p0, p1, bulge: float) -> Segment:
    """Сегмент полилинии: прямая или дуга по выпуклости (bulge = tan(угол/4))."""
    p0 = np.asarray(p0, float)
    p1 = np.asarray(p1, float)
    if abs(bulge) < 1e-12:
        return LineSeg(p0, p1)
    d = float(np.hypot(*(p1 - p0)))
    theta = 4.0 * math.atan(bulge)
    r = d / (2.0 * math.sin(abs(theta) / 2.0))
    mid = (p0 + p1) / 2.0
    chord = (p1 - p0) / d
    left = np.array([-chord[1], chord[0]])
    centre = mid + left * d * (1.0 - bulge * bulge) / (4.0 * bulge)
    a0 = math.atan2(*(p0 - centre)[::-1])
    return EllipseSeg(centre, (r, 0.0), (0.0, r), a0, a0 + theta)


def polyline_segments(pts, bulges=None, closed: bool = False) -> list[Segment]:
    pts = [np.asarray(p, float) for p in pts]
    n = len(pts)
    if bulges is None:
        bulges = [0.0] * n
    segs: list[Segment] = []
    count = n if closed else n - 1
    for i in range(count):
        a, b = pts[i], pts[(i + 1) % n]
        if float(np.hypot(*(b - a))) < 1e-12:
            continue
        segs.append(bulge_seg(a, b, bulges[i]))
    return segs


def catmull_rom_segments(points, closed: bool = False) -> list[Segment]:
    """Кривая через точки (fit points сплайна) как цепочка кубических кривых."""
    p = [np.asarray(q, float) for q in points]
    n = len(p)
    if n < 2:
        return []
    segs: list[Segment] = []
    count = n if closed else n - 1
    for i in range(count):
        def get(k):
            return p[k % n] if closed else p[min(max(k, 0), n - 1)]
        p0, p1, p2, p3 = get(i - 1), get(i), get(i + 1), get(i + 2)
        segs.append(CubicSeg(p1, p1 + (p2 - p0) / 6.0, p2 - (p3 - p1) / 6.0, p2))
    return segs


# ------------------------------------------------------------------- полигоны
def poly_area(p: np.ndarray) -> float:
    """Площадь со знаком (против часовой стрелки — положительная)."""
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def poly_perimeter(p: np.ndarray) -> float:
    d = np.roll(p, -1, axis=0) - p
    return float(np.sum(np.hypot(d[:, 0], d[:, 1])))


def point_in_poly(pt, poly: np.ndarray) -> bool:
    x, y = float(pt[0]), float(pt[1])
    xs, ys = poly[:, 0], poly[:, 1]
    xs2, ys2 = np.concatenate((xs[1:], xs[:1])), np.concatenate((ys[1:], ys[:1]))
    cond = (ys > y) != (ys2 > y)
    if not cond.any():
        return False
    dy = ys2[cond] - ys[cond]
    xint = xs[cond] + (y - ys[cond]) * (xs2[cond] - xs[cond]) / dy
    return bool(np.count_nonzero(x < xint) % 2 == 1)


def union_bbox(boxes) -> tuple[float, float, float, float]:
    b = np.array(list(boxes), float)
    return float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 2].max()), float(b[:, 3].max())
