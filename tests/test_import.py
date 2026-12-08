import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

from catnesting.core.geometry import SplineSeg, bulge_seg  # noqa: E402
from catnesting.core.model import ImportOptions  # noqa: E402
from catnesting.importer import import_file  # noqa: E402
from dxfgen import Dxf  # noqa: E402


def load(d: Dxf, options=None, name="t.dxf"):
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, name)
        d.save(p)
        return import_file(p, options)


def load_svg(text, options=None):
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "t.svg")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return import_file(p, options)


class TestGeometry(unittest.TestCase):
    def test_nurbs_quarter_circle(self):
        w = math.sqrt(0.5)
        s = SplineSeg(2, [(1, 0), (1, 1), (0, 1)], [0, 0, 0, 1, 1, 1], [1, w, 1])
        p = s.point(0.5)
        self.assertAlmostEqual(math.hypot(*p), 1.0, places=9)
        pts = s.flatten(0.001)
        self.assertLess(np.max(np.abs(np.hypot(pts[:, 0], pts[:, 1]) - 1)), 0.002)

    def test_bulge_semicircle(self):
        seg = bulge_seg((0, 0), (10, 0), 1.0)
        self.assertAlmostEqual(seg.c[0], 5.0)
        self.assertAlmostEqual(seg.c[1], 0.0)
        self.assertAlmostEqual(float(np.hypot(*seg.u)), 5.0)
        box = seg.bbox()
        self.assertAlmostEqual(box[1], -5.0, places=9)   # CCW-дуга уходит вниз


class TestDxf(unittest.TestCase):
    def test_rectangles_and_grouping(self):
        d = Dxf()
        d.lwpolyline([(0, 0), (600, 0), (600, 300), (0, 300)])
        d.lwpolyline([(700, 0), (1300, 0), (1300, 300), (700, 300)])
        d.rect_lines(0, 400, 200, 100)
        r = load(d)
        self.assertEqual(len(r.parts), 3)
        self.assertEqual(len(r.groups), 2)
        g = r.groups[0]
        self.assertEqual(g.qty, 2)
        self.assertAlmostEqual(g.width, 600)
        self.assertAlmostEqual(g.height, 300)
        self.assertAlmostEqual(g.area, 180000)

    def test_u_shape_is_one_part_with_true_area(self):
        d = Dxf()
        d.lwpolyline([(0, 0), (300, 0), (300, 200), (200, 200), (200, 50), (100, 50), (100, 200), (0, 200)])
        r = load(d)
        self.assertEqual(len(r.parts), 1)
        self.assertAlmostEqual(r.parts[0].area, 300 * 200 - 100 * 150)  # внутреннее пространство свободно

    def test_hole_circle_and_island(self):
        d = Dxf()
        d.lwpolyline([(0, 0), (400, 0), (400, 300), (0, 300)])
        d.circle((100, 150), 40)
        r = load(d)
        self.assertEqual(len(r.parts), 1)
        self.assertEqual(len(r.parts[0].holes), 1)
        self.assertAlmostEqual(r.parts[0].area, 120000 - math.pi * 1600, delta=5)

        d = Dxf()
        d.lwpolyline([(0, 0), (300, 0), (300, 300), (0, 300)])
        d.lwpolyline([(50, 50), (250, 50), (250, 250), (50, 250)])
        d.lwpolyline([(100, 100), (200, 100), (200, 200), (100, 200)])
        r = load(d)
        self.assertEqual(len(r.parts), 2)     # рамка с вырезом + деталь внутри выреза
        self.assertEqual(sorted(len(p.holes) for p in r.parts), [0, 1])

    def test_c_shape_from_arcs_and_lines(self):
        d = Dxf()
        cx, cy, R, r = 800, 100, 150, 100
        a0, a1 = 30, 330
        p = lambda rad, a: (cx + rad * math.cos(math.radians(a)), cy + rad * math.sin(math.radians(a)))
        d.arc((cx, cy), R, a0, a1)
        d.arc((cx, cy), r, a0, a1)
        d.line(p(R, a0), p(r, a0))
        d.line(p(R, a1), p(r, a1))
        res = load(d)
        self.assertEqual(len(res.parts), 1)
        expected = 0.5 * math.radians(300) * (R * R - r * r)
        self.assertAlmostEqual(res.parts[0].area, expected, delta=expected * 5e-4)
        self.assertAlmostEqual(res.parts[0].height, 300, places=6)

    def test_gap_tolerance(self):
        d = Dxf()
        d.rect_lines(0, 0, 100, 50, gap=0.03)
        self.assertEqual(len(load(d).parts), 1)
        d = Dxf()
        d.rect_lines(0, 0, 100, 50, gap=0.5)
        r = load(d)
        self.assertEqual(len(r.parts), 0)
        self.assertTrue(any("Незамкнутых" in w for w in r.warnings))
        r = load(d, ImportOptions(join_tol=1.0))
        self.assertEqual(len(r.parts), 1)

    def test_ellipse_and_spline(self):
        d = Dxf()
        d.ellipse((0, 0), (150, 0), 0.5)
        r = load(d)
        self.assertAlmostEqual(r.parts[0].area, math.pi * 150 * 75, delta=15)
        self.assertAlmostEqual(r.parts[0].width, 300, places=6)
        self.assertAlmostEqual(r.parts[0].height, 150, places=6)

        d = Dxf()
        d.spline([(0, 0), (100, -60), (200, 60), (300, 0), (300, 200), (150, 280), (0, 200), (0, 0)])
        r = load(d)
        self.assertEqual(len(r.parts), 1)
        self.assertGreater(r.parts[0].area, 30000)

    def test_units_and_layers(self):
        d = Dxf(insunits=5)   # сантиметры
        d.lwpolyline([(0, 0), (10, 0), (10, 5), (0, 5)], layer="DETAIL")
        d.lwpolyline([(20, 0), (30, 0), (30, 5), (20, 5)], layer="FRAME")
        r = load(d)
        self.assertAlmostEqual(r.parts[0].width, 100)
        self.assertEqual(len(r.parts), 2)
        r = load(d, ImportOptions(layers={"DETAIL"}))
        self.assertEqual(len(r.parts), 1)

    def test_duplicate_and_container(self):
        d = Dxf()
        d.lwpolyline([(0, 0), (100, 0), (100, 100), (0, 100)])
        d.lwpolyline([(0, 0), (100, 0), (100, 100), (0, 100)])
        r = load(d)
        self.assertEqual(len(r.parts), 1)

        d = Dxf()
        d.lwpolyline([(-50, -50), (1000, -50), (1000, 500), (-50, 500)])     # рамка листа
        d.lwpolyline([(0, 0), (300, 0), (300, 300), (0, 300)])
        d.circle((150, 150), 40)
        r = load(d, ImportOptions(drop_container=True))
        self.assertEqual(len(r.parts), 1)
        self.assertEqual(len(r.parts[0].holes), 1)

    def test_not_dxf(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "x.dxf")
            with open(p, "w") as f:
                f.write("0\nEOF\n")
            with self.assertRaises(Exception):
                import_file(p)


