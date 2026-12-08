"""Консольная проверка импорта: python -m catnesting.cli файл.dxf [--png out.png] [--layers A,B]."""
from __future__ import annotations

import argparse
import sys

from .core.model import ImportOptions
from .importer import read_drawing
from .core.assemble import build_parts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="catnesting.cli")
    ap.add_argument("file")
    ap.add_argument("--png", help="сохранить картинку (нужен matplotlib)")
    ap.add_argument("--layers", help="слои через запятую")
    ap.add_argument("--join-tol", type=float, default=0.05)
    ap.add_argument("--drop-container", action="store_true")
    a = ap.parse_args(argv)

    raw = read_drawing(a.file)
    opts = ImportOptions(join_tol=a.join_tol, drop_container=a.drop_container,
                         layers=set(a.layers.split(",")) if a.layers else None)
    res = build_parts(raw, opts)
    print(f"Файл: {a.file}\n{res.info['units']}")
    print(f"Слои: {res.info['layers']}")
    print(f"Контуров: {res.info['loops']}, деталей: {res.info['parts']}, отверстий: {res.info['holes']}")
    for g in res.groups:
        print(f"  {g.name:<12} x{g.qty:<3} {g.width:9.2f} x {g.height:9.2f} мм  S={g.area:12.1f} мм²  отв.={len(g.sample.holes)}")
    for w in res.warnings:
        print("! ", w)

    if a.png:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import PathPatch
        from matplotlib.path import Path as MPath
        fig, ax = plt.subplots(figsize=(10, 7))
        for gi, g in enumerate(res.groups):
            for p in g.parts:
                verts, codes = [], []
                for lp in [p.outer] + p.holes:
                    n = len(lp.polygon)
                    verts += [tuple(x) for x in lp.polygon] + [tuple(lp.polygon[0])]
                    codes += [MPath.MOVETO] + [MPath.LINETO] * (n - 1) + [MPath.CLOSEPOLY]
                ax.add_patch(PathPatch(MPath(verts, codes), fc=plt.cm.tab20(gi % 20), ec="k", lw=0.6, alpha=0.85))
                b = p.bbox
                ax.text((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, p.name, ha="center", va="center", fontsize=7)
        ax.autoscale()
        ax.set_aspect("equal")
        ax.set_xlabel("мм")
        fig.savefig(a.png, dpi=110, bbox_inches="tight")
        print("Картинка:", a.png)
    return 0


if __name__ == "__main__":
    sys.exit(main())
