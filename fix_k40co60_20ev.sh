#!/bin/bash
#SBATCH --job-name=duneec-k40fix
#SBATCH --account=dunelb
#SBATCH --partition=shared
#SBATCH --time=04:00:00
#SBATCH --ntasks=1
#SBATCH --mem=4G
# One-off (EC 01-Jan-2027): the 17 K40/Co60 gamma sims of the 20ev pipeline ran as a separate array, so their
# sim logs were not beside the root files, the ana could not get Ngood and the models were built without them.
# After re-running those ana tasks: upload only the K40/Co60 (asU238) copies, re-import both models, re-summarize.
set -u
BKGD=/rcfs/projects/dunelb/chur558/containers/worker/duneec/v10_17_01/bkgdrun; cd "$BKGD" || exit 1
TAG=20ev; LOG=pipeline_$TAG/pipeline.log; UP=bgexplorer/upload_${TAG}_k40co60; ACT=bgexplorer/activities_JR_22May2025.csv
log() { echo "$(date '+%F %T') k40fix: $*" | tee -a "$LOG"; }
die() { log "FATAL: $*"; exit 1; }
n5=$(ls slurmgammaana/output/bgdexp_*fid5cm.json | wc -l); n100=$(ls slurmgammaana/output/bgdexp_*fid100cm.json | wc -l)
log "gamma JSONs now $n5 fid5cm + $n100 fid100cm (want 41 each)"; (( n5 == 41 && n100 == 41 )) || die "gamma JSONs incomplete"
[[ -e $UP ]] && die "$UP exists"
python3 bgexplorer/prepare_upload.py --out "$UP" --suffix "$TAG" >> "$LOG" 2>&1 || die "prepare_upload failed"
files=$(ls "$UP"/fid5cm/*asU238* "$UP"/fid100cm/*asU238*); log "uploading $(echo "$files" | wc -l) K40/Co60 files"
python3 bgexplorer/upload_simdata.py --db testing $files > pipeline_$TAG/upload_k40co60.out 2>&1 || die "upload errors, see pipeline_$TAG/upload_k40co60.out"
grep -v '^  ok ' pipeline_$TAG/upload_k40co60.out >> "$LOG"
for b in fid5cm fid100cm; do
    python3 bgexplorer/make_model.py --rates "$UP/rates_$b.csv" --activities "$ACT" --name "EC_v8_${TAG}_$b" \
        --description "20-event v8 sims, $b box, now with K40/Co60 (KLUGE: uploaded labelled U238, components *_K40asU238_*, *_Co60asU238_*). Gammas/Neutrons sub-assemblies. Activities: $(basename $ACT). Rebuilt by fix_k40co60_20ev.sh job ${SLURM_JOB_ID:-?}, $(date +%F)" \
        --simsdb testing --out "$UP/model_$b.json" --import --comment "20ev + K40/Co60" 2>&1 | grep -v '^  note' >> "$LOG" || die "make_model $b failed"
done
log "models re-imported; re-running summary"
mv pipeline_$TAG/summary pipeline_$TAG/summary_noK40Co60
bash summarize_20ev.sh || die "summary failed"
log "done"
