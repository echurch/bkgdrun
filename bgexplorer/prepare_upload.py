#!/usr/bin/env python3
"""Prepare j4bgexp JSONs for BackgroundExplorer (bgexplorer) upload. EC 01-Jan-2027

bgexplorer matches a model component to simulation datasets with the query
{volume: <component name>, nuclide: <spec name>} and pools every dataset that matches.
So each upload copy gets its own `volume` tag:

    <volume>_<g|n|i>_<fidbox>[_<suffix>]     e.g.  volRadioRockShell_g_fid5cm_2ev

(internals: <source set>_i_<fidbox>[_<suffix>], e.g. 210Bi_CathodeMeshLow_i_fid5cm_2ev, since
their volume field is shared by several sets), which keeps gammas, neutrons and internals, the two fiducial boxes, and this production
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
FIELDS = ["component", "volume_orig", "material", "primary", "nuclide", "fidbox", "mass_kg",
          "sim_rate_Bq_per_kg", "rate_Bq_per_kg", "file", "note"]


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
        tag = "_".join(x for x in (base, code, box, a.suffix) if x)
        nuc = d["nuclide"]
        key = (tag, nuc)
        if key in seen:
            sys.exit(f"two files would upload as volume={tag} nuclide={nuc}: {seen[key]} and {fn}")
        seen[key] = fn
        d["volume_orig"], d["volume"], d["uploadTag"] = vol, tag, tag
        os.makedirs(os.path.join(a.out, box), exist_ok=True)
        # name the copy by its (unique) upload key: gamma and neutron ana JSONs of one volume share a basename
        outfn = os.path.join(a.out, box, f"{tag}_{nuc.replace('+', '-')}.json")
        if os.path.exists(outfn):
            sys.exit(f"{outfn} already exists: remove {a.out} first")
        with open(outfn, "w") as fp:
            json.dump(d, fp)

        row = dict(component=tag, volume_orig=vol, material=d.get("material", ""), primary=d["primary"],
                   nuclide=nuc, fidbox=box, file=os.path.basename(fn), note="")
        if code in ("g", "n"):
            k = BQ_PER_G_PPB.get(nuc)
            row["mass_kg"] = "%.6g" % (d["massMaterial_gm"] / 1000.)
            if k is None:
                row["note"] = f"no Bq/(g ppb) for {nuc}: set rate_Bq_per_kg by hand"
            else:
                r = d["frac_ppb"] * k * 1000.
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
