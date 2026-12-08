"""Упрощение контуров при экспорте: меньше узлов при той же форме.

Серии коротких прямых отрезков (так часто выгружают кривые БАЗИС и другие CAD) заменяются:
  * одной линией, если отрезки лежат на прямой (отклонение не больше tol/2);
  * несколькими кубическими кривыми Безье (алгоритм Шнайдера), если это плавная кривая;
углы (поворот больше CORNER_DEG) сохраняются острыми. Дуги, эллипсы, сплайны и готовые
кривые не трогаются. Отклонение от исходного контура не превышает tol (мм).
"""
from __future__ import annotations

import math

import numpy as np

from ..core.geometry import CubicSeg, LineSeg

CORNER_DEG = 28.0
CORNER_SPAN = 1.5      # мм: на каком расстоянии измеряется поворот в узле


# --------------------------------------------------------- подгонка кривой
def _unit(v):
    n = float(np.hypot(*v))
    return v / n if n > 1e-12 else np.array([1.0, 0.0])


def _chord_param(pts):
    d = np.hypot(*np.diff(pts, axis=0).T)
    u = np.concatenate([[0.0], np.cumsum(d)])
    return u / u[-1] if u[-1] > 0 else np.linspace(0, 1, len(pts))


def _gen_bezier(pts, u, t1, t2):
    p0, p3 = pts[0], pts[-1]
    b0 = (1 - u) ** 3
    b1 = 3 * (1 - u) ** 2 * u
    b2 = 3 * (1 - u) * u ** 2
    b3 = u ** 3
    a1 = t1[None, :] * b1[:, None]
    a2 = t2[None, :] * b2[:, None]
    c00, c01, c11 = (a1 * a1).sum(), (a1 * a2).sum(), (a2 * a2).sum()
    tmp = pts - (p0[None, :] * (b0 + b1)[:, None] + p3[None, :] * (b2 + b3)[:, None])
    x0, x1 = (a1 * tmp).sum(), (a2 * tmp).sum()
    det = c00 * c11 - c01 * c01
    seg = float(np.hypot(*(p3 - p0)))
    if abs(det) > 1e-12:
        al1 = (x0 * c11 - x1 * c01) / det
        al2 = (c00 * x1 - c01 * x0) / det
    else:
        al1 = al2 = seg / 3.0
    if al1 < 1e-6 * seg or al2 < 1e-6 * seg:
        al1 = al2 = seg / 3.0
    return CubicSeg(p0, p0 + t1 * al1, p3 + t2 * al2, p3)


def _max_error(pts, c: CubicSeg, u):
    d = np.hypot(*(c.point(u) - pts).T)
    i = int(np.argmax(d))
    return float(d[i]), min(max(i, 1), len(pts) - 2)


def _reparam(c: CubicSeg, pts, u):
    p = [c.p0, c.p1, c.p2, c.p3]
    d1 = [3 * (p[i + 1] - p[i]) for i in range(3)]
    d2 = [2 * (d1[i + 1] - d1[i]) for i in range(2)]
    t = u[:, None]
    b = c.point(u)
    b1 = (1 - t) ** 2 * d1[0] + 2 * (1 - t) * t * d1[1] + t ** 2 * d1[2]
    b2 = (1 - t) * d2[0] + t * d2[1]
    num = ((b - pts) * b1).sum(axis=1)
    den = (b1 * b1).sum(axis=1) + ((b - pts) * b2).sum(axis=1)
    return u - np.where(np.abs(den) > 1e-12, num / np.where(np.abs(den) > 1e-12, den, 1.0), 0.0)


def _fit_cubic(pts, t1, t2, err, out, depth=0):
    n = len(pts)
    if n == 2:
        d = float(np.hypot(*(pts[1] - pts[0]))) / 3.0
        out.append(CubicSeg(pts[0], pts[0] + t1 * d, pts[1] + t2 * d, pts[1]))
        return
    u = _chord_param(pts)
    bez = _gen_bezier(pts, u, t1, t2)
    e, split = _max_error(pts, bez, u)
    if e <= err:
        out.append(bez)
        return
    if e <= err * 6 and depth < 60:
        for _ in range(12):
            u = _reparam(bez, pts, u)
            u = np.clip(u, 0.0, 1.0)
            bez = _gen_bezier(pts, u, t1, t2)
            e, split = _max_error(pts, bez, u)
            if e <= err:
                out.append(bez)
                return
    tc = _unit(pts[split - 1] - pts[split + 1])
    _fit_cubic(pts[:split + 1], t1, tc, err, out, depth + 1)
    _fit_cubic(pts[split:], -tc, t2, err, out, depth + 1)


