#!/usr/bin/env python3
"""External (RadioGen) background fcls for fcl-gammas/ and fcl-neutrons/ in the v8 geometry.

1. Every existing fcl in fcl-gammas/ and fcl-neutrons/ is moved to the v8 GDML and gets a box
   that tightly contains the volume(s) its RadioGen Volume string selects (+1 cm).
   RadioGen (EC version) generates BqPercc x box-volume x window decays per event and redraws
   each position until it lands in Material && Volume; j4bgexp gets the live time from
   Ngood / (mass x activity x yield), so the box only has to CONTAIN the volume. A tight box
   keeps decays/event ~ physical and avoids ~1e4 redraws/decay for thin shells.
2. New sources (SOURCES below) are written from the volConcrete templates.
   BqPercc = assumed activity [Bq/kg] x GDML density / 1000. If that gives more than
   CAP_GAMMA (CAP_NEUTRON) primaries per event, BqPercc is scaled down to the cap (memory: the
   rock test had 47k gammas/event at 2.7 GB). The unscaled value is recorded in the fcl, and the
   analysis normalizes with whatever BqPercc the fcl uses, so results can be rescaled linearly.
Box extents: geometry_bboxes_v8.txt (from geometry_bboxes.py / diag/vd_fcl_volume_bbox.py).
EC, 30-Dec-2026
"""
import os
import re

BKGD = os.path.dirname(os.path.abspath(__file__))
GDML = "dunevd10kt_3view_30deg_v8_full10kt_shielded_warm12mm_ggd.gdml"
BBOXES = os.path.join(BKGD, "geometry_bboxes_v8.txt")
WINDOW_S = 4.492e-3          # T1 - T0 = 2 x 2.246 ms
MARGIN = 1.0                 # cm
CAP_GAMMA, CAP_NEUTRON = 30000, 10000
LARG4DET = ('# Geant4 geometry: without this, larg4 uses the dunefd_simulation_services default (HD dune10kt_v6_refactored.gdml). EC 30-Dec-2026\n'
            f'services.LArG4Detector.gdmlFileName_: "{GDML}"\n'
            'services.LArG4Detector.volumeNames: [ "volTPCActive" ]\n'
            'services.LArG4Detector.stepLimits: [ 0.4 ]\n')

# RadioGen Volume string -> bbox key in geometry_bboxes_v8.txt
VOLKEY = {"volRadioRockShell": "volRadioRockShell", "volShotbox": "volShotbox", "volConcrete": "volConcrete",
          "volGrout": "volGrout", "fShellLog": "fShellLog", "Beam": "Beam", "volSteelShell": "volSteelShell",
          "ShellOutLog": "ShellOutLog", "Belt": "Belt", "FoamLog": "FoamLog", "WoodLog": "WoodLog",
          "boxshapeVol": "boxshapeVol"}

# Assumed activities (Bq/kg). radiopurity.org search was down (HTTP 500) on 30-Dec-2026, so:
STEEL = {"238U": 0.021, "232Th": 0.0352, "40K": 0.010, "60Co": 0.137,
         "_src": "DUNE SDSMT+SURF assay of APA SS304 (dunesim hd_common: U-late 21, Th 35.2 (90% UL), "
                 "60Co 137 mBq/kg); 40K 10 mBq/kg typical steel upper limit"}
SOURCES = [
    # tag, Volume, Material, density g/cc, activities, NeuCBOT material tag or None, gamma nuclides
    ("volSteelShell", "volSteelShell", "STEEL_STAINLESS_Fe7Cr2Ni", 7.93, STEEL, "SS304", ["238U", "232Th", "40K", "60Co"]),
    ("fShellLog",     "fShellLog",     "fDuneSteel", 7.93, STEEL, None,         ["60Co"]),
    ("WarmSkin",      "ShellOutLog",   "fDuneSteel", 7.93, STEEL, "fDuneSteel", ["238U", "232Th", "40K", "60Co"]),
    ("Belts",         "Belt",          "fDuneSteel", 7.93, STEEL, "fDuneSteel", ["238U", "232Th", "40K", "60Co"]),
    ("volBeams",      "Beam",          "fDuneSteel", 7.93, STEEL, None,         ["60Co"]),
    ("Foam", "FoamLog", "foam_protoDUNE_RPUF_assayedSample", 0.09,
     {"238U": 0.0124, "232Th": 0.00406, "40K": 0.155,
      "_src": "typical rigid PU foam ICP-MS: 1 ppb U, 1 ppb Th, 5 ppm K (placeholder for the PNNL R-PUF assay)"},
     "Foam", ["238U", "232Th", "40K"]),
    ("Wood", "WoodLog", "Wood", 0.5,
     {"238U": 2.0, "232Th": 2.0, "40K": 100.,
      "_src": "typical plywood: 2 Bq/kg U, 2 Bq/kg Th, 100 Bq/kg 40K"}, "Wood", ["238U", "232Th", "40K"]),
    ("BPShield", "boxshapeVol", "BP", 0.95,
     {"238U": 0.3, "232Th": 0.2, "40K": 3.0,
      "_src": "typical 5% borated polyethylene: 0.3 Bq/kg U, 0.2 Bq/kg Th, 3 Bq/kg 40K"}, "BP", ["238U", "232Th", "40K"]),
]
NEUTRON_CHAINS = [("Early", "Early_U", "238U"), ("Late", "Late_U", "238U"), ("Th", "Th", "232Th")]


