import math
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from catnesting.core.model import ImportOptions  # noqa: E402
from catnesting.core.project import Project, SheetSettings  # noqa: E402
from catnesting.importer import read_drawing  # noqa: E402
from catnesting.nesting.engine import nest, verify_result  # noqa: E402
from dxfgen import Dxf  # noqa: E402
import tempfile  # noqa: E402


def groups_from(d: Dxf, qty=None):
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "t.dxf")
        d.save(p)
        pr = Project()
        pr.add_raw(read_drawing(p))
    gs = [g for _, g in pr.entries()]
    if qty:
        for g, q in zip(gs, qty):
            g.qty = q
    return gs


def rect(d, x, y, w, h):
    d.lwpolyline([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])


class TestNesting(unittest.TestCase):
    def test_rectangles_no_overlap_and_gap(self):
        d = Dxf()
        rect(d, 0, 0, 600, 300)
        rect(d, 1000, 0, 400, 400)
        gs = groups_from(d, [4, 3])
        s = SheetSettings(width=2000, height=1000, margin=10, gap=5, variants=2)
        res = nest(gs, s)[0]
        self.assertEqual(res.placed_count, 7)
        self.assertFalse(res.unplaced)
        v = verify_result(res)
        self.assertTrue(v["ok"], v["problems"])
        self.assertGreaterEqual(v["min_distance"], 4.8)

    def test_part_goes_inside_u_shape(self):
        d = Dxf()
        d.lwpolyline([(0, 0), (300, 0), (300, 200), (200, 200), (200, 50), (100, 50), (100, 200), (0, 200)])
        rect(d, 400, 0, 80, 80)
        gs = groups_from(d)
        # лист чуть больше самой П-детали: малый квадрат помещается только внутрь выреза
        s = SheetSettings(width=320, height=220, margin=5, gap=5, variants=1, keep_texture=True)
        res = nest(gs, s)[0]
        self.assertEqual(len(res.sheets), 1)
        self.assertEqual(res.placed_count, 2)
        self.assertTrue(verify_result(res)["ok"])

    def test_part_goes_inside_hole(self):
        d = Dxf()
        rect(d, 0, 0, 300, 300)
        rect(d, 50, 50, 200, 200)       # вырез
        rect(d, 500, 0, 100, 100)       # малая деталь
        gs = groups_from(d)
        s = SheetSettings(width=310, height=310, margin=5, gap=5, variants=1)
        res = nest(gs, s)[0]
        self.assertEqual(res.placed_count, 2)
        self.assertEqual(len(res.sheets), 1)
        self.assertTrue(verify_result(res)["ok"])

    def test_texture_blocks_rotation(self):
        d = Dxf()
        rect(d, 0, 0, 900, 100)
        gs = groups_from(d, [1])
        s = SheetSettings(width=300, height=1000, margin=0, gap=5, variants=1, keep_texture=True)
        res = nest(gs, s)[0]
        self.assertEqual(res.placed_count, 0)          # повернуть нельзя — не поместится
        s.keep_texture = False
        res = nest(gs, s)[0]
        self.assertEqual(res.placed_count, 1)
        self.assertAlmostEqual(res.sheets[0].placed[0].angle % 180, 90.0)

    def test_sheet_limit_and_multi_sheet(self):
        d = Dxf()
        rect(d, 0, 0, 500, 500)
        gs = groups_from(d, [5])
        s = SheetSettings(width=1100, height=600, margin=10, gap=5, variants=1, count=2)
        res = nest(gs, s)[0]
        self.assertEqual(res.placed_count, 4)
        self.assertEqual(sum(n for _, n, _ in res.unplaced), 1)
        s.count = 0
        res = nest(gs, s)[0]
        self.assertEqual((res.placed_count, len(res.sheets)), (5, 3))

    def test_curved_parts_realistic(self):
        pr = Project()
        pr.add_raw(read_drawing(os.path.join(os.path.dirname(HERE), "samples", "02_u_and_c_shapes.dxf")))
        pr.add_raw(read_drawing(os.path.join(os.path.dirname(HERE), "samples", "03_plate_with_holes_spline_ellipse.dxf")))
        gs = [g for _, g in pr.entries()]
        for g in gs:
            g.qty = 3
            g.rotation = 3
        s = SheetSettings(width=1500, height=1000, margin=10, gap=6, variants=2, keep_texture=False)
        t = time.time()
        res = nest(gs, s)[0]
        dt = time.time() - t
        self.assertFalse(res.unplaced)
        v = verify_result(res)
        self.assertTrue(v["ok"], v["problems"])
        print(f"\n  кривые детали: листов {len(res.sheets)}, {res.stats['utilization']:.1f}%, {dt:.1f} c")


if __name__ == "__main__":
    unittest.main()


class TestFreeRotation(unittest.TestCase):
    def test_free_rotation_aligns_tilted_part(self):
        a = math.radians(30)
        w, l = 50.0, 1000.0
        ux, uy = math.cos(a), math.sin(a)       # вдоль длинной стороны
        vx, vy = -math.sin(a), math.cos(a)
        pts = [(0, 0), (l * ux, l * uy), (l * ux + w * vx, l * uy + w * vy), (w * vx, w * vy)]
        d = Dxf()
        d.lwpolyline([(x + 100, y + 100) for x, y in pts])
        gs = groups_from(d)
        gs[0].rotation = 2
        s = SheetSettings(width=1000, height=300, margin=0, gap=5, variants=1, keep_texture=False)
        self.assertEqual(nest(gs, s)[0].placed_count, 0)        # углы, кратные 90°, не помогают
        s.free_rotation = True
        res = nest(gs, s)[0]
        self.assertEqual(res.placed_count, 1)                   # авто-угол выровнял деталь по оси
        self.assertTrue(verify_result(res)["ok"])


class TestDensity(unittest.TestCase):
    def test_arcs_interlock(self):
        sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
        from density_bench import build
        gs = build()
        s = SheetSettings(width=2800, height=2070, margin=10, gap=5, variants=1, keep_texture=False, free_rotation=True)
        res = nest(gs, s)[0]
        self.assertEqual(res.placed_count, 4)
        self.assertTrue(verify_result(res)["ok"])
        self.assertGreater(res.stats["density"], 38.0)     # дуги сцеплены, а не выложены столбиком


class TestParallel(unittest.TestCase):
    def test_parallel_matches_and_relinks(self):
        d = Dxf()
        rect(d, 0, 0, 300, 200)
        rect(d, 1000, 0, 150, 150)
        gs = groups_from(d, [6, 5])
        s = SheetSettings(width=1500, height=800, margin=10, gap=5, variants=3, workers=2, keep_texture=False)
        res = nest(gs, s)
        self.assertEqual(res[0].placed_count, 11)
        self.assertTrue(all(r.verify["ok"] for r in res))
        for sh in res[0].sheets:
            for p in sh.placed:
                self.assertIs(p.group, gs[p.group_index])      # ссылки на исходные позиции восстановлены
