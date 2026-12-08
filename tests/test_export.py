import math
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from catnesting.core.assemble import build_parts  # noqa: E402
from catnesting.core.project import Project, SheetSettings  # noqa: E402
from catnesting.export.writers import write_dxf, write_svg  # noqa: E402
from catnesting.importer import read_drawing  # noqa: E402
from catnesting.nesting.engine import nest  # noqa: E402


def make_result(files, rotation=3, qty=2, texture=False):
    pr = Project()
    for f in files:
        pr.add_raw(read_drawing(os.path.join(ROOT, "samples", f)))
    gs = [g for _, g in pr.entries()]
    for g in gs:
        g.qty, g.rotation = qty, rotation
    s = SheetSettings(width=2000, height=1200, margin=10, gap=6, variants=1, keep_texture=texture)
    return nest(gs, s)[0], gs


class TestExport(unittest.TestCase):
    def roundtrip(self, res, writer, ext):
        sheet = res.sheets[0]
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "out." + ext)
            writer(p, sheet, include_outline=False)
            text = open(p, encoding="utf-8").read()
            back = build_parts(read_drawing(p))
        return sheet, text, back

    def check_same(self, sheet, back, tol=0.004, dy=0.0):
        self.assertEqual(len(back.parts), len(sheet.placed))
        want = sorted(p.part.area for p in sheet.placed)
        got = sorted(p.area for p in back.parts)
        for a, b in zip(want, got):
            self.assertAlmostEqual(a, b, delta=a * tol)
        # координаты: общий габарит совпадает с расчётным положением деталей
        bx0 = min(p.bbox[0] for p in sheet.placed)
        by0 = min(p.bbox[1] for p in sheet.placed)
        bx1 = max(p.bbox[2] for p in sheet.placed)
        by1 = max(p.bbox[3] for p in sheet.placed)
        gx0 = min(p.bbox[0] for p in back.parts)
        gy0 = min(p.bbox[1] for p in back.parts)
        gx1 = max(p.bbox[2] for p in back.parts)
        gy1 = max(p.bbox[3] for p in back.parts)
        for a, b in ((bx0, gx0), (by0 + dy, gy0), (bx1, gx1), (by1 + dy, gy1)):
            self.assertAlmostEqual(a, b, delta=0.1)

    def test_dxf_roundtrip_curves_rotated(self):
        res, _ = make_result(["02_u_and_c_shapes.dxf", "03_plate_with_holes_spline_ellipse.dxf"])
        sheet, text, back = self.roundtrip(res, write_dxf, "dxf")
        self.check_same(sheet, back)
        kinds = set(re.findall(r"(?m)^0\r?\n([A-Z]+)\r?$", text))
        for k in ("POLYLINE", "VERTEX", "SEQEND", "CIRCLE"):
            self.assertIn(k, kinds)
        self.assertIn("AC1009", text)
        self.assertNotIn("LWPOLYLINE", kinds)

    def test_svg_roundtrip_curves_rotated(self):
        res, _ = make_result(["02_u_and_c_shapes.dxf", "03_plate_with_holes_spline_ellipse.dxf"])
        sheet, text, back = self.roundtrip(res, write_svg, "svg")
        # читатель SVG переворачивает Y без сдвига: возвращённые координаты ниже на высоту листа
        self.check_same(sheet, back, dy=-sheet.height)
        self.assertIn("A", text)
        self.assertIn("C", text)

    def test_svg_source_to_both(self):
        res, _ = make_result(["05_shapes.svg"])
        for writer, ext in ((write_dxf, "dxf"), (write_svg, "svg")):
            sheet, _, back = self.roundtrip(res, writer, ext)
            self.check_same(sheet, back, dy=-sheet.height if ext == "svg" else 0.0)

    def test_units_scale_one_to_one(self):
        res, _ = make_result(["01_rectangles.dxf"], rotation=0, qty=1, texture=True)
        sheet = res.sheets[0]
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.svg")
            write_svg(p, sheet)
            t = open(p, encoding="utf-8").read()
        self.assertIn('width="2000mm"', t)
        self.assertIn('viewBox="0 0 2000 1200"', t)


if __name__ == "__main__":
    unittest.main()


class TestSimplify(unittest.TestCase):
    def test_dense_polyline_reduced(self):
        import numpy as np
        from catnesting.core.geometry import LineSeg
        from catnesting.export.simplify import simplify_loop
        pts = []
        # прямоугольник 200x100: стороны по 0.2 мм, скруглённый (синусоида) верх
        for x in np.arange(0, 200, 0.2): pts.append((x, 0.0))
        for y in np.arange(0, 100, 0.2): pts.append((200.0, y))
        for x in np.arange(200, 0, -0.2): pts.append((x, 100 + 10 * math.sin(math.pi * x / 200)))
        for y in np.arange(100, 0, -0.2): pts.append((0.0, y))
        P = np.array(pts, float)
        segs = [LineSeg(P[i], P[(i + 1) % len(P)]) for i in range(len(P))]
        out = simplify_loop(segs, 0.03)
        self.assertLess(len(out), 20)
        self.assertLess(len(out), len(segs) / 50)
        # отклонение от исходных точек
        u = np.linspace(0, 1, 20000)[:, None]
        dense = np.vstack([(s.point(u[:, 0]) if hasattr(s, "p2") else
                            np.asarray(s.p0) * (1 - u) + np.asarray(s.p1) * u) for s in out])
        from scipy.spatial import cKDTree
        d, _ = cKDTree(dense).query(P)
        self.assertLess(d.max(), 0.05)


class TestEngraving(unittest.TestCase):
    def _make(self, tmp):
        from dxfgen import Dxf
        d = Dxf()
        d.lwpolyline([(0, 0), (200, 0), (200, 300), (0, 300)])                 # деталь
        d.lwpolyline([(20, 20), (40, 20), (40, 120), (20, 120)])              # настоящий вырез (паз)
        d.circle((100, 200), 60)                                               # кольцо гравировки (вырез с островком)
        d.circle((100, 200), 50)
        d.lwpolyline([(90, 180), (110, 180), (110, 220), (90, 220)])         # «лепесток»
        d.lwpolyline([(70, 100), (90, 90), (110, 90), (130, 100)], closed=False)   # открытая линия внутри детали
        p = os.path.join(tmp, "eng.dxf")
        d.save(p)
        return p

    def test_engraving_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = build_parts(read_drawing(self._make(tmp)))
            self.assertEqual(len(res.parts), 1)                  # кружок не стал отдельной деталью
            part = res.parts[0]
            self.assertEqual(len(part.holes), 1)                 # вырезан только паз
            self.assertEqual(len(part.extras), 4)                # 2 кольца + лепесток + открытая линия
            pr = Project()
            pr.add_raw(read_drawing(self._make(tmp)))
            gs = [g for _, g in pr.entries()]
            from catnesting.nesting.engine import nest
            r = nest(gs, SheetSettings(width=400, height=400, margin=5, gap=5, variants=1))[0]
            out = os.path.join(tmp, "o.dxf")
            write_dxf(out, r.sheets[0])
            text = open(out).read()
            self.assertGreaterEqual(text.count("ENGRAVE"), 4)
            svg = os.path.join(tmp, "o.svg")
            write_svg(svg, r.sheets[0])
            self.assertIn('id="ENGRAVE"', open(svg, encoding="utf-8").read())
            # со снятой галочкой всё как раньше: кружок стал деталью, линии отброшены
            from catnesting.core.model import ImportOptions
            res2 = build_parts(read_drawing(self._make(tmp)), ImportOptions(engrave=False))
            self.assertGreater(len(res2.parts), 1)