class TestSvg(unittest.TestCase):
    def test_units_and_flip(self):
        r = load_svg('<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm" viewBox="0 0 10 5">'
                     '<rect x="1" y="1" width="4" height="2"/></svg>')
        self.assertAlmostEqual(r.parts[0].width, 40)
        self.assertAlmostEqual(r.parts[0].height, 20)

    def test_path_holes_arcs_and_transform(self):
        r = load_svg('<svg xmlns="http://www.w3.org/2000/svg" width="200mm" height="100mm" viewBox="0 0 200 100">'
                     '<g transform="translate(10,10) scale(2)">'
                     '<path d="M0 0 H50 V30 H0 Z M10 10 H20 V20 H10 Z"/>'
                     '<path d="M60 0 a15 15 0 0 1 30 0 Z"/></g></svg>')
        self.assertEqual(len(r.parts), 2)
        big = max(r.parts, key=lambda p: p.width)
        self.assertAlmostEqual(big.width, 100)
        self.assertEqual(len(big.holes), 1)
        self.assertAlmostEqual(big.area, 100 * 60 - 20 * 20, delta=0.5)
        half = min(r.parts, key=lambda p: p.width)
        # полукруг R=30; вписанный полигон с допуском 0,02 мм занижает площадь примерно на 1,2 мм²
        self.assertAlmostEqual(half.area, math.pi * 30 ** 2 / 2, delta=2.0)

    def test_samples_folder(self):
        sdir = os.path.join(os.path.dirname(HERE), "samples")
        if not os.path.isdir(sdir):
            self.skipTest("нет samples")
        for name in os.listdir(sdir):
            r = import_file(os.path.join(sdir, name))
            self.assertGreater(len(r.parts), 0, name)


if __name__ == "__main__":
    unittest.main()