def _chord_dev(pts) -> float:
    a, b = pts[0], pts[-1]
    d = b - a
    L = float(np.hypot(*d))
    if L < 1e-12:
        return float(np.max(np.hypot(*(pts - a).T)))
    n = np.array([-d[1], d[0]]) / L
    return float(np.max(np.abs((pts - a) @ n)))


def fit_run(pts: np.ndarray, tol: float) -> list:
    """Точки между двумя узлами -> линия или цепочка кубических кривых."""
    keep = [0] + [i for i in range(1, len(pts)) if np.hypot(*(pts[i] - pts[i - 1])) > 1e-9]
    pts = pts[keep]
    if len(pts) < 2:
        return []
    if len(pts) == 2 or _chord_dev(pts) <= tol * 0.5:
        return [LineSeg(pts[0], pts[-1])]
    m = len(pts) - 1
    j = min(3, m)
    t1 = _unit(pts[j] - pts[0])
    t2 = _unit(pts[m - j] - pts[m])
    out: list = []
    _fit_cubic(pts, t1, t2, tol, out)
    return out


# ----------------------------------------------------------------- узлы
def _corner_flags(P: np.ndarray, closed: bool) -> np.ndarray:
    n = len(P)
    if closed:
        E = np.vstack([P, P, P])
        off = n
    else:
        E = P
        off = 0
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(E, axis=0).T))])
    ang = np.zeros(n)
    for i in range(n):
        k = i + off
        if not closed and (i == 0 or i == n - 1):
            ang[i] = 180.0
            continue
        jb = int(np.searchsorted(s, s[k] - CORNER_SPAN, side="left"))
        jf = int(np.searchsorted(s, s[k] + CORNER_SPAN, side="right")) - 1
        jb = min(max(jb, 0), k - 1)
        jf = max(min(jf, len(E) - 1), k + 1)
        a, b = E[k] - E[jb], E[jf] - E[k]
        na, nb = np.hypot(*a), np.hypot(*b)
        if na < 1e-12 or nb < 1e-12:
            continue
        ang[i] = math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b) / (na * nb)))))
    cand = ang > CORNER_DEG
    flags = np.zeros(n, dtype=bool)
    for i in np.flatnonzero(cand):
        k = i + off
        ok = True
        for dj in range(-12, 13):
            if dj == 0:
                continue
            ii = i + dj
            if closed:
                ii %= n
            elif ii < 0 or ii >= n:
                continue
            if abs(s[(ii + off)] - s[k]) <= CORNER_SPAN and cand[ii] and (ang[ii] > ang[i] or (ang[ii] == ang[i] and ii < i)):
                ok = False
                break
        flags[i] = ok
    if not closed:
        flags[0] = flags[-1] = True
    return flags


def _simplify_line_run(P: np.ndarray, tol: float) -> list:
    """Открытая серия точек (между не-линейными сегментами)."""
    if len(P) < 3:
        return [LineSeg(P[0], P[-1])] if len(P) == 2 else []
    flags = _corner_flags(P, closed=False)
    idx = np.flatnonzero(flags)
    segs: list = []
    for a, b in zip(idx[:-1], idx[1:]):
        segs += fit_run(P[a:b + 1], tol)
    return segs


def _simplify_closed_lines(segs, tol: float) -> list:
    P = np.array([s.p0 for s in segs])
    n = len(P)
    if n < 4:
        return segs
    flags = _corner_flags(P, closed=True)
    idx = list(np.flatnonzero(flags))
    if not idx:
        far = int(np.argmax(np.hypot(*(P - P[0]).T)))
        idx = sorted({0, far})
    if len(idx) == 1:
        far = int(np.argmax(np.hypot(*(P - P[idx[0]]).T)))
        idx = sorted({idx[0], far})
    out: list = []
    for a, b in zip(idx, idx[1:] + [idx[0] + n]):
        run = np.array([P[k % n] for k in range(a, b + 1)])
        out += fit_run(run, tol)
    return out


