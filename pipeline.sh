#!/bin/bash
#SBATCH --job-name=duneec-pipeline
#SBATCH --account=dunelb
#SBATCH --partition=shared
#SBATCH --time=7-00:00:00           # production: ~39 h sims + possible ~40 h rerun pass + ana
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=2G
#
# Unattended sims -> ana -> bgexplorer upload + models, as one Slurm job. EC 01-Jan-2027
#
#   sbatch pipeline.sh                 (NEV=20 TAG=20ev by default; override with --export=ALL,NEV=..,TAG=..)
#   sbatch --export=ALL,NEV=default,TAG=prod1 pipeline.sh
#                                           (production: NEV=default uses each slurm*/submit.sh default event count,
#                                            gamma 500, neutron 600, internal 8000 as of 01-Jan-2027)
#
# Stages (each writes $STATE/<stage>.done, so resubmitting this script resumes after the last finished stage):
#   0 park   move the previous slurm{gamma,neutron,internal}/run and slurm*ana/output out of the way (suffix _pre$TAG)
#   1 sims   submit the 3 sim arrays with LAR_Nevts="-n $NEV" (or, with SIM_JOBS=<ids>, attach to sims already
#            submitted), wait; one RERUN=1 pass for missing root files, wait
#   2 ana    submit the 3 ana arrays over the full fcl lists, wait; resubmit failed ana tasks once, wait
#   3 upload prepare_upload.py --suffix $TAG, upload_simdata.py to the `testing` simulations db
#   4 models make_model.py --import EC_v8_${TAG}_<box> for each box in $BOXES (fid0cm fid5cm fid100cm; simsdb testing,
#            activities_JR_22May2025.csv);
#            K40/Co60 go in via the U238-label KLUGE of prepare_upload.py / make_model.py
# Progress: $STATE/pipeline.log (one line per step) and the slurm output file of this job.
set -u
BKGD=/rcfs/projects/dunelb/chur558/containers/worker/duneec/v10_17_01/bkgdrun
NEV=${NEV:-20}
NEVENV=()      # NEV=default: leave LAR_Nevts unset so every slurm*/submit.sh uses its own default
[[ "$NEV" != default ]] && NEVENV=(LAR_Nevts="-n $NEV" LAR_Nevts_fShell="-n $NEV")
if [[ "$NEV" == default ]]; then NEVDESC="production (submit.sh default events: gamma $(sed -n 's/^LAR_Nevts=.*-n \([0-9]*\).*/\1/p' slurmgamma/submit.sh 2>/dev/null), neutron $(sed -n 's/^LAR_Nevts=.*-n \([0-9]*\).*/\1/p' slurmneutron/submit.sh 2>/dev/null), internal $(sed -n 's/^LAR_Nevts=.*-n \([0-9]*\).*/\1/p' slurminternal/submit.sh 2>/dev/null))"; else NEVDESC="$NEV-event"; fi
TAG=${TAG:-20ev}
STATE=${STATE:-$BKGD/pipeline_$TAG}
POLL=${POLL:-120}
ACT=${ACT:-$BKGD/bgexplorer/activities_JR_22May2025.csv}
BOXES=${BOXES:-"fid0cm fid5cm fid100cm"}   # must match the FidBoxes in the fcls (make_fcl_external.py); one model per box
mkdir -p "$STATE"
LOG="$STATE/pipeline.log"
log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
done_() { touch "$STATE/$1.done"; log "== stage $1 done"; }
isdone() { [[ -e "$STATE/$1.done" ]]; }
die() { log "FATAL: $*"; exit 1; }
cd "$BKGD" || exit 1

