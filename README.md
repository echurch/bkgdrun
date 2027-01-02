# bkgdrun — DUNE FD-VD radiological background production

Geant4 (larsoft `duneec` v10_17_01) sims of external gammas and neutrons and of internal sources in the v8 VD
geometry, analysed into per-fiducial-box JSONs and uploaded to BackgroundExplorer
(<http://bgtest01.pnl.gov/dune/>) as one model per fiducial box.

## The four steps

1. **Simulation** job submission
2. **Analysis** submission
3. **Loading** the JSONs and models into bgexplorer
4. **Summary** plots and tables

Run them all unattended with `pipeline.sh` + `summarize.sh` (next section), or one at a time
([below](#running-the-four-steps-one-at-a-time)).

## Full workflow: `pipeline.sh`

One Slurm job runs steps 1–3, and `summarize.sh` runs step 4 when it succeeds; losing the login session does not matter.

```bash
cd bkgdrun
P=$(sbatch --parsable --export=ALL,NEV=default,TAG=prod1 pipeline.sh)        # production
sbatch --dependency=afterok:$P --export=ALL,TAG=prod1 summarize.sh           # tables + plots when it succeeds
```

* `TAG` names everything the run makes (`pipeline_<tag>/`, `bgexplorer/upload_<tag>/`, models `EC_v8_<tag>_<box>`).
  Use a new tag per production.
* `NEV=default` uses each kind's own event count from `slurm{gamma,neutron,internal}/submit.sh`;
  `NEV=20` (the script default) forces that count for all three, for quick tests.
* `BOXES` (default `"fid0cm fid5cm fid100cm"`) must match the boxes in the fcls.

| Step | Stage | What it does | Typical time (production) |
|---|---|---|---|
| 1 | 0 park | moves the previous `slurm*/run` and `slurm*ana/output` to `*_pre<tag>` (nothing is deleted) | seconds |
| 1 | 1 sims | submits the 3 sim arrays (41 gamma, 36 neutron, 41 internal fcls), waits; then one `RERUN=1` pass for every fcl whose root file is missing, waits | ~39 h (slowest: neutron volSteelShell/Wood); a rerun pass can add up to ~40 h |
| 2 | 2 ana | submits the 3 ana arrays, waits; resubmits failed ana tasks once; **stops** if any fcl lacks a JSON for any box | minutes per file |
| 3 | 3 upload | `bgexplorer/prepare_upload.py` (upload copies, K40/Co60 KLUGE) and `upload_simdata.py` to the `testing` db; stops on any upload error | minutes |
| 3 | 4 models | `bgexplorer/make_model.py --import` for each box: `EC_v8_<tag>_fid0cm`, `_fid5cm`, `_fid100cm` | minutes |
| 4 | summary | `summarize.sh` → `bgexplorer/summarize_model.py` over the models and the internal JSONs | ~1 min |

Each stage writes `pipeline_<tag>/<stage>.done`; resubmitting the same command resumes after the last finished stage
(remove a `.done` file to redo that stage; the upload stage refuses an existing `upload_<tag>/`).

## Running the four steps one at a time

The same work as `pipeline.sh`, by hand, from `bkgdrun/`. `<k>` is `gamma`, `neutron` or `internal` (do each);
`<tag>` names the production. Wait for each step's jobs to leave `squeue` before starting the next.

### 1. Simulation job submission

```bash
for k in gamma neutron internal; do
    [[ -e slurm$k/run ]] && mv slurm$k/run slurm$k/run_pre<tag>          # submit.sh reuses/overwrites run/
    (cd slurm$k && ./submit.sh)                                          # default events: gamma 500, neutron 600, internal 8000
    cp slurm$k/run/fcl_list.txt slurm$k/run/fcl_list_all.txt             # keep the full list (a rerun rewrites fcl_list.txt)
done
# quick test instead: (cd slurm$k && LAR_Nevts="-n 20" LAR_Nevts_fShell="-n 20" ./submit.sh)
```

When all sims have left the queue, resubmit the fcls whose root file is missing (same event options as above):

```bash
for k in gamma neutron internal; do (cd slurm$k && RERUN=1 ./submit.sh); done
ls slurm<k>/run/root_files/*-hist*.root | wc -l                          # want 41 / 36 / 41
```

Output: `slurm<k>/run/root_files/*-hist.root`, logs in `slurm<k>/run/logs/`.

### 2. Analysis submission

```bash
for k in gamma neutron internal; do
    [[ -e slurm${k}ana/output ]] && mv slurm${k}ana/output slurm${k}ana/output_pre<tag>
    FCL_LIST=$PWD/slurm$k/run/fcl_list_all.txt slurm${k}ana/submit.sh slurm$k/run
done
# (DRY_RUN=3 in front shows what 3 tasks would run, without submitting)
```

Check there is one JSON per fcl and box before going on (the pipeline stops here if not):

```bash
for k in gamma neutron internal; do for b in fid0cm fid5cm fid100cm; do
    echo "$k $b: $(ls slurm${k}ana/output/bgdexp_*_$b.json | wc -l) of $(wc -l < slurm$k/run/fcl_list_all.txt)"; done; done
```

Rerun failed tasks with a list of just those fcls: `FCL_LIST=<list> slurm<k>ana/submit.sh slurm<k>/run`.
Output: `slurm<k>ana/output/bgdexp_*_<box>.json`, logs in `slurm<k>ana/logs/`.

### 3. Loading the JSONs and models into bgexplorer

```bash
python3 bgexplorer/prepare_upload.py --out bgexplorer/upload_<tag> --suffix <tag>
python3 bgexplorer/upload_simdata.py --db testing --dry-run bgexplorer/upload_<tag>/fid*/*.json    # look first
python3 bgexplorer/upload_simdata.py --db testing bgexplorer/upload_<tag>/fid*/*.json
for b in fid0cm fid5cm fid100cm; do
    python3 bgexplorer/make_model.py --rates bgexplorer/upload_<tag>/rates_$b.csv \
        --activities bgexplorer/activities_JR_22May2025.csv --name EC_v8_<tag>_$b \
        --simsdb testing --out bgexplorer/upload_<tag>/model_$b.json --import
done
```

Then check: `curl http://bgtest01.pnl.gov/dune/explore/EC_v8_<tag>_<box>/<version>/export`; every `simdata`
entry should be `newmatch`. Details of each command: [bgexplorer/README.md](bgexplorer/README.md).

### 4. Output summary plots and tables

```bash
sbatch --export=ALL,TAG=<tag> summarize.sh                # or run it directly: TAG=<tag> bash summarize.sh
```

Output: `pipeline_<tag>/summary/summary.md` (all tables, PNGs embedded), `contributors.csv`, `*.png`.
It reads the models from the server (latest version), the upload copies in `bgexplorer/upload_*` (box-deposit and
capture counts), and the internal JSONs in `slurminternalana/output`.

## Watching a run (either way)

* `pipeline_<tag>/pipeline.log`: one line per step (job ids, root-file and JSON counts, upload result, model ids).
* `squeue -u $USER`; per-task logs in `slurm*/run/logs/` (sims) and `slurm*ana/logs/` (ana).
* Sim tasks that hit the ups environment-setup race on busy nodes retry in a fresh container (up to 5 times,
  `slurm*/job.sh`); what still fails is caught by the stage-1 rerun pass.
* Slurm runs a spooled copy of `pipeline.sh` / `summarize.sh`, so editing them does not affect a running job;
  the helpers they call (`slurm*/submit.sh`, `bgexplorer/*.py`) are read live; leave those alone during a run.

## Outputs

| Where | What |
|---|---|
| `slurm{gamma,neutron,internal}/run/root_files/` | sim output (`*-hist.root`), ~430 GB for a production |
| `slurm{gamma,neutron,internal}ana/output/` | `bgdexp_*_<box>.json`, one per fcl and box |
| `bgexplorer/upload_<tag>/<box>/` | upload copies; `rates_<box>.csv`; `model_<box>.json` |
| `pipeline_<tag>/summary/` | `summary.md` (all tables, PNGs embedded), `contributors.csv`, `*.png` |
| bgexplorer | models `EC_v8_<tag>_<box>`; datasets in the `testing` simulations db |

## Event counts (production defaults, `slurm*/submit.sh`)

| Kind | Events / fcl | Slowest fcl | Output |
|---|---|---|---|
| gamma | 500 | ~25 h (60Co volSteelShell) | ~77 GB |
| neutron | 600 | ~39 h (volSteelShell, Wood) | ~164 GB |
| internal | 8000 | ~10 h (39Ar_LAr) | ~190 GB |

Each task is ~0.3 h of setup plus a per-event time (measured 01-Jan-2027 from the 30-Dec-2026 500/600/2000-event runs).

## Fiducial boxes

`fid0cm` (TPC active: bounding box of the 640 `volTPCActive`), `fid5cm`, `fid100cm` (5 and 100 cm inside it), set in
`make_fcl_external.py` and carried by every fcl. Details: [bgexplorer/README.md](bgexplorer/README.md#fiducial-boxes).

## Regenerating the fcls

```bash
python3 make_fcl_external.py       # fcl-gammas/, fcl-neutrons/  (sources, activities for the sims, fiducial boxes)
python3 make_fcl_internal_vd.py    # fcl-internal/  (uses a gamma fcl as template, so run it second)
```

The activities in the fcls only normalize the sims. The model activities come from
`bgexplorer/activities_JR_22May2025.csv` (assays, then radiopurity.org suggested values), never from the fcls.

## More

* [bgexplorer/README.md](bgexplorer/README.md): the steps after the ana one by one, naming, what the server does,
  the K40/Co60 KLUGE, activities, summary contents.
* `fix_k40co60_20ev.sh`: one-off recovery used for the 20ev run (not needed for new runs).
