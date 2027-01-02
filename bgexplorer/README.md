# bkgdrun/bgexplorer — from analysis JSONs to BackgroundExplorer models

BackgroundExplorer ("bgexplorer") server: <http://bgtest01.pnl.gov/dune/>.
Simulation databases: `testing` (the default for these scripts) and `default` (shared production;
the scripts refuse it unless `--really-default`). Models are shared by everyone on the server.

## After the analysis jobs end

Run these from `bkgdrun/`. The full workflow (sims → ana → steps 2–5 → summary) runs unattended as
`pipeline.sh` + `summarize.sh`; see [../README.md](../README.md). This table is what they do after the ana, for
running or redoing a step by hand.

| # | Step | Command | Reads | Writes / does |
|---|------|---------|-------|---------------|
| 1 | Check the ana output | `ls slurm{gamma,neutron,internal}ana/output/*_fid5cm.json \| wc -l` (and `_fid0cm`, `_fid100cm`) | — | One JSON per fcl and fiducial box (`bgdexp_<vol>-<mat>_<nuc>_<box>.json`, `bgdexp_internal_<set>_<box>.json`) |
| 2 | Prepare upload copies | `python3 bgexplorer/prepare_upload.py --out bgexplorer/upload_<tag> --suffix <tag>` | `slurm*ana/output/bgdexp_*.json` | `upload_<tag>/<box>/<uploadtag>_<nuclide>.json`; `rates_<box>.csv` (model structure); `activities_template.csv` |
| 3 | Set the activities | Edit `bgexplorer/activities_JR_22May2025.csv` (or copy `activities_template.csv`) | assay sources | One row per (`volume_orig`, nuclide) in Bq/kg, plus `source` and `note`. Optional `primary=gammas\|neutrons` override rows |
| 4 | Upload to the simulation db | `python3 bgexplorer/upload_simdata.py upload_<tag>/fid5cm/*.json upload_<tag>/fid100cm/*.json` (`--dry-run` first) | upload copies | POST `/dune/simulations/testing/api/upload`; prints entries/errors; `upload_log_testing.json` |
| 5 | Build and import the models | `python3 bgexplorer/make_model.py --rates upload_<tag>/rates_fid5cm.csv --activities bgexplorer/activities_JR_22May2025.csv --name EC_v8_<tag>_fid5cm --simsdb testing --import` (again for `fid0cm` and `fid100cm`) | `rates_<box>.csv`, activities | Model JSON (`--out`); creates + saves the model on the server. A second import under the same name becomes the next version |
| 6 | Check | `curl http://bgtest01.pnl.gov/dune/explore/<name>/<version>/export` | — | Every `simdata` entry should have status `newmatch`, and none `error` |
| 7 | Summarize leading contributors | `python3 bgexplorer/summarize_model.py --model EC_v8_<tag>_fid0cm --model EC_v8_<tag>_fid5cm --model EC_v8_<tag>_fid100cm --internal-dir slurminternalana/output --out summary.md --csv contributors.csv --plot-dir <dir>` (`summarize.sh` as a Slurm job) | models on the server, internal ana JSONs | Rates above 0/0.5/1/3/5/9 MeV Edep per contributor (± stat.) for gammas, neutrons, internals, internal alphas; per-volume tables (gammas; neutrons with captures and box-deposit counts); neutron capture rate in the box (ncaptures / server livetime, i.e. at the model activities) per box, per day, per year; spectrum, threshold and capture PNGs |
| 8 | Clean up (optional) | `python3 bgexplorer/delete_models.py <names> \| --regex RE \| --all --keep RE [--version V]`, then `--yes` | — | Deletes model versions, newest first. **No undo**; list first. Datasets cannot be deleted this way |

### Fiducial boxes
Set in `make_fcl_external.py` (`FID_REF`, `FID_INSETS_CM`); every gamma, neutron and internal fcl carries them, and the
ana writes one JSON per box. One model per box. The insets are from the TPC active volume: the bounding box of the 640
`volTPCActive` (x ±644.25, y ±674.49, z 0.53–5998.37 cm). It cannot follow the gaps between them (cathode, CRP gaps,
~1.7% of the volume).

| Box | Definition | Box volume × LAr density |
|---|---|---|
| `fid0cm` | TPC active | 14.55 kt (the 640 volTPCActive hold 14.56 kt) |
| `fid5cm` | 5 cm inside TPC active | 14.30 kt |
| `fid100cm` | 100 cm inside TPC active | 10.12 kt |

Until the 20ev production (01-Jan-2027) fid5cm/fid100cm were inset from the TPC envelope `volEnclosureTPC`
(x ±644.34, y ±675.13, z 0–5998.9 cm; 14.32 / 10.13 kt), 0.1–0.6 cm larger per face, and there was no fid0cm.

