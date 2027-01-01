#!/usr/bin/env python3
# -*- coding: latin-1 -*-
"""j4bgexp for INTERNAL backgrounds (fcl-internal, Decay0Gen producer "cInternal").

Derived from slurmgammaana/j4bgexp.py (same json layout where it makes sense). Differences:
  * Normalization: Decay0Gen generates at the true rate (BqPercc x MC-sampled source volume),
    so simulated live time = N_events x (T1 - T0). No TGraph, ppb or mass needed.
  * Source config (isotope / decay_chain, BqPercc, T0/T1, volume, material) comes from
    `fhicl-dump <fcl>`. LArSoft provenance (sam_metadata, config_metadata) comes from a 1-event
    lar rerun + sam_metadata_dumper/config_dumper, as in slurmgammaana (skip: --no-provenance).
  * Counts, in the LAr fiducial volume (TPC enclosure minus 50 cm):
      - primary e-, e+, alpha, gamma that START there (direct deposits: betas/alphas from
        39Ar, 85Kr, 42Ar/42K, Rn chains in LAr) -> KE spectra and rates
      - e+- made by gammas there (compt / phot / conv), summed per (event, parent gamma),
        each categorized by where the parent gamma came from:
          decay      : gamma is a Decay0 primary (de-excitation gamma)
          alpha      : gamma created by an alpha (parent PDG 1000020040), e.g. (alpha,gamma),
                       (alpha,n gamma), alpha inelastic; also creator process "alpha*"
          nCapture   : gamma from neutron capture
          eBrem      : bremsstrahlung from e+-
          annihil    : e+ annihilation
          other      : anything else (process name kept in the json)
    Gamma-made e+- exist in MCTTree only with services.ParticleListAction.keepEMShowerDaughters: true.
EC, 30-Dec-2026
"""
import argparse
import ast
import collections
import datetime
import glob
import json
import os
import re
import subprocess

import sys
import numpy as np
import ROOT
# Shared fiducial-box / Edep code (bkgdrun/j4bg_edep.py). EC 01-Jan-2027
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import j4bg_edep as edep
from ROOT import TChain, TFile

ROOT.PyConfig.IgnoreCommandLineOptions = True
ROOT.gInterpreter.Declare(r'''
#include <string>
#include <algorithm>
#include <cctype>
#include "ROOT/RVec.hxx"
inline std::string cstr_ci(const ROOT::VecOps::RVec<char> &v) {
   std::string s(v.begin(), v.end());
   const auto z = s.find('\0');
   if (z != std::string::npos) s.resize(z);
   std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c){ return std::tolower(c); });
   return s;
}

// an MCTTree with 0 entries has 1-byte /C leaves, which RDataFrame types as a single Char_t. EC 01-Jan-2027
inline std::string cstr_ci(char c) {
   return c ? std::string(1, (char)std::tolower((unsigned char)c)) : std::string();
}
''')

# Fiducial boxes: from the hist files (largana/FidBoxes, set in the sim fcl), see j4bg_edep.py. EC 01-Jan-2027
EKE_MIN = 0.5      # MeV, kinetic-energy threshold for gamma-made e+-, as in slurmgammaana
ME = 0.000510999   # GeV
PDG_ALPHA = 1000020040
PRIM_PDGS = {"electron": 11, "positron": -11, "alpha": PDG_ALPHA, "gamma": 22}
EBINS = np.arange(0., 10.10, 0.10)   # MeV


