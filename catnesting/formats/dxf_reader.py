"""Чтение ASCII DXF (в т.ч. из БАЗИС-Мебельщик, CorelDRAW, AutoCAD).

Поддерживаются: LINE, ARC, CIRCLE, ELLIPSE, LWPOLYLINE, POLYLINE, SPLINE, INSERT/BLOCK.
Результат — RawDrawing: контуры в миллиметрах, ось Y вверх.
"""
from __future__ import annotations

import math
from collections import Counter

import numpy as np

from ..core.geometry import (TWO_PI, EllipseSeg, LineSeg, SplineSeg, arc_seg,
                             catmull_rom_segments, circle_seg,
                             clamped_uniform_knots, mat_rotate, mat_scale,
                             mat_translate, polyline_segments)
from ..core.model import Path, RawDrawing


class DxfError(Exception):
    pass


# INSUNITS -> (название, коэффициент в мм)
_UNITS = {
    0: ("без единиц (принято: мм)", 1.0),
    1: ("дюймы", 25.4),
    2: ("футы", 304.8),
    4: ("миллиметры", 1.0),
    5: ("сантиметры", 10.0),
    6: ("метры", 1000.0),
    8: ("микродюймы", 25.4e-6),
    9: ("милы", 25.4e-3),
    10: ("ярды", 914.4),
    13: ("микроны", 1e-3),
    14: ("дециметры", 100.0),
}

_IGNORED = {"TEXT", "MTEXT", "DIMENSION", "HATCH", "POINT", "ATTRIB", "ATTDEF", "LEADER",
            "MLEADER", "TOLERANCE", "IMAGE", "VIEWPORT", "SOLID", "3DFACE", "WIPEOUT",
            "RAY", "XLINE", "OLE2FRAME", "MLINE", "REGION", "BODY", "3DSOLID", "MESH"}


class _Ent:
    __slots__ = ("type", "pairs")

    def __init__(self, etype: str):
        self.type = etype
        self.pairs: list[tuple[int, str]] = []

    def first(self, code: int, default=None):
        for c, v in self.pairs:
            if c == code:
                return v
        return default

    def f(self, code: int, default: float = 0.0) -> float:
        v = self.first(code)
        return default if v is None else float(v)

    def i(self, code: int, default: int = 0) -> int:
        v = self.first(code)
        return default if v is None else int(float(v))

    def all(self, code: int) -> list[str]:
        return [v for c, v in self.pairs if c == code]


