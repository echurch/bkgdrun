#!/bin/bash
# Usage: run_in_container.sh <fcl> <root_dir> <output_dir> <work_dir>   (runs INSIDE the container)
FCL="$1"; ROOT_DIR="$2"; OUTPUT_DIR="$3"; WORK="$4"
WORKER_DIR=/rcfs/projects/dunelb/chur558/containers/worker
V=$WORKER_DIR/duneec/v10_17_01/bkgdrun
SLURMANA=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
RADDIR=$V/gdml-ec/Radionuclides

[[ -f "$FCL" ]] || { echo "fcl not found: $FCL"; exit 1; }

# Values from the fcl (ignore commented lines)
BQ=$(grep -v '^\s*#' "$FCL" | grep -i 'BqPercc' | head -1 | sed 's/.*://; s/[][ ]//g; s/,.*//')
NUC=$(grep -v '^\s*#' "$FCL" | grep 'Nuclide:' | head -1 | sed 's/.*://; s/[]["[:space:]]//g; s/,.*//')
HIST=$(grep -v '^\s*#' "$FCL" | grep 'TFileService' | head -1 | sed 's/.*fileName:[[:space:]]*"\([^"]*\)".*/\1/')
SPEC="$RADDIR/$NUC.root"

# j4bgexp appends "*-hist*.root" to -i, so pass the fcl TFileService name up to "-hist"
IN="$ROOT_DIR/${HIST%%-hist*}"

# Generated primaries from the sim job log (RadioGen prints "N good decays ... M of them in desired volume."
# per event). Needed because KeepParticlesInVolumes drops primaries that never reach the LAr. EC 30-Dec-2026
SIMLOG=$(grep -l "^FCL *: *$FCL\$" "$(dirname "$ROOT_DIR")"/logs/*.out 2>/dev/null | tail -1)
NGOOD=$( [[ -n "$SIMLOG" ]] && grep 'of them in desired volume' "$SIMLOG" | awk '{s+=$10} END {print s+0}')
echo "FCL=$FCL"; echo "BqPercc=$BQ  Nuclide=$NUC"; echo "-i $IN"; echo "-s $SPEC"; echo "sim log: ${SIMLOG:-<none>}  Ngood: ${NGOOD:-<none>}"
[[ -n "$BQ" && -n "$NUC" && -n "$HIST" ]] || { echo "Could not parse fcl"; exit 1; }
[[ -f "$SPEC" ]] || { echo "Spectrum file missing: $SPEC"; exit 1; }
ls $IN*-hist*.root >/dev/null 2>&1 || { echo "No input matches $IN*-hist*.root"; exit 1; }

J4_CMD=("$SLURMANA/j4bgexp.py" -f "$FCL" -c "$BQ" -i "$IN" -s "$SPEC")
if [[ -n "$NGOOD" && "$NGOOD" != 0 ]]; then J4_CMD+=(-g "$NGOOD")
elif grep -v '^\s*#' "$FCL" | grep -q 'KeepParticlesInVolumes'; then
    echo "ERROR: $FCL uses KeepParticlesInVolumes but no RadioGen sim log was found for Ngood"; exit 1; fi
# DRY_RUN=1: print the j4bgexp command and its inputs, then stop (no setup, no lar). EC 31-Dec-2026
if [[ -n "$DRY_RUN" ]]; then
    echo "DRY RUN: would run in $WORK:"; printf '  %q' "${J4_CMD[@]}"; echo
    echo "  input root files ($IN*-hist*.root):"
    for f in $IN*-hist*.root; do
        age=$(( ( $(date +%s) - $(stat -c %Y "$f") ) / 60 ))
        printf '    %-90s %8.1f MB  %s%s\n' "$(basename "$f")" "$(stat -c %s "$f" | awk '{print $1/1e6}')" "$(date -d @$(stat -c %Y "$f") +%F_%R)" "$( (( age < 15 )) && echo '  <- modified <15 min ago, may still be written')"
    done
    echo "  sim logs whose FCL line matches (last one is used):"
    for l in $(grep -l "^FCL *: *$FCL\$" "$(dirname "$ROOT_DIR")"/logs/*.out 2>/dev/null); do
        if grep -q 'TrigReport Events total' "$l"; then st="done, $(grep -h 'TrigReport Events total' "$l" | tail -1 | awk '{print $5}') events"
        else st="NO TrigReport: still running, or died"; fi
        echo "    $(basename "$l"): $st"
    done
    exit 0
fi

cd "$WORKER_DIR" || exit 1
source "$V/setup_grid.sh"


# j4bgexp copies the fcl into $WORK/lar-tmp-out and runs lar there, so make sure
# includes next to the original fcl are still found
export FHICL_FILE_PATH="$(dirname "$FCL"):${FHICL_FILE_PATH}"

# j4bgexp finds its lar art-root output via os.getcwd()/lar-tmp-out/, so it must
# run from this absolute per-task directory
mkdir -p "$WORK" "$OUTPUT_DIR" && cd "$WORK" || exit 1
echo "Running in $PWD on $(hostname):"; printf '%q ' "${J4_CMD[@]}"; echo
"${J4_CMD[@]}"
STATUS=$?

if (( STATUS == 0 )); then
    mv -f ./*.json "$OUTPUT_DIR"/ && cd / && rm -rf "$WORK"
else
    echo "j4bgexp failed; scratch left in $WORK"
fi
exit $STATUS
