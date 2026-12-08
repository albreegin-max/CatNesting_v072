"""Создаёт образцы DXF/SVG в папке samples/ (для проверки программы и тестов)."""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from dxfgen import Dxf  # noqa: E402

OUT = os.path.join(ROOT, "samples")


def c_shape(d: Dxf, cx, cy, R, r, a0, a1, layer="0"):
    """С-образная деталь: сектор кольца от угла a0 до a1 (градусы)."""
    p = lambda rad, a: (cx + rad * math.cos(math.radians(a)), cy + rad * math.sin(math.radians(a)))
    d.arc((cx, cy), R, a0, a1, layer)
    d.arc((cx, cy), r, a0, a1, layer)
    d.line(p(R, a0), p(r, a0), layer)
    d.line(p(R, a1), p(r, a1), layer)


def make():
    os.makedirs(OUT, exist_ok=True)

    d = Dxf()   # прямоугольные детали
    d.lwpolyline([(0, 0), (600, 0), (600, 300), (0, 300)])
    d.lwpolyline([(700, 0), (1300, 0), (1300, 300), (700, 300)])
    d.lwpolyline([(0, 400), (400, 400), (400, 800), (0, 800)])
    d.rect_lines(500, 400, 200, 100)
    d.save(os.path.join(OUT, "01_rectangles.dxf"))

    d = Dxf()   # П-образная деталь, маленькая деталь, С-образная деталь с дугами
    d.lwpolyline([(0, 0), (300, 0), (300, 200), (200, 200), (200, 50), (100, 50), (100, 200), (0, 200)])
    d.lwpolyline([(400, 0), (480, 0), (480, 80), (400, 80)])
    c_shape(d, 800, 100, 150, 100, 30, 330)
    d.save(os.path.join(OUT, "02_u_and_c_shapes.dxf"))

    d = Dxf()   # плита с отверстиями, пазом, сплайном и эллипсом
    d.lwpolyline([(0, 0), (400, 0), (400, 300), (0, 300)])
    d.circle((100, 150), 40)
    d.lwpolyline([(220, 100), (340, 100), (340, 200), (220, 200)],
                 bulges=[0, 1.0, 0, 1.0])  # паз-«таблетка» из дуг по bulge
    d.spline([(500, 0), (600, -60), (700, 60), (800, 0), (800, 200), (650, 280), (500, 200), (500, 0)])
    d.ellipse((1000, 100), (150, 0), 0.5)
    d.save(os.path.join(OUT, "03_plate_with_holes_spline_ellipse.dxf"))

    d = Dxf()   # деталь внутри выреза другой детали
    d.lwpolyline([(0, 0), (300, 0), (300, 300), (0, 300)])
    d.lwpolyline([(50, 50), (250, 50), (250, 250), (50, 250)])
    d.lwpolyline([(100, 100), (200, 100), (200, 200), (100, 200)])
    d.save(os.path.join(OUT, "04_nested_part_in_hole.dxf"))

    svg = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="300mm" height="200mm" viewBox="0 0 300 200">
  <g id="parts">
    <path d="M10 10 H110 V90 H10 Z M30 30 H90 V70 H30 Z"/>
    <path d="M150 20 C 200 -10, 250 -10, 280 20 A 40 40 0 0 1 240 100 L 160 100 Z"/>
    <circle cx="60" cy="150" r="30"/>
    <g transform="translate(150,120) rotate(15)"><rect x="0" y="0" width="60" height="40" rx="8"/></g>
  </g>
</svg>
"""
    with open(os.path.join(OUT, "05_shapes.svg"), "w", encoding="utf-8") as f:
        f.write(svg)


if __name__ == "__main__":
    make()
    print("Образцы созданы в", OUT)