### Names
| Thing | Form | Example |
|---|---|---|
| Upload tag (`volume` in the uploaded JSON; the model component name) | `<volume>_<g\|n>_<box>_<tag>` | `volRadioRockShell_g_fid5cm_20ev` |
| ... internal sources | `<set>_i_<box>_<tag>` | `210Bi_CathodeMeshLow_i_fid5cm_20ev` |
| ... K40 / Co60 (KLUGE, below) | `<volume>_<g\|n>_<K40\|Co60>asU238_<box>_<tag>` | `WoodLog_g_K40asU238_fid5cm_20ev` |
| Model | `EC_v8_<tag>_<box>` | `EC_v8_20ev_fid5cm` |
| Model layout | root assembly → `Gammas` / `Neutrons` sub-assemblies → components → one spec per nuclide | |

## What the server does (measured 01-Jan-2027)

* **Matching.** A model spec matches datasets with `{volume: component name, nuclide: spec name}`.
  It ignores `primary` and the filename, and pools every dataset that matches. That is why every upload gets a
  unique tag.
* **Livetime.** `livetime = nprimaries / (component mass [g] × model activity in ppb × IntegratedSpectrum_invgm_ppb_sec)`.
  The Bq/kg → ppb conversion uses a per-nuclide unit: U238/Ra226 1.2e-5 Bq/(g·ppb), Th232 4.1e-6.
  `frac_ppb` and `simtime_sec` are **not** used. Our constants are 1.244e-5 and 4.06e-6, so the server's
  U/Ra livetimes are 3.5% short and its Th livetimes 1% long.
* **Activity changes.** Setting a model rate rescales each dataset's livetime by (sim activity / model activity).
  Never edit the JSONs to change an activity.
* **Values/spectra.** There is one spectrum and one value, both called **"Neutrons"**. They are built from every matched
  dataset's `hits` histogram. For us `hits` is the energy deposited in the fiducial box, 0–10 MeV, per primary,
  for gammas **and** neutrons; the label is just the server's name. Split the spectrum by sub-assembly:
  `…/explore/<model>/<ver>/getspectrum/Neutrons?componentid=<Gammas or Neutrons assembly id>&format=png|csv`,
  or by `groupname=Component|Material|Source&groupval=<value>`.
* **Internal sources** (`primary` = `internal`) cannot get a livetime: their JSONs have no `massMaterial_gm`/`frac_ppb`.
  They are uploaded but left out of the models.

## KLUGE: K40 and Co60 uploaded labelled U238

bgtest01 has no usable Bq/(g·ppb) unit for K40 or Co60. Left alone, they match but get livetime 0
(`newmatch error`), and the charts show them as ~counts × 10⁶ Hz. So `prepare_upload.py` uploads them as
`nuclide = "U238"`. It scales `IntegratedSpectrum_invgm_ppb_sec` by 1.2e-5 / k_true (and `frac_ppb` by the
inverse), and keeps `nuclide_true`, `frac_ppb_true`, `IntegratedSpectrum_true` and a `kluge_note`.
`make_model.py` then names their spec `U238`, but gives it the **true** K40/Co60 activity from
`activities.csv`. Livetimes are exact: verified with ratio 1.00000 in model `EC_test_K40Co60_asU238` v2.0.
In bgexplorer these contributions show under Source "U238". Tell them apart by the component name
(`…_K40asU238_…`, `…_Co60asU238_…`).
Remove the kluge once the server knows 40K (2.65e-4 Bq/(g·ppb)) and 60Co (4.19e4): use `prepare_upload.py --no-relabel`
and `make_model.py --allow-unrelabelled`, then re-upload. The code comments marked `KLUGE` describe the details.

## Activities (`activities_JR_22May2025.csv`)

* **Rock, shotcrete, concrete/grout, foam:** J. Reichenbacher, DUNE CM FNAL 22-May-2025 (slides 5, 19).
  Gamma U238 uses the Ra-226 value: the chain's gammas are late-chain ²¹⁴Pb/²¹⁴Bi.
* **Steel, wood, borated PE:** radiopurity.org "suggested" values, marked `SUGGESTED`. fDuneSteel uses the
  stainless-steel values (`ASSUMED`).
* **Never use the activity the sim used** (the fcl `BqPercc`, the `sim_rate_*` columns). It is a normalization,
  not a measurement.

## Files
| File | Purpose |
|---|---|
| `prepare_upload.py` | ana JSONs → upload copies (unique tags, K40/Co60 kluge), `rates_<box>.csv`, `activities_template.csv` |
| `upload_simdata.py` | upload to a simulation db (`testing` by default) |
| `make_model.py` | rates + activities → model JSON; `--import` creates and saves it on the server |
| `summarize_model.py` | leading contributors above Edep thresholds: markdown tables, CSV, PNG plots. Internals come from the ana JSONs at the fcl activities |
| `delete_models.py` | list/delete model versions (`--all --keep RE`, `--version`) |
| `activities_JR_22May2025.csv` | the activities used for the models |
| `../pipeline.sh` | unattended Slurm driver: sims → ana → upload → models, resumable by stage |
| `../summarize.sh` | Slurm job for step 7: `sbatch --dependency=afterok:<pipeline job> summarize.sh` → `pipeline_<tag>/summary/` |