def _decode(data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("cp1251", errors="replace")
    return text.lstrip("﻿")


def _tokenize(text: str) -> list[tuple[int, str]]:
    lines = text.splitlines()
    pairs: list[tuple[int, str]] = []
    for k in range(0, len(lines) - 1, 2):
        try:
            code = int(lines[k].strip())
        except ValueError:
            raise DxfError(f"Некорректный DXF: ожидался код группы в строке {k + 1}")
        pairs.append((code, lines[k + 1].strip()))
    return pairs


def _split_entities(pairs, start: int, end: int) -> list[_Ent]:
    ents: list[_Ent] = []
    cur: _Ent | None = None
    for code, val in pairs[start:end]:
        if code == 0:
            cur = _Ent(val.upper())
            ents.append(cur)
        elif cur is not None:
            cur.pairs.append((code, val))
    return ents


def _sections(pairs) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    i, n = 0, len(pairs)
    while i < n:
        if pairs[i] == (0, "SECTION") and i + 1 < n and pairs[i + 1][0] == 2:
            name = pairs[i + 1][1].upper()
            j = i + 2
            while j < n and pairs[j] != (0, "ENDSEC"):
                j += 1
            out[name] = (i + 2, j)
            i = j
        i += 1
    return out


def _header_vars(pairs, rng) -> dict[str, str]:
    out: dict[str, str] = {}
    if rng is None:
        return out
    k = rng[0]
    while k < rng[1]:
        if pairs[k][0] == 9 and k + 1 < rng[1]:
            out[pairs[k][1]] = pairs[k + 1][1]
            k += 2
        else:
            k += 1
    return out


def _closed_path(segs, layer, force: bool = False, eps: float = 1e-6) -> Path:
    closed = force
    if segs:
        gap = float(np.hypot(*(segs[-1].end() - segs[0].start())))
        if gap < eps:
            closed = True
        elif force:
            segs = segs + [LineSeg(segs[-1].end(), segs[0].start())]
    return Path(segs, closed, layer)


class _Converter:
    def __init__(self, blocks: dict[str, tuple[np.ndarray, list[_Ent]]]):
        self.blocks = blocks
        self.skipped: Counter = Counter()
        self.warnings: list[str] = []

    # -- общий цикл
    def convert(self, ents: list[_Ent], m: np.ndarray, depth: int = 0,
                layer_override: str | None = None) -> list[Path]:
        out: list[Path] = []
        i = 0
        while i < len(ents):
            e = ents[i]
            i += 1
            layer = e.first(8, "0")
            if layer_override is not None and layer == "0":
                layer = layer_override
            try:
                if e.type == "POLYLINE":
                    verts = []
                    while i < len(ents) and ents[i].type != "SEQEND":
                        if ents[i].type == "VERTEX":
                            verts.append(ents[i])
                        i += 1
                    i += 1  # SEQEND
                    paths = self._polyline(e, verts, layer)
                elif e.type == "INSERT":
                    paths = self._insert(e, m, depth, layer)
                    out.extend(paths)
                    continue
                else:
                    paths = self._entity(e, layer)
            except (ValueError, ZeroDivisionError) as exc:
                self.warnings.append(f"Не удалось прочитать {e.type}: {exc}")
                continue
            for p in paths:
                out.append(p.transformed(m))
        return out

    def _entity(self, e: _Ent, layer: str) -> list[Path]:
        t = e.type
        if t == "LINE":
            p0 = (e.f(10), e.f(20))
            p1 = (e.f(11), e.f(21))
            if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) < 1e-9:
                return []
            return [Path([LineSeg(p0, p1)], False, layer)]
        if t == "CIRCLE":
            r = e.f(40)
            if r <= 0:
                return []
            return [self._ocs(e, Path([circle_seg((e.f(10), e.f(20)), r)], True, layer))]
        if t == "ARC":
            r = e.f(40)
            if r <= 0:
                return []
            seg = arc_seg((e.f(10), e.f(20)), r, e.f(50), e.f(51))
            return [self._ocs(e, Path([seg], False, layer))]
        if t == "ELLIPSE":
            u = np.array([e.f(11), e.f(21)])
            ratio = e.f(40, 1.0)
            v = ratio * np.array([-u[1], u[0]])
            t0, t1 = e.f(41, 0.0), e.f(42, TWO_PI)
            if abs(t1 - t0 - TWO_PI) < 1e-6:
                t1 = t0 + TWO_PI
            while t1 <= t0:
                t1 += TWO_PI
            seg = EllipseSeg((e.f(10), e.f(20)), u, v, t0, t1)
            return [self._ocs(e, Path([seg], seg.is_full(), layer))]
        if t == "LWPOLYLINE":
            return [self._lwpolyline(e, layer)]
        if t == "SPLINE":
            return self._spline(e, layer)
        if t in _IGNORED or t in ("VERTEX", "SEQEND", "BLOCK", "ENDBLK"):
            if t in _IGNORED:
                self.skipped[t] += 1
            return []
        self.skipped[t] += 1
        return []

    @staticmethod
    def _ocs(e: _Ent, path: Path) -> Path:
        """Отражение по X при направлении выдавливания Z = -1."""
        if e.f(230, 1.0) < 0:
            return path.transformed(mat_scale(-1.0, 1.0))
        return path

    def _lwpolyline(self, e: _Ent, layer: str) -> Path:
        pts, bulges = [], []
        for code, val in e.pairs:
            if code == 10:
                pts.append([float(val), 0.0])
                bulges.append(0.0)
            elif code == 20 and pts:
                pts[-1][1] = float(val)
            elif code == 42 and bulges:
                bulges[-1] = float(val)
        flag_closed = bool(e.i(70) & 1)
        segs = polyline_segments(pts, bulges, flag_closed)
        if not segs:
            return Path([], False, layer)
        return self._ocs(e, _closed_path(segs, layer, flag_closed))

    def _polyline(self, e: _Ent, verts: list[_Ent], layer: str) -> list[Path]:
        flags = e.i(70)
        if flags & 16 or flags & 64:
            self.skipped["POLYLINE(3D-сетка)"] += 1
            return []
        pts, bulges = [], []
        for v in verts:
            if v.i(70) & 16:      # управляющая точка сплайн-аппроксимации
                continue
            pts.append((v.f(10), v.f(20)))
            bulges.append(v.f(42))
        segs = polyline_segments(pts, bulges, bool(flags & 1))
        if not segs:
            return []
        return [self._ocs(e, _closed_path(segs, layer, bool(flags & 1)))]

    def _spline(self, e: _Ent, layer: str) -> list[Path]:
        degree = e.i(71, 3)
        flags = e.i(70)
        knots = [float(v) for v in e.all(40)]
        weights = [float(v) for v in e.all(41)]
        ctrl: list[list[float]] = []
        fit: list[list[float]] = []
        for code, val in e.pairs:
            if code == 10:
                ctrl.append([float(val), 0.0])
            elif code == 20 and ctrl:
                ctrl[-1][1] = float(val)
            elif code == 11:
                fit.append([float(val), 0.0])
            elif code == 21 and fit:
                fit[-1][1] = float(val)
        closed_flag = bool(flags & 1)
        if len(ctrl) >= degree + 1 and degree >= 1:
            if len(knots) != len(ctrl) + degree + 1:
                knots = list(clamped_uniform_knots(len(ctrl), degree))
            w = weights if len(weights) == len(ctrl) else None
            segs = [SplineSeg(degree, ctrl, knots, w)]
        elif len(fit) >= 2:
            segs = catmull_rom_segments(fit, closed_flag)
        else:
            self.warnings.append("SPLINE без достаточного числа точек пропущен")
            return []
        return [_closed_path(segs, layer, closed_flag, eps=1e-4)]

    def _insert(self, e: _Ent, m: np.ndarray, depth: int, layer: str) -> list[Path]:
        name = e.first(2, "")
        if depth >= 8 or name not in self.blocks:
            if name not in self.blocks:
                self.warnings.append(f"Блок «{name}» не найден")
            return []
        base, ents = self.blocks[name]
        sx, sy = e.f(41, 1.0), e.f(42, 1.0)
        if e.f(230, 1.0) < 0:
            sx = -sx
        t_ins = mat_translate(e.f(10), e.f(20))
        mi = m @ t_ins @ mat_rotate(math.radians(e.f(50))) @ mat_scale(sx, sy) @ mat_translate(-base[0], -base[1])
        if e.i(70, 1) > 1 or e.i(71, 1) > 1:
            self.warnings.append(f"Массив вставок блока «{name}» развёрнут не полностью (только первый экземпляр)")
        return self.convert(ents, mi, depth + 1, layer_override=layer)


