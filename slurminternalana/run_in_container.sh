#!/bin/bash
# Usage: run_in_container.sh <fcl> <root_dir> <output_dir> <work_dir>   (runs INSIDE the container)
# Internal-background version (Decay0Gen "cInternal"); see j4bgexp.py here. EC 30-Dec-2026
FCL="$1"; ROOT_DIR="$2"; OUTPUT_DIR="$3"; WORK="$4"
WORKER_DIR=/rcfs/projects/dunelb/chur558/containers/worker
V=$WORKER_DIR/duneec/v10_17_01/bkgdrun
SLURMANA=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

[[ -f "$FCL" ]] || { echo "fcl not found: $FCL"; exit 1; }
HIST=$(grep -v '^\s*#' "$FCL" | grep 'TFileService' | head -1 | sed 's/.*fileName:[[:space:]]*"\([^"]*\)".*/\1/')
[[ -n "$HIST" ]] || { echo "Could not parse TFileService fileName from $FCL"; exit 1; }
# j4bgexp appends "*-hist*.root" to -i, so pass the fcl TFileService name up to "-hist"
IN="$ROOT_DIR/${HIST%%-hist*}"
ls $IN*-hist*.root >/dev/null 2>&1 || { echo "No input matches $IN*-hist*.root"; exit 1; }

# Number of simulated events: take it from the sim job log next to root_files/ if we can find it
# (Decay0Gen events can be empty for low-rate sources, so max(MCEvt) can undercount).
NEV=$(grep -l "^FCL *: *$FCL\$" "$(dirname "$ROOT_DIR")"/logs/*.out 2>/dev/null | xargs -r grep -h 'TrigReport Events total' | tail -1 | awk '{print $5}')
echo "FCL=$FCL"; echo "-i $IN"; echo "nevents from sim log: ${NEV:-<not found, using max MCEvt>}"

cd "$WORKER_DIR" || exit 1
source "$V/setup_grid.sh"
export FHICL_FILE_PATH="$(dirname "$FCL"):${FHICL_FILE_PATH}"

mkdir -p "$WORK" "$OUTPUT_DIR" && cd "$WORK" || exit 1
J4_CMD=(python3 "$SLURMANA/j4bgexp.py" -f "$FCL" -i "$IN")
[[ -n "$NEV" ]] && J4_CMD+=(-n "$NEV")
echo "Running in $PWD on $(hostname):"; printf '%q ' "${J4_CMD[@]}"; echo
"${J4_CMD[@]}"
STATUS=$?

if (( STATUS == 0 )); then
    mv -f ./*.json "$OUTPUT_DIR"/ && cd / && rm -rf "$WORK"
else
    echo "j4bgexp failed; scratch left in $WORK"
fi
exit $STATUS
