#!/bin/bash
# Nightly cold-storage pass (owner, 2026-11-28: "automate the nightly export"). Built on the existing tools; nothing new in the format.
# One run per night, never drops anything, never touches InfluxDB except to read. Night window only (heavy: it reads InfluxDB).
#   1. next finished run without a verified raw export on Cold  -> scripts/cold-export.sh <run>
#   2. else next run without a forecasts export                  -> scripts/cold-export.sh --forecasts <run>
#   3. optional second copy of what was just exported (COLD_COPY2), checked by an offline verify of the copy
#   4. on Sundays: offline verify of every export on Cold (no VM needed)
# Locked runs are exported only when COLD_ALLOW_LOCKED=1 is set (owner's call, after the locked verdict, docs/daily-loop.md).
# A failure writes the stop file; the owner removes it. Status for the daily pass: runs/cold-nightly-status.txt.
# Settings (env, or ~/cold-nightly.conf which is sourced if present): COLD_ROOT, COLD_COPY2, COLD_ALLOW_LOCKED, MIN_HOST_FREE_GB.
#   scripts/cold-nightly.sh [--dry-run]        (test hooks: COLD_EXPORT_CMD, RUNS_DIR, STOP_FILE, NIGHT_ANYTIME, SKIP_MOUNT_CHECK)
set -u
cd "$(dirname "$0")/.."
export PATH=$PATH:/opt/homebrew/bin
[ -f "$HOME/cold-nightly.conf" ] && . "$HOME/cold-nightly.conf"
COLD="${COLD_ROOT:-/Volumes/Cold}"; RUNS="${RUNS_DIR:-runs}"; STOP="${STOP_FILE:-$HOME/cold-nightly.stop}"
CE="${COLD_EXPORT_CMD:-scripts/cold-export.sh}"; MINFREE="${MIN_HOST_FREE_GB:-20}"
STATUS="$RUNS/cold-nightly-status.txt"; LOG="$RUNS/cold-nightly.log"
DRY=0; [ "${1:-}" = --dry-run ] && DRY=1
mkdir -p "$RUNS"
say() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
status() { echo "$(date +%F) $*" > "$STATUS"; say "status: $*"; }
fail() { say "FAILED: $*"; status "FAILED: $* (stop file $STOP; owner removes it)"; touch "$STOP"; exit 1; }

[ -e "$STOP" ] && { status "stopped: $STOP present (a night failed; the owner reads $LOG and removes it)"; exit 0; }
if [ -z "${NIGHT_ANYTIME:-}" ]; then
  h=$((10#${COLD_HOUR:-$(date +%H)})); { [ $h -ge 23 ] || [ $h -lt 6 ]; } || { say "not in the night window (${h}h), nothing done"; exit 0; }
fi
[ -n "${SKIP_MOUNT_CHECK:-}" ] || /sbin/mount | grep -q " on $COLD " || fail "cold volume not mounted at $COLD"
free_gb=$(( $(df -k . | tail -1 | awk '{print $4}') / 1048576 )); [ "$free_gb" -ge "$MINFREE" ] || fail "host free disk ${free_gb} GB under ${MINFREE} GB"
pgrep -f 'scripts/nightly.sh|skylink-sim run' >/dev/null && { status "waiting: the nightly simulation is running, no export tonight"; exit 0; }

todo_raw=""; todo_fc=""; waiting_locked=""
for s in $(ls "$RUNS"/*/summary.json 2>/dev/null | sort); do
  r=$(basename "$(dirname "$s")")
  case "$r" in locked*) [ "${COLD_ALLOW_LOCKED:-0}" = 1 ] || { [ -f "$COLD/skylink/$r/manifest.json" ] || waiting_locked="$waiting_locked $r"; continue; };; esac
  [ -f "$COLD/skylink/$r/manifest.json" ] || { [ -z "$todo_raw" ] && todo_raw=$r; }
  [ -d "$COLD/skylink-forecasts/$r" ] || { [ -z "$todo_fc" ] && todo_fc=$r; }
done
flags=""; case "${todo_raw:-$todo_fc}" in locked*) flags="--allow-locked";; esac
if [ -n "$todo_raw" ]; then run=$todo_raw; mode=raw; cmd=("$CE" "$run"); case "$run" in locked*) cmd+=(--allow-locked);; esac
elif [ -n "$todo_fc" ]; then run=$todo_fc; mode=forecasts; cmd=("$CE" --forecasts "$run"); case "$run" in locked*) cmd+=(--allow-locked);; esac
else run=""; mode=none; fi
[ -n "$waiting_locked" ] && say "locked runs waiting for the owner (COLD_ALLOW_LOCKED=1 after the verdict):$waiting_locked"
if [ "$mode" = none ]; then status "ok: every finished run is on Cold${waiting_locked:+; waiting (locked):$waiting_locked}"; else
  if [ $DRY = 1 ]; then status "dry run: would export $mode of $run${waiting_locked:+; waiting (locked):$waiting_locked}"; exit 0; fi
  say "exporting $mode of $run"
  "${cmd[@]}" >> "$LOG" 2>&1 || fail "export $mode of $run did not complete"
  if [ -n "${COLD_COPY2:-}" ]; then
    d=skylink; [ $mode = forecasts ] && d=skylink-forecasts
    mkdir -p "$COLD_COPY2/$d" && rsync -a --checksum "$COLD/$d/$run" "$COLD_COPY2/$d/" >> "$LOG" 2>&1 || fail "second copy of $run to $COLD_COPY2 failed"
    case $mode in raw) v=(env COLD_ROOT="$COLD_COPY2" scripts/cold-export.sh --verify "$run");; forecasts) v=(env COLD_ROOT="$COLD_COPY2" scripts/cold-export.sh --verify-forecasts "$run");; esac
    "${v[@]}" >> "$LOG" 2>&1 || fail "the second copy of $run does not verify"
    copy2="; second copy ok"
  else copy2="; NO SECOND COPY TARGET set (COLD_COPY2): one copy only"; fi
  status "ok: exported $mode of $run and verified${copy2}${waiting_locked:+; waiting (locked):$waiting_locked}"
fi
if [ "$(date +%u)" = 7 ] && [ -z "${SKIP_WEEKLY:-}" ]; then
  say "weekly: offline verify of every export on Cold"
  for d in "$COLD"/skylink/*/; do r=$(basename "$d"); [ -f "$d/manifest.json" ] && { scripts/cold-export.sh --verify "$r" >> "$LOG" 2>&1 || fail "weekly verify: $r does not verify"; }; done
fi
exit 0