def read_bboxes():
    bb = {}
    for line in open(BBOXES):
        m = re.match(r"BBOX\s+(\S+)\s+n=\s*\d+\s+(.+)", line)
        if m:
            bb[m.group(1)] = [float(v) for v in m.group(2).split()]
            continue
        m = re.match(r"(\S+)\s+n=\s*\d+\s+x\[\s*(\S+),\s*(\S+)\]\s+y\[\s*(\S+),\s*(\S+)\]\s+z\[\s*(\S+),\s*(\S+)\]", line)
        if m:
            bb[m.group(1)] = [float(v) for v in m.groups()[1:]]
    return bb


def box_of(bb, volume):
    x0, x1, y0, y1, z0, z1 = bb[VOLKEY[volume]]
    b = [x0 - MARGIN, x1 + MARGIN, y0 - MARGIN, y1 + MARGIN, z0 - MARGIN, z1 + MARGIN]
    return [round(v, 1) for v in b]


def box_volume(b):
    return (b[1] - b[0]) * (b[3] - b[2]) * (b[5] - b[4])


def set_key(s, key, val):
    """Replace the first uncommented ' key: [ ... ]' line value."""
    pat = re.compile(r"^(\s*" + key + r":\s*)\[[^\]]*\](.*)$", re.M)
    s2, n = pat.subn(lambda m: f"{m.group(1)}[ {val} ]{m.group(2)}", s, count=1)
    assert n == 1, key
    return s2


def set_box_and_gdml(s, b, note):
    s = re.sub(r"^# Box enlarged 30-Dec-2026.*\n", "", s, flags=re.M)
    s = re.sub(r"^# x\[-648\.4,2463\.9\].*\n", "", s, flags=re.M)
    s = re.sub(r"^# Box: .*\n", "", s, flags=re.M)
    s = re.sub(r"^#\s*X1:\s*\[\s*990\.0\s*\]\s*\n", "", s, flags=re.M)
    for k, v in zip(["X0", "X1", "Y0", "Y1", "Z0", "Z1"], b):
        s = set_key(s, k, f"{v:.1f}")
    s = re.sub(r"^(\s*X0:)", f"# Box: {note}\\n\\1", s, count=1, flags=re.M)
    s = re.sub(r'(services\.(?:Aux)?(?:Det)?Geometry\.GDML:\s*)"[^"]*"', f'\\1"{GDML}"', s)
    s = re.sub(r'(services\.Geometry\.GDML:\s*)"[^"]*"', f'\\1"{GDML}"', s)
    s = re.sub(r'(services\.AuxDetGeometry\.GDML:\s*)"[^"]*"', f'\\1"{GDML}"', s)
    # Geant4's own geometry (otherwise dunefd_simulation_services' HD dune10kt_v6_refactored.gdml). EC 30-Dec-2026
    if "services.LArG4Detector.gdmlFileName_" not in s:
        s = re.sub(r'^(services\.AuxDetGeometry\.GDML:[^\n]*\n)',
                   lambda m: m.group(1) + LARG4DET, s, count=1, flags=re.M)
    s = re.sub(r'(services\.LArG4Detector\.gdmlFileName_:\s*)"[^"]*"', f'\\1"{GDML}"', s)
    assert s.count(f'services.LArG4Detector.gdmlFileName_: "{GDML}"') == 1
    return s


