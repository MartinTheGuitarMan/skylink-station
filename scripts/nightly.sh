#!/bin/bash
# Nightly runner. Works through config/queue.txt inside the 23:00-06:00 Europe/Stockholm window,
# niced, resumable: every run resumes from its checkpoint and stops cleanly at the window end.
#
# queue.txt lines: <run-id> <scenario.toml> <seed> <days> <speed> [edge-config]   (# comments ok)
# Installed on the night host as the system daemon se.skylink.nightly (ops/README.md).
# Stops early when free disk drops below MIN_FREE_GB (default 3) or the colima VM disk that holds InfluxDB below MIN_VM_FREE_GB (6). A simulation does not start under
# MIN_SIM_FREE_GB (100) on the host or when the VM disk cannot be read, and stops itself under MIN_RUN_FREE_GB (10). Writes runs/last-night.txt: one line per
# item (ok / stopped / cut / failed), read by the daytime loop (docs/daily-loop.md).
# Night fallback: when the queues above gave nothing to do (no new work since the last pass), it runs
# config/default-queue.txt (dev seeds only), runs whatever code the night host has, and appends the commit it ran
# to runs/night-log.tsv (docs/night-fallback.md). The daily pass reads that log with scripts/missed_passes.py.
# The Docker VM is off by day (docs/vm-on-demand.md): this script starts it (scripts/vm.sh up/stack, bounded waits) and stops it
# on exit, whatever the exit, unless a lease or a job it started still needs it. VM_STOP_AFTER_NIGHT=0 in .env keeps the old
# always-on behaviour (the VM is then also left running).
set -u
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
export INFLUX_URL=http://localhost:8086
END="${WINDOW_END:-06:00}"
MIN_FREE_GB="${MIN_FREE_GB:-3}"
MIN_VM_FREE_GB="${MIN_VM_FREE_GB:-6}"   # InfluxDB lives on the colima VM disk (100 GB since 2026-10-24); it filled up on 2026-10-19 and voided dev-s2-drift
MIN_SIM_FREE_GB="${MIN_SIM_FREE_GB:-100}"   # the host lost 89 GB during a 7-day run on 2026-10-29/30, and ran out in 37 min on 2026-10-30/31, which broke the VM's disk
MIN_RUN_FREE_GB="${MIN_RUN_FREE_GB:-10}"    # a running simulation stops at a block boundary under this; the VM must never see a full host disk
SUMMARY=runs/last-night.txt
ran=0
ran_main=0   # set when a queued simulation, collect, agent eval or bench ran (the escalation inbox does not count)
mode=idle
started=0
vm_touched=0
VM_STOP_AFTER_NIGHT="${VM_STOP_AFTER_NIGHT:-1}"

free_gb() { df -g . | awk 'NR==2 {print $4}'; }
vm_free_gb() { docker exec skylink-influxdb-1 df -Pk /var/lib/influxdb2 2>/dev/null | awk 'NR==2 {print int($4/1048576)}'; }
note() { echo "$*" >> "$SUMMARY"; }
# prints why simulations (the only InfluxDB writers) must not start, or nothing
vm_reason() {
  [ "$(free_gb)" -lt "$MIN_SIM_FREE_GB" ] && { echo "disk low for a simulation ($(free_gb) GB free, need $MIN_SIM_FREE_GB)"; return; }
  local vm; vm=$(vm_free_gb)
  [ -n "$vm" ] || { echo "VM disk unreadable (InfluxDB volume did not answer)"; return; }
  [ "$vm" -lt "$MIN_VM_FREE_GB" ] && echo "VM disk low (InfluxDB volume: $vm GB free, need $MIN_VM_FREE_GB)"
}
# prints why the night must stop (window over, disk low), or nothing
stop_reason() {
  local now; now=$(TZ=Europe/Stockholm date +%H%M)
  if [ "$now" -ge "${END/:/}" ] && [ "$now" -lt 2300 ]; then echo "window over"; return; fi
  [ "$(free_gb)" -lt "$MIN_FREE_GB" ] && echo "disk low ($(free_gb) GB free, need $MIN_FREE_GB)"
}

