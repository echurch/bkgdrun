#!/usr/bin/env python3
"""Generate fcl-internal/*.fcl (Decay0Gen, producer cInternal) for the v8 VD 10 kt geometry from
dunesim's newer VD radiological model (dune_radiological_model_decay0_vd_common.fcl, v3.1.4.VD,
J. Reichenbacher 2023) + its cathode-mesh sets (dune_radiological_model_decay0_vd_1x8x6.fcl),
and add the in-LAr detector materials that model lacks (PDS G10, field cage Al).

Coordinates: dunevd10kt_3view_30deg_v8_full10kt_shielded_warm12mm_ggd.gdml, world x = 0 at the cathode centre
(x is vertical), anodes at x = +-644.34 cm, drift 641.2 cm, y centred, z = 0 at the upstream CRP face.
The dunesim sets were tuned on the single-drift 1x8x6 geometry (anode x = +325, cathode x = -325):
  * LAr x-profiles of the 222Rn daughters are polynomials in |325 - x| = distance below the anode.
    Here: distance from the NEAREST anode = 644.34 - |x|  (both drift volumes).
  * "upperCathodeMesh" plate-out = Gaussian (sigma 0.5 cm) 5 cm above the cathode (x = -320 there),
    with a fixed 'rate' (decays per event) for one drift volume. Here: one source 5 cm above
    (x = +5, top drift) and one 5 cm below (x = -5, bottom drift) the cathode, each with
    rate = BqPercc(222Rn or 42Ar) x ion fraction x (T1-T0) x drift x (W + 2*78) x (L + 2*78),
    the same formula as dunesim with our window (4.492 ms), drift (641.2 cm), and the full 10 kt
    CRP-array W x L (1350.26 x 5998.9 cm, volEnclosureTPC).
Boxes (world cm, +1 cm margin; geometry_bboxes_v8.txt) are given for every volume_gen source: they
avoid the larsimrad findMotherNode bug and keep the MC volume sampling efficient.
EC, 30-Dec-2026
"""
import os
import re

BKGD = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(BKGD, "fcl-gammas", "prodbackground_gamma_larfd_volRadioRock_238U.fcl")
OUTDIR = os.path.join(BKGD, "fcl-internal")
INCLUDES = ['dune_radiological_model_decay0_vd_common.fcl', 'dune_radiological_model_decay0_vd_1x8x6.fcl']
T0, T1 = -2246000., 2246000.
WINDOW_S = (T1 - T0) * 1e-9

# ---- v8 geometry -------------------------------------------------------------------------------
X_ANODE = 644.34          # |x| of both anode planes
DRIFT = 641.2             # cm (v8, cold)
W_CRP, L_CRP = 1350.26, 5998.9
AREA = (W_CRP + 2 * 78.) * (L_CRP + 2 * 78.)
X_MESH_UP, X_MESH_LOW = +5.0, -5.0
BOX = {
    "Cathode":   "X0: -4.05  X1: 4.05  Y0: -676.13 Y1: 676.13 Z0: -1.0  Z1: 5999.9",
    "AnodeTop":  "X0: 643.33  X1: 645.34  Y0: -676.13 Y1: 676.13 Z0: -1.0  Z1: 5999.9",
    "AnodeBot":  "X0: -645.34 X1: -643.33 Y0: -676.13 Y1: 676.13 Z0: -0.47 Z1: 5999.37",
    "PDS":       "X0: -637.8  X1: 637.8   Y0: -747.26 Y1: 747.26 Z0: -113.03 Z1: 6071.03",
    "FieldCage": "X0: -642.74 X1: 642.74  Y0: -685.82 Y1: 685.82 Z0: -10.69 Z1: 6009.59",
}


def u(expr):
    """dunesim 1x8x6 profile variable (325.-x) -> distance from the nearest v8 anode."""
    return expr.replace("325.-x", f"{X_ANODE}-TMath::Abs(x)")


# dunesim vd_common LAr profiles (copied verbatim, then recentred with u())
PROF = {
    "218Po": "10255.2+(41.3788*TMath::Abs(325.-x))-(0.135462*(325.-x)*(325.-x))+(0.000203379*TMath::Power(TMath::Abs(325.-x),3))-(1.14356e-007*TMath::Power(TMath::Abs(325.-x),4))",
    "214Pb": "6520.63+(26.8336*TMath::Abs(325.-x))-(0.0516248*(325.-x)*(325.-x))+(3.858e-005*TMath::Power(TMath::Abs(325.-x),3))",
    "214Bi": "2997.66+(14.8718*TMath::Abs(325.-x))-(0.00824868*(325.-x)*(325.-x))",
    "210Pb": "1863.42+(9.70072*TMath::Abs(325.-x))-(0.0057322*(325.-x)*(325.-x))",
}


