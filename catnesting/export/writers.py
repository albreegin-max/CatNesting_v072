"""Экспорт готовой раскладки в DXF и SVG. Масштаб 1:1, миллиметры.

Дуги, окружности, эллипсы и кривые остаются кривыми:
  DXF (R12): окружность -> CIRCLE; контур из линий и дуг -> один замкнутый POLYLINE с bulge (дуги точные);
       эллипс, сплайн, кривая Безье -> частые вершины (отклонение не более 0,005 мм).
  SVG: дуги -> команды A, кривые Безье -> C, сплайны -> цепочка кубических кривых (погрешность 0,005 мм).
Слои / группы: SHEET (контур листа), CUT_OUTER (внешние контуры), CUT_INNER (отверстия и вырезы).
"""
from __future__ import annotations

import math

import numpy as np

from ..core.geometry import TWO_PI, CubicSeg, EllipseSeg, LineSeg, SplineSeg
from .simplify import fit_arcs, simplify_loop, simplify_open

DEFAULT_SIMPLIFY = 0.05     # мм: допустимое отклонение при упрощении контуров (0 — без упрощения)

LAYERS = {"0": 7, "SHEET": 5, "CUT_INNER": 1, "CUT_OUTER": 7, "ENGRAVE": 3}


# ------------------------------------------------------------------ общее
def sheet_loops(sheet, simplify: float = 0.0):
    """[(слой, [сегменты в координатах листа])] для всех контуров всех деталей листа.

    simplify > 0: контуры предварительно упрощаются (один раз на деталь, а не на каждую копию)."""
    cache: dict = {}

    def segs_of(loop):
        key = id(loop)
        if key not in cache:
            cache[key] = simplify_loop(loop.segments, simplify) if simplify > 0 else loop.segments
        return cache[key]

    out = []
    for p in sheet.placed:
        out.append(("CUT_OUTER", [s.transformed(p.matrix) for s in segs_of(p.part.outer)]))
        for h in p.part.holes:
            out.append(("CUT_INNER", [s.transformed(p.matrix) for s in segs_of(h)]))
    return out


def sheet_extras(sheet, simplify: float = 0.0):
    """[(сегменты, замкнут)] — гравировка и линии внутри деталей в координатах листа."""
    cache: dict = {}
    out = []
    for p in sheet.placed:
        for k, (segs, closed) in enumerate(getattr(p.part, "extras", [])):
            key = (id(p.part), k)
            if key not in cache:
                if simplify > 0:
                    cache[key] = simplify_loop(segs, simplify) if closed else simplify_open(segs, simplify)
                else:
                    cache[key] = segs
            out.append(([s.transformed(p.matrix) for s in cache[key]], closed))
    return out


def _det(s: EllipseSeg) -> float:
    return float(s.u[0] * s.v[1] - s.u[1] * s.v[0])


def _circle_radius(s: EllipseSeg):
    ru, rv = float(np.hypot(*s.u)), float(np.hypot(*s.v))
    if abs(ru - rv) <= 1e-6 * max(ru, 1.0) and abs(float(s.u @ s.v)) <= 1e-6 * ru * rv:
        return ru
    return None


def _signed_sweep(s: EllipseSeg) -> float:
    """Угол обхода дуги в координатах чертежа (>0 — против часовой стрелки)."""
    return (s.t1 - s.t0) * (1.0 if _det(s) >= 0 else -1.0)


def _is_full(s: EllipseSeg) -> bool:
    return abs(abs(s.t1 - s.t0) - TWO_PI) < 1e-9


def _ccw_range(ts: float, tm: float, te: float):
    if (tm - ts) % TWO_PI <= (te - ts) % TWO_PI:
        return ts % TWO_PI, te % TWO_PI
    return te % TWO_PI, ts % TWO_PI


def _major_frame(s: EllipseSeg):
    """Большая ось, отношение осей и единичные векторы для DXF ELLIPSE."""
    M = np.array([[s.u[0], s.v[0]], [s.u[1], s.v[1]]])
    U, S, _ = np.linalg.svd(M)
    a = U[:, 0] * S[0]
    ah = U[:, 0]
    nh = np.array([-ah[1], ah[0]])
    return a, float(S[1] / S[0]), ah, nh, float(S[0]), float(S[1])


def spline_to_cubics(s: SplineSeg, tol: float = 0.01) -> list[CubicSeg]:
    u0, u1 = s.domain
    n = max(4, len(s.ctrl))
    while True:
        us = np.linspace(u0, u1, n + 1)
        h = (u1 - u0) * 1e-6
        P = [s.point(u) for u in us]
        D = []
        for u in us:
            a, b = max(u - h, u0), min(u + h, u1)
            D.append((s.point(b) - s.point(a)) / (b - a))
        cubics, err = [], 0.0
        for i in range(n):
            dt = us[i + 1] - us[i]
            c = CubicSeg(P[i], P[i] + D[i] * dt / 3.0, P[i + 1] - D[i + 1] * dt / 3.0, P[i + 1])
            for f in (0.25, 0.5, 0.75):
                err = max(err, float(np.hypot(*(c.point(f)[0] - s.point(us[i] + f * dt)))))
            cubics.append(c)
        if err <= tol or n >= 512:
            return cubics
        n *= 2


