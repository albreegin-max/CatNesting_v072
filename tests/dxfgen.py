"""Минимальный генератор ASCII DXF для тестов и образцов."""
from __future__ import annotations

import math


class Dxf:
    def __init__(self, insunits: int = 4):
        self.insunits = insunits
        self.out: list[str] = []

    def _g(self, code, value):
        self.out.append(f"{code}\n{value}")

    def line(self, p0, p1, layer="0"):
        for c, v in ((0, "LINE"), (8, layer), (10, p0[0]), (20, p0[1]), (11, p1[0]), (21, p1[1])):
            self._g(c, v)

    def circle(self, c, r, layer="0"):
        for cc, v in ((0, "CIRCLE"), (8, layer), (10, c[0]), (20, c[1]), (40, r)):
            self._g(cc, v)

    def arc(self, c, r, a0, a1, layer="0"):
        for cc, v in ((0, "ARC"), (8, layer), (10, c[0]), (20, c[1]), (40, r), (50, a0), (51, a1)):
            self._g(cc, v)

    def ellipse(self, c, major, ratio, t0=0.0, t1=2 * math.pi, layer="0"):
        for cc, v in ((0, "ELLIPSE"), (8, layer), (10, c[0]), (20, c[1]), (11, major[0]), (21, major[1]),
                      (40, ratio), (41, t0), (42, t1)):
            self._g(cc, v)

    def lwpolyline(self, pts, closed=True, bulges=None, layer="0"):
        self._g(0, "LWPOLYLINE")
        self._g(8, layer)
        self._g(90, len(pts))
        self._g(70, 1 if closed else 0)
        for i, p in enumerate(pts):
            self._g(10, p[0])
            self._g(20, p[1])
            if bulges and bulges[i]:
                self._g(42, bulges[i])

    def rect_lines(self, x, y, w, h, layer="0", gap=0.0):
        p = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        for i in range(4):
            a, b = p[i], p[(i + 1) % 4]
            if gap and i % 2 == 0:
                b = (b[0] - gap if b[0] > a[0] else b[0] + gap if b[0] < a[0] else b[0], b[1])
            self.line(a, b, layer)

    def spline(self, ctrl, degree=3, knots=None, weights=None, closed=False, layer="0"):
        n = len(ctrl)
        if knots is None:
            inner = n - degree - 1
            knots = [0.0] * (degree + 1) + [float(k) for k in range(1, inner + 1)] + [float(inner + 1)] * (degree + 1)
        self._g(0, "SPLINE")
        self._g(8, layer)
        self._g(70, (1 if closed else 0) | (4 if weights else 0) | 8)
        self._g(71, degree)
        self._g(72, len(knots))
        self._g(73, n)
        self._g(74, 0)
        for k in knots:
            self._g(40, k)
        if weights:
            for w in weights:
                self._g(41, w)
        for p in ctrl:
            self._g(10, p[0])
            self._g(20, p[1])
            self._g(30, 0)

    def text(self) -> str:
        head = ["0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n9\n$INSUNITS\n70\n%d\n0\nENDSEC" % self.insunits,
                "0\nSECTION\n2\nENTITIES"]
        return "\n".join(head + self.out + ["0\nENDSEC\n0\nEOF"]) + "\n"

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.text())
