#!/usr/bin/env python3
"""Leading background contributors above energy-deposition thresholds. EC 01-Jan-2027

Gammas and neutrons: from a bgexplorer model on the server. For every matched dataset (model
simdata entry) the server's own spectrum is fetched,
    <base>/explore/<model>/<version>/getspectrum/Neutrons?m=<match id>&format=csv
(the "Neutrons" spectrum is the summed `hits` = Edep in the fiducial box per primary, for gammas
and neutrons alike; Value is in 1/MeV/s, bins of 0.1 MeV). The rate in bins with lower edge >= T is
summed for each threshold T. Components are put in the Gammas/Neutrons sub-assemblies by make_model.py.
The K40/Co60 KLUGE components (..._K40asU238_...) are reported under their true nuclide.

Internals: not in the models (bgexplorer cannot give them a livetime), so they come straight from
the internal ana JSONs: rate = counts / simtime_sec, i.e. at the activities in the internal fcls
(the VD radiological model), not at activities.csv. Alpha primaries are listed separately
(`edep_fid_alpha`, unquenched energy).

Usage:
    summarize_model.py --model EC_v8_20ev_fid5cm --internal-dir ../slurminternalana/output --box fid5cm
    summarize_model.py --model EC_v8_20ev_fid5cm --model EC_v8_20ev_fid100cm --internal-dir ... --out summary.md \
        --csv contributors.csv --plot-dir .
"""
import argparse
import csv
import glob
import io
import json
import os
import re
import sys

import requests

BASE = "http://bgtest01.pnl.gov/dune"
THRESH = [0., 1., 3., 5., 9.]
BINW = 0.1


def latest_version(s, base, name):
    r = s.get(base + "/", timeout=300)
    r.raise_for_status()
    vs = re.findall(r'data-modelname="%s"\s+data-modelversion="([\d.]+)"' % re.escape(name), r.text)
    if not vs:
        sys.exit(f"no saved version of {name} on the server")
    return max(vs, key=float)


def above(bins, rate_per_bin):
    return {t: sum(r for b, r in zip(bins, rate_per_bin) if b >= t - 1e-9) for t in THRESH}


def above_err(bins, err_per_bin):
    """statistical error of above(): per-bin errors added in quadrature"""
    return {t: sum(e * e for b, e in zip(bins, err_per_bin) if b >= t - 1e-9) ** 0.5 for t in THRESH}


def mkrow(category, volume, nuclide, component, bins, rates, errs, **extra):
    r = dict(category=category, volume=volume, nuclide=nuclide, component=component, **extra)
    r.update({f"R{t:g}": x for t, x in above(bins, rates).items()})
    r.update({f"E{t:g}": x for t, x in above_err(bins, errs).items()})
    r["_bins"], r["_rates"] = list(bins), list(rates)
    return r


def model_rows(s, base, name, version):
    m = s.get(f"{base}/explore/{name}/{version}/export", timeout=1200).json()
    comps, specs = m["components"], m["specs"]
    cat = {}
    for sub in comps[m["assemblyroot"]].get("components", []):
        sc = comps[sub["component"]]
        for c in sc.get("components", []):
            cat[comps[c["component"]]["name"]] = sc["name"]
    rows, bad = [], []
    for mid, v in m["simdata"].items():
        q = v["query"]
        if "error" in v.get("status", "") or not v.get("dataset"):
            bad.append((q["volume"], q["nuclide"], v.get("status")))
            continue
        t = s.get(f"{base}/explore/{name}/{version}/getspectrum/Neutrons", params={"m": mid, "format": "csv"},
                  timeout=600).text
        rr = list(csv.DictReader(io.StringIO(t)))
        bins = [float(x[next(k for k in x if k.startswith("Bin"))]) for x in rr]
        rates = [float(x[next(k for k in x if k.startswith("Value"))]) * BINW for x in rr]
        errs = [float(x.get("Error") or 0.) * BINW for x in rr]
        comp = q["volume"]
        nuc = q["nuclide"]
        mk = re.search(r"_(K40|Co60)asU238_", comp)
        if mk:                      # KLUGE component: report the true nuclide
            nuc = mk.group(1)
        vol = comp.split("_")[0]
        rows.append(mkrow(cat.get(comp, "?"), vol, nuc, comp, bins, rates, errs))
    return rows, bad, m.get("version")


def internal_rows(d, box):
    rows = []
    for fn in sorted(glob.glob(os.path.join(d, f"bgdexp_internal_*_{box}.json"))):
        j = json.load(open(fn))
        st = j.get("simtime_sec")
        if not st:
            continue
        tag = os.path.basename(fn)[len("bgdexp_internal_"):-len(f"_{box}.json")]
        for key, label in (("hits", ""), ("edep_fid_alpha", " (alphas)")):
            h = j.get(key)
            if not h:
                continue
            counts, edges = h
            # the set name (e.g. 232Th_Cathode, 39Ar_LAr) already says the nuclide/chain; the JSON's
            # nuclide field is the full chain string, too long for the tables (kept in the --csv output)
            rows.append(mkrow("Internal" + label, tag, "", tag, edges[:-1], [c / st for c in counts],
                              [c ** 0.5 / st for c in counts], chain=j.get("nuclide", "")))
    return rows