hour=$(TZ=Europe/Stockholm date +%H)
if [ "${FORCE:-0}" != 1 ] && [ "$hour" -ge 6 ] && [ "$hour" -lt 23 ]; then
  echo "outside the night window (23:00-06:00 Europe/Stockholm); FORCE=1 overrides" >&2; exit 0
fi
export PATH=$PATH:/opt/homebrew/bin:/usr/local/bin
echo "night $(TZ=Europe/Stockholm date '+%F %H:%M'), $(free_gb) GB free" > "$SUMMARY"
# fingerprint of the queues the daily pass fills; unchanged since the last night = no pass queued anything
fingerprint() { cat config/queue.txt config/agent-queue.txt config/proposal-queue.txt config/verdict-queue.txt 2>/dev/null | shasum | cut -c1-12; }
commit=$(git rev-parse --short HEAD 2>/dev/null || echo unknown); git diff --quiet HEAD 2>/dev/null || commit="$commit+dirty"
night=$(TZ=Europe/Stockholm date +%F); fp=$(fingerprint); prev_fp=$(tail -1 runs/night-log.tsv 2>/dev/null | cut -f6)
queue_changed=yes; [ "$fp" = "$prev_fp" ] && queue_changed=no
# the sizes the daytime disk watch needs; read at night's end because the VM is off by day (night-sync.sh status shows this line)
vm_sizes_note() {
  local data vm
  data=$(docker exec skylink-influxdb-1 du -sh /var/lib/influxdb2/engine/data 2>/dev/null | awk '{print $1}')
  vm=$(docker exec skylink-influxdb-1 df -Pk /var/lib/influxdb2 2>/dev/null | awk 'NR==2 {print int($4/1048576) " GB free of " int($2/1048576)}')
  [ -n "$data$vm" ] && note "vm disk at end: influx data ${data:-?}; VM disk ${vm:-?}"
}
vm_finish() {  # stop the VM after anything this script did to it; never under a running job (vm.sh checks)
  [ "$vm_touched" = 1 ] && [ "$VM_STOP_AFTER_NIGHT" = 1 ] || return 0
  vm_sizes_note
  note "vm: $(scripts/vm.sh down 2>&1 | tail -1 | sed 's/^vm: //')"
}
on_exit() {
  trap - EXIT
  vm_finish
  note "end $(TZ=Europe/Stockholm date +%H:%M), $(free_gb) GB free"; [ $ran = 0 ] && note "nothing ran"
  [ $started = 1 ] && printf "%s\t%s\t%s\t%s\t%s\t%s\n" "$night" "$commit" "$queue_changed" "$mode" "" "$fp" >> runs/night-log.tsv
}
trap on_exit EXIT   # also runs when bash is ended by TERM/INT/HUP; a sim still running then keeps the VM up (vm.sh down checks)

why=$(stop_reason); [ -n "$why" ] && { note "not started: $why"; echo "$why" >&2; exit 0; }
vm_touched=1; started=1; note "code: $commit"   # started=1 before the VM comes up: a failed cold start is a logged night, not a missing one
scripts/vm.sh up 2>> "$SUMMARY" || { note "failed: docker VM did not start (cold start, see runs/colima.log)"; echo "docker VM did not start" >&2; exit 1; }
scripts/vm.sh stack 2>> "$SUMMARY" || { note "failed: docker stack not available (InfluxDB not healthy)"; echo "docker stack not available" >&2; exit 1; }

# ---- escalation inbox (C5e inbox run, docs/escalation.md): seconds of work, before anything long --------
# Applies answers sent back by the daily pass, scores applied nights, asks the next night in config/escalation-queue.txt.
if [ -f config/escalation-queue.txt ]; then
  if out=$(nice uv run --extra agent python scripts/escalate.py night 2>&1); then ran=1; note "escalation: $(echo "$out" | tr '\n' ';' | cut -c1-200)"
  else note "escalation: failed ($(echo "$out" | tail -1 | cut -c1-120))"; fi
fi

