#!/usr/bin/env python3
"""Leading background contributors above energy-deposition thresholds. EC 01-Jan-2027

Gammas and neutrons: from a bgexplorer model on the server. For every matched dataset (model
simdata entry) the server's own spectrum is fetched,
    <base>/explore/<model>/<version>/getspectrum/Neutrons?m=<match id>&format=csv
(the "Neutrons" spectrum is the summed `hits` = Edep in the fiducial box per primary, for gammas
and neutrons alike; Value is in 1/MeV/s, bins of 0.1 MeV). The rate in bins with lower edge >= T is
summed for each threshold T. Components are put in the Gammas/Neutrons sub-assemblies by make_model.py.
The K40/Co60 KLUGE components (..._K40asU238_...) are reported under their true nuclide.

Neutron captures: `ncaptures` in each neutron ana JSON counts captured neutrons (distinct event, parent)
whose nCapture gammas start in LAr inside the fiducial box. Its `ncaptime_invsec` is at the SIM activity,
so it is not used; the capture rate at the MODEL activity is ncaptures / (server livetime of that match).
The JSONs are the upload copies, found as <upload-glob>/<box>/<component>_<nuclide>.json.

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
import collections
import csv
import glob
import io
import json
import os
import re
import sys

import requests

BASE = "http://bgtest01.pnl.gov/dune"
THRESH = [0., 0.5, 1., 3., 5., 9.]
BINW = 0.1
YEAR_S = 3.15576e7            # the server's livetime unit "a" (Julian year)
HERE = os.path.dirname(os.path.abspath(__file__))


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


def find_upload_json(upload_glob, box, comp, nuc):
    for d in sorted(glob.glob(upload_glob), reverse=True):      # newest upload dir name first
        fn = os.path.join(d, box or "*", f"{comp}_{nuc}.json")
        hit = glob.glob(fn)
        if hit:
            return hit[0]
    return None


def model_rows(s, base, name, version, upload_glob=None, box=None):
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
        r = mkrow(cat.get(comp, "?"), vol, nuc, comp, bins, rates, errs)
        fn = find_upload_json(upload_glob, box, comp, q["nuclide"]) if upload_glob else None
        if fn:
            dj = json.load(open(fn))
            r["n_edep_fid"] = dj.get("n_edep_fid")          # simulated primaries depositing in the box
            lt = float(str(v.get("livetime", "0")).split()[0]) * YEAR_S
            nc = dj.get("ncaptures")
            if r["category"] == "Neutrons" and nc is not None and lt > 0:
                r.update(ncaptures=nc, capture_Hz=nc / lt, capture_err=nc ** 0.5 / lt)
        rows.append(r)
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


def volume_table(rows, top, title, captures=False):
    """Contributors summed over nuclides per volume: rate above every threshold (+ captures), ranked by
    the rate above 0. 'box deposits' = simulated primaries with Edep in the box (few = poorly measured)."""
    out = [f"\n### {title}\n"]
    if not rows:
        return out + ["(none)\n"]
    agg = {}
    for r in rows:
        a = agg.setdefault(r["volume"], collections.defaultdict(float))
        for t in THRESH:
            a[f"R{t:g}"] += r[f"R{t:g}"]
            a[f"E{t:g}"] += r[f"E{t:g}"] ** 2
        a["n"] += r.get("n_edep_fid") or 0
        if "capture_Hz" in r:
            a["C"] += r["capture_Hz"]; a["CE"] += r["capture_err"] ** 2; a["nc"] += r["ncaptures"]
    tot = collections.defaultdict(float)
    for a in agg.values():
        for k, x in a.items():
            tot[k] += x
    pm = lambda v, v2: (f"{v:.3g} ± {v2 ** 0.5:.2g}" if v2 ** 0.5 > 0.1 * v else f"{v:.3g}") if v else "0"
    pct = lambda v, t: f" ({100 * v / t:.0f}%)" if (t and v) else ""
    hdr = ["volume"] + [f"≥ {t:g} MeV [Hz]" for t in THRESH] + (["captures in box [Hz]"] if captures else []) + ["box deposits"]
    out.append("| " + " | ".join(hdr) + " |")
    out.append("|" + "---|" * len(hdr))
    for vol, a in sorted(agg.items(), key=lambda kv: -kv[1]["R0"])[:top]:
        cells = [vol] + [pm(a[f"R{t:g}"], a[f"E{t:g}"]) + pct(a[f"R{t:g}"], tot[f"R{t:g}"]) for t in THRESH]
        if captures:
            cells.append(pm(a["C"], a["CE"]) + pct(a["C"], tot["C"]) + f" [{int(a['nc'])} sim.]")
        cells.append(f"{int(a['n'])}")
        out.append("| " + " | ".join(cells) + " |")
    cells = ["**total**"] + [pm(tot[f"R{t:g}"], tot[f"E{t:g}"]) for t in THRESH]
    if captures:
        cells.append(pm(tot["C"], tot["CE"]))
    cells.append(f"{int(tot['n'])}")
    out.append("| " + " | ".join(cells) + " |")
    return out


def capture_table(rows, top, title):
    out = [f"\n### {title}\n"]
    rr = [r for r in rows if "capture_Hz" in r]
    miss = [r["component"] + " " + r["nuclide"] for r in rows if "capture_Hz" not in r]
    if not rr:
        return out + ["(no ncaptures found: give --upload-glob)\n"]
    tot = sum(r["capture_Hz"] for r in rr)
    etot = sum(r["capture_err"] ** 2 for r in rr) ** 0.5
    n = sum(r["ncaptures"] for r in rr)
    lead = sorted((r for r in rr if r["capture_Hz"] > 0), key=lambda r: -r["capture_Hz"])[:top]
    pm = lambda v, dv: f"{v:.3g} ± {dv:.2g}" if dv > 0.1 * v else f"{v:.3g}"
    out.append("| captures in LAr in the box | total rate [Hz] | per day | per year | leading contributors (volume nuclide: Hz, % of total; ± = stat. error, shown when > 10%) |")
    out.append("|---|---|---|---|---|")
    txt = "; ".join(f"{_label(r)}: {pm(r['capture_Hz'], r['capture_err'])} ({100 * r['capture_Hz'] / tot:.0f}%)"
                    for r in lead) or "—"
    out.append(f"| {n} simulated captures (unweighted) | {pm(tot, etot)} | {tot * 86400:.3g} | {tot * YEAR_S:.3g} | {txt} |")
    if miss:
        out.append(f"\n(no ncaptures for {len(miss)} matches: {', '.join(miss[:6])})")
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
       <fnbase>_thresholds.png: rate above 0/0.5/1/3/5/9 MeV, top contributors per threshold (log x)."""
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
        ax.text(t, 1.0, f" {t:g}", transform=ax.get_xaxis_transform(), va="top", ha="left", fontsize=7, color=INK2)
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
    fig, axs = plt.subplots(1, len(THRESH), figsize=(13, 3.4), dpi=150)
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