def mesh(x0):
    return f'"(7.2257e+4*TMath::Exp(-(x-({x0}))*(x-({x0}))/(2.*0.5*0.5)))+1."'


RN222, AR42 = 1.395e-6, 1.283768e-7
MESH = [  # tag, dunesim set, parent BqPercc, ion fraction (dunesim)
    ("42K",   "dunevd10kt_1x8x6_42Kfrom42Ar_in_upperCathodeMesh",         AR42, 0.80),
    ("218Po", "dunevd10kt_1x8x6_222Rn_chain_218PoOnly_in_upperCathodeMesh", RN222, 0.072257),
    ("214Pb", "dunevd10kt_1x8x6_222Rn_chain_214PbOnly_in_upperCathodeMesh", RN222, 0.322051),
    ("214Bi", "dunevd10kt_1x8x6_222Rn_chain_214BiOnly_in_upperCathodeMesh", RN222, 0.575246),
    ("210Pb", "dunevd10kt_1x8x6_222Rn_chain_210PbOnly_in_upperCathodeMesh", RN222, 0.731822),
    ("210Bi", "dunevd10kt_1x8x6_222Rn_chain_from210Bi_in_upperCathodeMesh", RN222, 0.731822),
    ("212Pb", "dunevd10kt_1x8x6_220Rn_chain_from212Pb_in_upperCathodeMesh", RN222 / 3., 0.672),
]

# FR4 (SDSMT assay used by dunesim for cathode/anode): 40K 7.0, U(late) 5.1, 232Th 7.2 Bq/kg
FR4 = {"40K": 7.0, "238U": 5.1, "232Th": 7.2}
# Aluminium field cage: typical commercial Al alloy (radiopurity.org unavailable 30-Dec-2026)
ALU = {"40K": 0.05, "238U": 0.3, "232Th": 0.2, "60Co": 0.001}
BASE = {"40K": "dunevd10kt_40K_in_Cathode", "238U": "dunevd10kt_238U_chain_in_Cathode",
        "232Th": "dunevd10kt_232Th_chain_in_Cathode", "60Co": "dunevd10kt_40K_in_Cathode"}


def sources():
    S = []  # (tag, pset, extra-fhicl, comment)
    for tag, ps in [("39Ar_LAr", "dunevd10kt_39Ar_in_LAr"), ("85Kr_LAr", "dunevd10kt_85Kr_in_LAr"),
                    ("42Ar_LAr", "dunevd10kt_42Ar_in_LAr"), ("42K_LAr", "dunevd10kt_42Kfrom42Ar_in_LAr"),
                    ("222Rn_LAr", "dunevd10kt_222Rn_chain_222RnOnly_in_LAr"),
                    ("212Pb_chain_LAr", "dunevd10kt_220Rn_chain_212PbOnly_in_LAr")]:
        S.append((tag, ps, "", "dunesim VD model, uniform in LAr"))
    for iso in ["218Po", "214Pb", "214Bi", "210Pb"]:
        S.append((f"{iso}_LAr", f"dunevd10kt_222Rn_chain_{iso}Only_in_LAr", f'distrib_x: "{u(PROF[iso])}"',
                  "dunesim VD model; x-profile recentred: |325-x| -> 644.34-|x| (distance from nearest anode)"))
    for iso, ps, a, f in MESH:
        rate = a * f * WINDOW_S * DRIFT * AREA
        for side, x0 in (("Up", X_MESH_UP), ("Low", X_MESH_LOW)):
            S.append((f"{iso}_CathodeMesh{side}", ps, f"rate: {rate:.5g}  distrib_x: {mesh(x0)}",
                      f"plate-out {abs(x0):g} cm {'above' if x0 > 0 else 'below'} the cathode; rate = {a:.6g} Bq/cc x {f} "
                      f"x {WINDOW_S:g} s x {DRIFT} cm x {AREA:.6g} cm2 = {rate:.5g} decays/event"))
    for iso in ["40K", "238U", "232Th"]:
        ps = {"40K": "dunevd10kt_40K_in_Cathode", "238U": "dunevd10kt_238U_chain_in_Cathode",
              "232Th": "dunevd10kt_232Th_chain_in_Cathode"}[iso]
        S.append((f"{iso}_Cathode", ps, BOX["Cathode"], "dunesim VD model (FR4 assay), volCathodeGrid G10"))
        pa = {"40K": "dunevd10kt_40K_in_Anode", "238U": "dunevd10kt_238U_chain_in_Anode",
              "232Th": "dunevd10kt_232Th_chain_in_Anode"}[iso]
        S.append((f"{iso}_AnodeTop", pa, 'volume_gen: "volAnodePlate"  ' + BOX["AnodeTop"],
                  "dunesim VD model (FR4 PCB assay in 0.01 cm vm2000 AnodePlate), top CRPs"))
        S.append((f"{iso}_AnodeBottom", pa, 'volume_gen: "volAnodePlateBottom"  ' + BOX["AnodeBot"],
                  "dunesim VD model (FR4 PCB assay in 0.01 cm vm2000 AnodePlate), bottom CRPs"))
    S.append(("222Rn_chain_PDS", "dunevd10kt_222Rn_chain_in_PDS", BOX["PDS"], "dunesim VD model, 222Rn plate-out on PDS"))
    for iso, a in FR4.items():   # PDS G10 (Arapuca + ArapucaDouble), density 1.7 g/cc
        bq = a * 1.7e-3
        S.append((f"{iso}_PDS_G10", BASE[iso], f'volume_gen: "Arapuca(Double)?"  material: "G10"  BqPercc: {bq:.4g}  ' + BOX["PDS"],
                  f"EC: PDS G10, FR4 assay {a} Bq/kg x 1.7 g/cc = {bq:.4g} Bq/cc"))
    for iso, a in ALU.items():   # field cage, density 2.699 g/cc
        bq = a * 2.699e-3
        iso_line = '  isotope: "Co60"' if iso == "60Co" else ""
        S.append((f"{iso}_FieldCage", BASE[iso],
                  f'volume_gen: "volFieldShaper.*"  material: "ALUMINIUM_Al"  BqPercc: {bq:.4g}{iso_line}  ' + BOX["FieldCage"],
                  f"EC: field cage Al, typical Al alloy {a} Bq/kg x 2.699 g/cc = {bq:.4g} Bq/cc"))
    return S


