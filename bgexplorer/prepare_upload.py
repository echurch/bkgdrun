#!/usr/bin/env python3
"""Prepare j4bgexp JSONs for BackgroundExplorer (bgexplorer) upload. EC 01-Jan-2027

bgexplorer matches a model component to simulation datasets with the query
{volume: <component name>, nuclide: <spec name>} and pools every dataset that matches.
So each upload copy gets its own `volume` tag:

    <volume>_<g|n|i>_<fidbox>[_<suffix>]     e.g.  volRadioRockShell_g_fid5cm_2ev

(internals: <source set>_i_<fidbox>[_<suffix>], e.g. 210Bi_CathodeMeshLow_i_fid5cm_2ev, since
their volume field is shared by several sets), (K40/Co60: <volume>_<g|n>_<K40|Co60>asU238_<fidbox>[_<suffix>], see KLUGE below), which keeps gammas, neutrons and internals, the fiducial boxes (fid0cm, fid5cm, fid100cm), and this production
apart from each other and from datasets already on the server. The original volume is kept
in `volume_orig`. The ana outputs themselves are not touched.

Writes, for each fiducial box found:
    <out>/<fidbox>/<tag>_<nuclide>.json   upload copies (ana file name kept in rates_*.csv 'file')
    <out>/rates_<fidbox>.csv         one row per (component, nuclide): the model structure for
                                     make_model.py (component names, masses, the activity the sim used).
    <out>/activities_template.csv    one row per (volume_orig, nuclide): the ONE place to set
                                     activities. Copy to activities.csv, fill rate_Bq_per_kg (+ source);
                                     make_model.py --activities applies each row to the gamma and neutron
                                     components of that volume in every box model.

Usage:
    prepare_upload.py --out upload_2ev --suffix 2ev
    prepare_upload.py --out upload_prod                     # production, default ana dirs
"""
import argparse
import csv
import glob
import json
import os
import sys

BKGD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANA_DIRS = [os.path.join(BKGD, d, "output") for d in ("slurmgammaana", "slurmneutronana", "slurminternalana")]
PRIM_CODE = {"gammas": "g", "neutrons": "n", "internal": "i"}
# Bq per gram of material per ppb, as j4bgexp.py's bqpercc_to_ppb (specific activity / 1e9).
# frac_ppb x this x 1000 = the activity the sim used, in Bq/kg.
BQ_PER_G_PPB = {"U238": 1.244e4 / 1e9, "Ra226": 1.244e4 / 1e9, "Th232": 4.06e3 / 1e9,
                "K40": 2.65e5 / 1e9, "Co60": 4.187e13 / 1e9}
FIELDS = ["component", "volume_orig", "material", "primary", "nuclide", "spec_nuclide", "fidbox", "mass_kg",
          "sim_rate_Bq_per_kg", "rate_Bq_per_kg", "file", "note"]

