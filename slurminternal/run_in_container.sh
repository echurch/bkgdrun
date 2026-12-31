#!/bin/bash
# Usage: run_in_container.sh <fcl_file> <task_work_dir>
# Executed INSIDE the container by job.sh

FCL="$1"
TASK_DIR="$2"

WORKER_DIR=/rcfs/projects/dunelb/chur558/containers/worker/duneec/v10_17_01/bkgdrun/slurminternal

echo "=== Inside container on $(hostname) ==="
echo "FCL      : $FCL"
echo "TASK_DIR : $TASK_DIR"

# Same as your interactive step: source setup_grid.sh after entering the container.
# (Adjust the path if setup_grid.sh lives somewhere else.)
cd "$WORKER_DIR" || exit 1
# Private TMPDIR per task: ups writes its setup scripts to tempnam() files, and tasks started
# together on one node (same small PIDs under apptainer --pid) can collide in a shared /tmp,
# leaving a half-set-up environment (30-Dec-2026: 49/118 tasks lost dunesw). EC 30-Dec-2026
export TMPDIR=$(mktemp -d /tmp/duneec_${SLURM_JOB_ID:-$$}_XXXXXX)
sleep $(( RANDOM % 300 ))   # stagger simultaneous starts (0-5 min); heavy nodes break ups setup
source /rcfs/projects/dunelb/chur558/containers/worker//duneec/v10_17_01/bkgdrun/setup_grid.sh 2> "$TMPDIR/setup.err"
cat "$TMPDIR/setup.err" >&2
# A partial ups setup shows up as "ERROR: Cannot do unsetup, SETUP_<pkg> is not defined" from mrbslp
if grep -q "ERROR" "$TMPDIR/setup.err"; then
    echo "ERROR: environment setup incomplete on $(hostname): $(grep -m1 ERROR "$TMPDIR/setup.err")"; rm -rf "$TMPDIR"; exit 99
fi
for v in SETUP_DUNESW SETUP_DUNESIM SETUP_DUNECORE SETUP_LARSIM SETUP_LARG4 SETUP_ARTG4TK SETUP_NUG4 SETUP_GEANT4 SETUP_LARANA SETUP_LARRECO; do
    if [[ -z "${!v}" ]]; then
        echo "ERROR: environment setup incomplete on $(hostname): $v not defined"; rm -rf "$TMPDIR"; exit 99
    fi
done
echo "Environment OK: dunesw ${SETUP_DUNESW%% *} ... TMPDIR=$TMPDIR"

# Make sure includes sitting next to the fcl are found
export FHICL_FILE_PATH="$(dirname "$FCL"):${FHICL_FILE_PATH}"

# Each task runs in its own directory so outputs (root files, hist files) don't collide
mkdir -p "$TASK_DIR"
cd "$TASK_DIR" || exit 1

echo "=== Starting lar at $(date) ==="
# Add -n <events>, -o <output>, etc. as needed via LAR_EXTRA_ARGS
NEV="$LAR_Nevts"
[[ "$(basename "$FCL")" == *fShellLog* ]] && NEV="${LAR_Nevts_fShell-$LAR_Nevts}"
ARGS="$NEV $LAR_EXTRA_ARGS"
echo "lar args: $ARGS"
lar -c "$FCL" ${ARGS}
STATUS=$?
echo "=== lar finished at $(date) with status $STATUS ==="

# Collect all .root outputs (hist files, art output) into the common directory.
# File names are unique per fcl (TFileService name encodes Volume/Material/Nuclide).
if [[ -n "$OUTPUT_DIR" ]]; then
    mkdir -p "$OUTPUT_DIR" || exit 1
    for f in *.root; do
        [[ -e "$f" ]] || continue
        mv "$f" "$OUTPUT_DIR/$f" || echo "WARNING: could not move $f"
    done
    echo "Root files moved to $OUTPUT_DIR"
else
    echo "WARNING: OUTPUT_DIR not set; root files left in $TASK_DIR"
fi
rm -rf "$TMPDIR"
exit $STATUS