def simplify_loop(segs: list, tol: float) -> list:
    """Замкнутый контур (список сегментов) -> контур с меньшим числом узлов."""
    if tol <= 0 or len(segs) < 4:
        return segs
    is_line = [isinstance(s, LineSeg) for s in segs]
    if not any(is_line):
        return segs
    if all(is_line):
        return _simplify_closed_lines(segs, tol)
    start = next(i for i, v in enumerate(is_line) if not v)
    segs = segs[start:] + segs[:start]
    out: list = []
    i, n = 0, len(segs)
    while i < n:
        if not isinstance(segs[i], LineSeg):
            out.append(segs[i])
            i += 1
            continue
        j = i
        while j < n and isinstance(segs[j], LineSeg):
            j += 1
        run = segs[i:j]
        P = np.array([run[0].p0] + [s.p1 for s in run])
        out += _simplify_line_run(P, tol)
        i = j
    return out


def simplify_open(segs: list, tol: float) -> list:
    """Незамкнутая цепочка (гравировка) -> меньше узлов; не-линейные сегменты не трогаются."""
    if tol <= 0 or len(segs) < 3:
        return segs
    out: list = []
    i, n = 0, len(segs)
    while i < n:
        if not isinstance(segs[i], LineSeg):
            out.append(segs[i])
            i += 1
            continue
        j = i
        while j < n and isinstance(segs[j], LineSeg):
            j += 1
        run = segs[i:j]
        P = np.array([run[0].p0] + [s.p1 for s in run])
        out += _simplify_line_run(P, tol)
        i = j
    return out


# ------------------------------------------------- подгонка дуг (для DXF R12: нет кривых Безье)
def _circle3(a, b, c):
    """Центр и радиус окружности через три точки или None (точки на одной прямой)."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return np.array([ux, uy]), math.hypot(ax - ux, ay - uy)


def _fit_one(P: np.ndarray, i: int, j: int, tol: float):
    """Укладываются ли точки i..j в одну дугу/линию с отклонением <= tol. -> (ok, bulge)."""
    if j - i < 2:
        return True, 0.0
    seg = P[i:j + 1]
    if _chord_dev(seg) <= tol:
        return True, 0.0
    m = (i + j) // 2
    cr = _circle3(P[i], P[m], P[j])
    if cr is None:
        return False, 0.0
    c, r = cr
    if r > 1e5:
        return False, 0.0
    dev = np.abs(np.hypot(*(seg - c).T) - r).max()
    if dev > tol:
        return False, 0.0
    a0 = math.atan2(*(P[i] - c)[::-1])
    am = math.atan2(*(P[m] - c)[::-1])
    a1 = math.atan2(*(P[j] - c)[::-1])
    ccw = ((P[m][0] - P[i][0]) * (P[j][1] - P[m][1]) - (P[m][1] - P[i][1]) * (P[j][0] - P[m][0])) > 0
    two_pi = 2 * math.pi
    s1 = (am - a0) % two_pi if ccw else -((a0 - am) % two_pi)
    s2 = (a1 - am) % two_pi if ccw else -((am - a1) % two_pi)
    sweep = s1 + s2
    if abs(sweep) > 1.5 * math.pi:
        return False, 0.0
    return True, math.tan(sweep / 4.0)


def fit_arcs(pts: np.ndarray, tol: float):
    """Плотная ломаная -> [(точка, bulge)] вершины с дугами (bulge) и линиями (0); последняя точка не включена
    в список — она остаётся концом, его добавляет вызывающий."""
    P = np.asarray(pts, float)
    n = len(P)
    out = []
    i = 0
    while i < n - 1:
        step = 2
        best, best_b = i + 1, 0.0
        # быстрый рост окна, затем уточнение бинарным поиском
        j = min(n - 1, i + 2)
        ok, b = _fit_one(P, i, j, tol)
        if ok:
            best, best_b = j, b
            lo = j
            while lo < n - 1:
                hi = min(n - 1, lo + step)
                ok, b = _fit_one(P, i, hi, tol)
                if not ok:
                    break
                lo, best, best_b = hi, hi, b
                step *= 2
            else:
                hi = n - 1
            l, h = best, min(n - 1, lo + step)
            while h - l > 1:
                mid = (l + h) // 2
                ok, b = _fit_one(P, i, mid, tol)
                if ok:
                    l, best, best_b = mid, mid, b
                else:
                    h = mid
        out.append((P[i], best_b))
        i = best
    return out
