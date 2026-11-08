# Disk growth and retention: what fills the night host, and a proposal

Status: **proposal only** (2026-11-08). Nothing on the night host was changed, deleted, restarted or downsampled. Every number
below was read from the stopped stack's files, from the repo, or from `runs/` on the night host. Decisions are the owner's.

TLDR: 73 GB of the night host's Docker disk is InfluxDB, and 62 GB of that is the `forecasts` bucket (`raw` is only 6.2 GB), because
every 7-day run writes about 9 GB of scoring rows and nothing ever removes them; exporting the dev runs to cold storage and then
dropping them frees about 60 GB, and the 100 GB "disk low" gate fires because of how that data is rewritten, not because of the
raw sensor data.

## 0. The plan in one page: a bounded steady state

Goal (owner, 2026-11-08): InfluxDB stops growing without bound, and an alert fires before "disk low" idles a night.

**The rule.** InfluxDB holds only (a) the run in progress, (b) finished runs that are not yet scored, exported and verified, (c) the
newest 2 finished dev runs, (d) one reference run (`dev-s3`), (e) all `truth_event` points, and (f) every locked run until its
verdict is written (owner's rule; locked drops stay his decision). Everything else is exported to Cold, verified, and dropped.

**Steady-state size** (InfluxDB data, at 9.7 GB a run):
- dev phase: 7.3 (reference) + 2 x 9.7 (newest) + 9.7 (running) = **about 36 GB at night's end, about 27 GB after the morning drop**.
  Today it is 69 GB, so this is a step down of about 35 to 40 GB, then flat.
- locked phase: 6 locked runs x 9.7 = 58 GB held until the verdict, plus the reference 7.3 = **about 66 GB peak**, flat after that
  (a seventh run is not queued until one is released). This fits the 99 GB VM disk with about 30 GB free.

**Nightly step** (new `scripts/retain.sh`, called at the end of `nightly.sh` and once by the daily pass; nothing runs without the
owner's go to enable it): for each finished dev run beyond the keep-2 window, in order: `verdict.py collect` has run (or the run
is a C7 replicate), `cold-export.sh` (raw, exists) and `cold-export.sh --forecasts` (does not exist yet), `--verify`, then the
drop. It refuses a locked run, a void run, a run with no verified export, and anything when Cold is not mounted. It prints one line
per run. The raw-only path that exists today frees **7 % of a run** (0.72 of 9.7 GB), so it cannot bound growth alone: the forecasts
exporter (section 6, step 1) is the piece that makes the steady state possible.

**Early warning** (written to `runs/last-night.txt` as `ALERT:` lines, which the daily pass already reads and must put first under
`Behöver dig:`; the nightly step also sends one macOS notification on the night host):

| level | condition (checked at 22:30 by a small job, and at night's end) | action |
|---|---|---|
| yellow | InfluxDB data over 45 GB, or VM disk under 40 GB free, or host free under 60 GB | the retain step runs now; say it in the report |
| red | InfluxDB data over 65 GB (dev phase), or VM disk under 25 GB free, or host free under 40 GB | no new run is queued; owner is told the same day |
| stop | VM disk under 25 GB free at the start of a run (today the guard is 6 GB, which a 9.7 GB run can cross) | the run is skipped, as `MIN_VM_FREE_GB` does now |

The 22:30 check matters because the 100 GB host gate (`MIN_SIM_FREE_GB`) is read at 23:00 with no time to react; snapshots expire
on their own clock (section 5).

**Smallest first step he can approve today (no new code).** Drop the forecasts and raw points of the two C7 replicates `dev-s3-r` and
`dev-s3-r2`: 17.8 + 1.5 = **about 19 GB** in InfluxDB. Nothing is lost that the simulator cannot recreate: same seed and code gave
the same chain hash three times (`436a2afc...`), their `summary.json` is kept, and `dev-s3` stays as the reference. It needs an owner
exception to the "export first" rule for these two, because `drop-raw.sh` refuses runs with no export. In the same sitting, run the
existing `drop-raw.sh` for the six runs that already have a verified export (`dev-s1 dev-s2 dev-s1-drift dev-s1-r dev-s2-r
dev-s3`): 4.3 GB. Together about 23 GB, taking the VM disk from 22 to about 45 GB free, enough for two runs plus the 25 GB stop
level. Before it, the read-only snapshot test below starts, so the host effect can be read the next day. Honest limit: this reduces
the VM disk use, not the host's, until trim and snapshot expiry have happened (next section).

### Does dropping inside Influx give the host disk back? (backlog item 3, read-only test)

The leading explanation (JOURNAL, backlog 3) is that Time Machine local snapshots hold the rewritten blocks of the VM's sparse
data disk (`~/.colima/_lima/_disks/colima/datadisk`, 73 GB real, 100 GB apparent). If true, deleting data inside InfluxDB does not
raise the host's free space until (1) the VM releases the blocks (`fstrim`) and (2) the snapshots that still reference them expire
(about 24 h, hourly snapshots; 13 exist now). Measurements so far: 12 to 13 hourly snapshots since 2026-11-07 23:48; the host fell
from 113 GB to 12 GB free across the 11-07 run while InfluxDB grew 8 GB; it recovered 60 GB by itself over 11-05 to 11-06.

Test, read-only, nothing changed: sample every 30 min for 24 h (a `launchd` job or a loop in a terminal on the Mini, output to a file):

```bash
date '+%F %T'; df -k /System/Volumes/Data | tail -1
du -sk ~/.colima/_lima/_disks/colima/datadisk        # real blocks of the VM disk
tmutil listlocalsnapshots / | wc -l                  # number of local snapshots
diskutil apfs listSnapshots /System/Volumes/Data     # names and sequence numbers, to see when the oldest one goes
```

Reading: if host free jumps up in steps at the moments the oldest snapshot disappears while `datadisk` stays at 73 GB, the
explanation holds. Then, in order of preference (each is outside this repo, so proposed, not run):

1. After a drop, wait 24 h, then `colima ssh -- sudo fstrim -v /var/lib/docker` and read `du -sk datadisk` again.
2. `tmutil thinlocalsnapshots / 80000000000 4` (root; deletes local snapshots until 80 GB are free; the real backups on TM-Mini are
   untouched), run by `nightly.sh` before the 100 GB check when free space is lower. Irreversible for those snapshots only.
3. `sudo tmutil addexclusion -p ~/.colima` (reversible with `removeexclusion`; `tmutil isexcluded` says it is included today).
   Snapshots are per volume, so this may not stop them from holding the blocks; the sampling above tells in one night.
4. Move the Colima disks to a volume that Time Machine does not snapshot (an external SSD; the USB drives here are slower and the
   VM broke once on an I/O error), last, after a test.

**How to verify the host's free space really rose:** `df -k /System/Volumes/Data` before the drop, 5 h later (after the full
compaction), after `fstrim`, and 24 h later (after snapshot expiry). The number that matters is the last one, and it should
stay up through the next run's night.

### Restore: needed for what, and how

- Dev runs can be recreated from their seed (C7 holds: same hash three times) at 3 h 40 min and 9.7 GB a run, with the **current**
  model set. Not recreatable: `dev-s1` and `dev-s2` forecasts (older code, fewer models), any locked run, and the void partial.
  So a restore matters for those, and for nothing else.
- Built (this branch): `src/skylink/coldrestore.py`, `scripts/cold-restore.sh <run> <bucket>`. It verifies the export offline,
  refuses an unmounted volume or a bucket that already holds the run, writes line protocol with exact floats, then compares
  per-(stream, field) count, sum, min and max with the Parquet. No default bucket; nothing is deleted on a mismatch. 10 tests with an
  in-memory target (round trip, corrupt file, existing run, missing volume, count mismatch, value mismatch); 149 tests pass.
  Raw sensor data only: the forecasts restore is part of the forecasts exporter (step 1).
- Cost: a restore writes the run's points again (87.6 million for a raw run, 0.72 GB in InfluxDB, written in 5 000-line batches),
  so about 1 GB of VM disk per 1 GB of TSM; expect minutes to tens of minutes, to be measured in the live test.
- **Precondition for approving any drop of non-recreatable data:** one live round trip has passed. Live test, small, Martin to approve
  (it writes to the live InfluxDB, a scratch bucket of a few MB, nothing else):

```bash
# on the night host, in the repo, VM up; mini-smoke-1 is 3.1 MB on Cold with a verified export
docker exec skylink-influxdb-1 influx bucket create --name restore-test --retention 0 --org "$INFLUX_ORG" --token "$INFLUX_TOKEN"
scripts/cold-restore.sh mini-smoke-1 restore-test     # prints "restore ok" only if counts, sums, min and max match the export
scripts/cold-export.sh --verify mini-smoke-1          # the export itself is unchanged
docker exec skylink-influxdb-1 influx bucket delete --name restore-test --org "$INFLUX_ORG" --token "$INFLUX_TOKEN"
```

  Then, for a size and time reading, repeat with a full run (`dev-s1`, 0.72 GB) when the VM disk has 5 GB free to spare.

### The existing cold-export has already run live

The journal (iteration 22) calls it untested live. `runs/cold-export.log` on the night host and the Cold volume show otherwise: after
a first failed attempt (`mount: command not found`, fixed in the script's PATH), 11 runs are exported and verified on
`/Volumes/Cold/skylink` (`dev-s1`, `dev-s2`, `dev-s1-drift`, `dev-s1-r`, `dev-s2-r`, `dev-s3`, `dev-c2-1x`, three base smokes,
`mini-smoke-1`), each 87.5 million points in about 15 minutes and 551 to 564 MB. Not exported: `dev-s2-drift` (void), `dev-s3-r`,
`dev-s3-r2`, `locked-101` (void). A "data lake" step is needed only for the gap that the design leaves: **query access** to old
Parquet (nothing reads it; a `duckdb`/`pyarrow` one-liner over `/Volumes/Cold/skylink/<run>/*.parquet` would do) and the missing
forecasts export. Neither is built or proposed beyond that.

## 1. What is in the volume

Docker volume `skylink_influx-data`: InfluxDB **2.7.12** (image `influxdb:2.7`), 69 GB of engine files (73 GB on the VM disk,
99 GB disk, 22 GB free). Sizes below are TSM block bytes read from the file indexes (`influxd inspect dump-tsm --index`, a throwaway
container with the volume mounted read-only; the stack was not started). No tombstones exist, so these are live bytes.
Point counts were not measured: that needs a running InfluxDB, which was out of scope.

| bucket | on disk | what | retention |
|---|---|---|---|
| `forecasts` | **62 GiB (66.2 GB of blocks)** | measurements `error` (52.8 GB), `forecast` (13.4 GB), `drift` (about 0) | 0 (forever) |
| `raw` | 6.2 GiB | `sensor` 6.6 GB, `truth_event` 2 MB, `skylink` 0 | 0 |
| `metrics` | 14 MB | `resource`, `base_arrival`, `decision` | 0 |
| `agent` | 4 KB | empty (not written yet) | 0 |
| `_monitoring`, `_tasks` | about 0 | system buckets (7 d, 3 d) | default |

The earlier assumption that the 73 GB is raw sensor data is wrong: raw is 9 % of it.

**What is in `forecasts`.** Per scored forecast the edge writes `forecast yhat=...` and `error err, abs_err, pers_abs_err, y`
(`src/skylink/edge/engine.py`, `_on_step`). Bytes by field (all 15 runs together):

| field | GB | note |
|---|---|---|
| `error.err` | 13.9 | `yhat - y` |
| `forecast.yhat` | 13.4 | the forecast itself |
| `error.y` | 12.8 | the truth, repeated for every model, horizon and arm |
| `error.abs_err` | 13.4 | `abs(err)` |
| `error.pers_abs_err` | 12.7 | persistence error, the same for every model of a (arm, stream, horizon, time) |

By arm: `river` 43.9 GB, the three base arms (`base-arrival`, `base-ignore`, `base-sorted`) 22.3 GB together. By stream: vibration
15.7, wind 14.8, temp 13.6, solar 12.2, pressure 9.9 GB. By horizon: 5 s and 30 s are the heaviest (about 10.7 GB each).

**Cardinality** (`influxd inspect report-tsm`, shard 2 and shard 5): about 88 000 and 60 000 series-field pairs, 78 % `error`, 19 %
`forecast`, 1 % `drift`. Tags: arm 4, horizon 10, kind 6, model 16, phase 3, rt 2, run 15 (9 in the second shard), stream 5. That is
roughly 1 150 to 1 300 series per run (times 4 fields for `error`). The raw bucket has 1 467 and 1 174. This is **not** a
cardinality problem: the `_series` index is 4 MB. The size is points, not series.

**Per run, in InfluxDB** (blocks, GB; `forecasts` = `error` + `forecast`):

| run | forecasts | raw sensor | scored copy kept in git/`runs/` | cold export (raw only) |
|---|---|---|---|---|
| dev-s1 | 3.5 | 0.72 | no collect JSON | yes |
| dev-s2 | 3.5 | 0.72 | no collect JSON | yes |
| dev-s1-drift | 8.7 | 0.72 | `verdict/dev-dry` | yes |
| dev-s2-drift (void, C8 hole) | 6.1 | 0.60 | `verdict/dev-dry` | no |
| dev-s3 | 6.6 | 0.74 | `verdict/dev-dry` | yes |
| dev-s1-r | 9.1 | 0.72 | `verdict/dev-r` | yes |
| dev-s2-r | 9.2 | 0.72 | `verdict/dev-r` | yes |
| dev-s3-r | 8.9 | 0.74 | none (C7 replicate, hash equal) | no |
| dev-s3-r2 | 8.9 | 0.73 | none (C7 replicate, hash equal) | no |
| locked-101 (void, partial) | 1.6 | 0.13 | none | no |
| dev-c2-1x, smoke runs | 0.2 | 0.03 | C2 resource data | yes |
| **total** | **66.2** | **6.6** | | |

(Runs with the older code have fewer models, which is why dev-s1 and dev-s2 are smaller. They cannot be regenerated with the
current code: same seed, different model set.)

## 2. Growth

- Per 7-day run at 60x (about 3 h 40 min): **about 9.7 GB** in InfluxDB, of which 9.0 GB is `forecasts` and 0.72 GB is raw sensor
  points (87.6 million points, exact counts in each `runs/<id>/summary.json`). It grows by run, not by clock.
- Logged InfluxDB data size (`vm disk at end` lines, JOURNAL.md): 30 GB (10-25), 40 (10-29), 49 (10-30), 51 (11-01), 60 (11-05),
  69 (11-08). That is **2.8 GB a day** on average over 14 days, and one 9 to 10 GB step per night that a run completed.
- Right now there is no queued work and the fallback list (`config/default-queue.txt`) is used up, so growth is 0 until the owner
  queues something. At one run a night the rate is 9.7 GB a night.
- VM disk: 22 GB free of 99. At 9.7 GB a night that is **about 2 nights**. At the 14-day average (2.8 GB a day) it is about 7 to 8 days
  (around 2026-11-16). The VM guard (`MIN_VM_FREE_GB`, 6) is checked only when a simulation starts: starting a run with 11 GB free
  can end near 1 GB, which is how the VM disk filled on 2026-10-19.
- The locked road (step 5 in `docs/daily-loop.md`: locked-101r, 102 to 105, 101b) is six more 7-day runs, **about 58 GB**. It does
  not fit in 22 GB, so something has to go before the first locked run.
- Mini host: `/System/Volumes/Data` is 413 GB of 460 GB used, 21 GB free. The VM data disk file is 73 GB of real blocks (sparse,
  100 GB apparent), Ollama models 30 GB.

## 3. Is there a retention policy? Is anything redundant?

Retention in the stack:
- All four user buckets have retention 0, on purpose (`influx/init/buckets.sh`): event time starts at 2026-01-01, so an age-based
  policy would delete live data. A bucket-level or time-based policy is therefore not an option here.
- The repo creates no Flux task or downsampling job (`docker-compose.yml`, `influx/init/`). I could not list tasks in the live
  database without starting it.
- Retention is by run, by hand (`docs/daily-loop.md`, "Raw data retention"): `cold-export.sh` then `drop-raw.sh`. That covers
  `raw`/`sensor` **only**. `cold-export.sh` exports only `sensor`, and `drop-raw.sh` deletes only
  `_measurement="sensor"` ("keeps ... all forecasts"). The 62 GB bucket has no export and no drop path, and the written rule
  "forecasts stay until the final report" is why it only grows.
- Several runs share the same two weekly shards: every run uses the same simulated week (2026-01-01 to 07), so 15 runs sit in two
  shard groups (38 GiB and 25 GiB). Any compaction of those shards rewrites old runs too.

Redundancy:
- `error.y`: the truth, stored once per (arm, model, horizon) instead of once per (stream, time). 12.8 GB.
- `error.err` and `forecast.yhat` and `error.abs_err`: `yhat` is stored, and also `err = yhat - y`, and `abs_err = abs(err)`. Any two of
  `yhat`, `y`, `err` give the third. 27 GB of the three are derivable.
- `error.pers_abs_err` is `abs(y(t-h) - y(t))`, the same for all 10 to 16 models of a series. 12.7 GB.
- Nothing in the scoring code reads `err`, `y` or `forecast.yhat`. `src/skylink/analysis.py` reads only `abs_err` and `pers_abs_err`
  (hourly sums and counts per stream/arm/model/horizon/phase/rt, and 60 s sums for C3). Only the Grafana panels
  (`scripts/gen_dashboard.py`) read `forecast.yhat`. So **40 GB of the 66 GB (`err`, `y`, `yhat`) are not read by any criterion**.
  This is a reading of the code, not a measurement; the check is in section 6.
- No duplicated or high-cardinality tags (see above). `phase` and `rt` are needed by C3/C6.

## 4. What the criteria and scripts need after the fact

- Verdict: `scripts/verdict.py collect` reads InfluxDB **once per run** and writes `runs/<label>/<run>.json` (hourly sums and counts,
  60 s series, resource rows, raw counts for C8). `decide` is pure and reads only those JSON files. After a verified `collect`, the
  `forecasts` points of that run are not read again by the verdict.
- C3 (recovery) and C4 read 60 s bins of `abs_err` (`influx_series`); C6 and C1 read hourly sums. Both are sums and counts, so a
  rollup at 60 s of (n, sum abs_err, sum pers_abs_err) reproduces them (up to float summation order).
- C7 (replicate): the chain hash from `summary.json` is the hard test (it was equal three times); the 1 % per-model MAE check is
  made from the collected hours of both runs.
- C8 reads `raw`/`sensor` counts against `summary.json`; that needs raw points kept until the run's check passed.
- Truth events (`raw`/`truth_event`, 2 MB) are needed by C3/C4: never drop them.
- Not needed after the fact: full-resolution `forecast`/`error` points of finished dev runs, once exported. The simulator can also
  recreate any run's data from its seed (C7), but only with the current model set.
- `docs/daily-loop.md` says locked runs keep their raw data until the locked verdict is written, then export plus a second copy.
  Locked forecasts must stay until `collect` has run and the final report is written. None of this proposal touches a locked run.

Open question for the owner: the rule "forecasts stay until the final report" (2026-10-31) predates the size numbers. This plan
asks to apply the raw rule (export, verify, drop) to dev forecasts as well. Locked forecasts stay as written.

## 5. Why nights go idle with "disk low"

Three different checks in `scripts/nightly.sh`, with three different thresholds. All of them read the **host's** free space with
`df -g .` (the Data volume), not InfluxDB's size:

| check | threshold | line written to `runs/last-night.txt` | when |
|---|---|---|---|
| `stop_reason` before the night starts and between items | `MIN_FREE_GB` 3 | `not started: disk low (2 GB free, need 3)`, `stop: disk low (...)` | 2026-10-23/24 (2 GB free), 10-31 (0 GB, the full-disk crash) |
| `vm_reason`, before each simulation | `MIN_SIM_FREE_GB` 100 | `sim queue skipped: disk low for a simulation (N GB free, need 100)` | 2026-11-05 (20 GB), 11-06 (66 GB) |
| `vm_reason`, VM disk | `MIN_VM_FREE_GB` 6 | `VM disk low (InfluxDB volume: N GB free, need 6)` | never fired yet |

The 100 GB gate was set after a 7-day run took 89 GB of host space on 2026-10-29/30. Host free space at 23:00 and at the end of
the night, from JOURNAL.md and `runs/last-night.txt`:

| night | free at 23:00 | what happened | free at the end |
|---|---|---|---|
| 11-04 | 123 GB | `dev-s3-r` ran | 35 GB (38 GB at 02:32) |
| 11-05 | 20 GB | skipped, gate 100 | not recorded; 80 GB by the next noon |
| 11-06 | 66 GB | skipped, gate 100 | 97 GB the next day |
| 11-07 | 113 GB | `dev-s3-r2` ran (fallback) | **12 GB** at 02:48 |
| now (11-08 12:30) | 21 GB | 12 hourly Time Machine local snapshots, oldest 2026-11-07 23:48 | |

Reading: a run that adds 9.7 GB of InfluxDB data uses **85 to 100 GB** of host space, and the space comes back by itself over the
next 1 to 2 days (60 GB between 11-05 23:00 and 11-06 noon, with nothing deleted). That fits one cause, not proved: the VM data disk
file is included in Time Machine and an APFS local snapshot is taken every hour (12 exist now). Snapshots keep every block of the
VM disk that is rewritten. InfluxDB rewrites blocks all night: because all runs share two shard groups, each run's compactions
rewrite most of the 60+ GB already there. The cost of a run on the host is therefore about the size of the whole hot dataset, not
the size of the run. The snapshots expire about 24 hours later, which is why free space recovers on its own and why the gate is
open on some nights (11-07: 113 GB) and closed on others (11-05: 20 GB).

What would show it: free space on the host sampled every 10 minutes through one night, together with `tmutil listlocalsnapshots /`,
and the same sampling after the data has been trimmed (section 6, step 5). A second, smaller effect: freed space inside the VM
may not shrink the sparse VM disk file on the host (see step 4, the `fstrim` test).

## 6. Options

| option | frees | cost / risk | notes |
|---|---|---|---|
| A. Do nothing | 0 | the locked road does not fit (58 GB needed, 22 GB free); host gate keeps idling nights | |
| B. Export dev `forecasts` to cold storage as zstd Parquet, verify, then drop (this repo's rule, extended to the second bucket) | about 60 GB inside the VM; fewer rewrites on the host | needs a new exporter (about 1 day of work with tests); export time; Cold space | **recommended** |
| C. Downsample old forecasts to 60 s rollups in a second bucket | about 50 to 55 GB | needs a new bucket, a Flux task, and a change in `analysis.py` to read it; the 10 s points are lost for good | not recommended now; only if full-resolution dev points are not wanted |
| D. Stop writing the derivable fields (`err`, `y`, `yhat`) for new runs | 40 GB of 66 (about 60 % of future runs: 9.7 to about 4 GB a run) | a code change in `engine.py` and the dashboard; pre-registered thresholds and metrics unchanged, but it changes what is stored during the locked runs | later, after B, owner decision (the `forecast` panel in Grafana needs `yhat`) |
| E. Lower the write rate (`stride`) | proportional | changes the experiment (C1/C3 inputs) | no |
| F. Thin the host's local snapshots before a run (`tmutil thinlocalsnapshots`) or keep `~/.colima` on a volume without snapshots | host space only (about 60 to 80 GB back at once) | `nightly.sh` or system change; deleting local snapshots is irreversible for those snapshots (real backups on TM-Mini unaffected) | cheap fix for the gate; after B first, to see if it is still needed |
| G. Bigger Colima disk | none | the host is the limit, not the VM (22 GB free on the host) | no |

**Cold storage** (read-only look): `/Volumes/Cold` is mounted, 3.3 GiB used, 144 GiB free, but it shares an APFS container with
`TM-Mini` (1.7 TiB, 93 %), so Time Machine can take that space. `/Volumes/Archive` has 249 GiB free but is the owner's archive and
`Archive-Copy` mirrors it: not used here. The existing raw export measured 564 MB of zstd Parquet against 720 MB of TSM for the
same run, so Parquet is about 0.78 of TSM. A full-column export of the nine dev runs (64.5 GB of blocks) is therefore **about
50 GB**; a compact export (store `yhat` per series and `y` once per stream and second, derive the rest) would be about a quarter of
that. Compact is an estimate and needs the equality test below first.

### Recommendation: B, in six steps (the one-page version is section 0), one at a time, with the owner's go at steps 2 and 3

1. **Build and test the exporter** (repo only, no night-host change): `src/skylink/coldexport.py` gets a `forecasts` mode: Parquet per
   run and measurement, one row per (time, arm, stream, model, horizon, phase, rt) with the field columns, zstd, one-hour windows
   as for `sensor`, manifest with per-(stream, arm, model, horizon) row counts, sums of `abs_err` and `pers_abs_err`, and SHA-256.
   Tests on invented data, the invented-entity test, and a planted-corruption test (the same pass criteria as the raw exporter).
2. **Trial on the smallest real run** (`dev-s1`, 3.5 GB), in a night window, `nice`d, VM on, with a lease:

   ```bash
   scripts/cold-export.sh --forecasts dev-s1        # new flag from step 1
   scripts/cold-export.sh --verify dev-s1           # offline
   ```

   Pass: for dev-s1 the Parquet aggregates equal the InfluxDB aggregates exactly for counts and to 1e-9 relative for sums. Then run
   the export of `dev-s1-r` and `dev-s2-r` and recompute `analysis.hourly` from the Parquet: the rows must equal the committed
   `runs/night/verdict/dev-r/dev-s1-r.json` and `dev-s2-r.json` (same for `dev-dry`'s three runs). That proves the cold copy holds
   everything the verdict reads.
3. **Export the rest of the dev runs**, one a night or all in one night window (estimated 30 to 60 min each, the raw export took
   about 15 min a run): `dev-s1`, `dev-s2`, `dev-s1-drift`, `dev-s2-drift` (void: owner decides, keep a copy), `dev-s3`, `dev-s1-r`,
   `dev-s2-r`, `dev-s3-r`, `dev-s3-r2`. Also export the raw of `dev-s3-r`, `dev-s3-r2` (hash equal to `dev-s3`, so cheap) and
   `dev-s2-drift` with the existing command.
4. **Drop, in one batch, once all exports verify** (after the owner's go; **irreversible**):

   ```bash
   # per run, as drop-raw.sh does, but on bucket forecasts and every measurement of that run
   docker exec skylink-influxdb-1 influx delete --org "$INFLUX_ORG" --token "$INFLUX_TOKEN" --bucket forecasts \
     --start 2025-01-01T00:00:00Z --stop 2027-01-01T00:00:00Z --predicate 'run="dev-s1-r"'
   scripts/drop-raw.sh dev-s1 dev-s2 dev-s1-r dev-s2-r dev-s1-drift dev-s3   # raw sensor points, existing path, exports already verified
   ```

   Keep hot: `dev-s3` forecasts (6.6 GB, the reference for dashboards), `dev-c2-1x` (C2), smoke runs, `locked-101` (void, owner
   decides), all `truth_event`. Delete in one batch so the compaction that follows rewrites the shards once.
   Space is returned at InfluxDB's next full compaction (after about 4 hours without writes), not at once. That compaction writes
   the shrunk files before it removes the old ones: **do it with at least 40 GB free on the host**, not at 21 GB.
5. **Check the space really comes back** (the unproved part): after the compaction, in the VM:

   ```bash
   colima ssh -- df -h /var/lib/docker                      # expect about 80 GB free of 99
   colima ssh -- sudo fstrim -v /var/lib/docker             # ask the VM to release freed blocks to the host
   du -sh ~/.colima/_lima/_disks/colima/datadisk            # on the host: expect it to fall from 73 GB toward 20 to 25 GB
   df -h /System/Volumes/Data                               # and the host's free space
   ```

   If the host file does not shrink after `fstrim`, the VM disk is the problem and the fallback is a new, smaller data disk
   (`colima delete` and a restore from the cold exports; the owner's call; irreversible for the volume, so only after a second copy of
   the exports). The trim result decides whether step 4's 60 GB are free on the host or only inside the VM.
6. **Then look at F and D** with the new numbers: sample host free space through the next run; if a run still needs more than about
   30 GB of host space, add a `tmutil thinlocalsnapshots / <bytes> 4` line before the 100 GB check, and consider lowering
   `MIN_SIM_FREE_GB` (an operations threshold, not a pre-registered one) once a measured run cost is known.

**Expected result of B.** InfluxDB about 10 to 16 GB (dev-s3 forecasts 6.6, the void runs if kept, the rest small); VM disk about 80 GB free
instead of 22; the locked road (58 GB) fits with about 20 GB to spare, and each locked run can then follow the same
`collect`, export, second copy, drop path after the locked verdict.

### How to check nothing the criteria need is lost

- Raw: the existing manifest check (points per stream equal `emitted` in `summary.json`, SHA-256) with `--verify`.
- Forecasts: per (run, stream, arm, model, horizon, phase, rt) counts, sum of `abs_err` and sum of `pers_abs_err` equal between
  InfluxDB (queried by the `analysis.hourly` Flux before the drop) and the Parquet. The manifest keeps these numbers.
- `decide` reproducibility: re-run `verdict.py decide` on the stored JSON for the `dev-r` and `dev-dry` labels, before and after, and
  compare `verdict.json` byte for byte. It reads only files, so it cannot change; the check is that the JSONs stay.
- C7: the three dev-s3 hashes in `summary.json` (unchanged by any of this).
- After the drop: query counts of `run="dev-s3"` and of `locked-101` in both buckets; they must equal the numbers taken before.

### What is irreversible

- `influx delete` (step 4). After a verified export the data is in cold storage; it can be written back as line protocol from the
  Parquet if ever needed. Without a verified export it is gone, and for `dev-s1` and `dev-s2` it cannot be regenerated (older code).
  The step refuses any run with no verified export.
- Thinning local snapshots (step 6) cannot be undone for those snapshots; the TM-Mini backups are separate and unaffected.
- Replacing the VM disk (only if the trim test fails) removes the old volume.
- Nothing in steps 1 to 3 or 5 deletes anything.

### What this plan does not touch

Pre-registered criteria, thresholds, locked seeds, the verdict rule, the nightly queue, and the stored `runs/` summaries.

## 7. Method

All figures from: `df`, `docker system df -v`, `colima ssh -- du`, `influxd inspect report-tsm --detailed` and
`influxd inspect dump-tsm --index` over the read-only mounted volume (a throwaway container, `--rm`), `tmutil listlocalsnapshots`,
`runs/last-night.txt`, `runs/night-log.tsv`, `/Volumes/Cold/skylink/*/manifest.json`, and the repo's scripts, config, docs and
JOURNAL.md. Block bytes are summed from the TSM indexes by measurement, run, arm, stream, horizon, field and model. Not measured:
point counts per measurement, the live task list, and whether `fstrim` returns blocks to the host.
