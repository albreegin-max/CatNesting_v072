"""Чтение SVG (CorelDRAW, Inkscape, Illustrator): path, rect, circle, ellipse, line,
polyline, polygon, use, g с трансформациями. Единицы переводятся в мм, ось Y — вверх.
"""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET

import numpy as np

from ..core.geometry import (TWO_PI, CubicSeg, EllipseSeg, LineSeg, Segment,
                             circle_seg, mat_identity, mat_rotate, mat_scale,
                             mat_translate)
from ..core.model import Path, RawDrawing


class SvgError(Exception):
    pass


_PX_MM = 25.4 / 96.0
_UNIT_MM = {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72.0, "pc": 25.4 / 6.0,
            "px": _PX_MM, "": _PX_MM}
_SKIP_TAGS = {"defs", "clipPath", "mask", "symbol", "pattern", "marker", "metadata",
              "title", "desc", "style", "script", "linearGradient", "radialGradient",
              "filter", "text", "image", "foreignObject", "namedview"}
_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_length(s: str | None):
    """Возвращает (значение, единица) или None."""
    if not s:
        return None
    m = re.match(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([a-zA-Z%]*)", s)
    if not m or m.group(2) == "%":
        return None
    return float(m.group(1)), m.group(2).lower()


def parse_transform(s: str | None) -> np.ndarray:
    m = mat_identity()
    if not s:
        return m
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", s):
        a = [float(x) for x in _NUM.findall(args)]
        if name == "matrix" and len(a) == 6:
            t = np.array([[a[0], a[2], a[4]], [a[1], a[3], a[5]], [0, 0, 1.0]])
        elif name == "translate" and a:
            t = mat_translate(a[0], a[1] if len(a) > 1 else 0.0)
        elif name == "scale" and a:
            t = mat_scale(a[0], a[1] if len(a) > 1 else a[0])
        elif name == "rotate" and a:
            t = mat_rotate(math.radians(a[0]))
            if len(a) == 3:
                t = mat_translate(a[1], a[2]) @ t @ mat_translate(-a[1], -a[2])
        elif name == "skewX" and a:
            t = np.array([[1, math.tan(math.radians(a[0])), 0], [0, 1, 0], [0, 0, 1.0]])
        elif name == "skewY" and a:
            t = np.array([[1, 0, 0], [math.tan(math.radians(a[0])), 1, 0], [0, 0, 1.0]])
        else:
            continue
        m = m @ t
    return m


# ------------------------------------------------------------------ path data
class _PathScanner:
    def __init__(self, s: str):
        self.s = s
        self.i = 0

    def skip(self):
        while self.i < len(self.s) and self.s[self.i] in " \t\r\n,":
            self.i += 1

    def at_end(self) -> bool:
        self.skip()
        return self.i >= len(self.s)

    def peek_cmd(self) -> str | None:
        self.skip()
        if self.i < len(self.s) and self.s[self.i].isalpha():
            return self.s[self.i]
        return None

    def cmd(self) -> str:
        c = self.s[self.i]
        self.i += 1
        return c

    def number(self) -> float:
        self.skip()
        m = _NUM.match(self.s, self.i)
        if not m:
            raise SvgError(f"Ошибка в данных пути около позиции {self.i}")
        self.i = m.end()
        return float(m.group(0))

    def flag(self) -> int:
        self.skip()
        if self.i < len(self.s) and self.s[self.i] in "01":
            v = int(self.s[self.i])
            self.i += 1
            return v
        raise SvgError(f"Ошибка флага дуги около позиции {self.i}")


def _svg_arc(p0, rx, ry, phi_deg, large, sweep, p1) -> Segment | None:
    """Дуга SVG (конечные точки) -> EllipseSeg (центральная параметризация)."""
    x1, y1 = p0
    x2, y2 = p1
    if math.hypot(x2 - x1, y2 - y1) < 1e-12:
        return None
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-12 or ry < 1e-12:
        return LineSeg(p0, p1)
    phi = math.radians(phi_deg)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = (x1p ** 2) / (rx ** 2) + (y1p ** 2) / (ry ** 2)
    if lam > 1:
        s = math.sqrt(lam)
        rx, ry = rx * s, ry * s
    num = rx ** 2 * ry ** 2 - rx ** 2 * y1p ** 2 - ry ** 2 * x1p ** 2
    den = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    co = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        co = -co
    cxp, cyp = co * rx * y1p / ry, -co * ry * x1p / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) / 2.0
    cy = sp * cxp + cp * cyp + (y1 + y2) / 2.0

    def ang(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a

    th1 = ang(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dth = ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and dth > 0:
        dth -= TWO_PI
    elif sweep and dth < 0:
        dth += TWO_PI
    u = (rx * cp, rx * sp)
    v = (-ry * sp, ry * cp)
    return EllipseSeg((cx, cy), u, v, th1, th1 + dth)


def parse_path_data(d: str) -> list[tuple[list[Segment], bool]]:
    """Возвращает список подпутей: (сегменты, закрыт ли через Z)."""
    sc = _PathScanner(d)
    subs: list[tuple[list[Segment], bool]] = []
    segs: list[Segment] = []
    cur = np.zeros(2)
    start = np.zeros(2)
    last_c = None      # последняя контрольная точка кубической
    last_q = None      # последняя контрольная точка квадратичной
    cmd = None

    def flush(closed):
        nonlocal segs
        if segs:
            subs.append((segs, closed))
        segs = []

    while not sc.at_end():
        c = sc.peek_cmd()
        if c is not None:
            cmd = sc.cmd()
        elif cmd is None:
            raise SvgError("Данные пути не начинаются с команды")
        elif cmd in "Mm":
            cmd = "L" if cmd == "M" else "l"
        rel = cmd.islower()
        up = cmd.upper()
        if up == "Z":
            if segs:
                if math.hypot(*(cur - start)) > 1e-12:
                    segs.append(LineSeg(cur, start))
                flush(True)
            cur = start.copy()
            last_c = last_q = None
            continue
        if up == "M":
            flush(False)
            x, y = sc.number(), sc.number()
            cur = cur + (x, y) if rel else np.array([x, y])
            start = cur.copy()
            last_c = last_q = None
        elif up in "LHV":
            if up == "L":
                x, y = sc.number(), sc.number()
                p = cur + (x, y) if rel else np.array([x, y])
            elif up == "H":
                x = sc.number()
                p = np.array([cur[0] + x if rel else x, cur[1]])
            else:
                y = sc.number()
                p = np.array([cur[0], cur[1] + y if rel else y])
            if math.hypot(*(p - cur)) > 1e-12:
                segs.append(LineSeg(cur, p))
            cur = p
            last_c = last_q = None
        elif up == "C":
            v = [sc.number() for _ in range(6)]
            pts = [np.array(v[i:i + 2]) + (cur if rel else 0) for i in (0, 2, 4)]
            segs.append(CubicSeg(cur, *pts))
            last_c, last_q, cur = pts[1], None, pts[2]
        elif up == "S":
            v = [sc.number() for _ in range(4)]
            pts = [np.array(v[i:i + 2]) + (cur if rel else 0) for i in (0, 2)]
            c1 = 2 * cur - last_c if last_c is not None else cur.copy()
            segs.append(CubicSeg(cur, c1, pts[0], pts[1]))
            last_c, last_q, cur = pts[0], None, pts[1]
        elif up == "Q":
            v = [sc.number() for _ in range(4)]
            q = np.array(v[0:2]) + (cur if rel else 0)
            p = np.array(v[2:4]) + (cur if rel else 0)
            segs.append(CubicSeg(cur, cur + 2 / 3 * (q - cur), p + 2 / 3 * (q - p), p))
            last_q, last_c, cur = q, None, p
        elif up == "T":
            v = [sc.number() for _ in range(2)]
            p = np.array(v) + (cur if rel else 0)
            q = 2 * cur - last_q if last_q is not None else cur.copy()
            segs.append(CubicSeg(cur, cur + 2 / 3 * (q - cur), p + 2 / 3 * (q - p), p))
            last_q, last_c, cur = q, None, p
        elif up == "A":
            rx, ry, phi = sc.number(), sc.number(), sc.number()
            large, sweep = sc.flag(), sc.flag()
            x, y = sc.number(), sc.number()
            p = cur + (x, y) if rel else np.array([x, y])
            seg = _svg_arc(cur, rx, ry, phi, large, sweep, p)
            if seg is not None:
                segs.append(seg)
            cur = p
            last_c = last_q = None
        else:
            raise SvgError(f"Неизвестная команда пути «{cmd}»")
    flush(False)
    return subs


# --------------------------------------------------------------------- читатель
class _Reader:
    def __init__(self):
        self.paths: list[Path] = []
        self.warnings: list[str] = []
        self.ids: dict[str, ET.Element] = {}

    def index(self, el):
        for e in el.iter():
            i = e.get("id")
            if i:
                self.ids[i] = e

    def emit(self, subs, m: np.ndarray, layer: str):
        for segs, closed in subs:
            if not segs:
                continue
            ts = [s.transformed(m) for s in segs]
            gap = float(np.hypot(*(ts[-1].end() - ts[0].start())))
            self.paths.append(Path(ts, closed or gap < 1e-4, layer))

    def walk(self, el, m: np.ndarray, layer: str, depth: int = 0):
        tag = _local(el.tag)
        if tag in _SKIP_TAGS or depth > 40:
            return
        style = el.get("style", "") or ""
        if el.get("display") == "none" or re.search(r"display\s*:\s*none", style):
            return
        m = m @ parse_transform(el.get("transform"))
        if tag in ("g", "svg", "a", "switch"):
            lab = el.get("{http://www.inkscape.org/namespaces/inkscape}label")
            mode = el.get("{http://www.inkscape.org/namespaces/inkscape}groupmode")
            if lab and mode == "layer":
                layer = lab
            elif layer == "SVG" and el.get("id") and tag == "g" and depth <= 2:
                layer = el.get("id")
            for ch in el:
                self.walk(ch, m, layer, depth + 1)
            return
        if tag == "use":
            href = el.get("{http://www.w3.org/1999/xlink}href") or el.get("href") or ""
            tgt = self.ids.get(href.lstrip("#"))
            if tgt is not None:
                tm = m @ mat_translate(float(el.get("x", 0) or 0), float(el.get("y", 0) or 0))
                self.walk(tgt, tm, layer, depth + 1)
            return
        try:
            self.shape(el, tag, m, layer)
        except (SvgError, ValueError) as exc:
            self.warnings.append(f"Элемент <{tag}> пропущен: {exc}")

    def shape(self, el, tag: str, m: np.ndarray, layer: str):
        def num(name, default=0.0):
            v = _parse_length(el.get(name))
            return default if v is None else v[0]

        if tag == "path":
            self.emit(parse_path_data(el.get("d", "")), m, layer)
        elif tag == "rect":
            x, y, w, h = num("x"), num("y"), num("width"), num("height")
            if w <= 0 or h <= 0:
                return
            rx, ry = num("rx", -1), num("ry", -1)
            if rx < 0 and ry < 0:
                rx = ry = 0.0
            elif rx < 0:
                rx = ry
            elif ry < 0:
                ry = rx
            rx, ry = min(rx, w / 2), min(ry, h / 2)
            if rx <= 0 or ry <= 0:
                p = [np.array(q) for q in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]
                segs = [LineSeg(p[i], p[(i + 1) % 4]) for i in range(4)]
            else:
                def corner(cx, cy, a0):
                    return EllipseSeg((cx, cy), (rx, 0), (0, ry), a0, a0 + math.pi / 2)
                segs = [
                    LineSeg((x + rx, y), (x + w - rx, y)), corner(x + w - rx, y + ry, -math.pi / 2),
                    LineSeg((x + w, y + ry), (x + w, y + h - ry)), corner(x + w - rx, y + h - ry, 0.0),
                    LineSeg((x + w - rx, y + h), (x + rx, y + h)), corner(x + rx, y + h - ry, math.pi / 2),
                    LineSeg((x, y + h - ry), (x, y + ry)), corner(x + rx, y + ry, math.pi),
                ]
            self.emit([(segs, True)], m, layer)
        elif tag == "circle":
            r = num("r")
            if r > 0:
                self.emit([([circle_seg((num("cx"), num("cy")), r)], True)], m, layer)
        elif tag == "ellipse":
            rx, ry = num("rx"), num("ry")
            if rx > 0 and ry > 0:
                seg = EllipseSeg((num("cx"), num("cy")), (rx, 0), (0, ry), 0.0, TWO_PI)
                self.emit([([seg], True)], m, layer)
        elif tag == "line":
            p0, p1 = (num("x1"), num("y1")), (num("x2"), num("y2"))
            if p0 != p1:
                self.emit([([LineSeg(p0, p1)], False)], m, layer)
        elif tag in ("polyline", "polygon"):
            v = [float(x) for x in _NUM.findall(el.get("points", ""))]
            pts = [np.array(v[i:i + 2]) for i in range(0, len(v) - 1, 2)]
            closed = tag == "polygon"
            n = len(pts)
            segs = [LineSeg(pts[i], pts[(i + 1) % n]) for i in range(n if closed else n - 1)
                    if math.hypot(*(pts[(i + 1) % n] - pts[i])) > 1e-12]
            if segs:
                self.emit([(segs, closed)], m, layer)


def read_svg(path: str) -> RawDrawing:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise SvgError(f"Некорректный SVG: {exc}")
    if _local(root.tag) != "svg":
        raise SvgError("Корневой элемент файла не <svg>")

    w = _parse_length(root.get("width"))
    h = _parse_length(root.get("height"))
    vb = [float(x) for x in _NUM.findall(root.get("viewBox", ""))]
    notes = []
    if len(vb) == 4 and vb[2] > 0 and vb[3] > 0:
        if w and h:
            sx = w[0] * _UNIT_MM.get(w[1], _PX_MM) / vb[2]
            sy = h[0] * _UNIT_MM.get(h[1], _PX_MM) / vb[3]
            notes.append(f"размер {w[0]:g}{w[1] or 'px'} × {h[0]:g}{h[1] or 'px'}, viewBox {vb[2]:g}×{vb[3]:g}")
        else:
            sx = sy = _PX_MM
            notes.append("размеры не заданы: единицы viewBox приняты за px (96 dpi)")
        base = mat_scale(sx, sy) @ mat_translate(-vb[0], -vb[1])
    else:
        k = _UNIT_MM.get(w[1], _PX_MM) if w else _PX_MM
        base = mat_scale(k)
        notes.append("viewBox нет: единицы приняты по атрибуту width" if w else "viewBox нет: единицы приняты за px (96 dpi)")
    base = mat_scale(1.0, -1.0) @ base   # Y вверх, как в CAD

    rd = _Reader()
    rd.index(root)
    rd.walk(root, base, "SVG")
    for i, p in enumerate(rd.paths):
        p.order = i
    return RawDrawing(path, rd.paths, "SVG: " + "; ".join(notes), {}, rd.warnings)
