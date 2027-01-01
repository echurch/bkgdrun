"""Shared by slurm{gamma,neutron,internal}ana/j4bgexp.py. EC 01-Jan-2027

Reads what larsim LArG4Ana writes when the sim fcl sets physics.analyzers.largana.FidBoxes:
  largana/FidBoxes : one row per fiducial box (Name, X0, X1, Y0, Y1, Z0, Z1) [cm]
  largana/EdepTree : one row per primary (generator) particle that deposited energy in the
                     sensitive LAr volumes: EdepLAr [MeV], EdepFid[k] / CenX,Y,Z[k] per box k,
                     PrimPdg, PrimKE [MeV], PrimT [ns], PrimFound, Evt, ...
and turns them into the JSON histograms. The boxes come only from the hist files, so they are set
once, in the sim fcl.
"""
import numpy as np
import ROOT

EBINS = np.around(np.arange(0., 10.10, 0.10), 6)   # MeV; same edges as the old gamma/neutron "hits"
NEB = len(EBINS) - 1
PDG_ALPHA = 1000020040
PERDECAY_MAX_ROWS = 30_000_000                        # above this, skip the per-decay grouping (memory)


def read_fidboxes(filelist):
    """[{'name', 'lo': [x0,y0,z0], 'hi': [x1,y1,z1]}, ...] from largana/FidBoxes; identical in every file."""
    boxes = None
    for fn in filelist:
        f = ROOT.TFile.Open(fn)
        t = f.Get("largana/FidBoxes") if f else None
        if not t:
            raise SystemExit(f"{fn}: no largana/FidBoxes. The sim fcl must set physics.analyzers.largana.FidBoxes "
                             "(LArG4Ana with EdepTree, 01-Jan-2027 or later).")
        these = []
        for row in t:
            these.append({"name": str(row.Name).rstrip("\x00"),
                          "lo": [float(row.X0), float(row.Y0), float(row.Z0)],
                          "hi": [float(row.X1), float(row.Y1), float(row.Z1)]})
        f.Close()
        if boxes is None:
            boxes = these
        elif these != boxes:
            raise SystemExit(f"{fn}: FidBoxes differ from {filelist[0]}: {these} vs {boxes}")
    if not boxes:
        raise SystemExit("FidBoxes tree is empty")
    return boxes


def fiducial_json(box):
    return {"fidx": [box["lo"][0], box["hi"][0]], "fidy": [box["lo"][1], box["hi"][1]],
            "fidz": [box["lo"][2], box["hi"][2]]}


LAR_DENSITY_G_CM3 = 1.3954


def fiducial_mass_kg(box, rho=LAR_DENSITY_G_CM3):
    """Box volume x LAr density (information only). The box also contains the 6 cm cathode plane (~0.5% of the volume)."""
    v = 1.
    for k in range(3):
        v *= box["hi"][k] - box["lo"][k]
    return v * rho / 1000.


def loc_edges(box):
    """30 x 30 x 300 cm bins over the box, as the old "location" histogram."""
    return [np.arange(box["lo"][0], box["hi"][0] + 30., 30.),
            np.arange(box["lo"][1], box["hi"][1] + 30., 30.),
            np.arange(box["lo"][2], box["hi"][2] + 300., 300.)]


def in_box(x, y, z, box):
    lo, hi = box["lo"], box["hi"]
    return (x > lo[0]) & (x < hi[0]) & (y > lo[1]) & (y < hi[1]) & (z > lo[2]) & (z < hi[2])


def hist_json(counts, edges=EBINS):
    return (np.asarray(counts).tolist(), np.around(edges, 6).tolist())


def location_json(h, edges):
    return (np.asarray(h).tolist(), [np.asarray(e).tolist() for e in edges])


def _th1_counts(h):
    return [h.GetBinContent(i) for i in range(1, h.GetNbinsX() + 1)], h.GetBinContent(h.GetNbinsX() + 1)


def _th3_array(h):
    nx, ny, nz = h.GetNbinsX(), h.GetNbinsY(), h.GetNbinsZ()
    a = np.zeros((nx, ny, nz))
    for i in range(nx):
        for j in range(ny):
            for k in range(nz):
                a[i, j, k] = h.GetBinContent(i + 1, j + 1, k + 1)
    return a


