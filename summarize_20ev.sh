#!/bin/bash
#SBATCH --job-name=duneec-summary
#SBATCH --account=dunelb
#SBATCH --partition=shared
#SBATCH --time=04:00:00
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#
# Leading-contributor summary of the pipeline's two models, after pipeline_20ev.sh. EC 01-Jan-2027
#   sbatch --dependency=afterok:<pipeline job id> summarize_20ev.sh      (TAG=20ev by default)
# Writes $STATE/summary/: summary.md (tables above 0/0.5/1/3/5/9 MeV for gammas, neutrons, internals, alphas, with
# stat. errors), contributors.csv (every contributor), <model>_<category>_{spectrum,thresholds}.png
set -u
BKGD=/rcfs/projects/dunelb/chur558/containers/worker/duneec/v10_17_01/bkgdrun
TAG=${TAG:-20ev}
BOXES=${BOXES:-"fid0cm fid5cm fid100cm"}
STATE=${STATE:-$BKGD/pipeline_$TAG}
OUT=$STATE/summary
cd "$BKGD" || exit 1
mkdir -p "$OUT"
export MPLBACKEND=Agg
echo "$(date '+%F %T') summary start (job ${SLURM_JOB_ID:-none})" | tee -a "$STATE/pipeline.log"
python3 bgexplorer/summarize_model.py $(for b in $BOXES; do printf -- '--model EC_v8_%s_%s ' "$TAG" "$b"; done) \
    --internal-dir slurminternalana/output --out "$OUT/summary.md" --csv "$OUT/contributors.csv" --plot-dir "$OUT" > "$OUT/summary.out" 2>&1
rc=$?
echo "$(date '+%F %T') summary $( ((rc==0)) && echo "done: $(ls "$OUT"/*.png 2>/dev/null | wc -l) plots in $OUT" || echo "FAILED rc=$rc, see $OUT/summary.out")" | tee -a "$STATE/pipeline.log"
exit $rc