wait_jobs() {   # wait until none of the given job ids is in the queue
    local ids; ids=$(echo "$*" | tr ' ' ',')
    [[ -n "$ids" ]] || return 0
    log "waiting for jobs $ids"
    while (( $(squeue -h -j "$ids" -o %i 2>/dev/null | wc -l) > 0 )); do sleep "$POLL"; done
    log "jobs $ids left the queue"
}
jobid_of() { sed -n 's/.*Submitted batch job \([0-9]*\).*/\1/p' | tail -1; }
failed_tasks() {   # array task indices of job $1 that did not complete
    sacct -j "$1" -X -n -P -o JobID,State 2>/dev/null | awk -F'|' '$2!="COMPLETED" && $1 ~ /_[0-9]+$/ {sub(/.*_/,"",$1); print $1}' | sort -n
}

log "pipeline start on $(hostname): NEV=$NEV TAG=$TAG STATE=$STATE job ${SLURM_JOB_ID:-none}"

# ---- 0. park previous outputs -------------------------------------------------------------------
if ! isdone park; then
    for d in slurmgamma/run slurmneutron/run slurminternal/run \
             slurmgammaana/output slurmneutronana/output slurminternalana/output; do
        if [[ -e "$d" ]]; then
            [[ -e "${d}_pre$TAG" ]] && die "${d}_pre$TAG already exists"
            mv "$d" "${d}_pre$TAG" && log "moved $d -> ${d}_pre$TAG"
        fi
    done
    done_ park
fi

# ---- 1. sims ---------------------------------------------------------------------------------------
if ! isdone sims; then
    ids=""
    if [[ -n "${SIM_JOBS:-}" ]]; then
        # attach mode: the sims were submitted already (job ids in SIM_JOBS, colon-separated: sbatch --export=ALL,SIM_JOBS=1:2:3) and
        # slurm*/run/fcl_list_all.txt already lists every fcl of this production
        for k in gamma neutron internal; do
            [[ -s "slurm$k/run/fcl_list_all.txt" ]] || die "SIM_JOBS given but slurm$k/run/fcl_list_all.txt missing"
        done
        ids=$(echo "$SIM_JOBS" | tr ",:" "  ")   # colon-separated on sbatch --export (which splits on commas)
        log "attaching to already-submitted sim jobs: $ids"
    else
    for k in gamma neutron internal; do
        out=$(cd "slurm$k" && env ${NEVENV[@]+"${NEVENV[@]}"} ./submit.sh 2>&1)
        echo "$out" >> "$LOG"
        j=$(echo "$out" | jobid_of); [[ -n "$j" ]] || die "slurm$k submit failed"
        cp "slurm$k/run/fcl_list.txt" "slurm$k/run/fcl_list_all.txt"
        log "slurm$k: job $j, $(wc -l < "slurm$k/run/fcl_list_all.txt") fcls"; ids+=" $j"
    done
    fi
    wait_jobs $ids
    ids=""
    for k in gamma neutron internal; do
        out=$(cd "slurm$k" && env RERUN=1 ${NEVENV[@]+"${NEVENV[@]}"} ./submit.sh 2>&1)
        echo "$out" >> "$LOG"
        j=$(echo "$out" | jobid_of)
        if [[ -n "$j" ]]; then log "slurm$k: rerun job $j for $(grep -c '^Re-run:' <<< "$out") fcls"; ids+=" $j"
        else log "slurm$k: all root files present"; fi
    done
    wait_jobs $ids
    for k in gamma neutron internal; do
        n=$(wc -l < "slurm$k/run/fcl_list_all.txt"); r=$(ls "slurm$k/run/root_files/"*-hist*.root 2>/dev/null | wc -l)
        log "slurm$k: $r root files for $n fcls"
    done
    done_ sims
fi