def edep_results(filelist, boxes, split_alpha=False, per_decay=False):
    """Per-box Edep histograms from largana/EdepTree, one event loop.

    split_alpha: primary alphas (unquenched Edep) go to "edep_fid_alpha", not "edep_fid".
    per_decay:   also "edep_fid_perdecay": non-alpha primaries summed per (event, primary time),
                 i.e. per Decay0 decay (beta + its de-excitation gammas).
    Returns ({box name: {...}}, {"edep_LAr": ..., "nrows": ...}).
    """
    ch = ROOT.TChain("largana/EdepTree")
    for fn in filelist:
        ch.AddFile(fn)
    nrows = ch.GetEntries()
    out = {b["name"]: {} for b in boxes}
    empty1 = hist_json(np.zeros(NEB))
    if nrows == 0:
        for b in boxes:
            e = loc_edges(b)
            r = out[b["name"]]
            r["edep_fid"] = empty1
            r["edep_location"] = location_json(np.zeros([len(x) - 1 for x in e]), e)
            r["n_edep_fid"] = 0
            r["n_edep_fid_above_10MeV"] = 0
            if split_alpha:
                r["edep_fid_alpha"] = empty1
                r["n_edep_fid_alpha"] = 0
            if per_decay:
                r["edep_fid_perdecay"] = empty1
        return out, {"edep_LAr": empty1, "n_edep_LAr": 0, "nrows": 0}

    df = ROOT.RDataFrame(ch)
    booked = []
    hLAr = df.Filter("EdepLAr > 0").Histo1D(("hLAr", "", NEB, EBINS[0], EBINS[-1]), "EdepLAr")
    nLAr = df.Filter("EdepLAr > 0").Count()
    for k, b in enumerate(boxes):
        d = df.Define("e", f"(double)EdepFid[{k}]").Filter("e > 0")
        d = (d.Define("cx", f"(double)CenX[{k}]").Define("cy", f"(double)CenY[{k}]")
              .Define("cz", f"(double)CenZ[{k}]"))
        dn = d.Filter(f"PrimPdg != {PDG_ALPHA}") if split_alpha else d
        e = loc_edges(b)
        m3 = ROOT.RDF.TH3DModel(f"loc{k}", "", len(e[0]) - 1, np.asarray(e[0], dtype=float),
                                len(e[1]) - 1, np.asarray(e[1], dtype=float),
                                len(e[2]) - 1, np.asarray(e[2], dtype=float))
        entry = {"h": dn.Histo1D((f"h{k}", "", NEB, EBINS[0], EBINS[-1]), "e"),
                 "n": dn.Count(), "loc": dn.Histo3D(m3, "cx", "cy", "cz", "e")}
        if split_alpha:
            da = d.Filter(f"PrimPdg == {PDG_ALPHA}")
            entry["ha"] = da.Histo1D((f"ha{k}", "", NEB, EBINS[0], EBINS[-1]), "e")
            entry["na"] = da.Count()
        booked.append(entry)
    ROOT.RDF.RunGraphs([hLAr] + [x for en in booked for x in en.values()])   # one event loop

    for k, b in enumerate(boxes):
        en, r, e = booked[k], out[b["name"]], loc_edges(b)
        c, over = _th1_counts(en["h"].GetValue())
        r["edep_fid"] = hist_json(c)
        r["n_edep_fid"] = int(en["n"].GetValue())
        r["n_edep_fid_above_10MeV"] = int(over)
        r["edep_location"] = location_json(_th3_array(en["loc"].GetValue()), e)
        if split_alpha:
            ca, _ = _th1_counts(en["ha"].GetValue())
            r["edep_fid_alpha"] = hist_json(ca)
            r["n_edep_fid_alpha"] = int(en["na"].GetValue())

    if per_decay:
        if nrows > PERDECAY_MAX_ROWS:
            print(f"EdepTree has {nrows} rows > {PERDECAY_MAX_ROWS}: per-decay grouping skipped")
            for b in boxes:
                out[b["name"]]["edep_fid_perdecay"] = None
        else:
            cols = ["Evt", "PrimT", "PrimPdg"] + [f"e{k}" for k in range(len(boxes))]
            dd = df.Filter(f"PrimPdg != {PDG_ALPHA}")
            for k in range(len(boxes)):
                dd = dd.Define(f"e{k}", f"(double)EdepFid[{k}]")
            a = dd.AsNumpy(cols)
            key = np.stack([a["Evt"].astype(np.int64), np.round(a["PrimT"].astype(float), 3)], axis=1)
            if len(key):
                _, inv = np.unique(key, axis=0, return_inverse=True)
            for k, b in enumerate(boxes):
                if len(key):
                    s = np.bincount(inv, weights=a[f"e{k}"])
                    s = s[s > 0]
                else:
                    s = np.array([])
                out[b["name"]]["edep_fid_perdecay"] = hist_json(np.histogram(s, bins=EBINS)[0])
                out[b["name"]]["n_edep_fid_perdecay"] = int(len(s))

    cl, _ = _th1_counts(hLAr.GetValue())
    return out, {"edep_LAr": hist_json(cl), "n_edep_LAr": int(nLAr.GetValue()), "nrows": int(nrows)}