def table(rows, top, title):
    out = [f"\n### {title}\n"]
    if not rows:
        return out + ["(none)\n"]
    tot = {t: sum(r[f"R{t:g}"] for r in rows) for t in THRESH}
    out.append("| E_dep threshold | total rate [Hz] | leading contributors (volume nuclide: Hz, % of total; ± = stat. error, shown when > 10%) |")
    out.append("|---|---|---|")
    for t in THRESH:
        k = f"R{t:g}"
        lead = sorted((r for r in rows if r[k] > 0), key=lambda r: -r[k])[:top]
        e = f"E{t:g}"
        etot = sum(r[e] ** 2 for r in rows) ** 0.5
        pm = lambda v, dv: f"{v:.3g} ± {dv:.2g}" if dv > 0.1 * v else f"{v:.3g}"   # show ± where stats are poor
        txt = "; ".join(f"{(r['volume'] + ' ' + r['nuclide']).strip()}: {pm(r[k], r[e])} ({100 * r[k] / tot[t]:.0f}%)"
                        for r in lead) or "—"
        out.append(f"| ≥ {t:g} MeV | {pm(tot[t], etot) if tot[t] else 0} | {txt} |")
    return out


# ---- plots (matplotlib, Agg) -------------------------------------------------------------------------
# Categorical slots 1-6 of the reference palette (validated: lightness, chroma, CVD and normal-vision
# separation pass on white; contrast < 3:1 for 4 of them, so every plot carries a legend and the numbers
# are in the markdown/CSV tables). Colour follows the contributor (fixed per plot pair), never the rank;
# everything beyond the top 6 folds into "all others" (gray).
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
OTHER, TOTAL, INK, INK2 = "#9c9c9c", "#191919", "#191919", "#666666"
NTOP = len(SERIES)


def _label(r):
    return (r["volume"] + " " + r["nuclide"]).strip()


def _key(r):     # one model component holds several nuclides (specs): identity is (component, nuclide)
    return (r["component"], r["nuclide"])


