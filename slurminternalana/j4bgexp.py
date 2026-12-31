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

import numpy as np
import ROOT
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
''')

# volEnclosureTPC in dunevd10kt_3view_30deg_v8_full10kt_shielded_warm12mm_ggd.gdml (v8: x = 0 at the cathode centre,
#   anodes at x = +-644.34, y centred, z = 0 at the upstream CRP face): x[-644.34,644.34] y[-675.13,675.13]
#   z[0,5998.9]; fiducial = 50 cm inside it. EC 30-Dec-2026 (v7 file had x[-112.03,1192.15]...)
FIDVOL = np.array([[-594.34, 594.34], [-625.13, 625.13], [50.0, 5948.9]])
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

    fid = ("MCOrigin[0] > {:.1f} && MCOrigin[0] < {:.1f} && MCOrigin[1] > {:.1f} && MCOrigin[1] < {:.1f} && "
           "MCOrigin[2] > {:.1f} && MCOrigin[2] < {:.1f}").format(*FIDVOL.ravel())
    # An empty tree (a low-rate source with 0 decays in all events) cannot be JIT-typed by RDataFrame;
    # write a JSON with zero counts instead (an upper limit is still useful). EC 30-Dec-2026
    if Ntot == 0:
        allc = {k: np.array([]) for k in ["MCEvt", "MCID", "MCParentID", "MCPdg", "proc", "KE", "inFid", "inLAr"]}
    else:
      df = (ROOT.RDataFrame(ch)
          .Define("proc", "cstr_ci(MCProcess)")
          .Define("mat", "cstr_ci(MCMaterial)")
          .Define("KE", "(MCMomentum[3] - (MCPdg == 11 || MCPdg == -11 ? %g : 0.) - "
                        "(MCPdg == %d ? 3.727379 : 0.))*1000." % (ME, PDG_ALPHA))
          .Define("inFid", fid)
          .Define("inLAr", 'mat.find("lar") != std::string::npos'))

    # --- everything needed for the parent lookup (all particles), one event loop ---
      allc = df.AsNumpy(["MCEvt", "MCID", "MCParentID", "MCPdg", "proc", "KE", "inFid", "inLAr"])
    evt = allc["MCEvt"].astype(np.int64)
    tid = allc["MCID"].astype(np.int64)
    par = allc["MCParentID"].astype(np.int64)
    pdg = allc["MCPdg"].astype(np.int64)
    proc = np.array([str(p) for p in allc["proc"]], dtype=str)
    KE = allc["KE"].astype(float)
    good = allc["inFid"].astype(bool) & allc["inLAr"].astype(bool)
    nev = args.nevents or (int(evt.max()) if len(evt) else 0)
    window_s = (cfg["T1"] - cfg["T0"]) * 1e-9
    tsim = nev * window_s
    print(f"events = {nev}  window = {window_s:.6g} s  tsim = {tsim:.6g} s")

    # --- primaries starting in fiducial LAr ---
    is_prim = proc == "primary"
    prim = {}
    for name, code in PRIM_PDGS.items():
        sel = is_prim & good & (pdg == code)
        h, _ = np.histogram(KE[sel], bins=EBINS)
        prim[name] = {"n": int(sel.sum()), "rate_hz": sel.sum() / tsim if tsim else None,
                      "KE_hist": (h.tolist(), np.around(EBINS, 6).tolist()),
                      "n_above_10MeV": int((KE[sel] >= EBINS[-1]).sum())}
    nprim_all = {name: int((is_prim & (pdg == code)).sum()) for name, code in PRIM_PDGS.items()}

    # --- gamma-made e+- in fiducial LAr, grouped per (event, parent gamma) ---
    is_gme = (good & ((pdg == 11) | (pdg == -11)) & (KE > EKE_MIN)
              & np.array([("compt" in p) or ("conv" in p) or ("phot" in p) for p in proc], dtype=bool))
    key_all = evt * 100000000 + tid                       # (event, track id) -> row
    order = np.argsort(key_all)
    sk = key_all[order]

    def lookup(e, t):
        k = e * 100000000 + t
        i = np.searchsorted(sk, k)
        i = np.clip(i, 0, len(sk) - 1)
        ok = sk[i] == k
        return np.where(ok, order[i], -1)

    rows = np.nonzero(is_gme)[0]
    groups = collections.OrderedDict()
    if len(rows):
        gkey = np.stack([evt[rows], par[rows]], axis=1)
        uniq, inv = np.unique(gkey, axis=0, return_inverse=True)
        esum = np.bincount(inv, weights=KE[rows])
        nel = np.bincount(inv)
        grow = lookup(uniq[:, 0], uniq[:, 1])                    # parent (should be a gamma)
        ggrow = np.where(grow >= 0, lookup(uniq[:, 0], np.where(grow >= 0, par[grow], -1)), -1)
        cats, procs_other = [], collections.Counter()
        for j in range(len(uniq)):
            if grow[j] < 0:
                cats.append("parent_not_saved")
                continue
            if pdg[grow[j]] != 22:
                cats.append("parent_not_gamma")
                continue
            gp_pdg = pdg[ggrow[j]] if ggrow[j] >= 0 else 0
            c = gamma_origin(proc[grow[j]], gp_pdg)
            if c == "other":
                procs_other[proc[grow[j]]] += 1
            cats.append(c)
        cats = np.array(cats)
        for c in ["decay", "alpha", "nCapture", "eBrem", "annihil", "other", "parent_not_gamma", "parent_not_saved"]:
            sel = cats == c
            h, _ = np.histogram(esum[sel], bins=EBINS)
            groups[c] = {"n_gammas": int(sel.sum()), "n_electrons": int(nel[sel].sum()),
                         "rate_hz": sel.sum() / tsim if tsim else None,
                         "Esum_hist": (h.tolist(), np.around(EBINS, 6).tolist())}
        groups["other"]["processes"] = dict(procs_other)
    else:
        esum = np.array([])

    print("primaries (all):", nprim_all)
    print("primaries in fiducial LAr:", {k: v["n"] for k, v in prim.items()})
    print("gamma-made e+- groups:", {k: v["n_gammas"] for k, v in groups.items()})

    mydict = collections.OrderedDict()
    mydict["timestamp_utc"] = datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    mydict["host"] = os.uname()
    mydict["nentries"] = Ntot
    mydict["nevents"] = nev
    mydict["nprimaries"] = nprim_all
    mydict["fiducialVolume"] = {"fidx": FIDVOL[0].tolist(), "fidy": FIDVOL[1].tolist(), "fidz": FIDVOL[2].tolist()}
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
    mydict["primaries_in_fidLAr"] = prim
    mydict["gamma_made_epm_in_fidLAr"] = groups
    mydict["eKE_min_MeV"] = EKE_MIN
    mydict["hits"] = (np.histogram(esum, bins=EBINS)[0].tolist(), np.around(EBINS, 6).tolist())
    mydict["volume"] = volume
    mydict["material"] = material
    mydict["nuclide"] = isotope

    tag = os.path.basename(args.fhicl).replace("prodbackground_internal_larfd_", "").replace(".fcl", "")
    fjout = "bgdexp_internal_" + tag + ".json"
    with open(fjout, "w") as fp:
        # numpy scalars/arrays (and anything else odd from the dumpers) -> plain python
        json.dump(mydict, fp, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))
    print("Created file " + fjout + ".")


if __name__ == "__main__":
    main()
