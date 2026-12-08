import sys, os, time, math, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests"))
import numpy as np
from dxfgen import Dxf
from catnesting.core.project import Project, SheetSettings
from catnesting.importer import read_drawing
from catnesting.nesting.engine import nest, verify_result

def sector(r0, r1, a0, a1, cx=0, cy=0, n=60):
    t = np.radians(np.linspace(a0, a1, n))
    o = [(cx + r1*math.cos(a), cy + r1*math.sin(a)) for a in t]
    i = [(cx + r0*math.cos(a), cy + r0*math.sin(a)) for a in t[::-1]]
    return o + i

def build():
    shapes = [sector(450, 500, 0, 100), sector(380, 430, 20, 175), sector(520, 570, 10, 80),
              [(0,0),(600,0),(600,40),(420,50),(300,129),(0,129)]]
    pr = Project()
    for k, pts in enumerate(shapes):
        d = Dxf(); d.lwpolyline([(x+1000*k, y) for x, y in pts])
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, f"{k}.dxf"); d.save(p); pr.add_raw(read_drawing(p))
    return [g for _, g in pr.entries()]

if __name__ == "__main__":
    gs = build()
    s = SheetSettings(width=2800, height=2070, margin=10, gap=5, variants=3, keep_texture=False, free_rotation=True)
    t = time.time(); res = nest(gs, s)
    r = res[0]; sh = r.sheets[0]
    bb = np.array([p.bbox for p in sh.placed])
    ext = (bb[:,2].max()-bb[:,0].min()) * (bb[:,3].max()-bb[:,1].min())
    area = sum(p.part.area for p in sh.placed)
    print(f"{time.time()-t:.1f}s sheets={len(r.sheets)} bbox {bb[:,2].max():.0f}x{bb[:,3].max():.0f} density={100*area/ext:.1f}% ok={verify_result(r)['ok']}")