# ------------------------------------------------------------------- DXF
# Формат R12 (AC1009): читается практически любой программой (ArtCAM, CorelDRAW, БАЗИС, станки ЧПУ).
# Окружности -> CIRCLE, дуги -> ARC, контур из линий и дуг -> один замкнутый POLYLINE с bulge (дуги точные).
# Эллипсы, сплайны и кривые Безье в R12 не существуют: они пишутся как частые вершины
# (отклонение от настоящей кривой не более 0,005 мм) внутри того же замкнутого контура.
DXF_FLATTEN_TOL = 0.01


class _Dxf:
    def __init__(self, flatten_tol: float = DXF_FLATTEN_TOL):
        self.lines: list[str] = []
        self.flatten_tol = flatten_tol
        self.arc_tol = None          # если задан: кривые записываются дугами (bulge), а не частой ломаной

    def g(self, code, value):
        if isinstance(value, float):
            value = f"{value:.6f}"
        self.lines.append(f"{code}\n{value}")

    def line(self, layer, a, b):
        for c, v in ((0, "LINE"), (8, layer), (10, float(a[0])), (20, float(a[1])), (30, 0.0),
                     (11, float(b[0])), (21, float(b[1])), (31, 0.0)):
            self.g(c, v)

    def circle(self, layer, c, r):
        for code, v in ((0, "CIRCLE"), (8, layer), (10, float(c[0])), (20, float(c[1])), (30, 0.0), (40, float(r))):
            self.g(code, v)

    def arc(self, layer, c, r, a0, a1):
        for code, v in ((0, "ARC"), (8, layer), (10, float(c[0])), (20, float(c[1])), (30, 0.0), (40, float(r)),
                        (50, float(math.degrees(a0) % 360.0)), (51, float(math.degrees(a1) % 360.0))):
            self.g(code, v)

    def polyline(self, layer, verts, bulges, closed=True):
        for code, v in ((0, "POLYLINE"), (8, layer), (66, 1), (10, 0.0), (20, 0.0), (30, 0.0), (70, 1 if closed else 0)):
            self.g(code, v)
        for p, bl in zip(verts, bulges):
            for code, v in ((0, "VERTEX"), (8, layer), (10, float(p[0])), (20, float(p[1])), (30, 0.0)):
                self.g(code, v)
            if abs(bl) > 1e-12:
                self.g(42, float(bl))
        self.g(0, "SEQEND")
        self.g(8, layer)

    def loop(self, layer, segs, closed=True):
        if closed and len(segs) == 1 and isinstance(segs[0], EllipseSeg) and _is_full(segs[0]):
            r = _circle_radius(segs[0])
            if r is not None:
                self.circle(layer, segs[0].c, r)
                return
        verts, bulges = [], []
        run: list = []                       # подряд идущие кривые: точки для подгонки дуг

        def flush(last_end=None):
            if not run:
                return
            pts = np.array(run)
            run.clear()
            if self.arc_tol:
                for q, bl in fit_arcs(pts, self.arc_tol):
                    verts.append(q)
                    bulges.append(bl)
            else:
                for q in pts[:-1]:
                    verts.append(q)
                    bulges.append(0.0)

        for s in segs:
            if isinstance(s, LineSeg):
                flush()
                verts.append(s.start())
                bulges.append(0.0)
            elif isinstance(s, EllipseSeg) and _circle_radius(s) is not None and not _is_full(s):
                flush()
                verts.append(s.start())
                bulges.append(math.tan(_signed_sweep(s) / 4.0))
            else:
                pts = s.flatten(self.flatten_tol)
                run.extend(list(pts) if not run else list(pts[1:]))
        flush()
        if not closed:
            verts.append(segs[-1].end())
            bulges.append(0.0)
        self.polyline(layer, verts, bulges, closed)

    def text(self, width: float, height: float) -> str:
        head = ["0\nSECTION\n2\nHEADER", "9\n$ACADVER\n1\nAC1009", "9\n$INSUNITS\n70\n4",
                f"9\n$EXTMIN\n10\n0.0\n20\n0.0\n30\n0.0", f"9\n$EXTMAX\n10\n{width:.3f}\n20\n{height:.3f}\n30\n0.0",
                "0\nENDSEC", "0\nSECTION\n2\nTABLES",
                "0\nTABLE\n2\nLTYPE\n70\n1",
                "0\nLTYPE\n2\nCONTINUOUS\n70\n0\n3\nSolid line\n72\n65\n73\n0\n40\n0.0",
                "0\nENDTAB",
                f"0\nTABLE\n2\nLAYER\n70\n{len(LAYERS)}"]
        for name, color in LAYERS.items():
            head.append(f"0\nLAYER\n2\n{name}\n70\n0\n62\n{color}\n6\nCONTINUOUS")
        head += ["0\nENDTAB", "0\nENDSEC", "0\nSECTION\n2\nENTITIES"]
        return "\n".join(head + self.lines + ["0\nENDSEC", "0\nEOF"]) + "\n"


