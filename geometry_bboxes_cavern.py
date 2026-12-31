"""World bbox of all physvols whose volume name CONTAINS each RadioGen Volume string (RadioGen uses find()). EC 30-Dec-2026"""
import ROOT, sys, numpy as np
ROOT.gErrorIgnoreLevel = ROOT.kError
ROOT.TGeoManager.Import(sys.argv[1]); gm = ROOT.gGeoManager
keys = ["volRadioRockShell", "volShotbox", "volConcrete", "volGrout", "fShellLog", "Beam"]
ext = {k: [] for k in keys}; names = {k: set() for k in keys}
it = ROOT.TGeoIterator(gm.GetTopVolume())
while True:
    node = it.Next()
    if not node: break
    v = node.GetVolume().GetName()
    hit = [k for k in keys if k in v]
    if hit:
        mat = ROOT.TGeoHMatrix(it.GetCurrentMatrix()); s = node.GetVolume().GetShape()
        dx, dy, dz = s.GetDX(), s.GetDY(), s.GetDZ(); o = s.GetOrigin(); pts = []
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    loc = np.array([o[0]+sx*dx, o[1]+sy*dy, o[2]+sz*dz], dtype="d"); g = np.zeros(3, dtype="d")
                    mat.LocalToMaster(loc, g); pts.append(g.copy())
        pts = np.array(pts)
        for k in hit: ext[k].append((pts.min(0), pts.max(0))); names[k].add(v)
    if "EnclosureTPC" in v or "volTPC" in v: it.Skip()
for k in keys:
    e = ext[k]
    if not e: print(k, "none"); continue
    lo = np.min([a for a, b in e], 0); hi = np.max([b for a, b in e], 0)
    print(f"{k:18s} n={len(e):5d} x[{lo[0]:9.2f},{hi[0]:9.2f}] y[{lo[1]:9.2f},{hi[1]:9.2f}] z[{lo[2]:9.2f},{hi[2]:9.2f}] vols={sorted(names[k])}")
