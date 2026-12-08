import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from catnesting.importer import read_drawing
from catnesting.core.project import Project, SheetSettings
from catnesting.nesting.engine import nest

def go(path, workers, qty=100, variants=4):
    pr = Project(); pr.add_raw(read_drawing(path)); gs = [g for _, g in pr.entries()]
    for g in gs: g.qty = qty; g.rotation = 2
    t = time.time()
    r = nest(gs, SheetSettings(width=2800, height=2070, variants=variants, keep_texture=False, workers=workers))
    print(f"workers={workers} {time.time()-t:.0f}s sheets={len(r[0].sheets)} placed={r[0].placed_count} dens={r[0].stats['density']:.1f} ok={r[0].verify['ok']} cpu={os.cpu_count()}", flush=True)
    return r

if __name__ == "__main__":
    go(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 100)