sim_queue() {  # $1 = queue file
  while read -r run scen seed days speed edge; do
    case "$run" in ""|\#*) continue;; esac
    if [ -f "runs/$run/summary.json" ] && grep -q '"finished": true' "runs/$run/summary.json"; then continue; fi
    why=$(stop_reason); [ -n "$why" ] && { echo "$why"; note "stop: $why"; break; }
    why=$(vm_reason); [ -n "$why" ] && { echo "$why"; note "sim queue skipped: $why"; break; }
    echo "$(date '+%F %T') run $run (seed $seed, $days d, ${speed}x)"; ran=1; ran_main=1
    resume=""; [ -f "runs/$run/checkpoint.json" ] && resume="--resume"
    nice -n 15 uv run skylink-sim run --config "$scen" --run-id "$run" --seed "$seed" --days "$days" \
        --speed "$speed" --until "$END" --min-free-gb "$MIN_RUN_FREE_GB" $resume
    curl -s -XPOST localhost:8000/flush >/dev/null
    if grep -qs '"finished": true' "runs/$run/summary.json"; then note "sim $run: ok"; else note "sim $run: stopped (resumes next night)"; fi
  done < "$1"
}
sim_queue config/queue.txt

# ---- verdict collect (scripts/verdict.py), minutes a run, after the simulations so tonight's finished runs are included ------
# config/verdict-queue.txt lines: <label>|<run,run,...>|<c2-run or empty>   collects only finished runs; done when all files exist
if [ -f config/verdict-queue.txt ]; then
  while IFS='|' read -r label vruns c2run; do
    case "$label" in ""|\#*) continue;; esac
    todo=""; for r in ${vruns//,/ }; do
      [ -f "runs/verdict/$label/$r.json" ] && continue
      grep -qs '"finished": true' "runs/$r/summary.json" && todo="$todo,$r"
    done
    todo=${todo#,}; c2arg=""
    [ -n "$c2run" ] && [ ! -f "runs/verdict/$label/resource.json" ] && grep -qs '"finished": true' "runs/$c2run/summary.json" && c2arg="--c2-run $c2run"
    [ -z "$todo" ] && [ -z "$c2arg" ] && continue
    if [ -z "$todo" ]; then   # --runs is required; re-collecting one finished run is cheap. None finished: wait, a collect would crash on it
      for r in ${vruns//,/ }; do grep -qs '"finished": true' "runs/$r/summary.json" && { todo=$r; break; }; done
      [ -z "$todo" ] && continue
    fi
    why=$(stop_reason); [ -n "$why" ] && { note "stop: $why"; break; }
    ran=1; ran_main=1
    if nice uv run python scripts/verdict.py collect --label "$label" --runs "$todo" $c2arg > "runs/verdict-$label.log" 2>&1
    then note "verdict collect $label: ok ($todo${c2arg:+, c2 $c2run})"
    else note "verdict collect $label: failed (see runs/verdict-$label.log)"; fi
  done < config/verdict-queue.txt
fi

# ---- agent evaluations (local models through mcp-minions), after the simulation queue --------------
# config/agent-queue.txt lines: <id>|<per-class cases>|<name=model-spec,...>[|<flags>]   (ollama:<model> for Ollama)
# flags: space-separated, from locked | fewshot=<n> | menus. `locked` = final C5a reading on cases-locked.json (seeds 101-105),
# few-shot examples from the dev cases only. An unknown flag skips the line.
if [ -f config/agent-queue.txt ] && command -v ollama >/dev/null; then
  curl -s -m 2 localhost:11434/api/version >/dev/null || { (nohup nice ollama serve >> runs/ollama.log 2>&1 &); sleep 8; }
  while IFS='|' read -r id per models flags; do
    case "$id" in ""|\#*) continue;; esac
    [ -f "runs/agent/$id/report.md" ] && continue
    locked=""; fewshot=0; xargs_=""; badflag=""
    for f in $flags; do
      case "$f" in
        locked) locked=1;;
        menus) xargs_="$xargs_ --menus";;
        fewshot=[0-9]|fewshot=[0-9][0-9]) fewshot=${f#fewshot=};;
        *) badflag=$f;;
      esac
    done
    [ -n "$badflag" ] && { note "agent eval $id: unknown flag '$badflag', skipped"; continue; }
    [ "$fewshot" -gt 0 ] && xargs_="$xargs_ --fewshot $fewshot"
    why=$(stop_reason); [ -n "$why" ] && { echo "$why (agent)"; note "stop: $why"; break; }
    echo "$(date '+%F %T') agent eval $id ($models, $per per class)"; ran=1; ran_main=1
    if [ -n "$locked" ]; then
      [ -f runs/agent/cases-locked.json ] || nice uv run --extra agent python scripts/agent_eval.py build --locked-final --seeds 101,102,103,104,105 --days 7
      [ "$fewshot" -gt 0 ] && { [ -f runs/agent/cases.json ] || nice uv run --extra agent python scripts/agent_eval.py build --seeds 1,2,3 --days 7; }
      xargs_="$xargs_ --locked-final"
    else
      [ -f runs/agent/cases.json ] || nice uv run --extra agent python scripts/agent_eval.py build --seeds 1,2,3 --days 7
    fi
    # shellcheck disable=SC2086
    nice uv run --extra agent python scripts/agent_eval.py run --models "$models" --per-class "$per" --id "$id" --timeout 300 --until "$END" $xargs_
    if [ -f "runs/agent/$id/report.md" ]; then note "agent eval $id: ok"; else note "agent eval $id: stopped (resumes next night)"; fi
  done < config/agent-queue.txt
