#!/bin/bash
# Restore one run's cold export into an InfluxDB bucket and compare it with the export (counts, sums, min, max).
# Writes data: run it only on purpose. The export is verified offline first; the cold volume must be mounted; the target
# bucket must exist and hold no points of the run. No default bucket: use a scratch bucket to test.
#   scripts/cold-restore.sh <run-id> <bucket>          (night host, in the repo; starts the VM and stack if off)
# COLD_ROOT overrides the volume path (default /Volumes/Cold). Nothing is deleted, here or on a mismatch.
set -eu
cd "$(dirname "$0")/.."
export PATH=$PATH:/opt/homebrew/bin
[ $# -eq 2 ] || { echo "usage: $0 <run-id> <bucket>" >&2; exit 2; }
run=$1; bucket=$2
COLD="${COLD_ROOT:-/Volumes/Cold}"
/sbin/mount | grep -q " on $COLD " || { echo "cold-restore: cold volume not mounted at $COLD" >&2; exit 1; }
[ -f "runs/$run/summary.json" ] || { echo "cold-restore: no runs/$run/summary.json" >&2; exit 1; }
uv run python -m skylink.coldexport verify "$run" >/dev/null || { echo "cold-restore: no verified cold export of $run" >&2; exit 1; }
set -a; . ./.env; set +a
started_vm=0
if [ "$(scripts/vm.sh state)" = off ]; then
  scripts/vm.sh up && scripts/vm.sh stack || { echo "could not start the Docker VM" >&2; scripts/vm.sh down; exit 1; }
  started_vm=1
fi
scripts/vm.sh lease $$
trap 'scripts/vm.sh unlease $$; [ $started_vm = 1 ] && scripts/vm.sh down' EXIT
uv run python -m skylink.coldrestore "$run" --bucket "$bucket"