def write_dxf(path: str, sheet, include_outline: bool = True, simplify: float = DEFAULT_SIMPLIFY):
    # допуск делится между этапами (сумма не больше заданного): линии/кривые 0,6, дуги 0,3, развёртка 0,1
    d = _Dxf(max(0.002, simplify * 0.1) if simplify > 0 else DXF_FLATTEN_TOL)
    if simplify > 0:
        d.arc_tol = simplify * 0.3          # кривые -> дуги: в разы меньше узлов, чем у ломаной
    if include_outline:
        W, H = sheet.width, sheet.height
        d.polyline("SHEET", [(0, 0), (W, 0), (W, H), (0, H)], [0, 0, 0, 0])
    for layer, segs in sheet_loops(sheet, simplify * 0.6):
        d.loop(layer, segs)
    for segs, closed in sheet_extras(sheet, simplify * 0.6):
        d.loop("ENGRAVE", segs, closed)
    with open(path, "w", encoding="ascii", newline="") as f:
        f.write(d.text(sheet.width, sheet.height).replace("\n", "\r\n"))


# ------------------------------------------------------------------- SVG
def _f(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _svg_loop(segs, spline_tol: float = 0.01, closed: bool = True) -> str:
    out = [f"M{_f(segs[0].start()[0])} {_f(segs[0].start()[1])}"]

    def arc(s: EllipseSeg, ta, tb):
        _, _, _, _, s0, s1 = _major_frame(s)
        U, _, _ = np.linalg.svd(np.array([[s.u[0], s.v[0]], [s.u[1], s.v[1]]]))
        rot = math.degrees(math.atan2(U[1, 0], U[0, 0]))
        p = s.point(tb)[0]
        large = 1 if abs(tb - ta) > math.pi + 1e-12 else 0
        sweep = 1 if (_det(s) > 0) == (tb > ta) else 0
        return f"A{_f(s0)} {_f(s1)} {_f(rot)} {large} {sweep} {_f(p[0])} {_f(p[1])}"

    for s in segs:
        if isinstance(s, LineSeg):
            out.append(f"L{_f(s.p1[0])} {_f(s.p1[1])}")
        elif isinstance(s, EllipseSeg):
            if _is_full(s):
                mid = s.t0 + (s.t1 - s.t0) / 2.0
                out += [arc(s, s.t0, mid), arc(s, mid, s.t1)]
            else:
                out.append(arc(s, s.t0, s.t1))
        elif isinstance(s, CubicSeg):
            out.append(f"C{_f(s.p1[0])} {_f(s.p1[1])} {_f(s.p2[0])} {_f(s.p2[1])} {_f(s.p3[0])} {_f(s.p3[1])}")
        elif isinstance(s, SplineSeg):
            for c in spline_to_cubics(s, spline_tol):
                out.append(f"C{_f(c.p1[0])} {_f(c.p1[1])} {_f(c.p2[0])} {_f(c.p2[1])} {_f(c.p3[0])} {_f(c.p3[1])}")
    if closed:
        out.append("Z")
    return "".join(out)


def write_svg(path: str, sheet, include_outline: bool = True, simplify: float = DEFAULT_SIMPLIFY):
    W, H = sheet.width, sheet.height
    flip = np.array([[1.0, 0.0, 0.0], [0.0, -1.0, H], [0.0, 0.0, 1.0]])   # CAD (Y вверх) -> SVG (Y вниз)
    groups = {"CUT_OUTER": [], "CUT_INNER": [], "ENGRAVE": []}
    stol = max(0.003, simplify * 0.3) if simplify > 0 else 0.005
    for layer, segs in sheet_loops(sheet, simplify * 0.6):
        groups[layer].append(_svg_loop([s.transformed(flip) for s in segs], stol))
    for segs, closed in sheet_extras(sheet, simplify * 0.6):
        groups["ENGRAVE"].append(_svg_loop([s.transformed(flip) for s in segs], stol, closed))
    rows = ['<?xml version="1.0" encoding="UTF-8"?>',
            f'<svg version="1.1" xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{_f(W)}mm" height="{_f(H)}mm" viewBox="0 0 {_f(W)} {_f(H)}">']
    if include_outline:
        rows.append(f'  <g id="SHEET"><path d="M0 0H{_f(W)}V{_f(H)}H0Z" '
                    f'style="fill:none;stroke:#0000ff;stroke-width:0.2"/></g>')
    for name, color in (("ENGRAVE", "#00a000"), ("CUT_INNER", "#ff0000"), ("CUT_OUTER", "#000000")):
        rows.append(f'  <g id="{name}">')
        rows += [f'    <path d="{d}" style="fill:none;stroke:{color};stroke-width:0.2"/>' for d in groups[name]]
        rows.append("  </g>")
    rows.append("</svg>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