# ---- 2. ana ----------------------------------------------------------------------------------------
if ! isdone ana; then
    declare -A AJ AL
    for k in gamma neutron internal; do
        out=$(FCL_LIST="$BKGD/slurm$k/run/fcl_list_all.txt" "slurm${k}ana/submit.sh" "slurm$k/run" 2>&1)
        echo "$out" >> "$LOG"
        j=$(echo "$out" | jobid_of); [[ -n "$j" ]] || die "slurm${k}ana submit failed"
        AJ[$k]=$j; AL[$k]=$(sed -n 's/^Submitting [0-9]* tasks from \([^;]*\);.*/\1/p' <<< "$out")
        log "slurm${k}ana: job $j over ${AL[$k]}"
    done
    wait_jobs "${AJ[@]}"
    ids=""
    for k in gamma neutron internal; do
        redo="$STATE/ana_redo_$k.txt"; : > "$redo"
        for t in $(failed_tasks "${AJ[$k]}"); do sed -n "${t}p" "${AL[$k]}" >> "$redo"; done
        if [[ -s "$redo" ]]; then
            log "slurm${k}ana: $(wc -l < "$redo") failed tasks, resubmitting: $(xargs -n1 basename < "$redo" | tr '\n' ' ')"
            out=$(FCL_LIST="$redo" "slurm${k}ana/submit.sh" "slurm$k/run" 2>&1); echo "$out" >> "$LOG"
            j=$(echo "$out" | jobid_of); [[ -n "$j" ]] && ids+=" $j" && AJ[$k]="${AJ[$k]} $j"
        fi
    done
    wait_jobs $ids
    short=0
    for k in gamma neutron internal; do
        nf=$(wc -l < "slurm$k/run/fcl_list_all.txt"); msg=""
        for b in $BOXES; do
            nb=$(ls slurm${k}ana/output/bgdexp_*_$b.json 2>/dev/null | wc -l); msg+=" $nb $b"
            (( nb == nf )) || short=1
        done
        log "slurm${k}ana: JSONs$msg for $nf fcls"
    done
    # (added 01-Jan-2027: the 20ev run built its models without the 17 K40/Co60 fcls because their ana failed
    #  twice and this was only logged) -- a missing JSON stops here, before anything is uploaded
    (( short == 0 )) || die "ana JSONs missing for some fcls (see slurm*ana/logs); fix, then resubmit this script to resume at ana"
    done_ ana
fi

# ---- 3. upload ---------------------------------------------------------------------------------------
UP="$BKGD/bgexplorer/upload_$TAG"
if ! isdone upload; then
    [[ -e "$UP" ]] && die "$UP exists (remove it to redo the upload stage)"
    python3 bgexplorer/prepare_upload.py --out "$UP" --suffix "$TAG" >> "$LOG" 2>&1 || die "prepare_upload failed"
    files=""; for b in $BOXES; do files+=" $UP/$b/*.json"; done
    python3 bgexplorer/upload_simdata.py --db testing $files > "$STATE/upload.out" 2>&1
    rc=$?; grep -v '^  ok ' "$STATE/upload.out" >> "$LOG"
    (( rc == 0 )) || die "upload reported errors (see $STATE/upload.out); models not built"
    done_ upload
fi

# ---- 4. models ---------------------------------------------------------------------------------------
if ! isdone models; then
    for b in $BOXES; do
        python3 bgexplorer/make_model.py --rates "$UP/rates_$b.csv" --activities "$ACT" --name "EC_v8_${TAG}_$b" \
            --description "$NEVDESC v8 sims, $b box. Gammas/Neutrons sub-assemblies; K40/Co60 uploaded labelled U238 (KLUGE, components *_K40asU238_*, *_Co60asU238_*). Activities: $(basename "$ACT"). Built by pipeline.sh job ${SLURM_JOB_ID:-?}, $(date +%F)" \
            --simsdb testing --out "$UP/model_$b.json" --import --comment "pipeline $TAG" 2>&1 | grep -v '^  note' >> "$LOG" \
            || die "make_model $b failed"
    done
    done_ models
fi
log "pipeline finished: models $(for b in $BOXES; do printf 'EC_v8_%s_%s ' "$TAG" "$b"; done)on http://bgtest01.pnl.gov/dune/"