def make(tag, pset, extra, comment, tmpl):
    s = re.sub(r"\nBEGIN_PROLOG.*?END_PROLOG\n", "\n", tmpl, flags=re.S)
    inc = "".join(f'#include "{i}"\n' for i in INCLUDES)
    s = s.replace('#include "services_dune.fcl"\n#include "largeantmodules_dune.fcl"',
                  f'#include "services_dune.fcl"\n{inc}#include "largeantmodules_dune.fcl"', 1)
    s = s.replace("process_name: GammaGen", "process_name: InternalGen")
    s = re.sub(r'TFileService:\s*\{ fileName: "[^"]*" \}', f'TFileService:          {{ fileName: "internal_{tag}-hist.root" }}', s)
    s = re.sub(r"^\s*cGammaGen: @local::larfd_gamma.*$",
               f"    cInternal: {{ @table::{pset}  T0: {T0:.0f}.  T1: {T1:.0f}.  {extra} }}", s, flags=re.M)
    s = s.replace("cGammaGen", "cInternal")
    s = s.replace("prodradiological_neutron_larfd_volBeams.root", f"prodradiological_internal_{tag}.root")
    code = "\n".join(l for l in s.splitlines() if not l.lstrip().startswith("#"))
    assert "larfd_gamma" not in code and "RadioGen" not in code, tag
    assert "dunevd10kt_3view_30deg_v8_full10kt_shielded_warm12mm_ggd.gdml" in code, tag
    assert 'services.LArG4Detector.gdmlFileName_: "dunevd10kt_3view_30deg_v8_full10kt_shielded_warm12mm_ggd.gdml"' in code, tag  # G4 geometry (template carries it)
    assert code.count("physics.analyzers.largana.FidBoxes:") == 1, tag  # EdepTree boxes (template carries them). EC 01-Jan-2027
    hdr = (f"# Internal background {tag}: Decay0Gen set {pset}\n# {comment}\n"
           f"# Generated by make_fcl_internal_vd.py (v8 geometry, x=0 at cathode), EC 30-Dec-2026\n")
    return hdr + s


def main():
    tmpl = open(TEMPLATE).read()
    os.makedirs(OUTDIR, exist_ok=True)
    for tag, pset, extra, comment in sources():
        fn = os.path.join(OUTDIR, f"prodbackground_internal_larfd_{tag}.fcl")
        open(fn, "w").write(make(tag, pset, extra, comment, tmpl))
        print(f"wrote {os.path.basename(fn):60s} {extra[:90]}")


if __name__ == "__main__":
    main()
