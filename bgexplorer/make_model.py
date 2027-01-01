#!/usr/bin/env python3
"""Build a BackgroundExplorer model from a rates table (prepare_upload.py), optionally import it. EC 01-Jan-2027

Model layout (what bgmodelbuilder's BgModel.buildfromdict expects, as in a model export):
    Assembly <name>
     Assembly Gammas | Neutrons
      Component <upload tag>  mass "<mass_kg> kg", material
        CombinedSpec <tag>_<nuclide>  ->  RadioactiveContam <nuclide>  rate "<rate_Bq_per_kg> Bq/kg"
        (K40/Co60: <nuclide> is "U238" with the true K40/Co60 rate -- see KLUGE below)
The server then matches each (component, spec) to datasets with {volume: component name,
nuclide: spec name}, i.e. to the upload copies with that volume tag. Internal-source rows are
skipped (their JSONs cannot give bgexplorer a livetime).

With --import the model is created on the server:
    1. GET  <base>/                        session cookie + csrf_token of the new-model form
    2. POST <base>/models/new              name, description, simsdb, file "importmodel"
                                           -> temporary model, redirect to /models/edit/<id>/
    3. GET  that edit page                 the save form and its csrf_token
    4. POST <base>/models/edit/<id>/save   name, description, user, comment -> saved model
Activities (--activities activities.csv, from prepare_upload.py's activities_template.csv):
    one row per (volume_orig, nuclide) sets rate_Bq_per_kg for the gamma AND neutron components of
    that volume, in whichever box model is built. A row with primary=gammas|neutrons overrides the
    blank-primary row for that primary only. bgexplorer rescales each dataset's livetime by
    rate / (activity the sim used), so gammas and neutrons each come out right from one decay rate.
    Every gamma/neutron component must get a rate (else exit), unless --fallback-sim-rate.
Usage:
    make_model.py --rates upload_2ev/rates_fid5cm.csv --activities activities.csv --name EC_v8_2ev_fid5cm --out model_fid5cm.json
    make_model.py --rates upload_2ev/rates_fid5cm.csv --name EC_v8_2ev_fid5cm --import --simsdb testing
"""
import argparse
import csv
import html
import json
import re
import sys
import uuid

BASE = "http://bgtest01.pnl.gov/dune"


def newid():
    return uuid.uuid4().hex[:22]


SUBASSEMBLY = {"gammas": "Gammas", "neutrons": "Neutrons"}

# KLUGE (EC 01-Jan-2027), the model half of the one in prepare_upload.py (read that block first).
# bgtest01 cannot compute a livetime for K40/Co60, so prepare_upload.py uploads those datasets labelled
# U238 with their IntegratedSpectrum rescaled, and writes spec_nuclide = "U238" in rates_<box>.csv.
# Here the spec (and subspec) that must match those datasets is therefore NAMED "U238", while its rate
# is the TRUE K40/Co60 activity: activities.csv is looked up with the true nuclide (column `nuclide`).
# The component name (..._K40asU238_...) is what tells the reader which nuclide it really is.
# Rows for these nuclides WITHOUT the relabel (old rates files, or prepare_upload.py --no-relabel)
# would get livetime 0 on bgtest01 and garbage rates, so they are skipped here unless
# --allow-unrelabelled (for when the server has learned the nuclides).
NEEDS_RELABEL = {"K40", "Co60"}


