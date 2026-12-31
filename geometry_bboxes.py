"""World bbox of all physvols whose volume name full-matches each regex. EC 30-Dec-2026"""
import ROOT, sys, re, numpy as np
ROOT.gErrorIgnoreLevel = ROOT.kError
ROOT.TGeoManager.Import(sys.argv[1]); gm = ROOT.gGeoManager
pats = {"volSteelShell": "volSteelShell", "fShellLog": "fShellLog", "ShellOutLog": "ShellOutLog",
        "Belt": ".*Belt.*", "Beam": ".*Beam.*", "FoamLog": "FoamLog", "WoodLog": "WoodLog",
        "boxshapeVol": "boxshapeVol", "FieldShaper": "volFieldShaper.*", "ArapucaG10": "Arapuca(Double)?",
        "AnodeTop": "volAnodePlate", "AnodeBottom": "volAnodePlateBottom", "Cathode": "volCathodeGrid",
        "TPCEncl": "volEnclosureTPC", "Cryostat": "volCryostat"}
ext = {k: [] for k in pats}
it = ROOT.TGeoIterator(gm.GetTopVolume())
while True:
    node = it.Next()
    if not node: break
    v = node.GetVolume().GetName()
    hit = [k for k, p in pats.items() if re.fullmatch(p, v)]
    if hit:
        mat = ROOT.TGeoHMatrix(it.GetCurrentMatrix()); s = node.GetVolume().GetShape()
        dx, dy, dz = s.GetDX(), s.GetDY(), s.GetDZ(); o = s.GetOrigin(); pts = []
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    loc = np.array([o[0]+sx*dx, o[1]+sy*dy, o[2]+sz*dz], dtype="d"); g = np.zeros(3, dtype="d")
                    mat.LocalToMaster(loc, g); pts.append(g.copy())
        pts = np.array(pts)
        for k in hit: ext[k].append((pts.min(0), pts.max(0)))
    if v.startswith("volTPC") or "Wire" in v: it.Skip()
for k in pats:
    e = ext[k]
    if not e: print(k, "none"); continue
    lo = np.min([a for a, b in e], 0); hi = np.max([b for a, b in e], 0)
    print(f"BBOX {k:12s} n={len(e):5d} {lo[0]:.2f} {hi[0]:.2f} {lo[1]:.2f} {hi[1]:.2f} {lo[2]:.2f} {hi[2]:.2f}")