def read_dxf(path: str) -> RawDrawing:
    with open(path, "rb") as f:
        data = f.read()
    if data.startswith(b"AutoCAD Binary DXF"):
        raise DxfError("Бинарный DXF не поддерживается. Сохраните файл как текстовый (ASCII) DXF.")
    pairs = _tokenize(_decode(data))
    secs = _sections(pairs)
    if "ENTITIES" not in secs:
        raise DxfError("В файле нет секции ENTITIES — это не похоже на DXF-чертёж.")

    hdr = _header_vars(pairs, secs.get("HEADER"))
    try:
        code = int(float(hdr.get("$INSUNITS", "0")))
    except ValueError:
        code = 0
    name, k = _UNITS.get(code, (f"код единиц {code} (принято: мм)", 1.0))
    unit_note = f"DXF: {name}" + (f", масштаб ×{k:g}" if k != 1.0 else "")

    blocks: dict[str, tuple[np.ndarray, list[_Ent]]] = {}
    if "BLOCKS" in secs:
        cur_name, cur_base, cur_ents = None, np.zeros(2), []
        for e in _split_entities(pairs, *secs["BLOCKS"]):
            if e.type == "BLOCK":
                cur_name = e.first(2, "")
                cur_base = np.array([e.f(10), e.f(20)])
                cur_ents = []
            elif e.type == "ENDBLK":
                if cur_name is not None:
                    blocks[cur_name] = (cur_base, cur_ents)
                cur_name = None
            elif cur_name is not None:
                cur_ents.append(e)

    conv = _Converter(blocks)
    paths = conv.convert(_split_entities(pairs, *secs["ENTITIES"]), mat_scale(k))
    paths = [p for p in paths if p.segments]
    for i, p in enumerate(paths):
        p.order = i
    return RawDrawing(path, paths, unit_note, dict(conv.skipped), conv.warnings)
