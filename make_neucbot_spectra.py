#!/usr/bin/env python3
"""Turn NeuCBOT (alpha,n) outputs (+ 238U SF for the early U chain) into RadioGen
Radionuclides TGraphs that follow the existing convention:

  TGraph "Neutrons", N=10000, x_i = i*0.001 MeV (i = 0..9999). RadioGen ignores x and
      treats point index i as i keV, so the grid must be exactly 1 keV starting at 0.
  y = dN/dE [n s^-1 g^-1 MeV^-1 per ppb (by mass) of chain parent] / 10, so that
      TGraph::Integral()*10 (as in j4bgexp.py) = n s^-1 g^-1 ppb^-1.
      Checked against S460ML_U_SF.root: Integral*10 = 1.354e-11 = 0.0136 n/s/g(238U) * 1e-9.

Chain parents in secular equilibrium: U early = U238 upper chain (U238, U234, Th230) + U238 SF;
U late = Ra226 and below (normalized per ppb U238, as j4bgexp does with Ra226 spec. act. = U238);
Th = full Th232 chain (Th232 SF, ~2e-11 n/decay, neglected).
EC, 30-Dec-2026
"""
import os
import sys
import numpy as np
import ROOT

WORK = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(WORK, "root")
SPEC_ACT = {"U238": 1.244e4, "Th232": 4.06e3}  # Bq/g, as in j4bgexp.py
SF_N_PER_U238_DECAY = 0.0136 / 1.244e4          # 0.0136 n/s/g(238U) -> 1.093e-6 n/decay
WATT_A, WATT_B = 0.6483, 6.811                  # 238U SF Watt parameters (MeV, 1/MeV), MCNP
NPTS, DE = 10000, 0.001                         # 1 keV grid, 0..10 MeV
E = np.arange(NPTS) * DE                        # point energies (MeV)
EC = E + 0.5 * DE                               # centre of RadioGen's 1-keV "bin" i

MATERIALS = {"Rock": "RadioAverageDuneRock", "Shotcrete": "RadioShotcretePeteLein",
             "fDuneSteel": "fDuneSteel",
             # added 30-Dec-2026: membrane (volSteelShell), R-PUF foam, plywood, borated poly shield
             "SS304": "STEEL_STAINLESS_Fe7Cr2Ni", "Foam": "foam_RPUF", "Wood": "Wood", "BP": "BP"}
ONLY = sys.argv[2].split(",") if len(sys.argv) > 2 else None   # optional subset of MATERIALS keys
CHAINS = {"Early_U": ("U238upperChain", "U238", True,  "Neutrons from Uranium early chain (#alpha, n) and SF"),
          "Late_U":  ("U238lowerChain", "U238", False, "Neutrons from Uranium late chain (#alpha, n)"),
          "Th":      ("Th232Chain",     "Th232", False, "Neutrons from Thorium (#alpha, n)")}


def read_neucbot(fn):
    """Returns (yield n/decay, bin low edges MeV, n/decay per bin)."""
    tot, e, y = None, [], []
    after = False
    for line in open(fn):
        if line.startswith("# Total neutron yield"):
            tot = float(line.split("=")[1].split()[0])
        elif line.startswith("# Integral of spectrum"):
            after = True
        elif after and line.strip():
            a, b = line.split()[:2]
            e.append(float(a) / 1000.0)
            y.append(float(b))
    return tot, np.array(e), np.array(y)


def alphan_dnde(fn):
    """(alpha,n) dN/dE [n/decay/MeV] on the 1-keV grid, normalized to NeuCBOT total yield."""
    tot, e, y = read_neucbot(fn)
    w = np.diff(e).mean()                       # 0.1 MeV
    dens = y / w                                # n/decay/MeV, per bin
    d = np.interp(EC, e + 0.5 * w, dens, left=dens[0], right=0.0)
    d[EC < e[0]] = 0.0
    d[0] = 0.0                                  # y(E=0)=0: TGraph::Integral closes the polygon to the first point
    frac_in = y[e + w <= 10.0 + 1e-9].sum() / y.sum()
    d *= tot * frac_in / (d.sum() * DE)         # keep total yield (minus the part above 10 MeV)
    return d, tot, 1.0 - frac_in


def sf_dnde():
    """238U SF Watt spectrum [n/decay/MeV] per U238 decay."""
    w = np.exp(-EC / WATT_A) * np.sinh(np.sqrt(WATT_B * EC))
    fine = np.linspace(0, 30, 300001)
    norm = np.trapz(np.exp(-fine / WATT_A) * np.sinh(np.sqrt(WATT_B * fine)), fine)
    return SF_N_PER_U238_DECAY * w / norm


def main():
    os.makedirs(OUT, exist_ok=True)
    sf = sf_dnde()
    print(f"SF fraction of Watt spectrum below 10 MeV: {sf.sum() * DE / SF_N_PER_U238_DECAY:.5f}")
    for mtag, mname in MATERIALS.items():
        if ONLY and mtag not in ONLY:
            continue
        for ctag, (chain, parent, add_sf, title) in CHAINS.items():
            d, tot, above = alphan_dnde(os.path.join(WORK, "out", f"{mname}_{chain}.txt"))
            if add_sf:
                d = d + sf
            bq_per_g_per_ppb = SPEC_ACT[parent] * 1e-9
            y = d * bq_per_g_per_ppb / 10.0
            y[0] = 0.0   # TGraph::Integral closes the polygon back to the first point
            y[-1] = 0.0  # ... and from the last point; zero both ends (old files do too)
            name = f"{mtag}_{ctag}_NeuCBOT"
            g = ROOT.TGraph(NPTS, E.astype("d"), y.astype("d"))
            g.SetName("Neutrons")
            g.SetTitle(f"{title}, {mname}, NeuCBOT/TALYS-1.95")
            g.GetXaxis().SetTitle("Neutron Energy [MeV]")
            g.GetYaxis().SetTitle("Rates/10 [MeV^{-1} s^{-1} g^{-1} ppb^{-1}]")
            f = ROOT.TFile(os.path.join(OUT, name + ".root"), "RECREATE")
            g.Write("Neutrons")
            f.Close()
            rate = y.sum() * DE * 10
            print(f"{name:28s} (a,n) {tot:.3g} n/decay (above 10 MeV dropped: {above:.2%})"
                  f"{' + SF' if add_sf else ''} -> {rate:.4g} n/s/g/ppb {parent}"
                  f"  TGraph::Integral*10 = {g.Integral() * 10:.4g}  meanE = {(EC * y).sum() / y.sum():.3f} MeV")


if __name__ == "__main__":
    main()