def plot_category(rows, title, fnbase):
    """<fnbase>_spectrum.png: Edep spectra of the top contributors, all others, total (log y).
       <fnbase>_thresholds.png: rate above 0/1/3/5/9 MeV, top contributors per threshold (log x)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = [r for r in rows if r["R0"] > 0]
    if not rows:
        return []
    # top contributors ranked by rate above 1 MeV (the total above 0 is dominated by low-energy betas/gammas)
    top = sorted(rows, key=lambda r: (-r["R1"], -r["R0"]))[:NTOP]
    color = {_key(r): SERIES[i] for i, r in enumerate(top)}
    bins = top[0]["_bins"]
    edges = bins + [bins[-1] + BINW]
    plt.rcParams.update({"font.size": 9, "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2,
                         "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False})
    out = []

    # 1. spectra
    fig, ax = plt.subplots(figsize=(8.0, 4.0), dpi=150)
    tot = [sum(r["_rates"][i] for r in rows) / BINW for i in range(len(bins))]
    oth = [sum(r["_rates"][i] for r in rows if _key(r) not in color) / BINW for i in range(len(bins))]
    ax.stairs(tot, edges, color=TOTAL, lw=2.0, label="total")
    for r in top:
        ax.stairs([x / BINW for x in r["_rates"]], edges, color=color[_key(r)], lw=1.4, label=_label(r))
    if any(oth):
        ax.stairs(oth, edges, color=OTHER, lw=1.4, label="all others")
    ax.set_yscale("log")
    pos = [x for x in tot if x > 0]
    if pos:
        ax.set_ylim(min(pos) * 0.3, max(pos) * 3)
    for t in THRESH[1:]:
        ax.axvline(t, color=INK2, lw=0.8, ls=(0, (3, 3)), zorder=0)
        ax.text(t, 1.0, f" {t:g} MeV", transform=ax.get_xaxis_transform(), va="top", ha="left", fontsize=7, color=INK2)
    ax.set_xlim(0, edges[-1])
    ax.set_xlabel("energy deposited in the fiducial box per primary [MeV]")
    ax.set_ylabel("rate [Hz / MeV]")
    ax.grid(axis="y", color="#e6e6e6", lw=0.6)
    ax.set_axisbelow(True)
    ax.set_title(title, loc="left", fontsize=10, color=INK)
    ax.legend(fontsize=7, frameon=False, loc="upper left", bbox_to_anchor=(1.01, 1.0))
    fig.text(0.01, 0.005, "legend ranked by rate above 1 MeV; statistical errors in the tables", fontsize=6.5, color=INK2)
    fig.tight_layout(rect=(0, 0.02, 1, 1))
    fn = fnbase + "_spectrum.png"; fig.savefig(fn); plt.close(fig); out.append(fn)

    # 2. rate above each threshold: small multiples, one panel per threshold, same contributor colours
    fig, axs = plt.subplots(1, len(THRESH), figsize=(11, 3.4), dpi=150)
    for ax, t in zip(axs, THRESH):
        k, e = f"R{t:g}", f"E{t:g}"
        lead = sorted((r for r in rows if r[k] > 0), key=lambda r: -r[k])[:NTOP]
        ax.set_title(f"≥ {t:g} MeV", fontsize=9, color=INK, loc="left")
        if not lead:
            ax.text(0.5, 0.5, "none", transform=ax.transAxes, ha="center", color=INK2); ax.set_axis_off(); continue
        y = list(range(len(lead)))[::-1]
        ax.barh(y, [r[k] for r in lead], xerr=[r[e] for r in lead], height=0.7,
                color=[color.get(_key(r), OTHER) for r in lead], edgecolor="white", linewidth=1,
                error_kw=dict(ecolor=INK2, lw=0.8, capsize=2))
        ax.set_yticks(y, [_label(r) for r in lead], fontsize=7)
        ax.set_xscale("log")
        ax.set_xlim(min(r[k] for r in lead) * 0.3, max(r[k] + r[e] for r in lead) * 12)
        for yy, r in zip(y, lead):
            ax.text((r[k] + r[e]) * 1.25, yy, f"{r[k]:.2g}", va="center", fontsize=6.5, color=INK)
        ax.tick_params(axis="x", labelsize=7)
        ax.set_xlabel("rate [Hz]", fontsize=8)
    fig.suptitle(title + ": rate above threshold, top contributors", x=0.01, ha="left", fontsize=10, color=INK)
    fig.text(0.01, 0.01, "colour = same contributor as in the spectrum plot (gray: outside its top 6); bars ± stat. error",
             fontsize=6.5, color=INK2)
    fig.tight_layout(rect=(0, 0.04, 1, 0.93))
    fn = fnbase + "_thresholds.png"; fig.savefig(fn); plt.close(fig); out.append(fn)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", action="append", required=True, help="model name (repeatable)")
    p.add_argument("--version", help="model version (default: latest saved)")
    p.add_argument("--internal-dir", help="internal ana output dir (bgdexp_internal_*_<box>.json)")
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--base", default=BASE)
    p.add_argument("--out", help="also write the tables (markdown) here")
    p.add_argument("--csv", help="also write every contributor's rates here")
    p.add_argument("--plot-dir", help="write <model>_<category>_{spectrum,thresholds}.png here")
    a = p.parse_args()
    s = requests.Session()
    lines, allrows = [], []
    for name in a.model:
        ver = a.version or latest_version(s, a.base, name)
        box = re.search(r"(fid\d+cm)", name)
        box = box.group(1) if box else None
        rows, bad, v = model_rows(s, a.base, name, ver)
        lines.append(f"\n## {name} v{v}" + (f" ({box})" if box else ""))
        if bad:
            lines.append(f"\n{len(bad)} matches without a livetime, left out: {bad[:6]}")
        for c in ("Gammas", "Neutrons"):
            lines += table([r for r in rows if r["category"] == c], a.top, f"{c} (model {name})")
        if a.internal_dir and box:
            irows = internal_rows(a.internal_dir, box)
            lines += table([r for r in irows if r["category"] == "Internal"], a.top,
                           f"Internals, betas/gammas ({box}; ana JSONs at the fcl activities, not in the model)")
            lines += table([r for r in irows if r["category"] != "Internal"], a.top,
                           f"Internals, alpha primaries ({box}; unquenched Edep)")
            rows = rows + irows
        for r in rows:
            r["model"] = name
        if a.plot_dir:
            os.makedirs(a.plot_dir, exist_ok=True)
            cats = [("Gammas", "gammas"), ("Neutrons", "neutrons"), ("Internal", "internal"),
                    ("Internal (alphas)", "internal_alphas")]
            for c, short in cats:
                title = {"Internal": "Internals, betas/gammas (fcl activities)",
                         "Internal (alphas)": "Internals, alpha primaries (unquenched)"}.get(c, c)
                for fn in plot_category([r for r in rows if r["category"] == c], f"{name} — {title}",
                                        os.path.join(a.plot_dir, f"{name}_{short}")):
                    lines.append(f"\n![{os.path.basename(fn)}]({os.path.basename(fn)})")
        allrows += rows
    txt = "\n".join(lines)
    print(txt)
    if a.out:
        open(a.out, "w").write(txt + "\n")
    if a.csv and allrows:
        keys = [k for k in dict.fromkeys(k for r in allrows for k in r) if not k.startswith("_")]
        with open(a.csv, "w", newline="") as fp:
            w = csv.DictWriter(fp, fieldnames=keys, restval="", extrasaction="ignore")
            w.writeheader()
            w.writerows(allrows)


if __name__ == "__main__":
    main()