def plot_captures(rows, title, fn):
    """Capture rate in the box per contributor (top 6 by rate + all others), log x, ± stat. error."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rr = sorted((r for r in rows if r.get("capture_Hz", 0) > 0), key=lambda r: -r["capture_Hz"])
    if not rr:
        return []
    lead, rest = rr[:NTOP], rr[NTOP:]
    vals = [(_label(r), r["capture_Hz"], r["capture_err"], SERIES[i]) for i, r in enumerate(lead)]
    if rest:
        vals.append((f"all others ({len(rest)})", sum(r["capture_Hz"] for r in rest),
                     sum(r["capture_err"] ** 2 for r in rest) ** 0.5, OTHER))
    fig, ax = plt.subplots(figsize=(6.4, 3.2), dpi=150)
    y = list(range(len(vals)))[::-1]
    ax.barh(y, [v[1] for v in vals], xerr=[v[2] for v in vals], height=0.7, color=[v[3] for v in vals],
            edgecolor="white", linewidth=1, error_kw=dict(ecolor=INK2, lw=0.8, capsize=2))
    ax.set_yticks(y, [v[0] for v in vals], fontsize=7)
    ax.set_xscale("log")
    ax.set_xlim(min(v[1] for v in vals) * 0.3, max(v[1] + v[2] for v in vals) * 12)
    for yy, v in zip(y, vals):
        ax.text((v[1] + v[2]) * 1.25, yy, f"{v[1]:.2g}", va="center", fontsize=6.5, color=INK)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    ax.set_xlabel("neutron captures in LAr inside the box [Hz]", fontsize=8)
    tot = sum(v[1] for v in vals)
    ax.set_title(f"{title}: neutron capture rate, total {tot:.3g} Hz", loc="left", fontsize=9, color=INK)
    fig.text(0.01, 0.01, "at the model activities (ncaptures / server livetime); bars ± stat. error",
             fontsize=6.5, color=INK2)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(fn); plt.close(fig)
    return [fn]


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
    p.add_argument("--upload-glob", default=os.path.join(HERE, "upload_*"),
                   help="upload-copy dirs holding the neutron JSONs (for ncaptures); default: %(default)s")
    a = p.parse_args()
    s = requests.Session()
    lines, allrows = [], []
    for name in a.model:
        ver = a.version or latest_version(s, a.base, name)
        box = re.search(r"(fid\d+cm)", name)
        box = box.group(1) if box else None
        rows, bad, v = model_rows(s, a.base, name, ver, a.upload_glob, box)
        lines.append(f"\n## {name} v{v}" + (f" ({box})" if box else ""))
        if bad:
            lines.append(f"\n{len(bad)} matches without a livetime, left out: {bad[:6]}")
        for c in ("Gammas", "Neutrons"):
            lines += table([r for r in rows if r["category"] == c], a.top, f"{c} (model {name})")
        for c, cap in (("Gammas", False), ("Neutrons", True)):
            lines += volume_table([r for r in rows if r["category"] == c], 6,
                                  f"{c} by volume (model {name}; summed over nuclides, ranked by the rate above 0)", captures=cap)
        lines += capture_table([r for r in rows if r["category"] == "Neutrons"], a.top,
                               f"Neutron captures (model {name}; captures in LAr inside the box, model activities)")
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
            for fn in plot_captures([r for r in rows if r["category"] == "Neutrons"], name,
                                    os.path.join(a.plot_dir, f"{name}_neutron_captures.png")):
                lines.append(f"\n![{os.path.basename(fn)}]({os.path.basename(fn)})")
        allrows += rows
    # neutron captures, all models (boxes) side by side
    caps = []
    for name in a.model:
        rr = [r for r in allrows if r["model"] == name and "capture_Hz" in r]
        if rr:
            c = sum(r["capture_Hz"] for r in rr); e = sum(r["capture_err"] ** 2 for r in rr) ** 0.5
            lead = max(rr, key=lambda r: r["capture_Hz"])
            caps.append(f"| {name} | {c:.3g} ± {e:.2g} | {c * 86400:.3g} | {c * YEAR_S:.3g} | {_label(lead)} ({100 * lead['capture_Hz'] / c:.0f}%) |")
    if caps:
        lines += ["\n## Neutron captures in LAr inside the box, all boxes (model activities)\n",
                  "| model | captures [Hz] | per day | per year | largest contributor |", "|---|---|---|---|---|"] + caps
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