# ---------------------------------------------------------------------------------------------
# LArSoft provenance, as in slurmgammaana/j4bgexp.py: rerun the fcl for 1 event with the art
# RootOutput stream switched on, then sam_metadata_dumper + config_dumper on that art file.
def runOne(fcl):
    import time
    date = datetime.datetime.utcnow().strftime("%d-%B-%Y-%s")
    outdir = os.getcwd() + "/lar-tmp-out/"
    txt_file = "oneshot_" + date + ".out"
    art_root_file = "oneshot_" + date + ".root"
    os.makedirs(outdir, exist_ok=True)
    fclnewcp = os.path.basename(fcl).split(".")[0] + "_cp.fcl"
    with open(fcl) as fin, open(outdir + fclnewcp, "w") as fout:
        for line in fin:
            if "end_paths" in line and "stream1" not in line and not line.lstrip().startswith("#"):
                line = "#" + line
            elif "end_paths" in line and "stream1" in line:
                line = line.lstrip("#")
            fout.write(line)
        fout.write("\nphysics.end_paths: [ larana, stream1 ]\n")
    cmd = "cd %s; lar -c %s -n 1 -o %s >& %s" % (outdir, fclnewcp, art_root_file, txt_file)
    print("Running 1-event lar for provenance:", cmd)
    r = subprocess.run(cmd, shell=True)
    if r.returncode != 0 or not os.path.exists(outdir + art_root_file):
        print("1-event lar failed (rc=%d); see %s" % (r.returncode, outdir + txt_file))
        return None, None
    sam = subprocess.check_output(["sam_metadata_dumper", outdir + art_root_file], stderr=subprocess.STDOUT)
    conf = subprocess.check_output(["config_dumper", outdir + art_root_file], stderr=subprocess.STDOUT)
    return sam, conf


def dotfordash(d):
    new = {}
    for k, v in iter(d.items()):
        if isinstance(v, dict):
            v = dotfordash(v)
        new[k.replace('.', '-')] = v
    return new


def wrapwords(strin):
    
    rc = strin.split("\n\n")[1:-1]  # peel off header and trailer of config_dumper output.
    # Now go put double quotes around all the Keys, so Json/python knows they are keys, not some undefined variable.
    for line in range(len(rc)):
        wc = rc[line].split(" ")
        for word in range(len(wc)):
            loc = wc[word].find(":") 
            if loc != -1:
                wc[word] = wc[word].replace(':','"')
                wc[word] = '"' + wc[word] + ':'

        rc[line] = (" ").join(wc)
    strout = (" ").join(rc)

    # Now go fix sundry extra/missing line-returns, commas, etc from config_dumper
    strout = strout.replace("\n",",")
    strout = strout.replace("]","],")
    strout = strout.replace("}","},")
    strout = strout.replace("[,","[")
    strout = strout.replace("{,","{")
    strout = strout.replace(",,",",")
    # python needs Capital bools
    strout = strout.replace("false","False")
    strout = strout.replace("true","True")
    # mongodb complains about keys with "." in them.
    strout = strout.replace('.root":','-dot-root":')
    
    # The braces make it look, finally, like a dictionary.
    strout = "{" + strout + "}"

    idx = strout.index('"largana"')
    truncated = strout[:idx].rstrip().rstrip(',') + '}'
    strout = ast.literal_eval(truncated)
    print (f"strout is {strout}")
    return strout



def create_parser():
    p = argparse.ArgumentParser(description="internal-background json maker (Decay0Gen)")
    p.add_argument("-i", "--ifilepath", required=True, help="hist-file path prefix; '*-hist*.root' is appended")
    p.add_argument("-f", "--fhicl", required=True, help="fcl used for the simulation")
    p.add_argument("--no-provenance", action="store_true",
                   help="skip the 1-event lar rerun (sam_metadata/config_metadata from config_dumper)")
    p.add_argument("-n", "--nevents", type=int, default=0,
                   help="number of simulated events (default: largest MCEvt seen; pass it if events can be empty)")
    return p.parse_args()


def fhicl_cinternal(fcl):
    """Return the resolved cInternal table from fhicl-dump as a flat dict of strings/lists."""
    out = subprocess.check_output(["fhicl-dump", fcl], stderr=subprocess.STDOUT).decode()
    m = re.search(r"^\s*cInternal:\s*\{(.*?)^\s{0,8}\}", out, flags=re.S | re.M)
    if not m:
        raise RuntimeError("no cInternal producer in " + fcl)
    body = m.group(1)
    cfg = {}
    chain = re.search(r"decay_chain:\s*\{(.*?)\}", body, flags=re.S)
    if chain:
        iso = dict(re.findall(r'isotope_(\d+):\s*"([^"]+)"', chain.group(1)))
        cfg["decay_chain"] = [iso[k] for k in sorted(iso, key=int)]
        body = body.replace(chain.group(0), "")
    for k, v in re.findall(r"^\s*(\w+):\s*(.+?)\s*$", body, flags=re.M):
        cfg[k] = v.strip('"')
    for k in ("BqPercc", "T0", "T1", "X0", "X1", "Y0", "Y1", "Z0", "Z1"):
        if k in cfg:
            cfg[k] = float(cfg[k])
    return cfg