def build(rows, name, description, simsdb, exclude=(), allow_unrelabelled=False):
    """Assembly <name> -> sub-assemblies Gammas / Neutrons -> components. The sub-assemblies let
    bgexplorer show gamma-only / neutron-only spectra (getspectrum/...?componentid=<sub-assembly id>)."""
    root = newid()
    comps = {root: {"name": name, "components": [], "__class__": "Assembly"}}
    sub = {}
    specs = {}
    bycomp = {}
    skipped = []
    for r in rows:
        if r["primary"] == "internal" or not r.get("rate_Bq_per_kg") or r["nuclide"] in exclude:
            skipped.append(r)
            continue
        if (r["nuclide"] in NEEDS_RELABEL and (r.get("spec_nuclide") or r["nuclide"]) == r["nuclide"]
                and not allow_unrelabelled):
            print(f"  skipping {r['component']} {r['nuclide']}: not relabelled as U238 (KLUGE), the server "
                  "would give it livetime 0")
            r["_skip"] = "unrelabelled"
            skipped.append(r)
            continue
        bycomp.setdefault(r["component"], []).append(r)
    for tag, rr in sorted(bycomp.items()):
        prim = {r["primary"] for r in rr}
        if len(prim) != 1:
            sys.exit(f"{tag}: rows disagree on primary {prim}")
        prim = prim.pop()
        if prim not in sub:
            sub[prim] = newid()
            comps[sub[prim]] = {"name": SUBASSEMBLY.get(prim, prim), "components": [], "__class__": "Assembly"}
            comps[root]["components"].append({"component": sub[prim]})
        masses = {r["mass_kg"] for r in rr}
        if len(masses) != 1:
            sys.exit(f"{tag}: rows disagree on mass_kg {masses}")
        cid = newid()
        comps[cid] = {"name": tag, "material": rr[0]["material"], "mass": f"{float(masses.pop()):.6g} kg",
                      "specs": [], "__class__": "Component"}
        comps[sub[prim]]["components"].append({"component": cid})
        for r in rr:
            sid, subid = newid(), newid()
            # spec/subspec name = the nuclide the DATASET carries: "U238" for KLUGE rows (true K40/Co60),
            # otherwise the true nuclide. bgexplorer matches datasets on this name.
            snuc = r.get("spec_nuclide") or r["nuclide"]
            specs[sid] = {"name": f"{tag}_{snuc}", "__class__": "CombinedSpec", "category": "RadioactiveContam",
                          "subspecs": [{"_id": subid, "name": snuc, "__class__": "RadioactiveContam",
                                        "rate": f"{float(r['rate_Bq_per_kg']):.6g} Bq/kg"}]}
            comps[cid]["specs"].append({"spec": sid})
    model = {"name": name, "description": description, "simsdb": simsdb, "assemblyroot": root,
             "components": comps, "specs": specs, "simdata": {}}
    return model, len(bycomp), sum(len(v) for v in bycomp.values()), skipped


def apply_activities(rows, fn, fallback):
    act = {}
    for a in csv.DictReader(open(fn)):
        if not a.get("rate_Bq_per_kg", "").strip():
            continue
        key = (a["volume_orig"], a["nuclide"], a.get("primary", "").strip())
        if key in act:
            sys.exit(f"{fn}: duplicate row {key}")
        act[key] = float(a["rate_Bq_per_kg"])
    used, missing = set(), []
    for r in rows:
        if r["primary"] not in ("gammas", "neutrons"):
            continue
        for key in ((r["volume_orig"], r["nuclide"], r["primary"]), (r["volume_orig"], r["nuclide"], "")):
            if key in act:
                r["rate_Bq_per_kg"] = "%.6g" % act[key]
                used.add(key)
                break
        else:
            if fallback and r.get("sim_rate_Bq_per_kg"):
                r["rate_Bq_per_kg"] = r["sim_rate_Bq_per_kg"]
                print(f"  {r['component']} {r['nuclide']}: no activity, using the sim's {r['rate_Bq_per_kg']} Bq/kg")
            else:
                missing.append((r["volume_orig"], r["nuclide"], r["primary"]))
    if missing:
        sys.exit(f"{fn}: no rate_Bq_per_kg for {len(missing)} components: {sorted(set(missing))} "
                 "(or use --fallback-sim-rate)")
    for (vol, nuc, prim), v in act.items():
        if nuc == "U238" and prim == "" and (vol, "Ra226", "") in act and act[(vol, "Ra226", "")] != v:
            print(f"  note {vol}: U238 {v} != Ra226 {act[(vol, 'Ra226', '')]} Bq/kg; gamma U238 (whole chain) uses the "
                  "U238 row unless a primary=gammas row is given")
    unused = set(act) - used
    if unused:
        print(f"  {len(unused)} activity rows match no component in this rates file: {sorted(unused)[:10]}")


def csrf(text):
    m = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', text) or re.search(r'value="([^"]+)"[^>]*name="csrf_token"', text)
    if not m:
        sys.exit("no csrf_token found in the page")
    return m.group(1)


def form_fields(form_html):
    """name -> value of the <input>/<textarea> fields of one form."""
    out = {}
    for tag in re.findall(r"<input[^>]*>", form_html):
        n = re.search(r'name="([^"]+)"', tag)
        if not n:
            continue
        v = re.search(r'value="([^"]*)"', tag)
        t = re.search(r'type="([^"]+)"', tag)
        if t and t.group(1) in ("checkbox", "radio") and "checked" not in tag:
            continue
        out[n.group(1)] = html.unescape(v.group(1)) if v else ""
    for n, v in re.findall(r'<textarea[^>]*name="([^"]+)"[^>]*>(.*?)</textarea>', form_html, re.S):
        out[n] = html.unescape(v)
    return out


