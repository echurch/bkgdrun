#!/usr/bin/env python3
"""Regenerate gdml-ec/Radionuclides/{238U,232Th,40K}GammaOnly.root ("Gammas" TGraph) from ENSDF.

Line data: IAEA LiveChart API (ENSDF), one csv per nuclide in CSVDIR, fetched with
  curl "https://www-nds.iaea.org/relnsd/v1/data?fields=decay_rads&nuclides=<nuc>&rad_types=g"
Only nuclear gamma transitions are kept (rows with a start level; X-rays dropped).
'intensity' there is gammas per 100 decays of the parent (absolute).

Chains are in secular equilibrium; weight = decays of that member per decay of the chain parent.

TGraph convention (same as the Neutrons TGraphs, and what slurmgammaana/j4bgexp.py expects):
  point i  <-> energy bin [i, i+1) keV   (RadioGen ignores x, fills TH1D(np,0,np) from y[i] and
                                          samples uniformly within the bin, then /1e6 -> GeV)
  y[i]     =  dN/dE  [gammas / (keV s g ppb-of-parent)] / 10
  so TGraph::Integral() * 10 = gammas / (s g ppb).   y[0] = y[-1] = 0 (Integral is a polygon area).
ppb is by mass of the parent isotope (238U, 232Th, 40K), matching j4bgexp's bqpercc_to_ppb.
EC, 30-Dec-2026
"""
import csv
import math
import os
import sys

import numpy as np
import ROOT

BKGD = os.path.dirname(os.path.abspath(__file__))
OUTDIR = os.path.join(BKGD, "gdml-ec", "Radionuclides")
CSVDIR = sys.argv[1] if len(sys.argv) > 1 else "/people/chur558/clod/diag/ensdf_gammas"
ONLY = sys.argv[2].split(",") if len(sys.argv) > 2 else None   # optional subset of CHAINS keys

SPEC_ACT = {"238U": 1.244e4, "232Th": 4.06e3, "40K": 2.65e5, "60Co": 4.187e13}   # Bq per g of the parent isotope
# member, parent level energy (keV) to take, weight per chain decay
CHAINS = {
    "238U": [("238u", "0", 1.), ("234th", "0", 1.),
             ("234pa", "76.5", 1.),        # 234mPa (B- 99.84 %, IT 0.16 %; intensities already absolute)
             ("234pa", "0", 0.0016),       # 234Pa g.s., fed only by the 0.16 % IT of 234mPa
             ("234u", "0", 1.), ("230th", "0", 1.), ("226ra", "0", 1.), ("222rn", "0", 1.),
             ("218po", "0", 1.), ("214pb", "0", 1.), ("214bi", "0", 1.), ("214po", "0", 0.99979),
             ("210pb", "0", 1.), ("210bi", "0", 1.), ("210po", "0", 1.)],
    "232Th": [("232th", "0", 1.), ("228ra", "0", 1.), ("228ac", "0", 1.), ("228th", "0", 1.),
              ("224ra", "0", 1.), ("220rn", "0", 1.), ("216po", "0", 1.), ("212pb", "0", 1.),
              ("212bi", "0", 1.),          # absolute over both branches (B- 64.06 %, A 35.94 %)
              ("212po", "0", 0.6406), ("208tl", "0", 0.3594)],
    "40K": [("40k", "0", 1.)],
    "60Co": [("60co", "0", 1.)],   # added 30-Dec-2026 (steel); ppb of 60Co is tiny but cancels in tsim
}
NPOINTS = {"238U": 3501, "232Th": 2875, "40K": 1606, "60Co": 1606}   # old file lengths; extended if a line is higher


def lines(member, plevel):
    out = []
    with open(os.path.join(CSVDIR, member + ".csv")) as f:
        for r in csv.DictReader(f):
            if r["p_energy"] != plevel or not r["start_level_energy"] or not r["intensity"]:
                continue
            try:
                out.append((float(r["energy"]), float(r["intensity"]) / 100.))
            except ValueError:
                pass
    return out


def main():
    for iso, chain in CHAINS.items():
        if ONLY and iso not in ONLY:
            continue
        emax = max(e for m, pl, w in chain for e, _ in lines(m, pl))
        n = max(NPOINTS[iso], int(math.floor(emax)) + 3)
        y = np.zeros(n)
        G = 0.
        for member, plevel, w in chain:
            for e, inten in lines(member, plevel):
                i = int(math.floor(e))
                if not 1 <= i < n - 1:
                    raise SystemExit(f"{iso}: {member} line {e} keV outside 1..{n - 2}")
                y[i] += w * inten
                G += w * inten
        # gammas/(keV s g ppb) / 10 ; bins are 1 keV wide
        y *= 1e-9 * SPEC_ACT[iso] / 10.
        g = ROOT.TGraph(n, np.arange(n, dtype="d"), y)
        g.SetName("Gammas")
        g.SetTitle(f"{iso} chain gammas (ENSDF, secular eq.);E [keV];dN/dE [#gamma/(keV s g ppb)] / 10")
        fn = os.path.join(OUTDIR, f"{iso}GammaOnly.root")
        f = ROOT.TFile(fn, "RECREATE")
        g.Write()
        f.Close()
        print(f"{fn}: G = {G:.4f} gammas/decay, Integral*10 = {g.Integral() * 10:.4e} gammas/(s g ppb) "
              f"[expect {1e-9 * SPEC_ACT[iso] * G:.4e}]")


if __name__ == "__main__":
    main()