# ==================================================================================================
# KLUGE (EC 01-Jan-2027): upload K40 and Co60 datasets labelled as U238.
# --------------------------------------------------------------------------------------------------
# WHY. bgtest01's DUNE livetime code (not public) computes, for every matched dataset,
#
#     livetime = nprimaries / ( component mass [g]
#                               x model activity converted to ppb of the *labelled* nuclide
#                               x IntegratedSpectrum_invgm_ppb_sec )
#
# It ignores frac_ppb and simtime_sec. The Bq/kg -> ppb conversion uses a per-nuclide unit; the server
# has one for U238/Ra226 (ppb_U = 12 mBq/kg, i.e. 1.2e-5 Bq/(g ppb)) and Th232 (4.1e-6), but none that
# works for K40 or Co60. Those datasets match their model specs but get status "newmatch error" and
# livetime 0, and the charts then show them as ~counts x 1e6 Hz (garbage that swamps every total).
# The formula was verified to the digit on 01-Jan-2027 (U238/Th232 production datasets, and the test
# model EC_test_K40Co60_asU238 v2.0 on the `testing` db, ratio 1.00000 for K40 and for Co60).
#
# WHAT. For K40/Co60 gamma (or neutron) datasets we pretend the nuclide is U238, and rescale the one
# number the server uses so that the U238 unit gives back the true activity:
#
#     nuclide                           := "U238"                     (true one kept in nuclide_true)
#     IntegratedSpectrum_invgm_ppb_sec  *= K_U238_SERVER / k_true      (primaries per g per ppb-of-U238 per s)
#     frac_ppb                          *= k_true / K_U238_SERVER      (not used by the server; rescaled only
#                                                                       so frac_ppb x IntegratedSpectrum, the
#                                                                       primary rate, is unchanged)
#     volume                            := <vol>_<g|n>_<K40|Co60>asU238_<box>[_<suffix>]
#
# where k_true = BQ_PER_G_PPB[true nuclide]. The originals are kept as nuclide_true, frac_ppb_true,
# IntegratedSpectrum_true, and the JSON gets a kluge_note. The model (make_model.py) must then have a
# spec *named* "U238" (matching is by spec name == nuclide) whose rate is the TRUE K40/Co60 activity in
# Bq/kg; rates_<box>.csv carries nuclide = true nuclide (for activities.csv) and spec_nuclide = U238.
#
# CONSEQUENCES. In bgexplorer these contributions appear under Source "U238". Tell them apart by the
# component name (..._K40asU238_..., ..._Co60asU238_...). Spectra, rates and livetimes are correct.
#
# REMOVE when bgtest01 gets Bq/(g ppb) units for 40K (2.65e-4) and 60Co (4.19e4): run with
# --no-relabel (or empty RELABEL_AS_U238) and re-upload.
# ==================================================================================================
RELABEL_AS_U238 = {"K40", "Co60"}
K_U238_SERVER = 1.2e-5        # Bq/(g ppb): bgtest01's ppb_U, measured from its U238 livetimes


ACT_FIELDS = ["volume_orig", "material", "nuclide", "primary", "rate_Bq_per_kg", "source",
              "sim_rate_gammas", "sim_rate_neutrons", "note"]