def import_model(model, base, user, comment):
    import requests
    s = requests.Session()
    r = s.get(base + "/", timeout=120)
    r.raise_for_status()
    files = {"importmodel": ("model.json", json.dumps(model), "application/json")}
    data = {"csrf_token": csrf(r.text), "name": model["name"], "description": model["description"],
            "simsdb": model["simsdb"]}
    r = s.post(base + "/models/new", data=data, files=files, timeout=600, allow_redirects=True)
    m = re.search(r"/models/edit/([0-9a-f]+)/", r.url)
    if not m:
        sys.exit(f"import did not reach an edit page (HTTP {r.status_code}, url {r.url}); "
                 f"server message: {re.findall(r'alert[^>]*>(.*?)<', r.text, re.S)[:3]}")
    modelid = m.group(1)
    fm = re.search(r'<form[^>]*action="([^"]*/models/edit/%s/save)"[^>]*>(.*?)</form>' % modelid, r.text, re.S)
    if not fm:
        sys.exit(f"temporary model {modelid} created, but no save form found; save it by hand at {r.url}")
    fields = form_fields(fm.group(2))
    for k in list(fields):
        low = k.lower()
        if low.endswith("-name") or low == "name":
            fields[k] = model["name"]
        elif low.endswith("-description"):
            fields[k] = model["description"]
        elif low.endswith("-user"):
            fields[k] = user
        elif low.endswith("-comment"):
            fields[k] = comment
    action = fm.group(1)
    if action.startswith("/"):
        action = re.match(r"https?://[^/]+", base).group(0) + action
    r = s.post(action, data=fields, timeout=1200, allow_redirects=True)
    saved = "/explore/" in r.url or "saved" in r.text.lower()
    print(f"save: HTTP {r.status_code} -> {r.url}")
    if not saved:
        print("  could not confirm the save; messages:", re.findall(r'alert[^>]*>\s*(.*?)\s*<', r.text, re.S)[:5])
    return modelid, r.url


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rates", required=True, help="rates_<fidbox>.csv from prepare_upload.py (edit rate_Bq_per_kg first)")
    p.add_argument("--activities", help="activities.csv (one row per volume_orig, nuclide); overrides rate_Bq_per_kg")
    p.add_argument("--fallback-sim-rate", action="store_true", help="components without an activity keep the sim's rate")
    p.add_argument("--exclude-nuclides", default="",
                   help="comma list of (true) nuclides left out of the model, e.g. K40,Co60")
    p.add_argument("--allow-unrelabelled", action="store_true",
                   help="keep K40/Co60 rows that were NOT relabelled as U238 (only once bgtest01 handles them)")
    p.add_argument("--name", required=True)
    p.add_argument("--description", default="")
    p.add_argument("--simsdb", default="testing", choices=("testing", "default"))
    p.add_argument("--out", help="write the model JSON here")
    p.add_argument("--import", dest="do_import", action="store_true", help="create and save the model on the server")
    p.add_argument("--base", default=BASE)
    p.add_argument("--user", default="EC")
    p.add_argument("--comment", default="made by bkgdrun/bgexplorer/make_model.py")
    a = p.parse_args()

    rows = list(csv.DictReader(open(a.rates)))
    if a.activities:
        apply_activities(rows, a.activities, a.fallback_sim_rate)
    exclude = {x.strip() for x in a.exclude_nuclides.split(",") if x.strip()}
    model, ncomp, nspec, skipped = build(rows, a.name, a.description or f"from {a.rates}", a.simsdb, exclude,
                                         a.allow_unrelabelled)
    nint = sum(r["primary"] == "internal" for r in skipped)
    nexc = sum(r["primary"] != "internal" and r["nuclide"] in exclude for r in skipped)
    nunr = sum(r.get("_skip") == "unrelabelled" for r in skipped)
    nklu = sum(1 for r in rows if (r.get("spec_nuclide") or r["nuclide"]) != r["nuclide"] and r not in skipped)
    print(f"{a.name}: {ncomp} components, {nspec} specs ({nklu} KLUGE K40/Co60-as-U238); skipped {len(skipped)} rows "
          f"({nint} internal, {nexc} excluded {sorted(exclude)}, {nunr} K40/Co60 not relabelled, "
          f"{len(skipped) - nint - nexc - nunr} without a rate)")
    if a.out:
        json.dump(model, open(a.out, "w"), indent=1)
        print("wrote", a.out)
    if a.do_import:
        modelid, url = import_model(model, a.base, a.user, a.comment)
        print(f"model {modelid}: {url}")


if __name__ == "__main__":
    main()