fi

# ---- job P closed-loop bench, live models (C5b/C5c on dev seeds), after the agent evaluations --------
# config/proposal-queue.txt lines: <id>|<seed>|<days>|<streams>|<name=model-spec,...>   (ollama:<model> for Ollama)
if [ -f config/proposal-queue.txt ] && command -v ollama >/dev/null; then
  curl -s -m 2 localhost:11434/api/version >/dev/null || { (nohup nice ollama serve >> runs/ollama.log 2>&1 &); sleep 8; }
  while IFS="|" read -r id seed days streams models; do
    case "$id" in ""|\#*) continue;; esac
    [ -f "runs/agent/proposals-$id/result.json" ] && continue
    why=$(stop_reason); [ -n "$why" ] && { echo "$why (proposals)"; note "stop: $why"; break; }
    # the bench is offline and takes hours: no reason to keep InfluxDB compacting on the VM disk beside it (a full host disk broke that disk on 2026-10-30)
    [ "$vm_touched" = 1 ] && { vm_finish; vm_touched=0; }
    echo "$(date "+%F %T") proposal bench $id (seed $seed, $days d, $streams, $models)"; ran=1; ran_main=1
    lockedflag=""; [ "$seed" -ge 101 ] && [ "$seed" -le 105 ] && lockedflag="--locked-final"   # final C5b reading, road step 5
    nice uv run --extra agent python scripts/agent_proposals.py $lockedflag --seed "$seed" --days "$days" --streams "$streams" \
        --models "$models" --out "runs/agent/proposals-$id" --until "$END" > "runs/agent/proposals-$id.txt" 2>&1
    case $? in
      0) note "proposals $id: ok";;
      3) note "proposals $id: cut at $END (no checkpoint: starts over next night; shorten days or drop a model)";;
      *) note "proposals $id: failed (see runs/agent/proposals-$id.txt)";;
    esac
  done < config/proposal-queue.txt
fi

# ---- night fallback (docs/night-fallback.md) ---------------------------------------------------------
# Nothing queued ran: the daily pass did not add work (day host off or app closed). Run config/default-queue.txt instead
# (dev seeds only: a locked seed in that file is refused). The code is whatever the night host has; $commit is in the log.
mode=queued; [ $ran_main = 0 ] && mode=idle
if [ $ran_main = 0 ] && [ -f config/default-queue.txt ]; then
  note "fallback: no queued work ran (queue changed since last night: $queue_changed); default queue on code $commit"
  safe=$(mktemp); grep -v '^[[:space:]]*#' config/default-queue.txt | awk 'NF && ($3 >= 101 && $3 <= 105) {print "refused locked seed: " $1 > "/dev/stderr"; next} NF' > "$safe"
  sim_queue "$safe"; rm -f "$safe"
  [ $ran_main = 1 ] && mode=fallback
  [ $mode = idle ] && note "fallback: default queue exhausted or blocked"
fi
exit 0
