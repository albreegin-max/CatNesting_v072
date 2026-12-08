"""Контур детали «спинка кресла» по фото -> DXF (мм). Габарит 350 x 212."""
import math, sys, os
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from catnesting.core.geometry import LineSeg
from catnesting.export.simplify import simplify_loop
from catnesting.export import writers
from catnesting.export.writers import _Dxf

S = 212 / 407.0
CX = 408.0
def mm(p): return ((p[0] - 205) * S, (915 - p[1]) * S)

def catmull(pts, n=24):
    P = [pts[0]] + list(pts) + [pts[-1]]
    out = []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = map(np.array, (P[i-1], P[i], P[i+1], P[i+2]))
        for t in np.linspace(0, 1, n, endpoint=False):
            out.append(0.5 * ((2*p1) + (-p0+p2)*t + (2*p0-5*p1+4*p2-p3)*t*t + (-p0+3*p1-3*p2+p3)*t**3))
    out.append(np.array(P[-2]))
    return np.array(out)

def rect(x0, y0, x1, y1):
    return np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], float)

def slot(a, b, wa, wb, bulge=0.0, n=40):
    a, b = np.array(a, float), np.array(b, float)
    m = (a + b) / 2
    d = (b - a) / np.hypot(*(b - a)); nrm = np.array([-d[1], d[0]])
    c = m + nrm * bulge
    t = np.linspace(0, 1, n)[:, None]
    ax = (1-t)**2*a + 2*(1-t)*t*c + t**2*b
    tg = np.gradient(ax, axis=0); tg /= np.hypot(*tg.T)[:, None]
    nn = np.stack([-tg[:, 1], tg[:, 0]], 1)
    w = (wa + (wb - wa) * t) / 2
    L, R = ax + nn * w, ax - nn * w
    def cap(center, nv, r, sgn):
        ang0 = math.atan2(nv[1], nv[0])
        return np.array([center + r * np.array([math.cos(ang0 + sgn*k), math.sin(ang0 + sgn*k)])
                         for k in np.linspace(0, math.pi, 14)[1:-1]])
    end = cap(ax[-1], nn[-1], w[-1, 0], -1)
    start = cap(ax[0], -nn[0], w[0, 0], -1)
    return np.vstack([L, end, R[::-1], start])

def seg_loop(P):
    P = np.array([mm(p) for p in P])
    segs = [LineSeg(P[i], P[(i+1) % len(P)]) for i in range(len(P))]
    return simplify_loop(segs, 0.03)

hw = [(340,112),(500,114),(560,117),(620,130),(700,158),(770,182),(840,196),(870,201)]
left = catmull([(CX - h, y) for y, h in hw])
right = catmull([(CX + h, y) for y, h in hw])[::-1]
panel = np.vstack([left, right])

loops_outer = [panel,
    rect(285, 243, 530, 283), rect(307, 283, 510, 303), rect(287, 306, 500, 340),
    rect(205, 870, 612, 915)]
loops_inner = [
    slot((333,405),(333,487),22,22), slot((370,380),(370,490),22,22), slot((408,352),(408,485),22,22),
    slot((447,380),(447,490),22,22), slot((484,405),(484,487),22,22),
    slot((318,693),(274,826),30,46,-8), slot((371,712),(340,828),30,46,-5),
    slot((408,716),(408,828),32,48,0), slot((445,712),(476,828),30,46,5), slot((498,693),(542,826),30,46,8)]

d = _Dxf(0.015)
writers.LAYERS.setdefault("ENGRAVE", 5)
for P in loops_outer: d.loop("CUT_OUTER", seg_loop(P))
for P in loops_inner: d.loop("CUT_INNER", seg_loop(P))
c = mm((CX, 588)); d.circle("ENGRAVE", c, 95 * S); d.circle("ENGRAVE", mm((CX, 537)), 8 * S)
out = sys.argv[1]
open(out, "w", encoding="ascii", newline="").write(d.text(212, 350).replace("\n", "\r\n"))
print("ok", out)