def volume_of(s):
    m = re.search(r'^\s*Volume:\s*\[\s*"([^"]*)"', s, flags=re.M)
    return m.group(1)


def capped(bq, b, cap):
    n = bq * box_volume(b) * WINDOW_S
    return (bq, n, 1.0) if n <= cap else (cap / (box_volume(b) * WINDOW_S), n, cap / n)


def main():
    bb = read_bboxes()
    # ---- 1. existing fcls: v8 GDML + tight box -----------------------------------------------
    for d in ("fcl-gammas", "fcl-neutrons"):
        for fn in sorted(os.listdir(os.path.join(BKGD, d))):
            if not fn.endswith(".fcl"):
                continue
            p = os.path.join(BKGD, d, fn)
            s = open(p).read()
            vol = volume_of(s)
            b = box_of(bb, vol)
            s = set_box_and_gdml(s, b, f'bbox of all "{vol}" volumes + {MARGIN:.0f} cm, {GDML}, EC 30-Dec-2026')
            open(p, "w").write(s)
            print(f"updated {d}/{fn:55s} Volume {vol:18s} box {b}")
    # ---- 2. new sources ------------------------------------------------------------------------
    tg = open(os.path.join(BKGD, "fcl-gammas", "prodbackground_gamma_larfd_volConcrete_238U.fcl")).read()
    tn = open(os.path.join(BKGD, "fcl-neutrons", "prodbackground_neutron_larfd_volConcrete_Early.fcl")).read()
    for tag, vol, mat, rho, act, nmat, gnucs in SOURCES:
        b = box_of(bb, vol)
        jobs = [("gamma", nuc, f"{nuc}GammaOnly", act[nuc], CAP_GAMMA) for nuc in gnucs]
        if nmat:
            jobs += [("neutron", ch, f"{nmat}_{spec}_NeuCBOT", act[par], CAP_NEUTRON) for ch, spec, par in NEUTRON_CHAINS]
        for kind, sfx, nuclide, a_bqkg, cap in jobs:
            bq0 = a_bqkg * rho / 1000.
            bq, n0, scale = capped(bq0, b, cap)
            s = tg if kind == "gamma" else tn
            s = set_key(s, "Nuclide", f'"{nuclide}"')
            s = set_key(s, "Material", f'"{mat}"')
            s = set_key(s, "Volume", f'"{vol}" ')
            s = set_key(s, "BqPercc", f"{bq:.4E}")
            s = re.sub(r"^(\s*BqPercc:.*)$",
                       f"\\1\n# BqPercc: {a_bqkg:g} Bq/kg ({act['_src']}) x {rho} g/cc = {bq0:.4E} Bq/cc"
                       + (f"; scaled by {scale:.4g} to cap {cap} primaries/event (unscaled {n0:.3g})" if scale < 1 else
                          f"; {n0:.3g} primaries/event"), s, count=1, flags=re.M)
            s = set_box_and_gdml(s, b, f'bbox of all "{vol}" volumes + {MARGIN:.0f} cm, {GDML}, EC 30-Dec-2026')
            if kind == "gamma":
                hist = f"gammas_{tag}_{nuclide}-hist.root"
                out = os.path.join(BKGD, "fcl-gammas", f"prodbackground_gamma_larfd_{tag}_{sfx}.fcl")
            else:
                hist = f"neutrons_{tag}_{ {'Early': 'U_Early', 'Late': 'U_Late', 'Th': 'Th'}[sfx] }-hist.root".replace(" ", "")
                out = os.path.join(BKGD, "fcl-neutrons", f"prodbackground_neutron_larfd_{tag}_{sfx}.fcl")
            s = re.sub(r'(TFileService:\s*\{ fileName: )"[^"]*"', f'\\1"{hist}"', s)
            s = s.replace("Now repurposed  for Neutrons from concrete.", f"Now used for {tag}.")
            s = re.sub(r"^# volGrout .*\n", "", s, flags=re.M)
            s = (f"# {kind} source {tag} ({vol}, {mat}), nuclide {nuclide}; generated by make_fcl_external.py, EC 30-Dec-2026\n" + s)
            open(out, "w").write(s)
            print(f"wrote {os.path.relpath(out, BKGD):70s} BqPercc {bq:.3E} ({n0:9.3g} -> {min(n0, cap):8.3g} /event)")


if __name__ == "__main__":
    main()