def gamma_origin(proc, parent_pdg):
    """Category of a gamma from its creator process and its parent's PDG."""
    if proc == "primary":
        return "decay"
    if parent_pdg == PDG_ALPHA or proc.startswith("alpha"):
        return "alpha"
    if "ncapture" in proc:
        return "nCapture"
    if "ebrem" in proc:
        return "eBrem"
    if "annihil" in proc:
        return "annihil"
    return "other"


def main():
    args = create_parser()
    cfg = fhicl_cinternal(args.fhicl)
    isotope = cfg.get("isotope") or "+".join(cfg.get("decay_chain", []))
    volume = cfg.get("volume_gen") or cfg.get("volume_rand") or "NA"
    material = cfg.get("material", ".*")
    print("cInternal:", cfg)

    filelist = sorted(glob.glob(args.ifilepath + "*-hist*.root"))
    if not filelist:
        raise SystemExit("no files match " + args.ifilepath + "*-hist*.root")
    ch = TChain("largana/MCTTree")
    for fn in filelist:
        ch.AddFile(fn)
    Ntot = ch.GetEntries()
    print("files:", filelist, " entries:", Ntot)

    # Fiducial boxes come from the hist files (largana/FidBoxes, set once in the sim fcl). EC 01-Jan-2027
    boxes = edep.read_fidboxes(filelist)
    nb = len(boxes)
    print("fiducial boxes:", boxes)

    # Everything is histogrammed inside RDataFrame; only the small filtered sets (gamma-made e+-, gammas,
    # alphas) go to numpy. The old version loaded every particle, which a 2000-event 39Ar run (12 GB of
    # hist file) cannot fit in memory. EC 01-Jan-2027
    prim_pdgs = list(PRIM_PDGS.items())
    if Ntot == 0:
        # An empty tree (a low-rate source with 0 decays) cannot be JIT-typed by RDataFrame: zero counts.
        nev = args.nevents
        prim_box = {b["name"]: {n: {"n": 0, "KE_hist": np.zeros(len(EBINS) - 1), "n_above_10MeV": 0}
                                for n, _ in prim_pdgs} for b in boxes}
        nprim_all = {n: 0 for n, _ in prim_pdgs}
        gme = {c: np.array([]) for c in ["MCEvt", "MCParentID", "KE", "ox", "oy", "oz"] + [f"inFid{k}" for k in range(nb)]}
        gam = {c: np.array([]) for c in ["MCEvt", "MCID", "MCParentID", "proc"]}
        alp = {c: np.array([]) for c in ["MCEvt", "MCID"]}
        ploc = {b["name"]: np.zeros([len(x) - 1 for x in edep.loc_edges(b)]) for b in boxes}
    else:
        df = (ROOT.RDataFrame(ch)
              .Define("proc", "cstr_ci(MCProcess)")
              .Define("mat", "cstr_ci(MCMaterial)")
              .Define("KE", "(MCMomentum[3] - (MCPdg == 11 || MCPdg == -11 ? %g : 0.) - "
                            "(MCPdg == %d ? 3.727379 : 0.))*1000." % (ME, PDG_ALPHA))
              .Define("inLAr", 'mat.find("lar") != std::string::npos')
              .Define("ox", "(double)MCOrigin[0]").Define("oy", "(double)MCOrigin[1]").Define("oz", "(double)MCOrigin[2]")
              .Define("isPrim", 'proc == "primary"'))
        for k, b in enumerate(boxes):
            df = df.Define(f"inFid{k}", "ox > %r && ox < %r && oy > %r && oy < %r && oz > %r && oz < %r"
                           % (b["lo"][0], b["hi"][0], b["lo"][1], b["hi"][1], b["lo"][2], b["hi"][2]))
        lazy = []
        nev_max = df.Max("MCEvt"); lazy.append(nev_max)
        cnt_all = {n: df.Filter(f"isPrim && MCPdg == {c}").Count() for n, c in prim_pdgs}
        lazy += list(cnt_all.values())
        pb = {}
        for k, b in enumerate(boxes):
            for n, c in prim_pdgs:
                d = df.Filter(f"isPrim && inLAr && inFid{k} && MCPdg == {c}")
                pb[(k, n)] = (d.Histo1D((f"p{k}{n}", "", len(EBINS) - 1, EBINS[0], EBINS[-1]), "KE"), d.Count(),
                              d.Filter("KE >= %r" % EBINS[-1]).Count())
                lazy += list(pb[(k, n)])
            e = edep.loc_edges(b)
            m3 = ROOT.RDF.TH3DModel(f"pl{k}", "", len(e[0]) - 1, np.asarray(e[0], dtype=float), len(e[1]) - 1,
                                    np.asarray(e[1], dtype=float), len(e[2]) - 1, np.asarray(e[2], dtype=float))
            # start points of primary e-/e+ in the box (with the gamma-made e+- below this is "location")
            pb[(k, "loc")] = df.Filter(f"isPrim && inLAr && inFid{k} && (MCPdg == 11 || MCPdg == -11)").Histo3D(m3, "ox", "oy", "oz")
            lazy.append(pb[(k, "loc")])
        gme_cols = ["MCEvt", "MCParentID", "KE", "ox", "oy", "oz"] + [f"inFid{k}" for k in range(nb)]
        gme_l = df.Filter(f'inLAr && (MCPdg == 11 || MCPdg == -11) && KE > {EKE_MIN} && '
                          '(proc.find("compt") != std::string::npos || proc.find("conv") != std::string::npos || '
                          'proc.find("phot") != std::string::npos)').AsNumpy(gme_cols, lazy=True)
        gam_l = df.Filter("MCPdg == 22").AsNumpy(["MCEvt", "MCID", "MCParentID", "proc"], lazy=True)
        alp_l = df.Filter(f"MCPdg == {PDG_ALPHA}").AsNumpy(["MCEvt", "MCID"], lazy=True)
        ROOT.RDF.RunGraphs(lazy)        # one event loop for the histograms; the AsNumpy results ride along
        gme, gam, alp = gme_l.GetValue(), gam_l.GetValue(), alp_l.GetValue()
        nev = args.nevents or int(nev_max.GetValue())
        nprim_all = {n: int(cnt_all[n].GetValue()) for n, _ in prim_pdgs}
        prim_box, ploc = {}, {}
        for k, b in enumerate(boxes):
            prim_box[b["name"]] = {}
            for n, _ in prim_pdgs:
                h, c, c10 = pb[(k, n)]
                hh = h.GetValue()
                prim_box[b["name"]][n] = {"n": int(c.GetValue()), "n_above_10MeV": int(c10.GetValue()),
                                          "KE_hist": np.array([hh.GetBinContent(i) for i in range(1, hh.GetNbinsX() + 1)])}
            ploc[b["name"]] = edep._th3_array(pb[(k, "loc")].GetValue())

    window_s = (cfg["T1"] - cfg["T0"]) * 1e-9
    tsim = nev * window_s
    print(f"events = {nev}  window = {window_s:.6g} s  tsim = {tsim:.6g} s")

    # --- parents of the gamma-made e+- (must be gammas), and the gammas' own parents (alpha or not) ---
    def keyof(e, t):
        return np.asarray(e).astype(np.int64) * 100000000 + np.asarray(t).astype(np.int64)
    gk = keyof(gam["MCEvt"], gam["MCID"])
    gorder = np.argsort(gk); gsk = gk[gorder]
    gproc = np.array([str(p) for p in gam["proc"]], dtype=object)
    gpar = np.asarray(gam["MCParentID"]).astype(np.int64)
    gevt = np.asarray(gam["MCEvt"]).astype(np.int64)
    ask = np.sort(keyof(alp["MCEvt"], alp["MCID"]))

    def lookup(sk, order, k):
        if not len(sk):
            return np.full(len(k), -1)
        i = np.clip(np.searchsorted(sk, k), 0, len(sk) - 1)
        return np.where(sk[i] == k, order[i], -1)

    gme_evt = np.asarray(gme["MCEvt"]).astype(np.int64)
    gme_par = np.asarray(gme["MCParentID"]).astype(np.int64)
    gme_KE = np.asarray(gme["KE"], dtype=float)
    gx, gy, gz = (np.asarray(gme[c], dtype=float) for c in ("ox", "oy", "oz"))

    def gme_groups(mask):
        """e+- KE summed per (event, parent gamma) inside a box, with the parent gamma's origin category."""
        groups = collections.OrderedDict()
        cats_all = ["decay", "alpha", "nCapture", "eBrem", "annihil", "other", "parent_not_saved_gamma"]
        rows = np.nonzero(mask)[0]
        if not len(rows):
            for c in cats_all:
                groups[c] = {"n_gammas": 0, "n_electrons": 0, "rate_hz": 0. if tsim else None,
                             "Esum_hist": edep.hist_json(np.zeros(len(EBINS) - 1))}
            return groups, np.array([])
        gkey = np.stack([gme_evt[rows], gme_par[rows]], axis=1)
        uniq, inv = np.unique(gkey, axis=0, return_inverse=True)
        esum = np.bincount(inv, weights=gme_KE[rows])
        nel = np.bincount(inv)
        grow = lookup(gsk, gorder, keyof(uniq[:, 0], uniq[:, 1]))          # parent gamma row, or -1
        cats, procs_other = [], collections.Counter()
        for j in range(len(uniq)):
            if grow[j] < 0:
                cats.append("parent_not_saved_gamma")   # parent not a saved gamma (not saved, or not a gamma)
                continue
            gp_is_alpha = len(ask) and np.isin(keyof(gevt[grow[j]], gpar[grow[j]]), ask)
            c = gamma_origin(gproc[grow[j]], PDG_ALPHA if gp_is_alpha else 0)
            if c == "other":
                procs_other[gproc[grow[j]]] += 1
            cats.append(c)
        cats = np.array(cats)
        for c in cats_all:
            sel = cats == c
            groups[c] = {"n_gammas": int(sel.sum()), "n_electrons": int(nel[sel].sum()),
                         "rate_hz": sel.sum() / tsim if tsim else None,
                         "Esum_hist": edep.hist_json(np.histogram(esum[sel], bins=EBINS)[0])}
        groups["other"]["processes"] = dict(procs_other)
        return groups, esum

    # Energy deposited per primary, for each box (LArG4Ana EdepTree); alphas kept separate (unquenched
    # Edep) and a per-decay sum (beta + its de-excitation gammas). EC 01-Jan-2027
    edep_box, edep_all = edep.edep_results(filelist, boxes, split_alpha=True, per_decay=True)

    print("primaries (all):", nprim_all)

    mydict = collections.OrderedDict()
    mydict["timestamp_utc"] = datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    mydict["host"] = os.uname()
    mydict["nentries"] = Ntot
    mydict["nevents"] = nev
    mydict["nprimaries"] = nprim_all
    mydict["fidBoxName"] = None          # set per box below
    mydict["fiducialVolume"] = None
    mydict["sam_metadata"] = "NULL"
    mydict["config_metadata"] = {"cInternal": cfg}
    if not args.no_provenance:
        return_sam, return_conf = runOne(args.fhicl)
        if return_sam is not None:
            try:
                mydict["sam_metadata"] = json.loads(return_sam)
            except Exception:
                try:
                    mydict["sam_metadata"] = json.loads(str(return_sam).replace("\\n", "").replace("\'", "").split("available")[1])
                except Exception:
                    mydict["sam_metadata"] = "NULL"
            if isinstance(mydict["sam_metadata"], dict):
                mydict["sam_metadata"] = dotfordash(mydict["sam_metadata"])
            try:
                conf = wrapwords(return_conf.decode())
                conf["cInternal_resolved"] = cfg
                mydict["config_metadata"] = conf
            except Exception as e:
                print("config_dumper output could not be parsed (%s); keeping fhicl-dump cInternal only" % e)
    mydict["simfilepath0"] = filelist[0]
    mydict["primary"] = "internal"
    mydict["isotope"] = isotope
    mydict["BqPercc"] = cfg.get("BqPercc")
    mydict["simtime_sec"] = tsim
    mydict["volume"] = volume
    mydict["material"] = material
    mydict["nuclide"] = isotope
    mydict["eKE_min_MeV"] = EKE_MIN
    mydict["edep_LAr"] = edep_all["edep_LAr"]          # Edep per primary, all sensitive LAr, no box
    mydict["n_edep_LAr"] = edep_all["n_edep_LAr"]

    tag = os.path.basename(args.fhicl).replace("prodbackground_internal_larfd_", "").replace(".fcl", "")
    for k, box in enumerate(boxes):
        nm = box["name"]
        inb = np.asarray(gme[f"inFid{k}"]).astype(bool) if len(gme_evt) else np.zeros(0, dtype=bool)
        groups, esum = gme_groups(inb)
        prim = collections.OrderedDict()
        for n, v in prim_box[nm].items():
            prim[n] = {"n": v["n"], "rate_hz": v["n"] / tsim if tsim else None,
                       "KE_hist": edep.hist_json(v["KE_hist"]), "n_above_10MeV": v["n_above_10MeV"]}
        e = edep.loc_edges(box)
        hloc = ploc[nm] + (np.histogramdd(np.stack([gx[inb], gy[inb], gz[inb]], axis=1), bins=e)[0]
                           if inb.any() else 0.)
        eb = edep_box[nm]
        d = collections.OrderedDict(mydict)
        d["fidBoxName"] = nm
        d["fiducialVolume"] = edep.fiducial_json(box)
        d["fiducialMass_kg"] = edep.fiducial_mass_kg(box)   # LAr mass in the box (information only)
        d["primaries_in_fidLAr"] = prim
        d["gamma_made_epm_in_fidLAr"] = groups
        d["hits"] = eb["edep_fid"]                         # Edep in the box per non-alpha primary (bgexplorer plots this)
        d["n_edep_fid"] = eb["n_edep_fid"]
        d["n_edep_fid_above_10MeV"] = eb["n_edep_fid_above_10MeV"]
        d["edep_fid_alpha"] = eb["edep_fid_alpha"]         # alphas: raw (unquenched) Edep
        d["n_edep_fid_alpha"] = eb["n_edep_fid_alpha"]
        d["edep_fid_perdecay"] = eb["edep_fid_perdecay"]   # non-alpha primaries summed per (event, decay time)
        d["n_edep_fid_perdecay"] = eb.get("n_edep_fid_perdecay")
        d["edep_location"] = eb["edep_location"]           # energy-weighted, 30x30x300 cm
        d["hits_eKE"] = edep.hist_json(np.histogram(esum, bins=EBINS)[0])   # the old "hits": gamma-made e+- sums
        d["ncaptures"] = int(len(esum))                    # entries of hits_eKE
        d["location"] = edep.location_json(hloc, e)        # start points: primary e+- and gamma-made e+- in the box
        print("[%s] primaries in box: %s; gamma-made e+- groups: %d; edep_fid entries: %d (alpha %d)"
              % (nm, {n: v["n"] for n, v in prim.items()}, len(esum), eb["n_edep_fid"], eb["n_edep_fid_alpha"]))
        fjout = "bgdexp_internal_" + tag + "_" + nm + ".json"
        with open(fjout, "w") as fp:
            # numpy scalars/arrays (and anything else odd from the dumpers) -> plain python
            json.dump(d, fp, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))
        print("Created file " + fjout + ".")


if __name__ == "__main__":
    main()