def write_activities_template(rows, fn):
    """One row per (volume_orig, nuclide) over gamma+neutron rows of all boxes; rate_Bq_per_kg left blank.
    primary blank = applies to gammas and neutrons; add a second row with primary=gammas or neutrons to override one."""
    act = {}
    for rr in rows.values():
        for r in rr:
            if r["primary"] not in ("gammas", "neutrons"):
                continue
            a = act.setdefault((r["volume_orig"], r["nuclide"]), dict(volume_orig=r["volume_orig"], material=r["material"],
                                nuclide=r["nuclide"], primary="", rate_Bq_per_kg="", source="",
                                sim_rate_gammas="", sim_rate_neutrons="", note=""))
            a["sim_rate_" + r["primary"]] = r.get("sim_rate_Bq_per_kg", "")
    for (vol, nuc), a in act.items():
        if nuc == "U238" and (vol, "Ra226") in act:
            a["note"] = "gamma U238 = whole chain in equilibrium; neutrons U238 = early chain (Ra226 row = late chain)"
    with open(fn, "w", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=ACT_FIELDS)
        w.writeheader()
        w.writerows(sorted(act.values(), key=lambda a: (a["volume_orig"], a["nuclide"])))
    print(f"activities template: {len(act)} (volume, nuclide) rows -> {fn}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True, help="output directory (created)")
    p.add_argument("--suffix", default="", help="tag suffix, e.g. 2ev or prod1")
    p.add_argument("--ana-dirs", nargs="+", default=ANA_DIRS, help="directories holding bgdexp_*.json")
    p.add_argument("--no-relabel", action="store_true",
                   help="upload K40/Co60 under their true nuclide (only once the server can handle them; see KLUGE)")
    a = p.parse_args()

    files = sorted(f for d in a.ana_dirs for f in glob.glob(os.path.join(d, "bgdexp_*.json")))
    if not files:
        sys.exit("no bgdexp_*.json in " + " ".join(a.ana_dirs))
    rows, seen = {}, {}
    for fn in files:
        d = json.load(open(fn))
        box = d.get("fidBoxName")
        if not box:
            sys.exit(f"{fn}: no fidBoxName (made by a j4bgexp.py from before 01-Jan-2027?)")
        code = PRIM_CODE[d["primary"]]
        vol = d.get("volume_orig", d["volume"])
        base = vol
        if code == "i":
            # internal JSONs: volume is a broad/regex volume (volCryostat, volFieldShaper.*) shared by several
            # source sets, so tag by the set name in the filename: bgdexp_internal_<set>_<box>.json
            b = os.path.basename(fn)
            base = b[len("bgdexp_internal_"):-len("_" + box + ".json")]
        nuc = d["nuclide"]
        spec_nuc = nuc
        kluge = code in ("g", "n") and nuc in RELABEL_AS_U238 and not a.no_relabel
        if kluge:
            # KLUGE (see the block at the top): the component name records the true nuclide, the
            # dataset/spec nuclide becomes U238, and the server's one input is rescaled to match.
            base = f"{base}_{code}_{nuc}asU238"
            code_in_tag = None
            k_true = BQ_PER_G_PPB[nuc]
            d["nuclide_true"] = nuc
            d["frac_ppb_true"] = d["frac_ppb"]
            d["IntegratedSpectrum_true"] = d["IntegratedSpectrum_invgm_ppb_sec"]
            d["nuclide"] = spec_nuc = "U238"
            d["IntegratedSpectrum_invgm_ppb_sec"] *= K_U238_SERVER / k_true
            d["frac_ppb"] *= k_true / K_U238_SERVER
            d["kluge_note"] = (f"{nuc} uploaded labelled U238: bgtest01 has no usable Bq/(g ppb) unit for {nuc}. "
                               f"IntegratedSpectrum_invgm_ppb_sec scaled by {K_U238_SERVER:g}/{k_true:g}, frac_ppb by "
                               f"the inverse; model spec must be named U238 with rate = true {nuc} activity [Bq/kg]. "
                               "See bkgdrun/bgexplorer/prepare_upload.py (KLUGE).")
        else:
            code_in_tag = code
        tag = "_".join(x for x in (base, code_in_tag, box, a.suffix) if x)
        key = (tag, spec_nuc)
        if key in seen:
            sys.exit(f"two files would upload as volume={tag} nuclide={nuc}: {seen[key]} and {fn}")
        seen[key] = fn
        d["volume_orig"], d["volume"], d["uploadTag"] = vol, tag, tag
        os.makedirs(os.path.join(a.out, box), exist_ok=True)
        # name the copy by its (unique) upload key: gamma and neutron ana JSONs of one volume share a basename
        outfn = os.path.join(a.out, box, f"{tag}_{spec_nuc.replace('+', '-')}.json")
        if os.path.exists(outfn):
            sys.exit(f"{outfn} already exists: remove {a.out} first")
        with open(outfn, "w") as fp:
            json.dump(d, fp)

        row = dict(component=tag, volume_orig=vol, material=d.get("material", ""), primary=d["primary"],
                   nuclide=nuc, spec_nuclide=spec_nuc, fidbox=box, file=os.path.basename(fn),
                   note="KLUGE: uploaded labelled U238 (see prepare_upload.py)" if kluge else "")
        if code in ("g", "n"):
            k = BQ_PER_G_PPB.get(nuc)
            row["mass_kg"] = "%.6g" % (d["massMaterial_gm"] / 1000.)
            if k is None:
                row["note"] = f"no Bq/(g ppb) for {nuc}: set rate_Bq_per_kg by hand"
            else:
                # true activity the sim used; for KLUGE rows frac_ppb was rescaled, so use the original
                r = d.get("frac_ppb_true", d["frac_ppb"]) * k * 1000.
                row["sim_rate_Bq_per_kg"] = row["rate_Bq_per_kg"] = "%.6g" % r
        else:
            row["note"] = ("internal: JSON has no massMaterial_gm/frac_ppb, so bgexplorer cannot compute "
                           "a livetime; not put in the model by make_model.py")
        rows.setdefault(box, []).append(row)

    write_activities_template(rows, os.path.join(a.out, "activities_template.csv"))
    for box, rr in sorted(rows.items()):
        fn = os.path.join(a.out, f"rates_{box}.csv")
        with open(fn, "w", newline="") as fp:
            w = csv.DictWriter(fp, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(sorted(rr, key=lambda r: (r["primary"], r["component"], r["nuclide"])))
        ncomp = len({r["component"] for r in rr})
        print(f"{box}: {len(rr)} files -> {os.path.join(a.out, box)}/, {ncomp} components; rates table {fn}")


if __name__ == "__main__":
    main()
