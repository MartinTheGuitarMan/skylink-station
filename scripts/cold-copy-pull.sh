#!/bin/bash
# Second copy of the cold exports, pulled by the Air from the night host's Cold volume (owner, 2026-11-28: "the Air is the second copy").
# Read-only on the night host. Copies each export that is complete there (manifest present) and not yet verified here, then runs the
# SHA-256 check of every file in the copy against the export's own SHA256SUMS (the Air has no run summaries, so the count check
# stays on the night host, where cold-export.sh verified the original). Nothing is deleted on either side.
#   scripts/cold-copy-pull.sh            (default destination ~/Archive/skylink-cold-copy; COPY2_ROOT overrides)
set -u
cd "$(dirname "$0")/.."
export PATH=$PATH:/opt/homebrew/bin
HOST="${NIGHT_HOST_SSH:-mini}"; SRC="${COLD_SRC:-/Volumes/Cold}"; DST="${COPY2_ROOT:-$HOME/Archive/skylink-cold-copy}"
mkdir -p "$DST/skylink" "$DST/skylink-forecasts"
ok=0; bad=0
for r in $(ssh "$HOST" "cd $SRC/skylink && ls -d */ 2>/dev/null | tr -d /"); do
  ssh "$HOST" "[ -f $SRC/skylink/$r/manifest.json ]" || continue
  rsync -a --checksum "$HOST:$SRC/skylink/$r" "$DST/skylink/" && (cd "$DST/skylink/$r" && shasum -a 256 -c SHA256SUMS >/dev/null 2>&1) && { ok=$((ok+1)); echo "raw $r: copy verified"; } || { bad=$((bad+1)); echo "raw $r: FAILED"; }
done
for r in $(ssh "$HOST" "cd $SRC/skylink-forecasts && ls -d */ 2>/dev/null | tr -d /"); do
  rsync -a --checksum "$HOST:$SRC/skylink-forecasts/$r" "$DST/skylink-forecasts/" && (cd "$DST/skylink-forecasts/$r" && shasum -a 256 -c SHA256SUMS >/dev/null 2>&1) && { ok=$((ok+1)); echo "forecasts $r: copy verified"; } || { bad=$((bad+1)); echo "forecasts $r: FAILED"; }
done
echo "second copy: $ok verified, $bad failed, in $DST"; [ $bad = 0 ]
