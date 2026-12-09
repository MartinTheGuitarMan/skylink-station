# Journal

Format: what I tried, why, result, decision. Newest last.

## Iteration 0 (2026-10-14): criteria, scaffold, one stream end to end

**Context found.** This machine is the day host, not the night host the brief names. Docker was
installed (colima, default profile 2 CPU / 2 GB, stopped). LM Studio is running with
gemma-3-1b, gemma-4-e4b (4B), gemma-4-12b, gpt-oss-20b; Ollama is installed but its server is
down. mcp-minions (v0.2, public repo, not touched) is clean on main. **Decision:** develop on the
Day host in a separate colima profile `skylink` (4 CPU, 6 GB, default profile untouched); everything is
config-as-code, so moving to the night host is a `make up`. Numbers from the day host do not count for C2.

**Did.** Pre-registered criteria and hypotheses first (commit 7515c2a, before any code). Then:
simulator for all five streams with a seeded event plan and ground truth; replayer (paced,
time-compressed, checkpointed, resumable, SIGTERM-safe, `--until` window end); Node-RED flows
(Skylink Markov gate, finite buffer, out-of-order rate-limited backfill, edge tap); River
service with a prequential engine and two baselines (persistence, seasonal naive); InfluxDB with
four buckets; Grafana dashboard as code; unit tests (14: determinism, engine scoring, gate
accounting and resume, run under node).

**Bugs the tests or the first run caught (all fixed).**
1. A stuck sensor was hidden by a later spike fault in the same stream: stuck now wins.
2. History lookup for second -1 matched the empty ring (NaN forecasts). Added `s < 0` guard.
3. The backfill shuffle drew from the same PRNG as the Markov chain, so a resumed run saw a
   different outage schedule. Separate generator (`rb`) for the shuffle.
4. Node-RED does not substitute `${ENV}` in http-request URLs; URLs are now set per message.
5. InfluxDB init script must not pass `--host` (temporary server runs on another port).
6. "Late data" metric flagged every batch (10 s span); now compares with the newest earlier arrival.
7. Grafana at 512 MB sat at 400 MB; raised to 768 MB.

**Smoke result** (1 simulated hour, temperature only, faults at 24x, 7 outages, seed 1; plumbing
check, not a result). Raw points in InfluxDB 31779 = emitted 31779 (C8 holds); 14179 points came
through backfill. Same seed gives the identical stream hash on three runs (C7 hard part holds).
Persistence MAE: h=10 s 0.118, h=60 s 0.228, h=600 s 0.96 degC. Dev-host resource use at 240x:
river 3-5 % of a core, 111 MB, p99 step latency 0.05 ms; Node-RED 12 %, 65 MB.

**Decision.** Next iteration: River models + score script (backlog 1, 2). Nothing run in the
night window yet; no launchd job installed (needs approval).

## Iteration 1 (2026-10-14, evening): River models, paired scoring, offline bench

**Did.** Models behind one interface: persistence, seasonal naive, seasonal anchor (seasonal naive
plus the present offset), Holt, SNARIMAX, direct per-horizon models on increments
(`lin_lag` = standardised, clipped features into River's BayesianLinearRegression; `lin_lag_static`
frozen after 2 days; `lin_lag_adwin` challenger on ADWIN detections; `lin_lag_reset` naive reset),
Hoeffding adaptive tree (`hat`). The engine writes the persistence error of the same step on every
error line, so skill is paired by construction (`skylink.analysis`: hourly sums, block bootstrap).
`scripts/bench.py` runs the engine offline on dev seeds. Per-model CPU cost per step is measured and
exported. All five streams run through the full stack at 60x for one simulated hour: river ~0.45 core
with 9 models (day host VM), p99 step 13 ms (SNARIMAX forecasting steps).

**Dev seed 1, 4 simulated days, 2 scored (low power; no verdict; dev seed only).** Skill vs persistence:
| stream | lin_lag | note |
|---|---|---|
| temp | +5 %, +15 %, +19 %, +33 % at 10/60/600/3600 s | static: same at short h, +13 %/+18 % at 600/3600 s |
| wind | +8 %, +24 %, +27 %, +27 % at 1/5/30/120 s | |
| vibration | +27 %, +20 %, +18 %, +18 % at 1/5/30/120 s | partly the deterministic 0.2 Hz microseism in the simulator |
| pressure | +3 % at 60 s, about 0 at 600/3600 s | fronts and the slow process are unpredictable |
| solar | -24 % at 5 s ... -10 % at 300 s | worse than persistence at every horizon |

**What this says against the pre-registered hypotheses (provisional, dev seed).**
- H1/H2 (pressure forecastable like temperature, vibration not): contradicted on this seed. Pressure has no useful horizon beyond 60 s; vibration RMS has +18 % (microseism, a simulator feature).
- H4/H5: online beat static on temp at long horizons (+33 % vs +18 % at 3600 s) while equal at short ones. Direction as predicted, size untested on locked seeds.
- H8: HAT costs 110-520 us/step, linear 55-75 us; ARF not run yet. Measured, not guessed.

**Negative results worth keeping.**
1. SGD-trained linear models diverged (MAE ~1e9) on spike faults; PA-II was stable but worse than persistence; Bayesian ridge on clipped features was stable and best. Clipping and a robust learner are needed before any "online linear" claim.
2. Drift handling is harmful as built. Reset on every ADWIN detection ruins h >= 60 (skill -75 % ... -136 % on temp). The challenger variant fixes short horizons but still loses at 600/3600 s: ADWIN on the absolute error fires on the diurnal change of error variance, and a challenger cannot learn a diurnal pattern in a 10 min probation. Error-stream drift detection does not fit increment models: a level step is a single transient in persistence-anchored errors.
3. Holt with defaults was worse than persistence; with alpha 0.02, beta 0.0003 (tuned on dev seed 1, one parameter pair for all horizons) it is +10 % at 60 s and +43 % at 3600 s but -23 % at 10 s.
4. SNARIMAX diverged with the default regressor and crashed with a Bayesian one (feature set grows); with a clipped Huber-SGD regressor it is stable but weak (+1 % at 10-60 s, +10 % at 600 s) and about 1 ms per step.
5. Seasonal naive is terrible here (MAE 3.96 on temp, flat in h): the simulator's step/drift faults last hours, so repeating yesterday repeats yesterday's fault. The anchored version is worse than persistence below 600 s.
6. A 12 h harmonic feature (for the pressure tide) made things worse (pressure -18 % at 3600 s). Reverted.
7. Hoeffding trees raise ZeroDivisionError on constant input (stuck sensor, night-time solar). The engine now contains model exceptions, resets the model, counts it. Unit-tested.

**Decisions.** Keep the simulator as is (not tuned to flatter a baseline). Default model set is in
`config/edge.toml`. Next: base arm and backfill strategies (RQ1), a drift mechanism that fits
increment models (ADWIN on volatility-normalised error, or exponentially forgetting least squares),
then the agent layer. Nothing run in the night window; the launchd job and the night host move wait for a yes.

## Move to the night host (2026-10-14, 23:00)

Approved by the owner. Night host (8 cores, 16 GB, 94 GB free) had no container runtime: installed
colima, docker, docker-compose, uv, node with Homebrew (user level, no sudo). colima VM 4 CPU / 6 GB.
`~/.docker/config.json` pointed at a missing Docker Desktop credential helper; fixed it (backup:
`config.json.bak-skylink`) and added the compose plugin path. Repo copied with git bundle (no remote).
`make up` works; 17 tests pass; five-stream smoke at 60x: stream hash identical to the day host
(267cdade...), so the simulator is reproducible across machines. Night host load during that run:
river 32 %, nodered 17 % of a core, p99 step 22 ms, no model crashes.
Installed `~/Library/LaunchAgents/se.skylink.nightly.plist` (23:00 daily, niced, ends 06:00).
Started the first run by hand at 23:09 (inside the window): `dev-s1`, seed 1, 7 days, 60x, all five
streams, default models. Day host stack stopped and its colima profile deleted.
Open: the job only runs while the main user is logged in on the night host (it is, console session).

## First night, dev-s1 (2026-10-14 23:09 to 2026-10-15 01:57)

Seed 1, 7 simulated days, 60x, all five streams, 10 models, on the night host. Finished in 2 h 48 m, 301 558
posts, 43 Skylink outages, no model crashes seen at the start; stream hash 91d31f49... (dev seed).
**C8:** raw points in InfluxDB equal points emitted for all five streams (wind counts double
because it has two fields). **Scores** (5 scored days, `reports/dev-s1-scores.md`) match the 4-day
bench: temp lin_lag +5 %/+15 %/+23 %/+41 % at 10/60/600/3600 s, online beats static at 600/3600 s
(+23 vs +20, +41 vs +35); pressure no skill beyond 60 s; solar worse than persistence for every
River model (SNARIMAX is +2 % at best); vibration +18-20 %; hat loses on pressure and solar.
**Incident:** the night host rebooted before 21:05 on 2026-10-15 (uptime 3 min when I looked). After a reboot
nobody is logged in, so colima is down and a per-user launchd job cannot run. In-memory counters
(Node-RED link state, river stats) were lost; InfluxDB data survived. I restarted colima and the stack by
hand. Needs a decision: auto-login for the main user, or accept manual start after reboots.

## Second night, dev-s2 (2026-10-15 23:00); no-login reboot test passed

`dev-s2` (seed 2, 7 days, 60x) started 23:00:06 by the system daemon and finished (301 515 posts, hash
f421e217...). Scores (`reports/dev-s2-scores.md`) agree with dev-s1 within a few points everywhere, so
the dev-seed findings are not seed noise: lin_lag temp +5/+15/+21/+37 %, wind +6/+21/+25/+24 %,
vibration +16-21 %, pressure about 0, solar -17 to -24 %; online beats static on temp at long horizons
(+37 vs +26 % at 3600 s); reset and ADWIN-challenger variants lose heavily at h >= 60 on both seeds;
HAT collapses on solar (-6x to -20x); seasonal anchor is worse than persistence below 1 h.
The night host rebooted again around 16:05 on 2026-10-16 with nobody logged in (uptime 5 h at 21:08); colima
and all four containers came back on their own. That is the intended behaviour of
`se.skylink.colima`. No data loss. Queue is empty.

## Iteration 2 (2026-10-16): base arms and backfill strategies (RQ1)

**Did.** The base side is now three River arms that only see what crossed Skylink (models:
persistence, lin_lag, holt; the edge arm keeps its 10): `base-ignore` (late data dropped),
`base-arrival` (everything in arrival order, even when event time goes backwards), `base-sorted`
(on a replay notice it holds live data until all backfill chunks arrived, then processes everything in
event-time order). Forecasts made from replayed data are hindcasts, tagged `rt=0`; only `rt=1` counts as
real-time. Every error line also carries a `phase` tag (outage / post = first 10 min after link-up /
normal) from link labels that never reach a model. `skylink.analysis --base` prints MAE ratio and
coverage (real-time forecasts relative to the edge) per phase.
**Bugs found while wiring it up.**
1. Node-RED sent link labels, the replay notice and the live batch to the river service as separate,
   concurrent HTTP requests, so they could overtake each other (the sorted arm then lost data). Live
   base messages now travel in one ordered request after the edge call; backfill chunks wait 300 ms
   behind it. The base endpoint has a lock.
2. A new outage can start before the previous replay finished; the sorted arm overwrote its hold and
   dropped data. Holds now accumulate (unit-tested).
**Unit tests:** 24 pass (gate notices, three strategies on a scripted outage, overlapping replays).
**Night host smoke (1 simulated hour, 5 streams, 7 outages, not a result):** steps processed per stream
edge 3286-3600; ignore 1596-1760 (outage + replay never processed); arrival and sorted = all.
**Decision.** Queued `dev-s3` (seed 3, 7 days, 60x) for tonight: first multi-day run with the base arms.
Pre-registered expectation stays H3: arrival order hurts most in the 10 min after link-up, sorted
removes most of it, at the price of coverage while the replay is pending.

## Iteration 3 (2026-10-16): agent layer built, not yet run live

Built per `docs/agent.md` (see its implementation map): MCP client for mcp-minions, four jobs with
in-code validation, labelled triage cases from dev seeds, guardrails, closed-loop switch bench.
37 tests pass. The Python link model reproduces the Node-RED outage chain exactly (checked over three
seeds). **Baseline fact:** the rules baseline scores macro-F1 0.658 on a balanced dev set (artefacts
perfect by construction; 122 of 175 faults called real events; 27 of 216 real events called artefacts),
so the C5a bar is 0.81. **Plumbing check of the closed loop with a scripted agent** (always proposes
`hat`): MAE 11 % worse than fixed (CI 1.06-1.16) even behind the guardrails; 22 of 26 proposals
rejected, 3 rollbacks. A bad agent really can hurt. No live model has been called: LM Studio's server is off.

## Local models and Jev wired in (2026-10-16 evening)

Ollama installed on the night host (Homebrew, with approval): models gemma3:1b, gemma3:4b, qwen3:4b; the
server is started by the nightly job if it is not running (optional daemon `ops/se.skylink.ollama.plist`
needs the sudo installer). mcp-minions cloned to the night host. Day host: LM Studio server started for the run only.
Jev (TypeSafe's System One decision model, jev-style 0.4.0, 0.8B v3, MLX) runs on the day host at port 8765 and
is used through mcp-minions' `systemone` backend (`config/roster-jev.json`).
**Live smoke, 18 triage cases each:** gemma3:1b collapses to one class (F1 0.17); gemma-4-e4b F1 0.57;
Jev 0.8B 0.69 (all within noise at n=18, rules 0.648).
**Jev 0.8B on the full balanced dev set (648 cases):** macro-F1 0.587 (rules 0.658), accuracy 0.619, 0 invalid,
p50 0.16 s. It finds 58 of 175 faults. A rules-first hybrid (rules decide artefacts and flat lines, Jev
decides the rest) gets 0.643. Its confidence is **not** calibrated on this task: accuracy among the 20 %
most confident answers is 0.37, overall 0.56. So the shortcut-by-confidence mechanism has nothing to
work with here, zero-shot. A decision model needs domain data (or a better description of the numbers).
**Night queue 2026-10-16/17:** night host: `dev-s3` (7 days with base arms), then `night-t1` (gemma3 1b/4b, qwen3 4b,
100 cases per class). Day host (started by hand under caffeinate, waits for 23:00): gemma-3-1b, gemma-4-e4b,
Jev 0.8B, then gemma-4-12b, then gpt-oss-20b, same cases (seed 7 balanced). The day host must stay awake and
plugged in; its job is not installed as a launchd agent.

## Night 2026-10-16/17 results

**Base arms, dev-s3 (7 days, 40+ outages), MAE ratio against the edge arm, lin_lag / persistence:**
normal phase 1.00 for all three strategies; first 10 min after link-up: ignore 1.03 / 1.00, arrival 1.00 / 0.99,
sorted 0.98 / 0.99; real-time coverage in that phase: ignore 0.79, arrival 0.70, sorted 0.65. So H3 is **not supported**
(predicted >= 20 % worse with arrival order): feeding backfill in arrival order costs about nothing in MAE. Likely reason: the
engine addresses history by absolute event second, so lag features survive out-of-order arrival; only the EWMA features see the
disorder. The price of waiting for a clean replay (sorted) is coverage (65 % vs 79 %), not accuracy. During the outage itself
the base arms produce nothing in real time (coverage 0-12 %), which is the actual degradation. Table: `reports/dev-s3-base.md`.
**Triage, local models:** see `reports/agent-triage-dev-2026-10-17.md`. No model beats the rules zero-shot (Jev 0.8B 0.599, e4b 0.527,
12B 0.491 vs rules 0.630). 0 invalid outputs everywhere.
**Process issues:** (1) the night host evaluation overran the 06:00 window (qwen3:4b at about 97 s per case); I stopped it at 08:30 and
scored the logged answers. The eval script needs a deadline (`--until`) like the simulator. (2) gpt-oss-20b was skipped by the
memory guard on the day host (34 % free). (3) The night host ran under heavy memory pressure (153 MB unused, 6.9 GB compressed) during the
Ollama run on top of the 6 GB Docker VM.

## Iteration 4 (2026-10-18): drift mechanism for increment models (RQ2), built, run queued

**Why the old detectors failed (from iteration 1 and the dev-s1/s2 scores).** ADWIN watched the raw
absolute error. That error is not stationary even when nothing is wrong: its scale follows the time
of day (temperature and wind are noisier by day). So ADWIN fired on the diurnal swing, and the two
responses were destructive: reset throws away a model that was fine (skill -75 to -136 % at h >= 60
on temp), and the challenger cannot learn a diurnal pattern in a 10 min probation. A level step
adds only one transient to an increment error (the model predicts y[t+h] - y[t]), so it is also a weak
signal for an error detector.

**What is different now (two changes, kept separate so the result is attributable).**
1. `lin_rls` (lam 0.9999, memory about 3 h) and `lin_rls_slow` (lam 0.99999, about 28 h): the same
   features and increment target as `lin_lag`, but an exponentially forgetting ridge regression
   (`ForgettingRidge`: decayed A and b, ridge term that does not decay, so a stuck sensor cannot wind it
   up; untrained = persistence). Forgetting is continuous, needs no detector, and never discards
   everything. This is the RQ2 arm without any detector.
2. `lin_rls_vn`: `lin_rls` plus ADWIN on the **volatility-normalised** error (abs error divided by
   its own slow EWMA, tau 1800 s, clipped at 10; delta 0.002). The slow diurnal change in error scale is divided
   out, so what is left for ADWIN is a sudden change in error relative to recent error. The response is **soft**:
   forgetting runs at 0.998 (memory about 8 min) for the next 600 learns, then returns to 0.9999. No reset, no
   challenger, no probation. Detections and boosts are logged in the `drift` measurement (kinds `detected`, `boost`).
Unit-tested (`tests/test_drift.py`, 45 tests pass): forgetting follows a sign flip where no forgetting does not, the normalised detector
stays quiet on a 4x slow swing in error scale where the raw one fires at least 3 times, and fires on a sudden
5x jump; stuck-sensor input stays finite. Cost on the day host, 4 temp horizons: 37-39 us per step per model
(`lin_lag` 48 us), no crashes.

**Honest expectation.** The pre-registered H5 (online beats static by >= 15 % in the hour after a
step or drift) may still fail for a mechanism reason I cannot fix by detection: persistence-anchored
increment forecasts barely notice a level step. Plain forgetting is more likely to help than the
detector. The detector variant earns its place only if it beats `lin_rls` itself.

**Plan.** Queued `dev-s1-drift` and `dev-s2-drift` (seeds 1 and 2, 7 days, 60x, default scenario) in
`config/queue.txt`; the three new models are in the default model set beside `lin_lag`, `lin_lag_static`,
`lin_lag_adwin`, `lin_lag_reset`, so every comparison is paired inside one run. Dev seeds only, nothing locked.
Resumable across nights (about 3 h each). Not run on the day host. **The night host needs the new code first:** the
river image bakes the source in, so after syncing this repo to the night host run `make up` (rebuild) once;
the nightly job does a plain `docker compose up -d` and would otherwise skip the new models.
**Read-out (scores with `skylink.analysis`, 2 day warm-up, per stream and horizon):**
- *Support for forgetting (RQ2):* `lin_rls` or `lin_rls_slow` skill >= `lin_lag_static` + 0.03 on temp at 600 and 3600 s on **both** seeds,
  and within 0.03 of `lin_lag` (no more than 3 % loss) on the stationary streams (wind, vibration) and pressure.
- *Support for the detector:* `lin_rls_vn` beats `lin_rls` by >= 0.02 skill on at least two of the
  stream/horizon cells where any event-driven gain is expected (temp 600/3600, wind 120), on both seeds, and its boosts per day
  stay below about 24 per horizon (a detector that fires hourly is the diurnal-swing failure again).
- *No support:* anything else. Specifically, `lin_rls_vn` equal to `lin_rls` means the detector adds nothing and the answer to RQ2 is "forget, do not detect".
- *Harm:* any new variant below `lin_lag` by more than 0.03 at h >= 60 on temp, as the reset variant was.
Not yet measured: the C4 window (MAE in the 60 min after logged fronts, steps and drifts, against static). The truth events are
in InfluxDB, but `analysis` has no event-window mode yet; add it before calling C4 (backlog 2b). The recipe line in section 3
stays `untested` until then.

## Iteration 5 (2026-10-18): event-window scoring for C4 (backlog 2b), built and tested offline

**Did.** `skylink.analysis --event-windows` and `scripts/bench.py --event-windows` score each model against the static model
(`lin_lag_static`) in the 60 min after logged regime changes: front, step, drift, seasonal onsets, plus the end of steps and drifts
(`step_end`, `drift_end`, reported but not part of the C4 rule), and in "stationary" bins (outside every window, resampled by day).
Reduction = 1 - MAE_online / MAE_static, pooled over windows, 95% CI by resampling events. `c4_verdict` applies the pre-registered
rule: >= 15 % reduction in the windows (front, step, drift, seasonal pooled, event-weighted) and no worse than -3 % in stationary bins,
per stream and horizon. The window starts at the logged onset on the target-time axis (the error is stamped when the truth arrives).
The Influx path (per-minute sums, truth events from the raw bucket) is written but could not be exercised here: there is no
InfluxDB on the day host and no dev run output on disk (`runs/` holds only agent logs), so it is untested against live data until the dev
runs sync back. 50 tests pass (5 new, synthetic series).

**Offline check** (bench, seed 1, 5 days, 2 warm-up, temp only, 2 drifts in the windows): `lin_rls` vs static: window reduction
+34 % at 600 s and +54 % at 3600 s, but stationary +21 % and +65 %. So the gain is not specific to events: the static model, frozen
after 2 days, is simply a worse model everywhere. Read the C4 rule literally and `lin_rls` passes; read it as "event-specific gain"
and it does not. I report both columns and will say so in the verdict; the pre-registered rule is unchanged. Too few events here
(2 drifts) to say anything about the 15 %; the 7-day dev runs have more.

**Support / no support for H5 / C4 when the drift runs return:** support = C4 rule passes on temp at >= 2 horizons on both seeds *and*
window reduction exceeds stationary reduction by >= 0.05 on at least one of them (event-specific gain). No support = rule passes only
because stationary gain is as large as the window gain (static is just stale), or fails.

## Iteration 6 (2026-10-18): solar, ratio to a clear-sky shape (backlog 4), offline only

**Why.** Every River model lost to persistence on solar (-10 to -24 %). Cloud cliffs are unpredictable steps, but the daily ramp
is deterministic and persistence ignores it; the linear learners lose because squared-error fitting chases cliffs and noise.
**Tried (bench, dev seeds 1-3, solar only, 7 days, 2 warm-up, skill vs persistence; seed 1 4-day runs for the dead ends):**
1. `clearsky` (self-learned per-minute envelope, maximum over days with decay; forecast = envelope(s+h) * recent clearness): -25 to
   -320 %. The envelope is jagged (max of noisy minutes, spike faults), and a persistence of a *ratio* to a noisy envelope is worse than
   persistence of the level. Anchored form (y + k * (env(s+h) - env(s))) with a 21-minute smoothed envelope: -1 to -7 %; the ramp
   it implies is wrong in the morning because the seasonal events shift phase and amplitude and a max over earlier days remembers the
   old curve. Class kept for the record, not in the default set.
2. `clearsky_shape`: yhat(s+h) = y(s) * f(s+h) / f(s), f = max(cos(2 pi (t - noon) / day), 0)^p, no fitted parameters, persistence
   at night (f below 0.05) and the ratio capped at 2. This is the first model that beats persistence on solar. Fixed noon 12:00, p=1
   (p=1.3 is the simulator's exponent: +0.5 point, so not used): seed 1 +0.1/+1.0/+1.7/+2.6 % at 5/30/60/300 s, seed 3 +0.0/+0.3/+0.6/+1.4 %,
   **seed 2 -0.3/-1.0/-1.1/-0.7 %** (CIs mostly exclude 0 on the negative side): a fixed noon is wrong after a seasonal phase shift.
3. `clearsky_adapt`: same, noon moved each day to the centroid of the previous day's curve (blend 0.5). Seed 1 +0.1/+0.9/+1.6/+2.2 %,
   seed 2 +0.2/+1.5/+2.2/+3.1 %, seed 3 +0.1/+0.8/+1.3/+2.1 %; all CIs exclude 0 for h >= 30. Cost 0.9 us per step (persistence 0.3, `lin_lag` 60).
4. `lin_cs` (linear learner on the residual of the shape forecast, day regime only): -25/-20/-19/-7 %, same as `lin_lag`. Nothing is left
   for a squared-error learner once the ramp is removed; the residual is cloud cliffs. Class kept for the record, not in the default set.
**Read honestly.** +2 to +3 % at 300 s is small and a development result with the shape tuned on these seeds (the adaptive rule was chosen
after seeing seed 2). It is far from C1's 0.10, so solar does not move C1 toward 3 of 5 streams by itself. What it does change is the
recipe line "persistence is the product on solar": a one-line geometric correction beats persistence at every horizon from 30 s, a learned
model does not. Not tested: a robust (quantile or Huber) learner on the shape residual; a seasonal fit of the amplitude (irrelevant for a
ratio). H1/H2 (solar useful horizon <= 60 s): consistent but at skill 0.01-0.02, below the 0.05 bar of H2's "useful".
**Plan.** No dedicated run. `clearsky_shape` and `clearsky_adapt` (cheap) are in the default model set, so they ride on the queued
`dev-s1-drift` and `dev-s2-drift` runs after the night host sync (the image must be rebuilt anyway for the drift models).
**Support / no support for "solar is forecastable beyond persistence with geometry":** support = on the night host runs `clearsky_adapt` has skill
> 0 with CI excluding 0 at h >= 30 s on both seeds, and `clearsky_adapt` >= `clearsky_shape` on the seed with a phase shift. No support = skill
<= 0 on either seed or CI covering 0 at 60 and 300 s. Result for the recipe: stays `dev` until locked seeds.

## Iteration 7 (2026-10-18): audit of the agent layer (backlog 3) and the small gaps built

**What exists (code, tests, evidence).** (1) MCP stdio client for mcp-minions (`MinionsClient`), errors returned as codes, latency measured,
`FakeTransport` for tests. (2) Four jobs with in-code validation (triage, proposal, explanation, note). (3) Guardrails (`guard.py`: action
space, dwell, 50 % worse rejection, 20 % rollback), tested. (4) Rules twin and fixed twin in the closed-loop bench. (5) Call log (JSONL).
(6) Local models: LM Studio gemma-3-1b, gemma-4-e4b, gemma-4-12b (gpt-oss-20b skipped by the memory guard), Ollama gemma3 1b/4b and qwen3:4b,
Jev 0.8B: **only used for job T**. Dev-seed result so far: no zero-shot model beats the rules (best 0.60 vs 0.63); with three worked
examples gemma-4-e4b 0.76, still below the 0.81 bar.
**What was missing against `docs/agent.md` and C5.** (a) The asynchronous worker with a bounded queue and dropped-call logging (C5c says
"enforced by test"): none; the bench called the agent inline. (b) The guardrail verdict was never attached to a call, so accepted fraction
and per-call outcome could not be computed; no run id, no call id. (c) No C5c summary (p50/p95, invalid rate, accepted fraction) from
the proposal bench, and no C5b rule check. (d) The doc listed `seasonal_naive` in the action space; the code has `seasonal_anchor`. (e) Jobs
P, N, E never called live; no scoring for N and E. (f) The agent is not in the live stack. (g) The bench ran one horizon on two streams.
(h) Nothing writes the `agent` Influx bucket.
**Built (small).** `AsyncAgent` (non-blocking submit, drop-oldest with a `DROPPED` log record; two tests incl. a slow model that never
holds the caller), call ids and `CallLog.verdict`, `summarise_log` (C5c), `c5b_check` (macro ratio <= 0.97 and no stream worse than +1 %),
wired into `scripts/agent_proposals.py` (verdicts logged, C5b/C5c printed), doc fixed. 59 tests pass. Scripted-agent smoke (2 dev days,
temp): rules twin 0.953 of fixed MAE (CI 0.91-0.99), the scripted bad agent 1.12, as before. Large gaps are in BACKLOG item 3 (a-f).
**Not run:** no live model, no new queue line. A closed-loop live run needs a model server on the night host plus a section in the night host's
`nightly.sh`, which I did not touch. Read-out when it is run: *support for the agent* = C5b macro ratio <= 0.97 over all five streams, no
stream worse than +1 %, **and** better than the rules twin; *no support* otherwise (H7 predicts |delta MAE| < 1 %).

## Iteration 8 (2026-10-20): C4 / H5 verdict on the dev drift runs, and a fairer yardstick

**Data.** `dev-s1-drift` and `dev-s2-drift` (7 days, 2 warm-up, all streams) finished on the night host on 2026-10-19 and were scored there with
`analysis --event-windows` (reports read read-only; copies of the numbers are in `reports/dev-drift-c4.md`). The night host had already scored
seed 2 as well. Pre-registered rule, unchanged: online beats the frozen model by >= 15 % in the 60 min after regime changes and loses
no more than 3 % in stationary bins. Windows per stream and seed: 1-7 (many streams have 1-3 events of one kind, so every CI is wide).
**Result (static reference = frozen after 2 days, the pre-registered one).**
1. **Temperature, pressure, wind, vibration: no model passes at any horizon on either seed** (266 stream/model/horizon rows per seed).
   Only solar rows pass, and only for persistence, snarimax and the clear-sky shapes at 5-60 s (seed 1) or 300 s (seed 2); none of those
   learns anything, so that is the frozen linear model being a bad solar forecaster, not adaptation.
2. **The learners the hypothesis is about gain nothing in windows.** Temperature seed 1, `lin_rls` window / stationary reduction: +0.017 /
   +0.040 at 60 s, -0.214 / +0.136 at 600 s, -0.084 / +0.049 at 3600 s; seed 2: -0.082 / +0.031, -0.409 / +0.163, -0.193 / +0.143. `lin_lag`,
   `lin_rls_slow` look the same. Online is better than the frozen model in quiet hours (it is not 2 days stale) and not better, mostly
   worse, in the hour after an event. Wind: `lin_rls` +0.01 to +0.03 in windows and +0.01 to +0.04 stationary (both seeds), so within
   2-4 points of each other, far from 15 %. Vibration: `lin_lag_adwin` / `lin_lag_reset` / `hat` +0.06 to +0.12 at 1 s, mostly negative at 5-120 s.
   Pressure: nothing beyond 0.02 except detector variants that are 100-300 % worse than static.
3. **Drift detectors made it worse**, as in iteration 1: `lin_lag_reset` and `lin_lag_adwin` lose 100-300 % at 60-600 s on temperature and pressure
   in windows and stationary alike (the error-variance swings with the time of day; see recipe section 3). `lin_rls_vn` (soft boost) is
   at -0.3 to -2.1 in windows at 60-600 s on temperature, +0.06 / -0.05 at 3600 s: no help either.
**Verdict (pre-registered wording).** *C4 / H5 not supported on the dev seeds.* The rule fails everywhere that matters, and where online is
ahead it is ahead in stationary bins by as much as or more than in windows, i.e. the frozen model is just stale. The "event-specific gain"
(window minus stationary reduction) is negative in 89 of 120 temp/pressure/wind/vibration learner rows of the bench re-run (below). No locked seed has been used.

**Yardstick (additional reported column, rule unchanged).** A frozen-after-2-days reference confounds "adaptation helps" with "the reference
is old". Added `lin_lag_retrain` (same linear class; a fresh shadow model learns for one period, then is frozen and served for the next
while a new shadow starts; period 1 day, so it is 1-2 days old and never learns inside an event) as a second reference, `--static
lin_lag_static,lin_lag_retrain` in `bench.py` and `analysis`, rows carry `ref`, verdict rows carry `event_gain`. It is in the default
model set (cost: one extra linear model per horizon plus a shadow). Tests: model freezes within a period and swaps at the boundary; two
references are separate columns and `event_gain` isolates a gain that exists only in windows (the new test also checks the old
single-reference path still works). 64 tests pass.
**Bench, same scenario, seeds 1-2, 7 days, 2 warm-up, all streams** (columns in `reports/dev-drift-c4.md`). The static column reproduces the
Night host's within about 0.01-0.05. Against the retrained reference the rule passes once in 120 learner rows (4 learners, all horizons, 2 seeds, solar excluded) (seed 2, pressure, `lin_lag` 3600 s:
window +0.172, stationary +0.234, event gain -0.06, i.e. not event-specific; the stationary stretch is where the retrained model, which sees
one day, is weak). Event gain >= 0.05 with a positive window gain appears in 2 of 120 rows per reference, both seed 1: `lin_rls_vn` on
pressure and temperature at 3600 s against the frozen model (+1.4 / +0.17), which is a stationary loss, not a window win, and `lin_lag` on
pressure at 3600 s against the retrained one (+0.06, window +0.04). So the stale-reference explanation holds: removing it does not
uncover event-specific gain, it moves the window reductions by only 0.01-0.1 in most rows and the stationary ones up (the retrained model sees one
day of data, so quiet-hour gains of online learners get larger, not smaller, at long horizons); event gain is negative in 101 of 120 rows.
**Read honestly.** (a) Small N of events and 2 seeds; CIs of window reductions are wide (a single front or step can swing a row by 0.1-0.5).
(b) The scenario's regime changes may be slow or small relative to the diurnal swing for the models to profit; this tests the model classes
as built, not every possible adaptation mechanism. (c) Retrain period (1 day) and training length are choices; a 2-hour retrain would
shrink the staleness further but is not a "static" model any more. (d) The C4 text says "same class with drift detection"; the detector
variants are the worst rows. The stricter reading of the rule (detector, not forgetting) fails by a large margin as well.
**Decision.** Recipe section 3 updated. Nothing else queued; the drift question is closed for dev seeds (`dev`). The locked-seed runs will
report both references; the rule and the support wording stay as pre-registered.

## Iteration 9 (2026-10-20): robust learner on the solar clear-sky residual (backlog 4 leftover), offline

**Why.** Iteration 6 left one hole: the squared-error linear learner on the residual of the shape forecast (`lin_cs`) loses 7-25 % because
cloud cliffs dominate the squared loss. A median or Huber loss should not chase them.
**Built.** `ScaledRobust` (linear learner with Huber or quantile-0.5 loss on a target divided by an EWMA of its own absolute size, so the
knee means the same on every stream) on the residual of `clearsky_adapt` (the adaptive-noon shape; `lin_cs` used the fixed noon), day
regime only, as `lin_cs_huber` and `lin_cs_quant`. Not in the default set. 2 tests (registration; outlier-robust fit).
**Bench (solar only, 7 days, 2 warm-up, dev seeds 1-3, skill vs persistence, 95 % CIs as printed by the bench).**
1. Learning rate 0.003 (as `lin_lag`): Huber -1 / -8 / -21 / -60 % at 5/30/60/300 s, quantile -0.4 / -4 / -9 / -42 % (seed 1; seeds 2-3 within 5 points);
   squared loss (`lin_cs`) -26 / -21 / -21 / -10 %. Robust loss helps at short horizons and is worse at 300 s, where the SGD residual
   model injects a large wrong bias.
2. Smaller steps (0.0003: quantile -4.9 % at 300 s; 0.00003: **quantile +0.6 / +1.3 / +1.7 / +1.8 %** seed 1; 0.00001 +0.3 / +1.2 / +1.8 / +2.4 %).
   The learner is effectively switched off at that rate, so this is almost `clearsky_adapt` plus a small correction.
3. Seeds 1-3 at 0.00003, `lin_cs_quant` vs `clearsky_adapt` (both vs persistence, 5/30/60/300 s):
   seed 1 +0.6/+1.3/+1.7/+1.8 vs +0.1/+0.9/+1.6/+2.2; seed 2 +0.4/+1.7/+2.4/+2.9 vs +0.2/+1.5/+2.2/+3.1; seed 3 +0.6/+1.1/+1.5/+1.8 vs +0.1/+0.8/+1.3/+2.1.
   All CIs exclude 0; Huber at the same rate is +0.1 to +1.3 at 5-60 s and -1.7 to -3.2 % at 300 s (CIs exclude 0 on seeds 1 and 3, not on 2).
**Read honestly.** The robust quantile learner at a very small rate is 0.3-0.6 points better than `clearsky_adapt` at 5 s, 0.2-0.4 at 30 s,
about equal at 60 s, 0.2-0.4 points worse at 300 s, at 20-25 times the per-step cost (35 us vs 1.5 us). Differences are inside what the three
seeds can resolve, and the learning rate was picked after looking at seed 1 (tuning on dev). It is not a win: **kept out of the default set.**
The informative result is the other direction: a robust loss turns -10 to -26 % into about +-2 %, which confirms the cloud cliffs, not
the loss, were the problem, and that nothing learnable remains in the residual beyond what the geometry gives.
**Decision.** Backlog item 4 closed. Recipe sentence added (solar). Stays `dev`.

## Iteration 10 (2026-10-20): five-model test on the day host (local models for jobs T, E, N, P and honesty)

**Why.** The owner asked for a comprehensive, comparable test of five candidate local models while the day host was idle. Four ran; Qwen3.5-9B is
on disk but LM Studio never indexed it (load by key, name and path all fail with "No model found that matches model key"), so it was not tested.
**Built.** `scripts/five_models.py` (load at context 4096 with free-memory record, speed/TTFT, honesty prompts from the llm-bench set plus a second
hippo case, unconstrained JSON adherence for E and P, constrained P, thinking arm) around the existing `agent_eval.py` and `model_profile.py`;
`scripts/five_models_report.py` for tables and bootstrap CIs. No locked seeds used.
**Result (`dev`, one run each, details in `reports/five-models-2026-10-20.md`).** Triage with three examples: gpt-oss-20b 0.822 [0.78, 0.86],
Qwen3-14B 0.797 [0.75, 0.84], Ministral 3 14B 0.524, LFM2 24B-A2B 0.492 (rules 0.630, previous best e4b 0.76). Zero-shot: Qwen3-14B 0.680, Ministral
0.509, gpt-oss 0.234, LFM2 0.160. Speed at ctx 4096: LFM2 79 tok/s, gpt-oss 45, Qwen3-14B 15, Ministral 10. Honesty core 3 (of 3): Qwen3-14B 2.0,
Ministral 2.0, gpt-oss 1.0, LFM2 0.0; all invent sister-vessel history. Second hippo case: only LFM2 passes. Thinking on made Qwen3-14B worse and 50x
slower on triage (16/30 vs 21/30). Constrained decoding gives 100 % valid output for T, E, P everywhere; unconstrained gpt-oss manages only 10/30 on E.
**Incidents.** LM Studio's server was stopped and restarted at 21:40 during the first LFM2 run (not by the harness); that run was discarded and redone.
**Decision.** Recipe section 5 updated (`dev`). Nothing changes in the pipeline: the pre-registered C5a bar (>= 0.80 and +0.15 over rules) is met at the
point estimate by gpt-oss-20b with examples, but that is one dev run with the examples drawn from the same pool, so it goes to the locked-seed plan, not to a verdict.
**Open.** Qwen3.5-9B needs re-adding through the LM Studio UI; thinking on/off on honesty for the second hippo case was not run.

## Night 2026-10-22/23 results: job P live on the night host (C5b/C5c, dev seeds 1-2)

**Run.** `night-p1` (seed 1) 23:00-05:10 and `night-p2` (seed 2) 05:10-11:19: closed-loop bench, 3 days, 1 warm-up, all five streams,
one horizon each, arms fixed (`lin_lag`), rules twin (best trailing MAE if 10 % better), gemma3:4b and qwen3:8b through Ollama.
**Result (MAE ratio vs fixed, macro over streams; worst stream).** Seed 1: rules 0.950 (wind 1.00, C5b pass), qwen3:8b 0.984
(pressure 1.079, fail), gemma3:4b 1.000 (never switched, fail). Seed 2: rules 0.958 (pressure 1.175, fail), qwen3:8b 0.961
(pressure 1.168, fail), gemma3:4b 1.000. The gains are solar (0.71-0.86 for rules and qwen3:8b alike) and temperature on seed 2;
pressure loses for every arm that switches. C5c: gemma3:4b p50 11 s, 0 invalid, 250 calls, no switch proposed at all;
qwen3:8b p50 57-59 s, p95 154-158 s, invalid 1.2-1.6 %, 70-73 % of its switches accepted by the guardrails, 3-4 calls per run hit the 300 s timeout.
**Read honestly.** Two dev seeds, one horizon per stream. qwen3:8b behaves like a slower copy of the rules twin, not better than it; the
small model is a no-op. Pressure is where switching hurts (H2: nothing beyond about a minute), so a "never switch pressure" rule would
help both arms; that is tuning on dev and stays an idea. The pre-registered wording for now: "lift not shown" (`dev`).
**Incident.** `night-p2` overran the window by 5 h 19 min: the bench had no deadline (the same gap as the eval script on 2026-10-17).
Fixed in iteration 11.
**Decision.** Recipe section 5 updated. Seed 3 queued to finish the dev triple.

Night 2026-10-22/23: finding (model selection moves from `untested` to `dev`).

## Iteration 11 (2026-10-23): plumbing for unattended nights and days

**Why.** The owner asked for the experiment to run on its own until the goal. Three gaps: the queues were empty (nothing would have run
tonight), job P could overrun the window, and nothing did the daytime part (write-up, next step, next queue) without a session started by hand.
**Built.** (1) `agent_proposals.py --until HH:MM`: stops at the window end, writes `cut.json`, exits 3 (no checkpoint, so a cut bench starts
over). (2) `nightly.sh`: one stop check for window and disk (`MIN_FREE_GB`, default 3; the night host had 5 GB free today), `--until` passed to
the bench, and `runs/last-night.txt` with one line per item (ok / stopped / cut / failed, nothing ran). (3) `scripts/night-sync.sh`
status / pull / push between the day host and the night host (git bundles over ssh, refuses while a night job runs or when the night host has its own commits).
(4) `docs/daily-loop.md`: the daily pass and the road to the verdict; `CLAUDE.md` points to it and no longer says there is no remote.
(5) A daily scheduled task on the day host runs that pass (outside the repo, set up by the owner's request).
**Tested.** Scripted-agent bench runs to the end and, with `--until` one minute ahead, stops after 2.2 of 30 days with exit 3; stop check
gives "window over" and "disk low" in the right cases; `night-sync.sh status` and `pull` against the night host.

## Night 2026-10-23/24: nothing ran (disk low on the night host)

**Run.** `night-p3` (job P, dev seed 3) was queued. The nightly stop check refused at 23:00: 2 GB free, `MIN_FREE_GB` 3.
**Look on 2026-10-24 (read-only).** The night host's data volume is full outside this repo: 3.2 GB free of 460 GB; the colima VM uses 39 GB,
Ollama models 15 GB, `~/Library/Caches` 8.6 GB. This repo's `runs/` is 30 MB, so the runs did not fill it. Free space went from 5 GB
(2026-10-23) to 2-3 GB without a run, so something outside the experiment is writing. Deleting anything on the night host is the owner's call;
nothing was deleted and the guard was not lowered.
**Decision.** `night-p3` stays queued; it starts tonight only if the guard sees at least 3 GB at 23:00. Asked in the report.

Night 2026-10-23/24: no finding (nothing ran).

## Iteration 12 (2026-10-24): C3 recovery-time scoring (road step 2), dry run on dev-s3

**Why.** Road step 2 (backlog 1, C3/C6). The C6 ratios per phase existed (`--base`, iteration 2); C3 had no code at all.
**Built.** `skylink.analysis --recovery --arm <arm> --seed <seed>`: recovery time per event (front and step onsets, drift ends, link-ups
from the Python twin of the link chain), median per stream, model, horizon and event kind, and the pre-registered rule (best model,
median <= 15 min). Choices the C3 text leaves open, fixed before any C3 number was seen: the steady state is the median of the 5-min
rolling MAE over the 30 min before the event; "stays" means up to the end of a 60-min look window, cut at the next event on the stream;
an event that never recovers is censored (infinitely slow in the median); for an outage, the 30 min before the link went down (the base
arm has no real-time forecasts during the outage; the first dry run measured before link-up and could score only 10-12 of 27 outages,
fixed). 5 tests.
**Dry run, dev-s3 (`reports/dev-s3-c3.md`).** Edge arm: drift ends and fronts (pressure, 3) recover in under a minute;
steps pass on wind and solar (3 each), fail on temperature (1 step) and vibration (2). Base arms after link-up (25 outages): horizon 1-5 s
and 3600 s recover in 1-8 min; 30 s to 10 min take 15-56 min (fail). The three strategies give the same medians to the minute.
**Read honestly.** (a) The edge arm is a built-in control at the link-up instants: it never sees the outage, yet the rule "fails" there on
temperature 60/600 s (40-44 min) and vibration (48-50 min). A 5-min rolling MAE of a noisy, diurnal stream leaves a band of +25 % around a
30-min median for long stretches, so the metric has a large noise floor and part of every failure is not the event. (b) "Best model" is the
minimum over 10 models of noisy medians, which favours passes; the winners are often the baselines (seasonal naive, persistence).
(c) 1-5 events per kind except outages. (d) Identical strategy medians fit iteration 2: the strategies differ in coverage, not accuracy.
**Seeds 1-2 too.** `dev-s1-drift` and `dev-s2-drift` (2026-10-18/19) postdate the base arms, so C3 ran on them as well (light queries,
daytime). Rows passing at link-up (stream x horizon, best model, 19 rows): edge control 13 / 15 / 12 on seeds 1 / 2 / 3; base arms 4-6 on
every seed and strategy (arrival 4 / 4 / 5, sorted 5 / 4 / 5, ignore 5 / 6 / 5; 16-33 outages per seed). So the outage does slow recovery
well beyond the noise floor, and no backfill strategy fixes it: after link-up all three see the same live data. Caveat: the base arms have
3 models, the edge 10, so part of the gap is the smaller choice of "best model".
**Decision, before any locked run.** (1) C3 "best model" reads as C1 does: the best River model; persistence and seasonal naive are
reported but not eligible. To be applied in the verdict pipeline (road step 4). (2) The verdict reports the edge arm's result at the same
link-up instants next to the base arm, as the control; the pass rule stays as pre-registered. No threshold changed.

## Iteration 13 (2026-10-24): job R, retrospective review (C5d), rules arm on dev seed 3

**Why.** The owner's idea: instead of having models select (job P: "lift not shown"), use them to analyse results after the fact.
Pre-registered first as C5d in the Amendments of `docs/success-criteria.md` (35e44f5), with H10, before any job-R code or number.
**Built.** `skylink.agent.review`: one-hour windows of event time holding the job-T alerts (same 3495 alerts on seeds 1-3), each with
hindsight numbers from the full event-time series (event-time z at the alert second, width above 4 sigma, later levels, flat-run length,
missing seconds, inside an outage); R0 (job-T rules) and R1 (hindsight rules); a report schema for model methods (labels, fault streams,
80-word summary; R4 gets the R1 labels and may only override with a reason); a summary check in code (word cap, alert ids exist, every
number in the input or a count of the report's own labels); scoring with window bootstrap and paired difference vs R1.
`scripts/review_eval.py` build / run / report (R2-R4 through mcp-minions). 6 tests; a fake-model dry run exercised R2-R4 and the check
caught an invented number.
**R1 thresholds, seeds 1-2 only** (2337 alerts, grid of 750 settings): flat run >= 60 s -> fault; event-time |z| < 2 -> artefact; at most
1 s beyond 4 sigma -> fault (spike); wind |z| >= 10 -> fault (a gust is at most about 2.6x). 0.915 on seeds 1-2 (0.928 / 0.895 per seed),
R0 0.534. A 2 h step-offset test was in the first draft and dropped: it fired on solar clouds and diurnal change, best with it off.
Frozen and committed (ac3598c) before seed 3 was scored.
**Result, seed 3** (`r-rules-s3`, 40 windows: all 24 windows with artefacts plus 16 random, 326 alerts, 97 artefacts):

| method | macro-F1 [95% CI] | fault-stream P / R | summary valid |
|---|---|---|---|
| R0 job-T rules | 0.677 [0.557, 0.775] | 1.0 / 0.333 | 1.0 (template) |
| R1 hindsight rules | 0.943 [0.902, 0.973] | 0.861 / 0.939 | 1.0 (template) |

On all 1158 seed-3 alerts: R0 0.709, R1 0.925.
**Read honestly.** H10's first part holds on dev: R1 >= 0.85. The artefact class is nearly free in hindsight (an alert the true-order
series does not show), which the 2-min triage could never see. The C5d lift bar is +0.05 over R1, about 0.99, so R2 and R3 can at best
tie; the live question is R4 (rules label, model writes, checked in code). One seed, the thresholds came from the other two.
**Not run: the model arms.** The day host was on battery all afternoon (the local-model rule: no model on battery). Ready to run when it is on
power: Qwen3-14B and gemma-4-e4b, 12 windows, R2-R4, under 30 min (context >= 12288 needed: the largest window is about 19k characters).
**Decision.** Recipe section 5 updated (`dev`, rules only). Model pilot next time the day host is plugged in; the full 40-window run needs a slot.

## Iteration 14 (2026-10-24): escalation to Claude (C5e), dev

**Why.** The owner's idea: the small model at the edge may escalate questions to a big brain when the link allows; the big brain is
Claude. Pre-registered as C5e (8ba2a52) before code or numbers.
**Built.** `skylink.agent.escalation` (policies P0-P5, link timing from each seed's chain, on-call and daily-pass shore, two-class
scoring with bootstrap) and `scripts/escalation_eval.py`, on stored runs (no new inference). Claude answered the 200 edge questions
blind (renamed, shuffled, no labels), fingerprinted before scoring. 5 tests.
**Result** (`reports/escalation-dev-2026-10-24.md`). Alone: Claude 0.935 [0.90, 0.97], Qwen3-14B 0.761, gpt-oss-20b 0.750, edge
gemma-4-e4b 0.707, job-T rules 0.510. Escalate all to Claude: +0.228 at 100 %, about 156 questions (62 kB) a day. Within the 50 % cap,
best P4/P5 +0.074 [0.022, 0.126] at 36-38 %. Pass rule: **not shown**. With a perfect shore the triggers buy +0.055 (P3) and
+0.108 (P4): the trigger is the limit, not the shore. On call: answer back in 3 min median, 42 min p95; daily pass 12.8 h / 23 h.
**Follow-up, rules sent down** (pre-registered fa0e6cc, after the scores, before the run): Claude's answers are five rules; as code
they score 0.912 [0.901, 0.923] on the 3079 other edge alerts (job-T rules 0.645). Left over: wind both ways, vibration faults.
**Read honestly.** Claude had the station physics text, the local models three examples, so the gap mixes model and knowledge. One
threshold (wind z >= 10) was seen on seeds 1-2 in iteration 13; seed 3 alone scores the same (0.931). Dev only.
**Decision.** Design in `docs/escalation.md`: decide locally, escalate the residue, questions ahead of the backfill, the daily pass as
the big brain for now (no cost), answers come back with rules and examples. H11 partly wrong (see report). Next: a residue trigger on
fresh cases; local models with the same physics text; the teacher loop.

Iteration 14: finding (escalation and the rules-sent-down result change recipe section 5).

## Iteration 15 (2026-10-24): the daily-pass escalation inbox

**Why.** The owner: build the inbox (questions from the night host, answers and rule proposals back via night-sync, handled in the daily
loop). Pre-registered as the C5e inbox run (0433c48): dev seeds 11-30 added for fresh alerts, residue trigger, H12.
**Built.** `skylink.agent.inbox` (ask / check / apply / score), `scripts/escalate.py` (night on the night host; pending, show, check on the
Day host), a nightly step before the simulation queue, `night-sync.sh answers`, daily-loop step 2b, queue `config/escalation-queue.txt`
(e11-e17). Rule proposals go through the daily report and land as code via `push` after the owner's OK; the edge's rules stay frozen
during the run. 4 tests; an end-to-end run on seed 30 (not queued) in a temporary folder: 207 alerts, 91 residue, 40 questions
(all wind: wind fills the budget), 443 bytes each, 3 s; an echo shore applied cleanly with zero gain.
**Decision.** First question night tonight (e11). The first answers go back in tomorrow's pass and are applied the night after.

## Iteration 16 (2026-10-24): job R model pilot, Qwen3-14B (C5d, dev seed 3)

**Run.** day host on power, Qwen3-14B MLX 4-bit at 16k context through mcp-minions (schema-constrained), R3 and R4 on 8 windows
(`r-pilot-q14`; the sample's first 8 are artefact windows, 46 alerts, 19 artefacts), about 2 min per method. Report copied to
`reports/review-pilot-q14-2026-10-24.md`.
**Result.** R1 0.858 [0.747, 1.0]; R0 0.621. **R3** (the model reads the whole hour alone) **0.129** [0.043, 0.272]: far below the
rules and below the 2-min rules. **R4** (rules label, model may override and writes the report) 0.778, -0.081 vs R1 [-0.185, -0.013]:
3 overrides, all wrong; fault-stream precision 0.417 (it names streams as faulty that were not). Summary validity 1.0 for both
(every number and alert id traceable), 15-17 s per window, 410-430 bytes per report.
**Read honestly.** Pilot, 8 windows, one model. Already clear in direction: a 14B model reading hindsight numbers does not label
better than four rules; as a writer it is safe on numbers (the checks pass) but not on claims (fault streams, overrides). H10's
"R3 below R1" holds; "R4 within 0.01 of R1" does not on the pilot. gemma-4-e4b and the full 40 windows stay on the road (1c).
**Decision.** For the recipe (after the full run): the model may word the report, never decide; fault streams come from the rules.

## Iteration 17 (2026-10-24): O1, per-stream menus (first ontology experiment)

**Why.** `docs/slm-backend.md` experiment 1; pre-registered (017f6e1) with H13. Day host on power, one model at a time.
**Result** (`reports/o1-menus-2026-10-24.md`). Qwen3-14B 0.797 -> 0.819, +0.022 [0.007, 0.040]: real but under the +0.03 bar.
gemma-4-e4b 0.762 -> 0.808, +0.046 [0.022, 0.072]: **menus help**. All of the gain is on temp and pressure; the 4B model with menus
matches the 14B model without. H13 holds.
**Read honestly.** One run each, dev cases, examples from the same pool. The menu encodes one fact of the station (no fast real events
on temp and pressure), seen in the data on seeds 1-2 and stated in the simulator's definitions.
**Decision.** Recipe section 5: give small models the station's allowed causes per stream; it is worth about a model size. Next
ontology step on the road: O2 (facts as named predicates) or backlog 1f (physics text), whichever the pass reaches first.

Iteration 17: finding (O1 changes recipe section 5; H13 holds).

## Iteration 18 (2026-10-24): verdict pipeline (road step 4), dry run on dev

**Why.** The owner: do road step 4 now, it is what every later step waits on.
**Built.** `skylink.verdict` (pure: C1-C8 rules, pooling over runs, the section-2 lines, report) and `scripts/verdict.py`
(`collect` on the night host from InfluxDB, one JSON per run; `decide` anywhere). Every choice the criteria leave open is written in the
module's docstring, fixed before any locked run. C3 rows now keep per-event times so seeds can be pooled. 6 tests.
**Dry run** (`dev-dry`: dev-s1-drift, dev-s2-drift, dev-s3; collect 15 min on the night host; `reports/verdict-dev-dry.md`). It runs end to end.
It found two things: (1) model sets differ between dev runs, so a model in one run only was pooled as if seen in all; fixed (a model
must be scored in every pooled run). (2) **C8 voids dev-s2-drift**: raw points are about 18 % short on every stream, a hole from about
2026-01-02 12:00 to 01-04 05:00 of event time (counts per 12 h in the raw bucket). Never checked by hand on that run. Its earlier C3
and C4 numbers came from the forecasts bucket and may carry the same gap; they were dev readings and are not re-done now.
Dev reading on the two good runs (not a verdict): C1 holds (temp, vibration, wind), C2 not measured, C3 fails (pressure steps and
drift ends, solar and vibration link-ups), C4 fails, C5 not run, C6 soft target met, C7 not run.
**Decision.** Road step 4 done. Two inputs added before the locked runs: a 1x C2 run and a C7 replicate. Backlog: find the cause
of the dev-s2-drift hole before the locked runs (a hole in a locked run would void it).

Iteration 18: finding (C8 voids a dev run; verdict pipeline exists).

## Incident found 2026-10-24: the colima VM disk filled and voided dev-s2-drift

**Cause** (backlog 1a). InfluxDB lives on the colima VM's own 40 GB disk, not the host's. On 2026-10-19 at 00:57 UTC (dev-s2-drift
running since 00:31) it logged "no space left on device", restarted at 01:26 and refused Node-RED's raw writes until about 01:57:
about 1.3 days of event time at 60x, the hole C8 found in iteration 18. The nightly guard only looked at the host's disk.
**Now.** The VM disk holds 35 of 40 GB (2.3 GB free): the next 7-day simulation would hit it again, and a locked run would be void.
**Fix in the repo.** Simulations (the only InfluxDB writers) do not start under 6 GB free on the VM disk (`MIN_VM_FREE_GB`); the job P
bench and the escalation inbox still run. `night-sync.sh status` shows the VM disk. Making room (grow the VM disk, or drop old raw data)
is the owner's call; asked.
**Done the same day (owner: "increase to 100 GB and delete data that has served its purpose").** The colima VM disk was grown to
100 GB (stack stopped in the daytime, no job running): InfluxDB volume 99 GB, 59 GB free; dev-s3's raw temp count still equals emitted
(6 042 618). `nightly.sh` starts colima with `--disk 100`. `scripts/drop-raw.sh` deletes the raw sensor points of runs whose purpose is
served, keeping truth events and forecasts; for night-smoke-1, base-smoke-1/2/3, dev-s1, dev-s2 and dev-s2-drift (void). Kept:
dev-s1-drift and dev-s3 (inputs of the verdict dry run).

## Night 2026-10-24/25 results: job P on dev seed 3 (C5b/C5c), and the escalation step failed

**Run.** `night-p3` (seed 3) 23:00-04:03, same bench as p1/p2 (3 days, 1 warm-up, five streams, fixed `lin_lag`, rules twin,
gemma3:4b and qwen3:8b through Ollama). Night host disk 85 -> 84 GB free; VM disk 59 GB free of 98; Influx data 30 GB.
**Result (MAE ratio vs fixed, macro; worst stream).** Rules 0.947 (worst wind 1.000, C5b pass); qwen3:8b 0.970 (worst pressure 1.010,
pass at the 1 % edge); gemma3:4b 1.000 (never switched, fail). Gains again on solar (0.86-0.87) and temp (rules 0.949). C5c: gemma3:4b
p50 11.7 s, 0 invalid; qwen3:8b p50 55 s, p95 151 s, invalid 1.6 %, 68 % of switches accepted, 4 calls hit the 300 s timeout.
**Dev reading of C5b on the triple (seeds 1-3, not a verdict).** Rules twin 0.950 / 0.958 / 0.947, passes on 2 of 3 (seed 2 pressure
1.175). qwen3:8b 0.984 / 0.961 / 0.970, passes on 1 of 3, and only at the edge (pressure 1.079 / 1.168 / 1.010); on every seed it is
0.3-3.4 points behind the rules twin. gemma3:4b 1.000 on all three (a no-op). Wording for the agent arms on dev: "lift not shown";
the smallest model that passes does not exist on dev. H7 ("|delta MAE| < 1 %") is wrong for qwen3:8b against the fixed model
(1.6-3.9 %), right in spirit against the rule: the model adds nothing the rule does not.
**Incident.** `escalation: failed`: `score()` wrote `summary.json` into `runs/escalation/`, which does not exist before the first night
asks anything, so e11 was never asked. Fixed (4fd6a2d, test added); e11 is asked tonight. The inbox run starts one night late.
**Decision.** Road step 1 done. Recipe section 5 updated to seeds 1-3.

Night 2026-10-24/25: finding (C5b dev reading on three seeds: the rules twin passes on 2 of 3, qwen3:8b on 1 of 3 at the edge; recipe claim changed).

## Iteration 19 (2026-10-25): job R model arms, gemma-4-e4b and R2 (road 1c, C5d pilot)

**Run.** day host on power, LM Studio, 16k context, one model at a time, about 25 min in all; the same 8 windows as iteration 16
(`reports/review-pilot-g4e-2026-10-25.md`). gemma-4-e4b R3 and R4, then R2 for gemma-4-e4b and Qwen3-14B.
**Result.** R1 0.858. gemma-4-e4b: R3 0.229 (-0.63), R4 0.858 (no override, so equal to R1; fault-stream precision 0.333, recall 0.8),
R2 0.801 (-0.058 [-0.330, +0.055]). Qwen3-14B R2 0.621 (-0.238 [-0.516, -0.112]): its labels are exactly R0's (16 / 29 / 1), so per
alert it follows the outage cue and ignores the hindsight numbers. All summaries valid, 4-11 s per window for the 4B model.
**Read honestly.** Pilot, 8 windows, one run each. Both sizes now point the same way: a model reading the whole hour alone (R3) is far
below the rules; per alert (R2) it is at best level with them; as writer on top of the rules (R4) the 4B model kept R1's labels
(so "safe as report writer" on the pilot, 1.0 validity, 0 change) while the 14B model's overrides cost 0.08. Fault streams written by
either model are worse than the rules' (precision 0.33-0.42 vs 0.83). The smaller model was the better writer here because it did less.
**Decision.** Next on 1c: the full 40 windows in chunks (`--until`), R2-R4 for both, about 30 min a pass. Recipe: fault streams come from
the rules, the model writes words only.

Iteration 19: finding (job R pilot on two model sizes; recipe claim on the model as writer changed). Open ideas: 20 (BACKLOG.md items and sub-items, 0 not counted).

## Iteration 20 (2026-10-25): job W, slow degradation of the radar pedestal bearing (C9)

**Why.** Owner's concern: an online learner adapts to slow wear and never alarms. Pre-registered first (C9, then an amendment that
made the vibration stream the radar pedestal's accelerometer and let wear grow the 12 rpm line too; the first run, on the old
definition, was deleted unread). Offline on the day host, dev seeds 1-3 and 41-60, each with a healthy twin, 21 days, a few minutes.
**Result.** Arm (b), frozen reference: detection 18 of 23 (0.78, bar 0.90), median delay 4.1 d, hold 0.945, vibration false alerts 0
per day: "not shown" on detection alone. (b') identical. Arm (a): 7 of 23 runs had 1-3 wear-only alerts (11 in all, 3 by chance the
other way), alerts fell a median 35 % in wear runs, its one-step error rose to 1.79x the twin. Report: `reports/wear-dev-2026-10-25.md`.
**Read honestly.** Every miss has vibration sensor faults inside the 2-day reference window: the reference learned a broken normal.
The comparison idea works when its reference is clean; taking the first 2 days blindly does not. H14 wrong by the letter on arm (a)
(it flags a few times), right in substance (an operator would not see it, and wear makes the detector quieter).
**Decision.** Rule unchanged. Backlog: a checked reference, pre-registered on fresh dev seeds 61-80. Recipe section 3 updated.

Iteration 20: finding (C9 dev reading; recipe claim on wear added). Open ideas: 21 (BACKLOG.md items and sub-items, 0 not counted).

## Backlog triage (2026-10-25, with the owner)

**Why.** The stop rule needs every idea tested or written off; about 20 were open. **Done.** 7 closed as already done, 10 written off
with reasons (in `BACKLOG.md`), 7 kept; road steps 1d and 3 updated. The wear follow-up (checked reference) moved to the next
experiment. **Decision.** Remaining work: the locked verdict and its inputs, the C5b CI, job R's 40 windows, the inbox read-out,
knowledge-or-model, the teacher loop, ARF cost.

Triage: no finding (backlog only). Open ideas: 7 (BACKLOG.md, Open).

## Nights 2026-10-25/26 to 2026-10-28/29, and the pass of 2026-10-29

**Incident: no daily pass from 2026-10-26 to 2026-10-28.** The night host stayed on the code of 2026-10-25 06:33 (15 commits behind)
and nothing was queued after the first night, so the last three nights ran only the escalation step (`nothing ran` otherwise). The
inbox questions of e11-e14 waited unanswered. Not found why the passes did not run (the day host is often off); noted, not worked around.
An uncommitted one-line wording change in `scripts/night-sync.sh` (not made by this pass) is left as it was.
Disk: night host 108 GB free, Influx data 40 GB, VM disk 50 GB free of 98.

**Night 2026-10-25/26: `dev-c2-1x` and `dev-s2-r`.** Why: road 4a (a 1x run for C2) and a replacement of the void dev-s2-drift.
Result: `dev-c2-1x` (seed 3, 2 h at 1x, 23:00-00:59) finished, 3570 posts; `dev-s2-r` (seed 2, 7 d at 60x, 00:59-04:39, 3 h 40 min)
finished with the same chain hash as dev-s2-drift (f421e217...): the simulator replays a seed exactly, across a week of code changes.
Read honestly: C2 is not measured yet (needs `verdict.py collect --c2-run` on the night host) and dev-s2-r's C8 (no raw hole) is not
checked yet. The measured 3 h 40 min means two 7-day runs do not fit one night: the locked runs take about six nights, not two.
Decision: the collect now runs at night from a queue (below); both checks are read tomorrow.

**Escalation inbox (C5e).** e11-e14 answered blind from the facts and the station physics (gust 3-15 s, spike 1-3 samples, stuck =
flat, step = offset for hours; drive kicks 2-8 s): 150 answers, 111 real_event, 39 sensor_fault, 18 kept as examples, all pass
`check`. Agreement with the edge's label: 137 of 150; I differ mostly on wind alerts with z >= 10 that hold 3-7 s (I read gusts) and
1-2 s jumps inside partly flat stretches (I read a frozen sensor). Truth not looked at. Sent with `night-sync.sh answers`.

**Built.** (1) `nightly.sh` works through `config/verdict-queue.txt` after the simulations (finished runs only, done when the files
exist), so a locked run is collected the night it ends; sandbox-tested with stubs. (2) The paired bootstrap CI of the C5b macro MAE
ratio (`jobs.macro_ratio_ci`, hours resampled jointly across streams and arms); `c5b_check` requires its upper end < 1 when the bench
has per-hour sums, which `agent_proposals.py` now stores. The dev job P readings stay point readings (no per-hour sums); recipe says so.
Road 1c (job R, 40 windows) skipped: the day host is on battery.
**Tonight.** `dev-s1-r` (seed 1, 7 d, 60x: a replicate of dev-s1-drift on the new code; its hash must be 91d31f49...), then
`verdict collect dev-r` (dev-s2-r, dev-s1-r, C2 from dev-c2-1x). Escalation e15 asked.

Night 2026-10-25/26: no finding (runs done, nothing scored yet). Nights 2026-10-26/27 to 2026-10-28/29: nothing ran (no pass, empty queue).
Open ideas: 6 (BACKLOG.md, Open).

## Night 2026-10-29/30, and the pass of 2026-10-30

**Look.** Night host on f8676bf (this repo's HEAD), no missed passes. The uncommitted one-line wording change in
`scripts/night-sync.sh` (not made by a pass) is still left as it was. **Disk:** night host 106 GB free at 23:00, 17 GB at 02:53,
24 GB now; Influx data 49 GB (+9), VM disk 40 GB free of 98. The run outputs in the checkout are 106 MB, so about 70-80 GB went
somewhere outside this repo during the night; not looked into (outside the checkout), reported to the owner.

**`dev-s1-r`** (seed 1, 7 d, 60x, 23:00 to about 02:40). Why: replicate of dev-s1-drift on the new code (C7 dry run) and a second
good run for the verdict dry run. Result: finished, chain hash 91d31f49... equal to dev-s1-drift's, 301 558 posts. Read honestly: the
simulator replays a seed exactly on two seeds now, across 11 days of code changes.

**`verdict collect dev-r`, then `decide` on the day host** (dev-s2-r, dev-s1-r; C2 from dev-c2-1x; `reports/verdict-dev-r.md`).
Result: **C8 ok on both runs** (no raw hole after the VM disk fix). **C2 measured for the first time and holds**: mean 0.024 core,
max RSS 257 MB, p99 step 21.8 ms (budget 0.5 core, 512 MB, 50 ms), compression >= 60x. C1 holds (temp, vibration, wind), C3 fails
(pressure front and step, solar, vibration link-ups), C4 fails, C6 soft target met, C5 not run. **C7 dry run** (scratch copy only,
not kept): dev-s1-drift vs dev-s1-r as a replicate pair, hash equal, max per-model MAE change 0.00 %, so the `--replicate` path works
end to end. Read honestly: two dev seeds; the footprint is the River service only at 1x (model servers excluded by C2's definition),
about a twentieth of the budget. This is a dev reading, not the verdict.
**Decision.** Road step 4 done: both inputs the dry run found missing now exist. Road step 5 starts tonight.

**Escalation inbox.** e11-e14 applied at night (150 answers, 0 rejected). e15 answered blind with the same signatures as e11-e14
(vibration excursions of 1-2 s are drive kicks; one huge 1 s value is a spike; wind holding >= 3 s or rising is a gust; a strong
wind jump of 1-2 s with no build-up is a spike): 40 answers, 35 real_event, 5 sensor_fault, 2 kept as examples; `check` passes;
34 of 40 agree with the edge (I differ on six wind alerts the edge calls faults that hold 3-5 s or build up). Truth for e15 not
looked at. Honest note: the pooled line of e11-e14 in `summary.md` was seen before e15 was answered (it is printed with the
per-night table); it is not read as a result until 5 nights, and the e15 answers follow the earlier rules unchanged.

**Locked run 1 of 6 queued: `locked-101`** (seed 101, 7 d, 60x, `config/scenario-default.toml`, about 3 h 40 min), then
`verdict collect locked` (C2 from dev-c2-1x, the designated 1x run). One locked run a night, so none is cut and resumed across a day.
Disk: a 7-day run adds about 10 GB of Influx data; 24 GB free covers it, and C8 voids the run if the disk fills anyway.
Not done: road 1c (job R, 40 windows); the day host is on power, but this pass kept to one change (starting road step 5). Next pass.

Night 2026-10-29/30: finding (C2 measured and holds; recipe section 7 gets a measured night-host footprint; C7 and C8 shown working on dev).
Open ideas: 6 (BACKLOG.md, Open).

## Docker VM off by day (2026-10-30, branch `claude/docker-day-off-840336`, not merged, not on the night host)
**Why.** The night host's colima VM held about 1.5 GB of RAM (VM process 1.42 GB, helpers about 0.12 GB; read-only `ps` on 2026-10-30
15:53, idle containers) around the clock, in a machine that also runs larger local models in the 06:00 and 22:00 windows. Owner approved
building an on-demand VM; the sync and the daemon change wait for the owner.
**What.** `scripts/vm.sh` (up / stack / down / lease, bounded waits for Docker and InfluxDB health). `nightly.sh` starts the VM after the
window check and stops it from its EXIT trap (switch `VM_STOP_AFTER_NIGHT`, default on), never under a lease or a running sim, agent,
verdict or escalate job. A failed cold start is a `failed:` line in `last-night.txt` plus a row in `night-log.tsv`. The night writes a
`vm disk at end` line before stopping so the disk watch still works by day. `se.skylink.colima` (KeepAlive) is retired by the installer;
the template is deleted; nightly plist gets `AbandonProcessGroup`. VM disk is 100 GB everywhere (the template said 40). `night-sync.sh
status` says `VM off`; `drop-raw.sh` starts the VM itself. Also fixed an apostrophe in a `${NIGHT_HOST:?...}` message that made
`night-sync.sh` fail on bash 3.2 (the main checkout has the same one-line edit uncommitted; same wording).
**Read honestly.** Tests use stubs for docker and colima: the real cold start, the real `colima stop` time and the launchd behaviour of
the new daemon set are not verified. Results: no change to any threshold, metric, queue or locked seed; River and Node-RED state is
rebuilt on `/config` at every run start and resume, so a cold container equals the reset that already happens. Timing: 1-3 minutes of the
23:00 window go to the start; first minutes run with cold caches (see `docs/vm-on-demand.md`).
**Decision.** Branch waits for the owner: merge, `night-sync.sh push`, then the admin step in `ops/README.md`. (Merged to main 2026-10-30; pushed by the pass of 2026-10-31.) The coding bench in
`mcp-minions` must start and lease the VM itself (`docs/vm-on-demand.md`).

## Night 2026-10-30/31: `locked-101` stopped by a full host disk, the Docker VM's disk broke (pass of 2026-10-31)

**What happened.** The night started at 23:00 with 36 GB free on the night host, on code 66d0b9c. Escalation e15 was applied and e16 asked.
`locked-101` (locked seed 101, run 1 of 6, logged here as a locked-seed run) started and at 23:37 crashed writing its checkpoint:
`OSError: [Errno 28] No space left on device`. `last-night.txt`: `sim locked-101: stopped`, `stop: disk low (0 GB free, need 3)`,
`end 23:37, 0 GB free`. The checkpoint on disk is intact JSON at block 1774 of 10080 (17.6 % of the run). No result of this run was read.
**The VM did not survive it.** At 06:28 `docker exec` into InfluxDB and `colima ssh` both fail with `input/output error`, `colima status`
fails, InfluxDB and Node-RED report `unhealthy`, and the VM's data disk file has not been written since 23:37. The VM process still runs,
which is why `status` said `VM off`: that message was wrong (fixed, below). InfluxDB's data, including every earlier run, could not be
checked. Nothing was restarted: `CLAUDE.md`, the task rules and the owner's "keep the raw data" leave that to the owner.
**Where the space went (read-only, not proved).** The host used 424 GB of 460 while files add up to about 230 GB (VM disks 90 GB). The VM
disk files and `.ollama` are included in Time Machine, and 18 hourly local snapshots exist. Leading explanation: the snapshots keep every
block of the VM's disk file that gets rewritten, so a run costs far more on the host than its 10 GB of database. It fits the 70-80 GB
"somewhere outside this repo" of 2026-10-29/30 (106 to 17 GB). Free space came back to 9 GB by 06:27 without any action here. A local
snapshot covers the whole volume, so excluding the VM disk from backups alone may not fix it.
**Why the guards missed it.** (1) `MIN_FREE_GB` is checked between runs, never inside one. (2) A 24 GB margin was assumed last pass from the
10 GB of Influx growth, although the same entry recorded the 89 GB fall: that was my error, and it put a locked run at risk.
(3) `vm_reason` treated an unreadable VM disk as fine, so tonight's old code would have resumed `locked-101` against the broken stack.
**Read honestly.** C8 will very likely void this partial run: points after the VM lost its disk, or still in the Node-RED buffer, are gone.
It cannot be checked until the VM answers. The seed itself is not spent, because no outcome was seen; whether `locked-101` restarts
clean is the owner's call, since it touches a locked seed and a restart needs its partial raw data handled.

**Fix in the repo (no threshold, metric or locked seed touched).** `nightly.sh`: a simulation does not start under `MIN_SIM_FREE_GB`
(100, from the 89 GB night) or when the VM disk does not answer. `skylink-sim run --min-free-gb` (nightly passes `MIN_RUN_FREE_GB`, 10)
stops at a block boundary; a test shows stop and resume give the chain hash of an unbroken run. `night-sync.sh status` now prints
`VM NOT ANSWERING` in this state. `locked-101` is commented out of `config/queue.txt`. 119 tests pass.
**The push.** This also brings c161139 (VM on only at night), merged by the owner, to the night host for the first time. With the VM as it
is, tonight's `vm.sh stack` should fail on the unhealthy InfluxDB and end as a `failed:` night; `se.skylink.colima` still runs until the
owner's admin step. Stub-tested only, as before.

**Tonight.** Nothing that writes. With the VM broken and 9 GB free every simulation is refused, including the fallback's `dev-s3-r`. The
queue has no other job that fits a broken stack. e16's answers wait on the night host.

**Escalation inbox.** e15: 34 of 40 agreed with the edge before, now scored (`summary.md`): answer accuracy 0.9, final F1 0.935.
e16 answered blind from the facts, with the same signatures as e14-e15 written down as a short script and then read through: 40 answers,
34 real_event, 6 sensor_fault, 2 kept as examples, `check` passes, 38 of 40 agree with the edge. Truth not looked at.
**C5e, pooled read after 5 nights** (`reports/escalation-inbox-2026-10-31.md`): edge F1 0.866, final 0.898, gain +0.032 [0.019, 0.047],
19 fixed, 0 broken, 190 answers at 0.768 against 0.668 for the edge on the same alerts. Meets the rule (>= +0.02, CI excluding 0): residue
escalation pays on dev. The CI's lower end is just under +0.02; H12 guessed +0.01 to +0.03.

**Minions.** `summarize_file` on `nightly.log` got the error right and the story wrong (it called this a final checkpoint after finished
calculations; the run was 17.6 % in): not used, every number here comes from the logs and scripts.
No missed passes. Disk: night host 9 GB free; Influx data and VM disk unknown (no `vm disk at end` line, old code, VM not answering).

Night 2026-10-30/31: finding (C5e residue escalation pays on dev; a run can cost the host far more disk than its database grows). Incident: disk full, `locked-101` stopped.
Open ideas: 6 (BACKLOG.md, Open).

## Iteration 21 (2026-10-31): job R on 40 windows, gemma-4-e4b (road 1c, C5d)

**Run.** Day host on power, LM Studio, 16k context, about 30 min in all, R2-R4 on the 40 windows of seed 3 (326 alerts, 97 artefacts).
**First run, void for R3 and R4.** Every window came back invalid, F1 0.0: `MINION_NOT_IN_SOURCE` on the required `summary`. `extract` in
mcp-minions now refuses a required value that is not in the source, and a summary is free text. The tool, not the model. Fixed here:
`summary` and an override's `reason` are no longer required in `review.report_schema`; `summary_check` still judges the summary. R2 uses
`classify` and stood. R3 and R4 were rerun (`r-full-g4e-b`, 0 invalid). The first run is kept in `runs/`, not in the report.
**Result** (`reports/review-g4e-40-2026-10-31.md`). R1 0.943 [0.902, 0.973], R0 0.677. gemma-4-e4b: R2 0.781 (-0.162 [-0.230, -0.102]), R3
0.197 (-0.746 [-0.818, -0.664]), R4 0.943 (+0.000), 0 overrides, fault-stream precision 0.509 against R1's 0.861, summaries valid 0.975.
**Read honestly.** One model, one seed, one run each, and the schema changed between pilot and this run, so a summary may now be left out
(none was missing enough to matter: 0 invalid). R4 equals R1 only because the model changed nothing, so it shows safety, not lift.
The direction of the 8-window pilot holds on 40 windows. Qwen3-14B on 40 windows is still open.
**Decision.** Recipe unchanged in substance: the model may word the report, never decide; fault streams come from the rules.
**Same risk in job P, not fixed today.** `PROPOSAL_SCHEMA` and `EXPLAIN_SCHEMA` in `src/skylink/agent/jobs.py` require free-text `reason` and `evidence`.
If the night host's mcp-minions has the same check, every job P proposal fails and reads as "no lift". Nothing queued uses it, and it cannot be
tried live today. Road step 5 now says to check it on a dev seed before the locked C5a/C5b.
Open ideas: 6 (BACKLOG.md, Open).

## Iteration 22 (2026-10-31): cold storage for raw data (branch claude/cold-export)

**Why.** The disk filled on 2026-10-30 and `locked-101` stopped. The owner decided on 2026-10-31 to keep raw data on cold storage and
not delete it. That replaces his 2026-10-24 line "keep the Influx raw data, but watch it".
**Rule.** `docs/daily-loop.md` ("Raw data retention") and `CLAUDE.md`: retention goes by run. Scored, C8 passed, exported and verified,
then drop. Dev: export then drop. Locked: stay until the locked verdict is written, then export plus a second copy. Void or partial:
the owner decides. Summaries, configs, truth events, reports and the journal are kept forever; forecasts until the final report.
**Code.** `src/skylink/coldexport.py` and `scripts/cold-export.sh <run> [--allow-locked]`; `--verify <run>` checks an export offline.
Per stream one zstd Parquet file (pyarrow, new dependency), `manifest.json` with per-stream counts, `SHA256SUMS`. The query runs in
one-hour windows and each window is one Parquet row group, so memory does not grow with the run. The export is built in a hidden
`.partial-*` directory, re-read, compared with `summary.json` (`emitted` minus `overflow_dropped`, the C8 form) and checksummed, then
renamed; the rename is the only step that makes it look finished. Refuses: Cold not mounted, run not finished, `locked*` without the
flag, existing export. Same VM lease pattern as `drop-raw.sh`. `drop-raw.sh` now verifies each run's export offline first and refuses
before it touches the VM; its two scripts append (not prepend) `/opt/homebrew/bin` to PATH so test stubs win.
**Tests.** 15 new, 134 in all pass: fake query source, interrupted export, count mismatch, missing volume, corruption, summary drift,
`drop-raw.sh` refusal and success paths with stubbed docker and vm.sh.
**Not tested live.** Flux queries and CSV parsing of `InfluxSource` against a real InfluxDB (the VM is down), real USB volume and mount
check, export wall time and file size on a real run (no estimate made), `cold-export.sh` end to end with the VM lease. A first real
export of a small dev run should be the first live test, with `--verify` after. Nothing was run on the night host, nothing deleted.
Open ideas: 6 (BACKLOG.md, Open).

## Recovery 2026-10-31: VM restarted by the owner's go, data checked, first cold export

The owner cleared the host's local snapshots (11 to 101 GB free, which supports the snapshot explanation of the night entry) and told Claude to
restart the VM. The VM's data disk mounted after journal recovery and is flagged for a filesystem check, not yet run. On start InfluxDB began a full
compaction at about 3 GB a minute on the host, so the stack was stopped until the space was back, then started under a free-disk watch.
Point counts of all 12 dev runs against `summary.json`: 11 match exactly on every stream; `dev-s2-drift` is 18 % short, the known hole of 2026-10-19.
`locked-101` was not read. First live cold export: `base-smoke-1`, 516 641 points, counts and checksums verified, 3.1 MB. No raw data was dropped.

## Decision 2026-10-31: `locked-101` void, restart as `locked-101r`
Owner's call. The partial run is void by infrastructure, with no outcome read (amendment in `docs/success-criteria.md`). Not queued yet: first free the host to 100 GB, then the VM filesystem check. `cold-export.sh` refuses unfinished runs, so storing the void partial on cold storage needs a small addition, and its points stay in InfluxDB until then.

## Pass 2026-11-01: an empty night, its causes fixed; job R on Qwen3-14B, first chunk

**Night.** Nothing simulated. The night host had 35 GB free at 23:00 (a simulation needs 100), and `locked-101r` is still commented out. The fallback did not run because the failed collect below counted as work. No missed passes.
**Disk.** Night host 35 GB free (101 GB after the owner cleared snapshots on 2026-10-31). Influx data 51G; VM disk 39 GB free of 98. Read-only look: 19 Time Machine local snapshots, oldest 2026-10-31 10:26, newest 2026-11-01 05:55; the VM's data disk holds about 92 GB on the host while the VM uses about 59 GB. So 66 GB went in a day with no simulation, only InfluxDB compaction and exports. That fits the snapshot explanation (backlog 3) and still does not prove it.
**Incident 1, escalation inbox failed:** `ModuleNotFoundError: No module named 'jsonschema'`. `nightly.sh` ran `escalate.py` without `--extra agent`; on the night host's venv the agent extra is gone (`jsonschema` and `mcp` missing, `pyarrow` present), most likely since the cold-export dependency was synced. Not proved. Fixed: the inbox runs with the extra (test). No new questions this pass, e17 waits for tonight.
**Incident 2, the collect tried the void run.** The night host still ran 9cceb4b: the pass's void commit never reached it, so `verdict-queue.txt` still named `locked-101`. `verdict.py collect` read that run's `config.json` and then crashed on the missing `summary.json`, before any query. No outcome was read and nothing was written under `runs/verdict/locked/`. Locked-run log: `locked-101` config read once, no score. Fixed: the queue names `locked-101r`, `verdict.py` refuses void runs, and `nightly.sh` no longer collects a label with no finished run (the C2 branch started it). Tests.
**Why 362d1cd did not ship.** It was committed at 16:42 on 2026-10-31 and no push followed. This pass's push carries it.
**Job P schemas.** Same fix as job R: free-text `reason` and `evidence` are no longer required in `PROPOSAL_SCHEMA` and `EXPLAIN_SCHEMA`. Road step 5's check is queued as `p1-ci` (below); not yet shown to work live.
**VM during long offline work.** `nightly.sh` now stops the VM before the proposal bench. The bench needs no InfluxDB, and a compaction running for six hours beside 35 GB free is the way the VM's disk broke (test).
**Job R, Qwen3-14B, first chunk** (`reports/review-q14-40-2026-11-01.md`, day host on power, 16k context, 33 min, stopped at the budget). R1 0.943 [0.902, 0.973]. R3 on 40 windows 0.119 (-0.824 [-0.870, -0.763]), fault precision 0.306, summaries valid 0.925. R4 on the first 32 windows 0.91 (-0.028 [-0.071, -0.003]), 6 overrides, fault precision 0.524. R2 not started.
**Read honestly.** One model, one seed, one run, and R4 is a partial set compared on its own 32 windows. The overrides made the labels worse, as in the pilot, and the CI's upper end only just misses 0. R4's summary valid 0.0 is not a quality result: all 32 replies left out `summary`, because the field has been optional since 2026-10-31 (gemma-4-e4b kept writing it, 0.975). So the schema fix cost this model its summaries, and that part of R4 needs a different call, not a retry.
**Decision.** Recipe unchanged in substance: the model may word, never decide. Next chunk: R2 on 40 windows, then R4 with the summary asked for in a second call.
**Minions.** Used `route_task`; the night's logs were short enough to read directly and older journal parts were not needed, so no `summarize_file`.

Night 2026-10-31/11-01: no finding (the night itself; the day's job R chunk did add to the recipe). Incidents: disk low for a simulation, escalation failed, collect failed.
Open ideas: 6 (BACKLOG.md, Open).

## Pass 2026-11-02: job P works again and passes nothing new; the rules' C5b now carries a CI

TLDR: Read `p1-ci` and answered the inbox, because road step 5 needs job P checked before locked runs; schema fix holds, the model arms still add no lift, and the locked runs stay blocked on disk.
**Night.** `p1-ci` ran offline, about 23:00 to 04:38, VM stopped. Inbox: e16 applied (0 rejected), e17 asked. No simulation: 93 GB free at 23:00, under the 100 GB bar, and `locked-101r` stays commented out. No missed passes. Both 2026-11-01 fixes held: escalation ran, the collect did not start.
**Disk.** Night host 88 GB free now (90 at 04:38). Influx data 51G; VM disk 39 GB free of 98. Free space rose from 35 GB (2026-10-31 23:00) to 93 GB (2026-11-01 23:00) with nothing deleted by a pass or night job; whether the owner cleared anything is unknown. Fits old snapshots expiring (backlog 3), proves nothing.
**Job P, `p1-ci`, seed 1, 3 days** (`runs/night/agent/proposals-p1-ci.txt`). Why: first run after the schema fix, and the first with the paired CI. Result: rules macro ratio 0.9498 [0.9366, 0.9631], C5b pass, worst stream wind 1.0. gemma3:4b 1.0 [1.0, 1.0], no switch on any stream, fail. qwen3:8b 1.0021 [0.9787, 1.0245], worst pressure 1.0842, fail. C5c: qwen3:8b invalid 0.008, p50 56.7 s, p95 145 s, 79 accepted, 40 rejected, 17 rollbacks; gemma3:4b invalid 0.0, p50 7.9 s.
**Call log.** Only 2 invalid rows in 250 proposals, both `MINION_BACKEND_ERROR` on the 300 s timeout (calls 207, 234). No row refused for a missing free-text field, so road step 5's check of job P passes.
**Read honestly.** One seed, 3 days. The older seed 1 reading had qwen3:8b at -1.6 % and the rule at -5.0 %. The rule repeats at -5.0 %, the model does not (+0.2 %, CI spans 1). So that -1.6 % was run-to-run noise of the model, and its old readings on seeds 2 and 3 should be trusted less too.
**Decision.** Finding: the rule's C5b pass now has a CI on seed 1 and the model's point gain on that seed did not repeat. Recipe updated. `p2-ci` queued to get the same reading on seed 2.
**Escalation.** e16: edge 0.862, final 0.883, answers 0.825, 2 fixed, 0 broken. Pooled 6 nights (939 alerts): edge 0.867, final 0.897, gain +0.030 [0.018, 0.043], 21 fixed, 0 broken. e17: 40 answers written blind, check passed, 2 marked as examples. Process slip: `summary.md` was opened before the e17 answers were written, against step 2b's wording. It held e11-e16 only, no e17 row, and e17's ledger was not opened, so the answers stayed blind.
**Job R chunk skipped.** `openai/gpt-oss-20b` sat loaded and idle in LM Studio, not loaded by this pass. The road says one model at a time, and unloading someone else's model is outside this pass. Instead R4's second call is built (`review_eval.word_report`, `review.with_summary`, test, fake-model dry run), not yet run live. Router: `route_task` failed with `MINION_BACKEND_ERROR`, so its `top_model` route says only that Jev is down.

**ARF cost (backlog 6, H8, RQ5)** (`reports/arf-cost-2026-11-02.md`). Why: the job R chunk could not run, and this needs no language model. Seeds 1-2, 2 days, 1 of them warm-up, three streams, day host, two runs side by side. Result: ARF costs 672-1858 us per step over 4 horizons, lin_lag 66-67 us: 10.2-27.7x. Skill: ARF wins on vibration on both seeds (+15 to +17 points at 1 s, +2 to +6 at 5-120 s) and on temp at 1 h (+14 and +3); it loses on wind (-1 to -5) and on temp up to 10 min (-5 to -20).
**Read honestly.** Two seeds, short runs, not on the night host, and trees grow, so a longer run may cost more. H8 as written is off on both counts here: ARF is 1-2 ms, not 5-30 ms, and 10-28x, not 50x; its extra skill is above 3 % on vibration at 1 s and elsewhere. H8 stays as registered; this is a dev reading of it. Complexity paid for the first time, on one stream, at 22-24x the cost.
**Decision.** Backlog 6 closed. Recipe section 2 updated. ARF does not join the locked runs: the scenario is fixed.
**Minions.** `scan_diff` over the pass's commits: only false alarms (dates read as phone numbers, experiment ids, the attribution address). Script scan clean. Logs were short enough to read directly, so no `summarize_file`.

Night 2026-11-01/02: finding (`p1-ci`; ARF cost from the day). Incidents: none in the night; job R chunk skipped.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-03: job P on seed 2 with the CI; Qwen3-14B per alert and as writer with a summary call

TLDR: Read `p2-ci` and ran two job R chunks, because road step 5 wants job P's CI readings and road 1c wants Qwen3-14B's R2 and R4; the model edged past the rule on seed 2 inside overlapping CIs, and the larger model is worse than the 4B one per alert.
**Night.** `p2-ci` ran offline, about 23:00 to 04:56, VM stopped after the inbox. Inbox: e17 applied (40 answers, 0 rejected), nothing left to ask. No simulation: `locked-101r` stays commented out (the VM filesystem check is the owner's). No missed passes.
**Disk.** Night host 127 GB free at 23:00, 126 at 04:56, 128 now. Influx data 51G; VM disk 39 GB free of 98. Above the 100 GB bar for the first time since 2026-10-31; nothing deleted by a pass or night job.
**Job P, `p2-ci`, seed 2, 3 days** (`runs/night/agent/proposals-p2-ci.txt`). Why: the second CI reading after `p1-ci`. Result: rules 0.9577 [0.9181, 0.9943], worst pressure 1.1747, fail. qwen3:8b 0.9514 [0.9209, 0.9778], worst pressure 1.1296, fail. gemma3:4b 1.0, no switch, fail. C5c: qwen3:8b invalid 0.008 (2 timeouts in 250), p50 56.75 s, p95 168.19 s, accepted 0.692; gemma3:4b invalid 0.0, p50 9.7 s.
**Read honestly.** The rule repeats its 2026-10-23 seed 2 reading (0.958, pressure 1.175) to the third place, as it did on seed 1. The model moved from 0.961 to 0.951, a point, and now sits a point ahead of the rule at the point estimate; the CIs overlap almost fully and no paired model-vs-rule CI exists. Both fail C5b on pressure. One run per seed.
**Decision.** Finding: the recipe's "the model is behind the rule on every seed" no longer holds on seed 2; recipe updated. Use the rule stays the advice (same gain, a minute per call, no CI separation). `p3-ci` queued to finish the set.
**Escalation.** e17: edge 0.812, final 0.891, answers 0.775, 9 fixed, 0 broken. Pooled 7 nights (1076 alerts): edge 0.86, final 0.896, gain +0.037 [0.025, 0.05], 30 fixed, 0 broken.
**Job R, Qwen3-14B, R2 on 40 windows** (`reports/review-q14-r2-2026-11-03.md`, day host on power, 9 min). Why: road 1c's next open piece. Result: 0.685 [0.568, 0.782], -0.258 [-0.377, -0.159] vs R1; fault precision 1.0, recall 0.364; p50 12.4 s a window; 0 invalid.
**Job R, Qwen3-14B, R4 with the summary in its own call** (`reports/review-q14-r4s-2026-11-03.md`, 20 min, stopped at the budget after 24 windows). Result: 0.881 [0.775, 0.946], -0.036 [-0.097, +0.000] vs R1, 5 overrides, fault P/R 0.448/0.867, summaries valid 0.917 (22 of 24: one 87 words against the 80 limit, one left empty after the summarize minion refused 106 words), p50 38 s a window.
**Read honestly.** One model, one seed, partial R4. Per alert the 14B model is near the triage rules (R0 0.677) and below the 4B model (0.781): it almost never calls a fault. As writer it again overrides wrongly, as on 2026-11-01 (-0.028 on 32 windows). The second call restores the summary (0.0 to 0.917), so asking for a report field by its own call works; length still needs the code check. LM Studio loaded the model with 32k context, not the road's 16k; it was unloaded after the run.
**Decision.** Recipe job R updated (`dev`). Road 1c: Qwen3-14B is done in substance; the last 16 R4 windows add little. Job R's last question, whether it joins the locked runs, is the default already written in road step 5 (reported claim outside the verdict rule).
**Minions.** No `summarize_file`: the logs were short enough to read directly. `scan_diff` before the push (below). Router not asked: the steps were fixed by the road.

Night 2026-11-02/03: finding (`p2-ci`; job R R2 and R4 from the day). Incidents: none.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-04: job P on seed 3 with the CI; first simulation queued since the void

TLDR: Read `p3-ci` and queued a dev replicate for tonight, because road step 5 wants job P's CI readings on all three dev seeds and the host is above the 100 GB bar again; the model still passes C5b on no seed, the rule on two of three.
**Night.** `p3-ci` ran offline, about 23:00 to 04:47, VM stopped after the inbox. Inbox: nothing left to ask; pooled 7 nights as in the last pass (gain +0.037 [0.025, 0.05]). No simulation ran: `locked-101r` is commented out. No missed passes. The VM cold-started and the stack came up without trouble.
**Disk.** Night host 124 GB free now (125 at 04:47). Influx data 51G; VM disk 39 GB free of 98. Above the bar; nothing deleted.
**Job P, `p3-ci`, seed 3, 3 days** (`runs/night/agent/proposals-p3-ci.txt`). Why: the third CI reading after `p1-ci` and `p2-ci`. Result: rules 0.9472 [0.9218, 0.9702], C5b pass, worst wind 1.0. qwen3:8b 0.9657 [0.9381, 0.9951], fail on pressure 1.0261. gemma3:4b 1.0, no switch, fail. C5c qwen3:8b: invalid 0.028 (7 of 250, the 300 s timeout), p50 55.2 s, p95 165.1 s, accepted 0.722; gemma3:4b invalid 0.0, p50 7.5 s.
**Read honestly.** One run per seed. The model's old seed 3 reading was 0.970; it moved a little under half a point. Across seeds 1-3 the rule is 0.950, 0.958, 0.947 and the model 1.002, 0.951, 0.966: the rule passes C5b on 2 of 3, the model on 0. No paired model-vs-rule CI exists.
**Decision.** No finding on the model-vs-rule question (it repeats the picture of the last two readings). Recipe updated: advice stays "use the rule". Job P's dev set on seeds 1-3 is complete. Queue tonight: `dev-s3-r` (seed 3, 7 d, 60x, a replicate on the current code, the C7 hash check; about 3 h 40 min). `locked-101r` stays commented out until the owner has done the VM filesystem check.
**Minions.** Logs short enough to read directly, so no `summarize_file`; `scan_diff` before the push (below).

Night 2026-11-03/04: no finding (`p3-ci` completes the set and repeats the earlier picture). Incidents: none.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-05: O2 station knowledge in the hint (gemma-4-e4b)

TLDR: Read `dev-s3-r` and tested whether a physics text in the triage hint helps a small model, because backlog 4 asked "knowledge or model?"; it did not help enough (+0.011), so the gap to Claude is not closed by prose.
**Night.** `dev-s3-r` (seed 3, 7 d, 60x) finished ok; hash identical to `dev-s3` (436a2afc...), so C7 holds on the current code. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). No missed passes. Night 2026-11-04/05: no finding.
**Disk.** Night host 35 GB free now (123 at 23:00, 38 at 02:32): the run took about 85 GB, as before. Influx data 60G; VM disk 30 GB free of 98. Under the 100 GB bar, so a simulation tonight would not start (`MIN_SIM_FREE_GB`). Nothing deleted by this pass. `dev-s3-r` raw points are the same as `dev-s3`, which has a verified cold export; export of `dev-s3-r` and the drop of finished dev runs are the owner's call (disk watch).
**O2** (pre-registered 2026-11-05 in `docs/success-criteria.md`, `runs/agent/o2-e4b`). Why: road backlog 4. Result: e4b 3-shot with the physics text 0.773 vs 0.762 without (`day-fs3`), paired CI of the difference [-0.031, +0.052]; not shown (bar +0.03). By stream, correct answers without/with: temp 60/67 of 72, pressure 27/29 of 33, wind 40/36 of 54, vibration 65/59 of 88, solar 40/43 of 53. Invalid 0.
**Read honestly.** One model, one run. The text helps where the cause is excluded by physics and hurts where the model must weigh a shape; H15 is wrong on vibration. The Qwen3-14B arm did not run: `qwen/qwen3-14b` is no longer on the day host (the run produced 300 invalid answers, the output was deleted). No download without asking.
**Decision.** Recipe updated. Backlog 4 kept open for the 14B arm only. The text file stays as the registered input.
**Queue tonight.** Nothing: disk is under 100 GB, so no simulation would start; the escalation inbox has nothing to ask.
**Minions.** Logs short, no `summarize_file`; `scan_diff` before the push.

Night 2026-11-04/05: no finding (`dev-s3-r` replicates dev-s3, hash equal). Day work: O2 not shown.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-06: idle night, nothing allowed to build

TLDR: Read last night and found it idle, because the night host had 20 GB free and a simulation needs 100; no new step on the road is open without the owner, so nothing was built and nothing queued.
**Night.** 2026-11-05: no queued work ran (default queue on code 9eba029), `sim queue skipped: disk low for a simulation (20 GB free, need 100)`. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: 1 night ran without new work (2026-11-05, idle, 0 behind main); not a finding.
**Disk.** Night host 80 GB free now (20 at 23:00, so about 60 GB came back without anything deleted by this pass). Influx data 61G; VM disk 29 GB free of 98. Still under the 100 GB bar. Export of `dev-s3-r` and the drop of finished dev runs are the owner's call.
**Blocked.** Road step 5 (locked runs) waits on the owner's VM filesystem check and the 100 GB bar. Backlog 4's Qwen3-14B arm needs a model download (owner). Nothing else on the road is open.
**Queue tonight.** Nothing: no simulation would start under 100 GB; the default fallback queue skips for the same reason.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-05/06: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-07: idle night again, nothing allowed to build

TLDR: Read last night and found it idle again, because the night host had 67 GB free at 23:00 and a simulation needs 100; the road has no open step without the owner, so nothing was built or queued.
**Night.** 2026-11-06: no queued work ran (default queue on code 66a1fab), `sim queue skipped: disk low for a simulation (66 GB free, need 100)`. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: 1 night ran without new work (2026-11-06, idle, 0 behind main); not a finding.
**Disk.** Night host 97 GB free now (67 at 23:00; the free space keeps coming back by itself, nothing deleted by this pass). Influx data 61G; VM disk 29 GB free of 98. Just under the 100 GB bar. Export of `dev-s3-r` and the drop of finished dev runs are still the owner's call.
**Blocked.** Road step 5 (locked runs) waits on the owner's VM filesystem check and the 100 GB bar. Backlog 4's Qwen3-14B arm needs a model download (owner).
**Queue tonight.** Nothing new. The default queue stays; it runs only if the host is above 100 GB at 23:00.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-06/07: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-08: fallback replicate ran, nothing open on the road

TLDR: Read last night and logged the fallback run `dev-s3-r2` (hash equal to `dev-s3`), because the host was above 100 GB at 23:00; the road has no open step without the owner, so nothing was built or queued.
**Night.** 2026-11-07: fallback, `dev-s3-r2` (seed 3, 7 d, 60x) finished ok, hash 436a2afc... identical to `dev-s3` and `dev-s3-r`: C7 holds a third time on code 349ed3c. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: 1 night ran without new work (2026-11-07, fallback, 0 behind main); not a finding.
**Disk.** Night host 24 GB free now (113 at 23:00, 12 at 02:48): the run took about 100 GB. Influx data 69G; VM disk 21 GB free of 98. Nothing deleted by this pass. Export of `dev-s3-r` and `dev-s3-r2` and the drop of finished dev runs are the owner's call; the fallback list is now used up.
**Blocked.** Road step 5 (locked runs) waits on the owner's VM filesystem check (VM disk 21 GB free of 98 is also getting tight). Backlog 4's Qwen3-14B arm needs a model download (owner).
**Queue tonight.** Nothing new; under 100 GB a simulation would not start.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-07/08: no finding (fallback replicate, hash equal). Incidents: none.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-09: idle night, disk low, nothing allowed to build

TLDR: Read last night and found it idle, because the night host had 58 GB free at 23:00 and a simulation needs 100; the road has no open step without the owner, so nothing was built or queued.
**Night.** 2026-11-08: no queued work ran (default queue on code d208c20, exhausted or blocked; 58 GB free, need 100). Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: 1 night ran without new work (2026-11-08, idle, 4 behind main); not a finding.
**Disk.** Night host 59 GB free now. Influx data 47G; VM disk 43 GB free of 98 (was 21 GB free on 2026-11-08, so space came back with nothing deleted by this pass). Under the 100 GB bar. Export of `dev-s3-r` and `dev-s3-r2` and the drop of finished dev runs are the owner's call.
**Blocked.** Road step 5 (locked runs) waits on the owner's VM filesystem check and the 100 GB bar. Backlog 4's Qwen3-14B arm needs a model download (owner).
**Queue tonight.** Nothing new; a simulation would not start under 100 GB.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-08/09: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-10: idle night, disk low, nothing allowed to build

TLDR: Read last night and found it idle, because the night host had 81 GB free at 23:00 and a simulation needs 100; the road has no open step without the owner, so nothing was built or queued.
**Night.** 2026-11-09: no queued work ran (default queue on code b249cd6, exhausted or blocked; 81 GB free, need 100). Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: 1 night ran without new work (2026-11-09, idle, 0 behind main); not a finding.
**Disk.** Night host 78 GB free now. Influx data 47G; VM disk 43 GB free of 98 (unchanged since last pass). Under the 100 GB bar. Export of `dev-s3-r` and `dev-s3-r2` and the drop of finished dev runs are the owner's call. Nothing deleted by this pass.
**Blocked.** Road step 5 (locked runs) waits on the owner's VM filesystem check and the 100 GB bar. Backlog 4's Qwen3-14B arm needs a model download (owner).
**Queue tonight.** Nothing new; a simulation would not start under 100 GB.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-09/10: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-11: locked-101r ran, but its raw count is 0.31% short (C8)

TLDR: Read last night and logged the locked run `locked-101r` (seed 101, 7 d), because it finished; its raw-point count is 0.31% below what the simulator emitted with no overflow drops, so under C8 it is void until the owner decides; nothing else was queued.
**Night.** 2026-11-10: LOCKED RUN `locked-101r` (seed 101, 7 d, 60x, code 13417a1) finished ok, hash cbd20162... Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: no missed passes. Collect `locked` ok (c2 `dev-c2-1x`).
**C8.** From `runs/night/verdict/locked/locked-101r.json`: raw points / emitted = 0.9969 on all five streams (temp 6012390 of 6031090, pressure 6019963 of 6038663, wind 12019512 of 12056912, vibration 60155294 of 60342294, solar 3006110 of 3015460); `overflow_dropped` is empty. The dev runs `dev-s1-r` and `dev-s2-r` show 1.0000. C8 says any other difference is a bug and the run's results are void. Same ratio on all streams points at a short gap in storage writes (the VM was cold-started at 23:00), not at a stream fault; cause not yet found. Not read: no C3/C5 numbers from this run.
**Disk.** Night host 56 GB free now (127 at 23:00, 68 at 02:35). Influx data 56G; VM disk 34 GB free of 98. Under the 100 GB bar, so no simulation starts tonight. Nothing deleted by this pass.
**Decision.** Locked-101r is treated as void under C8 pending the owner. No further locked run queued: the cause of the gap is unknown and 102 could repeat it; the queue is unchanged and the host is under 100 GB anyway.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-10/11: finding (locked run fails C8 data integrity, 0.31% of raw points missing). Incidents: C8 mismatch.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-12: idle night, disk low, locked-101r still waits on the owner

TLDR: Read last night and found it idle, because the night host had 33 GB free at 23:00 and a simulation needs 100; the road's next step (locked runs) waits on the owner's call on the C8 gap in `locked-101r`, so nothing was built or queued.
**Night.** 2026-11-11: no queued work ran (default queue on code 932782f, exhausted or blocked; 33 GB free, need 100). Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: 1 night ran without new work (2026-11-11, idle, 0 behind main); not a finding.
**Disk.** Night host 83 GB free now (33 at 23:00). Influx data 57G; VM disk 33 GB free of 98. Under the 100 GB bar. Nothing deleted by this pass.
**Blocked.** Road step 5 waits on the owner's decision about `locked-101r` (C8, 0.31% short, cause unknown) and on the 100 GB bar. Backlog 4's Qwen3-14B arm needs a model download (owner).
**Queue tonight.** Nothing new.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-11/12: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-13: idle night, disk low, locked-101r still waits on the owner

TLDR: Read last night and found it idle, because the night host had 86 GB free at 23:00 and a simulation needs 100; the road's next step (locked runs) still waits on the owner's call on the C8 gap in `locked-101r`, so nothing was built or queued.
**Night.** 2026-11-12: no queued work ran (default queue on code 720b3ab, exhausted or blocked; 86 GB free, need 100). Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: 1 night ran without new work (2026-11-12, idle, 0 behind main); not a finding.
**Disk.** Night host 85 GB free now. Influx data 57G; VM disk 33 GB free of 98 (unchanged). Under the 100 GB bar. Nothing deleted by this pass.
**Blocked.** Road step 5 waits on the owner's decision about `locked-101r` (C8, 0.31% short, cause unknown) and on the 100 GB bar. Backlog 4's Qwen3-14B arm needs a model download (owner).
**Queue tonight.** Nothing new.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-12/13: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Owner decision 2026-11-13: locked-101r is void; Qwen3-14B download approved

TLDR: Recorded the owner's decisions of 2026-11-13, because the daily pass was waiting on them: `locked-101r` is void under C8 (0.31% of raw points missing, cause unknown), and the Qwen3-14B download for backlog item 4 is approved; no run was queued and no data was dropped.
- **C8.** Owner (Martin, 2026-11-13): "Void." `locked-101r` (seed 101, 7 d, code 13417a1) does not count towards the locked verdict. Whether seed 101 is run again, and when, is not decided; the cause of the gap stays open, and the disk bar (100 GB) still applies. Do not queue another locked run until the cause is understood or the owner says otherwise.
- **Backlog 4.** Owner: "Go." `lms get qwen/qwen3-14b --mlx` started on the day host (the Air) at 18:5x; 8.32 GB, about 14 minutes. The model is not loaded and no run uses it yet; the Qwen3-14B arm runs in a night window, nice'd, through the minions as before.
- **Disk plan.** The retention plan (`docs/disk-growth-and-retention.md`, branch `influx-retention-plan`, commit b5920c4 and two more) awaits the owner's choice of first step. Nothing exported, dropped or restored.

## Pass 2026-11-14: idle night, disk low; O2 Qwen3-14B arm run, backlog 4 written off

TLDR: Read last night and found it idle (85 GB free at 23:00, need 100), then ran the Qwen3-14B arm of O2 on the day host because the owner approved the download and it was the only open step; the physics text did not help (-0.011), so backlog 4 is written off.
**Night.** 2026-11-13: no queued work ran (default queue on code c304ab4, exhausted or blocked; 85 GB free, need 100). Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: 1 night ran without new work (2026-11-13, idle); not a finding.
**Disk.** Night host 84 GB free now. Influx data 57G; VM disk 33 GB free of 98 (unchanged). Under the 100 GB bar. Nothing deleted by this pass.
**O2, Qwen3-14B** (`runs/agent/o2-q14`, as registered 2026-11-05; 300 cases, 3 worked examples per class, with `docs/station-knowledge.md`; day host, on power, nice'd, 816 s, one model loaded, unloaded after). Why: backlog 4's last arm. Result: macro-F1 0.786 vs 0.797 without (`five-q14-t3`), difference -0.011, paired bootstrap CI [-0.055, +0.034] (2000 resamples, same ids and truth); invalid 0. Not shown (bar +0.03). Correct answers without/with: temp 65/68 of 72, pressure 30/31 of 33, wind 42/37 of 54, vibration 69/65 of 88, solar 35/37 of 53.
**Read honestly.** Two models, one run each, no gain; H15 (both gain) is wrong. The "gap to Claude closes" check on the 200 escalation cases was not run: no arm gained on the 300 cases, so it would not have changed the reading. Run-to-run noise was not measured.
**Decision.** Backlog 4 closed as written off with that reason; recipe updated. Open ideas fall from 5 to 4.
**Queue tonight.** Nothing new: under 100 GB a simulation would not start. Locked runs stay stopped (owner, 2026-11-13: locked-101r void, cause open).
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-13/14: no finding (idle, disk low). Incidents: disk low, nothing ran. Day work: O2 Qwen3-14B not shown.
Open ideas: 4 (BACKLOG.md, Open).

## Investigation 2026-11-14: the C8 gap in `locked-101r` is the buffer at the end of the run

TLDR: Traced the 0.31 % raw-point gap of `locked-101r` to the last 1 870 s of the run, because seed 101's final outage is still open when the run ends and C8 has no term for points held in the buffer; read-only, nothing run, queued or dropped, and the cause is confirmed to the point on all five streams.
**Evidence.** Missing points per stream are exactly 1 870 s of the stream's rate (temp 18 700, pressure 18 700, wind 37 400, vibration 187 000, solar 9 350; 271 150 in all). The link model replayed offline (tested twin of the gate) gives an outage that starts at event second 602 938 and has not ended at 604 800. The generator replayed offline gives exactly those counts for the batches from 602 930. Dev seeds 1-3 and locked seeds 102-105 all end with the link up; only 101 does not. Overflow is excluded (longest outage 1.19 M points of 3 M). The edge arm saw the full run.
**Latent bug.** `replay.py` never writes `overflow_dropped` into `summary.json`, so C8 has always assumed zero overflow.
**Not done.** The confirming InfluxDB queries need the VM (owner's OK). No amendment, no code change; the fix and the precondition list for a re-run are in `reports/c8-gap-locked-101r.md`. `locked-101r` stays void until the owner decides (reinstate under an amended C8, or void and re-run, which repeats the gap for seed 101).
**Minions.** Journal read with the repo's own grep; analysis was scripts.

## Amendment 2026-11-14: C8 counts points in flight at the run's end

TLDR: Amended C8 on the owner's word ("Yes, amend C8") so that points still in the link buffer when a run stops count as in flight, not missing, because the `locked-101r` gap was exactly such a buffer; the in-flight count is now logged at stop time and checked against an offline replay, and the seed-101 re-run waits only on the 100 GB disk bar and the owner's go.
**Changed.** `docs/success-criteria.md` (dated amendment; thresholds, scores, hypotheses and seeds unchanged); `src/skylink/accounting.py` (buffer replay and expected-stored); `verdict.c8` (raw = emitted − overflow drops − in flight, replay must match the logged counts exactly); Node-RED `config.js`, `gate.js`, `state.js` (per-stream drop counters, per-stream buffer content on `GET /state`; `flows.json` rebuilt); `replay.py` writes `in_flight`, `overflow_dropped` and `link_state` into `summary.json` at stop (it never wrote `overflow_dropped` before); `scripts/verdict.py collect` stores both the logged counts and the replay. `coldexport.expected_counts` is not touched (the retention session's file); it should call `accounting.expected_stored` when their branch lands.
**Tests.** 161 pass. New: a run ending mid-outage passes with the exact in-flight count; a point lost (or added) fails; a logged count off by one against the replay fails; a run ending with the link up has in-flight 0; the replay equals the Node-RED gate (with and without overflow) and `/state`; `locked-101r` reproduced from the link model (271 150 points, per-stream counts exact) and from the generators.
**Not done.** No VM, no run, no queue, no locked data touched. The Node-RED change is not deployed to the night host (it needs `mini-sync.sh` and the owner's go before the next locked run).

## Pass 2026-11-15: idle night, disk low; nothing open on the road

TLDR: Read last night and found it idle (87 GB free at 23:00, need 100), because the night host's disk is still under the simulation bar; the road has no open step without the owner (locked runs wait on the disk bar and his go), so nothing was built or queued.
**Night.** 2026-11-14: no queued work ran (default queue on code a5a60f6, exhausted or blocked). Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: 6 nights since 2026-11-08 ran without new work, the last one 2026-11-14 (idle, 4 behind main); not a finding.
**Disk.** Night host 46 GB free now (87 at 23:00). Influx data 57G; VM disk 33 GB free of 98 (unchanged). Nothing deleted by this pass; export and drop of finished dev runs is the owner's call.
**Blocked.** Road step 5 (locked runs, seed 101 re-run after the C8 amendment) waits on 100 GB free and the owner's go; the amended Node-RED files are not deployed to the night host yet (`mini-sync.sh`, owner's go). The disk plan still awaits his choice of first step.
**Queue tonight.** Nothing new; under 100 GB a simulation would not start.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-14/15: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 4 (BACKLOG.md, Open).

## Pass 2026-11-16: seven idle nights, nothing open on the road

TLDR: Read the nights 2026-11-09 to 2026-11-15 and found them idle, because the night host was under 100 GB free at 23:00 (62 GB on 11-15); every open road step needs the owner, so nothing was built or queued.
**Night.** 2026-11-15: no queued work ran (code a7e00b5), fallback list used up. `scripts/missed_passes.py`: 7 nights ran without new work (2026-11-08, 09, 11, 12, 13, 14, 15, all idle; the last 0 behind main); not findings, no fallback run counted. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]).
**Disk.** Night host 58 GB free now (62 at 23:00). Influx data 57G; VM disk 33 GB free of 98 (`vm disk at end`). Under the 100 GB bar, so a simulation would not start. Nothing deleted by this pass. Export and drop of finished dev runs (`dev-s3-r`, `dev-s3-r2`) is the owner's call.
**Blocked.** Road step 5 (locked runs, `locked-101r` void/reinstate decision after the C8 gap report of 2026-11-14) and backlog 4's Qwen3-14B arm (model download) wait on the owner.
**Queue tonight.** Nothing new; under 100 GB a simulation would not start.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-15/16: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-17: one more idle night, nothing open on the road

TLDR: Read the night 2026-11-16 and found it idle, because the night host was at 91 GB free at 23:00 (under the 100 GB bar); every open road step needs the owner, so nothing was built or queued.
**Night.** 2026-11-16: no queued work ran (code a7e00b5), fallback list used up. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-16, idle, 0 behind main); not a finding. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]).
**Disk.** Night host 89 GB free now (91 at 23:00). Influx data 57G; VM disk 33 GB free of 98. About 11 GB short of the bar. Nothing deleted by this pass.
**Blocked.** Road step 5 (`locked-101r` void/reinstate decision, 100 GB free, VM check) and backlog 4's Qwen3-14B arm (model download) wait on the owner.
**Queue tonight.** Nothing new.
**Minions.** Logs short, read directly.

Night 2026-11-16/17: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-18: idle again, nothing open on the road

TLDR: Read the night 2026-11-17 and found it idle, because the night host was at 89 GB free at 23:00 (under the 100 GB bar); every open road step needs the owner, so nothing was built or queued.
**Night.** 2026-11-17: no queued work ran (code a7e00b5), fallback list used up. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: the nights since the last logged one ran without new work; not findings.
**Disk.** Night host 64 GB free now (89 at 23:00, 87 at end). Influx data 57G; VM disk 33 GB free of 98 (`vm disk at end`). Under the bar, so a simulation would not start. Nothing deleted by this pass.
**Blocked.** Road step 5 (`locked-101r` void/reinstate decision after the C8 gap report, 100 GB free, VM check) and backlog 4's Qwen3-14B arm (model download) wait on the owner.
**Queue tonight.** Nothing new.
**Minions.** Logs short, read directly.

Night 2026-11-17/18: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-19: idle again, nothing open on the road

TLDR: Read the night 2026-11-18 and found it idle, because the night host was at 66 GB free at 23:00 (under the 100 GB bar); every open road step needs the owner, so nothing was built; the push brings the night host up to date with the forecasts cold-export code.
**Night.** 2026-11-18: no queued work ran (code a7e00b5), fallback list used up. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-18, idle, 0 behind main); not a finding. Inbox: no unanswered questions; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]).
**Disk.** Night host 66 GB free now. Influx data 56G; VM disk 34 GB free of 98 (`vm disk at end`). Under the bar, so a simulation would not start. Nothing deleted by this pass.
**Blocked.** Road step 5 (`locked-101r` void/reinstate decision after the C8 gap report, 100 GB free, VM check) and backlog 4's Qwen3-14B arm (model download) wait on the owner.
**Queue tonight.** Nothing new.
**Minions.** Logs short, read directly. `scan_diff` before the push.

Night 2026-11-18/19: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-20: idle again, nothing open on the road

TLDR: Read the night 2026-11-19 and found it idle, because the night host was at 87 GB free at 23:00 (under the 100 GB bar); every open road step needs the owner, so nothing was built or queued.
**Night.** 2026-11-19: no queued work ran (code a7e00b5, 4 commits behind main, journal only), fallback list used up. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-19, idle); not a finding. Inbox: no unanswered questions; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]).
**Disk.** Night host 87 GB free now. Influx data 56G; VM disk 34 GB free of 98 (`vm disk at end`). Under the bar, so a simulation would not start. Nothing deleted by this pass.
**Blocked.** Road step 5 (`locked-101r` void/reinstate decision after the C8 gap report, 100 GB free, VM check) and backlog 4's Qwen3-14B arm (model download) wait on the owner.
**Queue tonight.** Nothing new.
**Minions.** Logs short, read directly.

Night 2026-11-19/20: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-21: idle again, nothing open on the road

TLDR: Read the night 2026-11-20 and found it idle, because the night host was at 89 GB free at 23:00 (under the 100 GB bar); every open road step needs the owner, so nothing was built or queued.
**Night.** 2026-11-20: no queued work ran (code a7e00b5), fallback list used up. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-20, idle, 0 behind main); not a finding. Inbox: no unanswered questions; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]).
**Disk.** Night host 92 GB free now (89 at 23:00). Influx data 56G; VM disk 34 GB free of 98 (`vm disk at end`). About 8 GB short of the bar. Nothing deleted by this pass.
**Blocked.** Road step 5 (`locked-101r` void/reinstate decision after the C8 gap report, 100 GB free, VM check) and backlog 4's Qwen3-14B arm (model download) wait on the owner.
**Queue tonight.** Nothing new.
**Minions.** Logs short, read directly.

Night 2026-11-20/21: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-22: idle again, nothing open on the road

TLDR: Read the night 2026-11-21 and found it idle, because the night host was at 88 GB free at 23:00 (under the 100 GB bar); every open road step needs the owner, so nothing was built or queued.
**Night.** 2026-11-21: no queued work ran (code a7e00b5), fallback list used up. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-21, idle, 0 behind main); not a finding. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]).
**Disk.** Night host 87 GB free now (88 at 23:00). Influx data 56G; VM disk 34 GB free of 98 (`vm disk at end`). About 13 GB short of the bar. Nothing deleted by this pass.
**Blocked.** Road step 5 (`locked-101r` void/reinstate decision after the C8 gap report, 100 GB free, VM check) and backlog 4's Qwen3-14B arm (model download) wait on the owner.
**Queue tonight.** Nothing new.
**Minions.** Logs short, read directly.

Night 2026-11-21/22: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-23: idle again, nothing open on the road

TLDR: Read the night 2026-11-22 and found it idle, because the night host was at 73 GB free at 23:00 (under the 100 GB bar); every open road step needs the owner, so nothing was built or queued.
**Night.** 2026-11-22: no queued work ran (code a7e00b5), fallback list used up. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-22, idle, 15 behind main); not a finding. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]).
**Disk.** Night host 71 GB free now (73 at 23:00; 87-88 two days ago, so it fell about 15 GB, cause not looked into: read-only pass). Influx data 66G (was 56G); VM disk 23 GB free of 98. About 29 GB short of the bar and trending down. Nothing deleted by this pass.
**Blocked.** Road step 5 (`locked-101r` reinstated by amendment 0ceaded, but needs 100 GB free and the VM disk checked) and backlog 4's Qwen3-14B arm (model download) wait on the owner. Freeing space means exporting finished runs with `scripts/cold-export.sh` and dropping raw points, the owner's call.
**Queue tonight.** Nothing new.
**Minions.** Logs short, read directly.

Night 2026-11-22/23: no finding (idle, disk low). Incidents: disk low, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-24: INCIDENT, night host disk full

TLDR: Found the night host's disk 100 % full (about 100 MB free) and its Docker VM not answering, because free space fell from 96 GB at 23:00 to nothing during the day while the VM was left running; I did read-only checks only and queued nothing, since pushing code or starting runs onto a full disk could corrupt data.
**Night.** 2026-11-23: no queued work ran (code c268d01), fallback list used up. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-23, idle); not a finding. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]).
**Incident.** `night-sync.sh status`: free disk 0 GB, `VM NOT ANSWERING` (colima status fails, containers influxdb and nodered unhealthy, up 8 h although the VM should be off by day). `ssh df /`: 460Gi size, 101Mi avail, 100 %. At end of night: 96 GB free, Influx data 66G, VM disk 23 GB free of 98. Cause not investigated (read-only). `night-sync.sh pull` could not finish its bundle step (no space in /tmp on the day host at that moment; local disk itself has 207 GB free).
**Blocked.** Nothing deleted, VM not touched, no push to the night host, no runs queued. Owner must decide what to free (cold-export and drop finished dev runs, or other).
**Queue tonight.** Nothing new.
**Minions.** Not needed.

Night 2026-11-23/24: no finding (idle, disk full). Incidents: disk full, VM not answering, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-25: night host recovered disk, VM still not answering

TLDR: Read the night 2026-11-24 and found nothing ran, because the Docker stack would not start (InfluxDB not healthy) after the disk-full incident; I did read-only checks only and queued nothing, since the VM is an incident state and every open road step needs the owner.
**Night.** 2026-11-24: nothing ran (code c268d01), `failed: docker stack not available (InfluxDB not healthy)`, 78 GB free at 23:00. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-24, idle, 0 behind main); not a finding. Inbox: not touched (VM incident, no new nights).
**Disk.** `status` now: 95 GB free (was about 0 yesterday; the free-up came from something other than this pass, cause unknown). Still under the 100 GB bar. Influx data and VM disk not readable.
**Incident.** `status`: `VM NOT ANSWERING` (colima status fails; influxdb and nodered unhealthy, grafana, river up 29 h). Read-only; VM not touched, nothing deleted.
**Blocked.** Locked-101r (needs 100 GB free and a checked VM disk) and Qwen3-14B download wait on the owner.
**Queue tonight.** Nothing new.
**Minions.** Not needed.

Night 2026-11-24/25: no finding (idle, VM not answering). Incidents: docker stack failed, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-26: VM still not answering, third idle night

TLDR: Read the night 2026-11-25 and found nothing ran, because the Docker stack again failed to start (InfluxDB not healthy) and the host is at 94 GB free (under the 100 GB bar); I did read-only checks only and queued nothing, since the VM is in incident state and every open road step needs the owner.
**Night.** 2026-11-25: nothing ran (code c268d01), `failed: docker stack not available (InfluxDB not healthy)`, 95 GB free at 23:00. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-25, idle, 0 behind main); not a finding. Inbox: no unanswered questions.
**Disk.** 94 GB free now. Influx data and VM disk not readable (VM off or broken).
**Incident.** `status`: `VM NOT ANSWERING` (colima process runs, `colima status` fails; influxdb and nodered unhealthy for 2 days, grafana and river up). Unchanged since 2026-11-24. VM not touched, nothing deleted.
**Blocked.** Locked-101r (needs 100 GB free and a checked VM disk) and the Qwen3-14B download wait on the owner. Nothing buildable on the road without them.
**Queue tonight.** Nothing new.
**Minions.** Not needed (short logs, no code commits this pass).

Night 2026-11-25/26: no finding (idle, VM not answering). Incidents: docker stack failed, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-27: VM still not answering, fourth idle night

TLDR: Read the night 2026-11-26 and found nothing ran, because the Docker stack again failed to start (InfluxDB not healthy) and the host is at 94 GB free (under the 100 GB bar); I did read-only checks only and queued nothing, since the VM is in incident state and every open road step needs the owner.
**Night.** 2026-11-26: nothing ran (code c268d01), `failed: docker stack not available (InfluxDB not healthy)`, 94 GB free at 23:00. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-26, idle, 0 behind main); not a finding. Inbox: no unanswered questions.
**Disk.** 94 GB free. Influx data and VM disk not readable.
**Incident.** `status`: `VM NOT ANSWERING` (colima process runs, `colima status` fails; influxdb and nodered unhealthy, grafana and river up). Unchanged since 2026-11-24 (four nights). VM not touched, nothing deleted.
**Blocked.** Locked-101r (needs 100 GB free and a checked VM disk) and the Qwen3-14B download wait on the owner. Nothing buildable on the road without them.
**Queue tonight.** Nothing new.
**Minions.** Not needed (short logs, only a journal commit; scan_diff skipped as no code or data changed).

Night 2026-11-26/27: no finding (idle, VM not answering). Incidents: docker stack failed, nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-11-28: VM answering again, fifth idle night

TLDR: Read the night 2026-11-27 and found the Docker stack started cleanly again but nothing ran, because the host had 93 GB free at 23:00 (under the 100 GB bar) and the default queue is used up; I queued nothing, since the only open road step (`locked-101r`) is gated on the owner's VM disk check.
**Night.** 2026-11-27: no queued work ran (code c268d01), fallback list used up. VM cold-started, `docker ready`, `stack ready`, then stopped by design. `scripts/missed_passes.py`: 1 night ran without new work (2026-11-27, idle, 0 behind main); not a finding. Inbox: nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]).
**Disk.** Night host 116 GB free now (93 at 23:00, 92 at end; the free space moves for reasons outside this pass, cause not looked into). Influx data 66G; VM disk 23 GB free of 98 (end of night). The incident of 2026-11-24 to 2026-11-26 (VM not answering) is over: the stack came up on its own last night; cause unknown, nothing was touched by this pass.
**Blocked.** Road step 5 (`locked-101r`: line stays commented out until the owner has done the VM disk check) and backlog 4's Qwen3-14B arm (model download) wait on the owner. Not queued: a dev replicate, because the host sat under 100 GB free at 23:00 and `nightly.sh` would refuse it anyway.
**Queue tonight.** Nothing new.
**Minions.** Not needed (short logs, journal-only commit; scan_diff skipped as no code or data changed).

Night 2026-11-27/28: no finding (idle, disk low). Incidents: nothing ran.
Open ideas: 5 (BACKLOG.md, Open).

## 2026-11-28: nightly cold pass (automation of the existing export)
TLDR: the cold export existed but every run was exported by hand and the nightly job was off, so I added one nightly pass that exports the next finished run and checks it, because the locked runs had no safety copy when the Docker VM disk failed; not live yet, it needs a healthy VM and the owner's sudo install.
- Why: owner, 2026-11-28, "Yes, automate the nightly export". Cold export, verify, restore and the retention rule are unchanged.
- What: `scripts/cold-nightly.sh` (one run per night, raw first, then forecasts; locked runs only with `COLD_ALLOW_LOCKED=1`; optional second copy `COLD_COPY2` checked by an offline verify; Sunday offline verify of everything; stop file after a failure; status in `runs/cold-nightly-status.txt`), `scripts/install-cold-nightly.sh` (system LaunchDaemon, owner runs it with sudo), tests `tests/test_cold_nightly.py` (6 pass, stubbed export).
- Not done: never drops raw data (that stays `drop-raw.sh`, owner's call); no live run; not installed on the night host; no second-copy target chosen yet (the pass says so in its status line).
- Open on the night host at this date: locked-101r and locked-102 have no export; dev-s2-drift, dev-s3-r, dev-s3-r2, escalation likewise.

## 2026-11-28: recovered data, `locked-102` void, finish plan
TLDR: the damaged VM disk was copied and read out, and the recovered Influx holds `locked-101r` intact but `locked-102` about 10% short, so `locked-102` is void for data loss and seed 102 runs again once as `locked-102r`, because its raw data cannot be restored and its scores were never read; the plan to finish before the 2026-12-06 hard date is in `~/Documents/Claude/skylink-finish-plan.md`.
- Evidence: all 55 Influx files verify (`influxd inspect verify-tsm`, 0 broken blocks of 10,136,587). Counts against `summary.json`: `locked-101r` short exactly by the documented 271,150 buffered points (C8 report), `locked-102` short by 8,789,605 points, an equal share on every stream.
- Done: amendment 6 in `docs/success-criteria.md`; `locked-101r` exported to Cold from the recovered store with an explicit recorded allowance for the documented gap (`accepted_gap` in the manifest); nothing dropped; second copy to the Air by `scripts/cold-copy-pull.sh`.
- Not done: fresh VM, deleting the old datadisk (owner's yes), uncommenting the locked run lines (owner), the `locked-102r` run.

## Amendment 2026-11-22: finish line, plateau stop in numbers, locked-101r reinstated

TLDR: Replaced the stop rule ("no findings and no idea left open", which new ideas kept resetting) with a finish line, because the experiment could never end; it now ends when the locked verdict is written and a pass shows no metric improvement by fixed numeric thresholds, with a hard date of 2026-12-06, and `locked-101r` is reinstated under the 2026-11-14 C8 wording instead of re-run. Owner: "Yes to both, merge it". No criterion threshold, verdict rule or hypothesis changed; see `docs/success-criteria.md`, Amendments.

## Locked run 2026-11-22: `locked-102` finished (seed 102, code a7e00b5)

TLDR: Ran the locked seed 102 for 7 simulated days on the Mini in the daytime (started 13:57, finished 17:44, 3 h 47 min), because the owner approved it ("Yes, start 102") once host disk was above the 100 GB bar; it finished clean and was not scored or looked at.
**Run.** `config/scenario-default.toml`, seed 102, `--speed 60`, all five streams, block 10080 of 10080, stream hash `88e32d7c...b361c`. Emitted: temp 6 036 706, pressure 6 035 817, wind 12 064 415, vibration 60 258 673, solar 3 019 002. Link: 39 outages, 11 745 439 points buffered and all 11 745 439 backfilled, dropped 0, **in flight at stop 0** (the link was up at the end, so seed 102 does not repeat the seed-101 end-of-run outage). VM stopped by the run script at 17:44:29.
**Not done.** No score, collect or C8 stored-count check yet (the `locked` collect is a later step). Raw points stay in InfluxDB until the locked verdict (retention rule).
**Disk.** Host free 108 GB at the start, 15 GB at the end (the run's data plus Time Machine local snapshots holding rewritten blocks); no locked run fits again until space is made. Next locked runs 103-105 and the C7 replicate `locked-101b` need at least 100 GB free at 23:00.

## Pass 2026-11-29: locked-102r finished clean, locked-103 cut at block 7923

TLDR: Read the night 2026-11-28 and found `locked-102r` finished clean with the same stream hash as the void `locked-102`, and `locked-103` started at 03:09 and was cut by the window end at block 7923 of 10080 (it resumes tonight); I merged the night host's queue commit and added the locked runs to the verdict collect queue, because without that line the finished runs would never be collected for scoring.
**Night.** 2026-11-28 (code 0874c73): VM cold start ok, 185 GB free at 23:00, 145 GB at 06:00. `locked-102r` (seed 102, 7 d, 60x) ran 23:00 to 03:09, finished, block 10080. Emitted: temp 6 036 706, pressure 6 035 817, wind 12 064 415, vibration 60 258 673, solar 3 019 002; link 39 outages, 11 745 439 points buffered and all backfilled, dropped 0, in flight at stop 0. Stream hash `88e32d7c...b361c`, **identical to the void `locked-102`** (same emitted counts); this is the replay property (C7) holding across a rerun on the new VM, not a score. Whether it also counts as the C7 replicate is for the owner and the amendments to say; I do not decide it. `locked-103` (seed 103) started 03:09, stopped by the window at block 7923 of 10080, emitted so far temp 4 740 067, pressure 4 747 382, wind 9 484 290, vibration 47 443 700, solar 2 374 259, 26 outages, nothing dropped, nothing in flight; the run resumes tonight, then `locked-104` should follow (about 3.8 h; 105 will be cut and resume the night after).
**Locked runs logged.** `locked-102r` finished (seed 102), `locked-103` partial (seed 103). Neither scored or looked at; only run files and counts read.
**Disk.** 145 GB free on the night host now; influx data 18G; VM disk 71 GB free of 97 (end of night). The fresh VM disk grows far more slowly than the old one; the 100 GB start bar is not in danger for 104 and 105 at this rate (inference from one night).
**Inbox.** Nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `scripts/missed_passes.py`: no missed passes.
**Merge.** `night/main` had one commit this branch lacked (the four queue lines, approved by the owner 2026-11-28); merged, journal conflict resolved by keeping both sides, 181 tests green.
**Built.** `config/verdict-queue.txt`: `locked` label now lists `locked-101r,locked-102r,locked-103,locked-104,locked-105`; `nightly.sh` collects only finished runs, so each is picked up after its own finish (queue change, no code change).
**Not done / owner.** No export of `locked-102r` to Cold yet (locked rule: after the verdict, or earlier with the owner's yes as for 101r; the nightly cold pass is not installed). Nothing dropped.
**Minions.** `scan_diff` run over this pass's commits before the push (see below).

Night 2026-11-28/29: no finding (locked-run progress, nothing scored).
Open ideas: 5 (BACKLOG.md, Open).
**Blocked (2026-11-29 pass).** `scripts/night-sync.sh push` refused: "the night host has commits missing here". The check compares against local `main` (c268d01), but this checkout is on branch `c8-gap`, which already contains `night/main` (0874c73) plus the cold-export work; `main` is checked out in the worktree `.claude/worktrees/c8-merge`. Not worked around (merging `c8-gap` into `main` needs the owner's approval line). Result: tonight's queue (`config/verdict-queue.txt`) did **not** reach the night host; the night host still runs 0874c73 and will resume `locked-103` and run `locked-104` from its own queue lines; the collect line for the new locked runs waits for the next push. scan_diff over night/main..HEAD: only false positives (dates and counts read as phone numbers, directory names read as secrets, the attribution address); nothing real.

## Pass 2026-11-30: locked-103 and locked-104 finished clean, locked-105 cut at block 9102

TLDR: Read the night 2026-11-29 and found `locked-103` (resumed) and `locked-104` finished clean and `locked-105` cut by the window end at block 9102 of 10080 (it resumes tonight), because the night host ran its own queue lines; I built nothing, because the only things left on the road are gated (push refused again, collect and verdict need the owner's merge).
**Night.** 2026-11-29 (code 0874c73): 144 GB free at 23:00, 106 GB at 06:00. `locked-103` (seed 103) finished, block 10080, emitted temp 6 027 862, pressure 6 039 466, wind 12 055 157, vibration 60 366 005, solar 3 017 621; link: 11 384 303 + 2 888 954 buffered, all backfilled, dropped 0, in flight 0. `locked-104` (seed 104) finished, emitted temp 6 033 968, pressure 6 040 266, wind 12 060 420, vibration 60 284 436, solar 3 016 701; 12 186 639 buffered, all backfilled, 31 outages, dropped 0, in flight 0. `locked-105` (seed 105) stopped at block 9102 of 10080, emitted so far temp 5 445 911, pressure 5 443 681, wind 10 882 790, vibration 54 563 471, solar 2 719 520, dropped 0, in flight 0; resumes tonight (about 40 min). Counts from the night host's run log and summary.json; nothing scored or looked at.
**Locked runs logged.** `locked-103` finished, `locked-104` finished, `locked-105` partial.
**Disk.** Night host 106 GB free now; influx data 36G; VM disk 52 GB free of 97 (end of night). Under 100 GB free at 23:00 would stop a run: tonight starts from about 106 GB, so it is tight (inference); `locked-105` needs only its last 40 min.
**Inbox.** Nothing left to ask; pooled 7 nights unchanged (gain +0.037 [0.025, 0.05]). `missed_passes.py`: 2026-11-29 ran without new work (queued lines only), not a finding.
**Blocked.** `scripts/night-sync.sh push` still refuses for the same reason as yesterday (`main` lags `c8-gap`; the check wants `main` to contain `night/main`). Not worked around: merging `c8-gap` into `main` needs the owner's approval line. Effect: the `locked` collect queue line (all five runs) is not on the night host, so nothing is collected or scored yet. Tonight's runs (finish `locked-105`, then the fallback list) go on from the night host's own queue.
**Not built.** No queue changes (nothing useful fits beside `locked-105`; `locked-101b` replicate waits on disk and the owner).
**Minions.** Not needed (journal-only commit; scan_diff skipped as no code or data changed).

Night 2026-11-29/30: no finding (locked-run progress, nothing scored).
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-12-01: all five locked runs scored (draft verdict), C8 refresh for `locked-101r`, job P queued on seed 101

TLDR: Read the night 2026-11-30 and found `locked-105` finished and the collect of all five locked runs done, so I ran `verdict.py decide` on them for the first time, because the road says the verdict follows the collects; C1 holds on 3 of 5 streams, C3 and C4 do not, C8 holds on all five once `locked-101r` gets the in-flight fields from the exact replay, and C5 and C7 are not in yet, so `reports/verdict-locked.md` is a draft; I queued job P (C5b) on locked seed 101 for tonight.
**Night.** 2026-11-30 (code de470fa): 148 GB free at 23:00, 121 GB at 23:38. `locked-105` finished (resumed part), collect of `locked-102r`, `103`, `104`, `105` ok, VM stopped. Influx data 37G; VM disk 51 GB free of 97. Inbox: nothing left to ask, pooled 7 nights unchanged (+0.037 [0.025, 0.05]). `missed_passes.py`: none. The owner's merge of `c8-gap` into `main` (de470fa) unblocked the push; this branch fast-forwarded to it.
**Locked runs read (logged).** `verdict.py decide --label locked` read the collected JSON of `locked-101r`, `102r`, `103`, `104`, `105`; scores read: C1, C3, C4, C6, C8. No threshold changed, nothing re-run, nothing tuned. `locked-102` (void) is not read.
**Built.** (1) `verdict.py c8-refresh`: `locked-101r` was collected on 2026-11-11, before C8's 2026-11-14 amendment, so its file had no in-flight fields and `decide` showed it void by exactly the documented 271 150 points. The new subcommand adds the in-flight and replay fields from the run's `config.json` and `summary.json` (no InfluxDB, no score, no raw count touched); the replay gives in-flight equal to the gap and C8 holds, which is the condition of amendment 2026-11-22 item 5. (2) `agent_proposals.py --locked-final` (only a locked seed, only with the flag) and `nightly.sh` passes it for seeds 101-105, because road step 5 wants C5b on the locked cases and the bench refused locked seeds. 181 tests green.
**Draft verdict** (`reports/verdict-locked.md`, five seeds, C5 and C7 missing): "edge forecasting is valuable" no, "online learning is justified" no, "agent layer is justified" no (C5 not run). C1: temp +0.529 [+0.484, +0.572], vibration +0.340 [+0.330, +0.349], wind +0.267 [+0.265, +0.270] pass; pressure +0.006 [+0.003, +0.010] and solar +0.025 [+0.022, +0.027] fail (dev: 3 of 5 as well). C2 holds (dev-c2-1x). C3 fails (edge control 6 of 19 rows). C4 fails (online beats frozen on no stream). C6 soft target met (base-sorted, outage 0.923, post 1.002). C8: all five hold.
**Read honestly.** The "no" on the first line follows the pre-registered verdict rule, not a new reading; the wording of the final report is for the verdict day. The C1 locked numbers sit close to dev, so no dev claim moved.
**Open for C7.** The replicate pair is not decided: `locked-102` (void for data loss, scores never read) and `locked-102r` have the same stream hash, but amendment 6 calls `locked-102` void, and `locked-101b` (the planned C7 replicate) needs a ~4 h run and 100 GB free. Default I take if the owner does not answer within two passes: no replicate run; C7 is reported as "stream hash identical on the 102 rerun" with the limit stated, and the verdict is written without a C7 pair.
**Queue tonight.** `l101-p` (job P, seed 101, 3 d, five streams, gemma3:4b and qwen3:8b, about 5.6 h, no checkpoint, fits the window). One seed a night: 102 to 105 follow on the next nights (hard date 2026-12-06 for the locked runs; whatever seeds are in by then go into the verdict with the wider interval). Merging several seeds' bench files for `decide --bench` is not built yet; it is the next step.
**Minions.** `scan_diff` over this pass's commits before the push (below).

Night 2026-11-30/12-01: finding (locked verdict inputs scored; recipe tags moved from `dev` to `locked` for C1, C3, C4, C6).
Open ideas: 5 (BACKLOG.md, Open).
**Blocked (2026-12-01 pass).** `scripts/night-sync.sh push` sends `main` only; this pass's commit (8050aaa) is on `c8-gap`, and `main` (de470fa, the owner's merge) is checked out in `.claude/worktrees/c8-merge`. Merging into `main` needs the owner's approval line, so I did not. Effect: `l101-p` and the `--locked-final` flag did not reach the night host; tonight it runs its own queue (nothing left, so the fallback list of dev runs). scan_diff over de470fa..HEAD: only false positives (dates read as phone numbers, the attribution address).

## Pass 2026-12-02: night idle, push still blocked by the unmerged `c8-gap` commit

TLDR: Read the night 2026-12-01 and found it idle (nothing queued reached the night host), because `l101-p` and the `--locked-final` flag sit in commit 8050aaa on `c8-gap`, which is not in `main`, and `night-sync.sh push` sends `main` only; I built nothing and did not work around it, since the merge needs the owner's approval line.
**Night.** 2026-12-01 (code de470fa): 121 GB free at 23:00, 146 GB at end; VM cold start ok; escalation inbox empty, pooled 7 nights unchanged (+0.037 [0.025, 0.05]); fallback list exhausted, no run. `missed_passes.py`: 2026-12-01 idle, 0 behind main; not a finding. Night host 143 GB free, influx data 38G, VM disk 50 GB free of 97. 181 tests green.
**Effect.** Job P on locked seed 101 (C5b) has now missed two nights; the hard date for the locked runs is 2026-12-06. Unmerged: 8050aaa (c8-refresh, `--locked-final`, draft `reports/verdict-locked.md`, queue line `l101-p`).
**Default.** If the owner does not merge `c8-gap` into `main` within two passes, I keep waiting and the verdict is written without C5 locked, stated as a limit.
**Minions.** Not needed (journal-only commit).

Night 2026-12-01/02: no finding (idle night).
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-12-03: job P on locked seed 101 read (first locked C5b point), gemma3:4b missing on the night host

TLDR: Read the night 2026-12-02 and found `l101-p` (job P on locked seed 101) finished, with the rules and qwen3:8b both failing C5b on pressure and the gemma3:4b arm void because that model is gone from the night host's Ollama, so every one of its 250 calls was refused; I built the pooling of several seeds' bench files for the verdict, because the final C5b reading comes one seed a night, and queued `l102-p` for tonight.
**Night.** 2026-12-02 (code cf0b5d0): 130 GB free at 23:00, 134 GB at 03:50 (night host 139 GB now); VM cold start ok, stopped by the script; influx data 37G, VM disk 52 GB free of 97. Inbox: nothing left to ask, pooled 7 nights unchanged (+0.037 [0.025, 0.05]). `missed_passes.py`: none. `l101-p`: ok, 17 359 s (4.8 h), inside the window.
**Result, seed 101 (locked, one run, from `runs/night/agent/proposals-l101-p.txt`).** C5b: rules macro 0.9601 [0.9227, 0.9943], worst pressure/600 1.0762, fail; agent:q8b macro 0.9828 [0.9418, 1.0177], worst pressure/600 1.0725, fail; agent:g4b 1.0000, fail. q8b: 250 calls, 2 invalid, 74 accepted, 15 rollbacks, 20 rejected, p50 50 s, p95 144 s, 2 timeouts at 300 s. Both rules and model win on solar (0.866 and 0.868) and lose on pressure, as on dev.
**Incident, gemma3:4b.** All 250 `g4b` calls got HTTP 404 `model 'gemma3:4b' not found`: the night host's Ollama now lists qwen3.5:9b, qwen2.5-coder:7b and 14b, gemma4:12b-mlx, qwen3:8b and phi4-mini, no gemma3:4b (read-only list over ssh). So its 1.000 is "no proposals", the same number the model gave on dev (a no-op there as well), but this time for a different reason. I did not pull the model (downloads on the night host need the owner). Effect on the verdict: none beyond the arm being untested live on locked seeds; the C5b "any arm" rule is still decided by rules-twin-like arms and q8b.
**Read honestly.** One locked seed, one run. Nothing here moves a dev claim: the pattern (gain on solar, loss on pressure, q8b not ahead of the rules) is the dev pattern. No threshold changed, nothing tuned.
**Built.** `V.merge_benches` and `verdict.py decide --bench a.json,b.json`: pools bench results of several seeds from the per-hour sums (hour keys offset per seed), recomputes every row, and sums the call counters; the pooled CI uses all seeds. Checked on real data: pooling the seed-101 file with itself reproduces every row ratio. 182 tests green.
**Queue tonight.** `l102-p` (about 5 h). Then 103, 104, 105 on the next nights, one per pass; l105-p ends on the morning of 2026-12-07, inside the moved hard date 2026-12-08 (amendment 7).
**Locked runs logged.** Job P (C5b) on seed 101 read; no simulation run.

Night 2026-12-02/03: finding (first locked C5b reading: rules and qwen3:8b both fail C5b on seed 101, as on dev; gemma3:4b arm void by a missing model).
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-12-04: job P on locked seed 102 read (second locked C5b point); queue l103-p

TLDR: Read the night 2026-12-03 and found `l102-p` (job P on locked seed 102) finished, with the rules and qwen3:8b both failing C5b again on pressure and the gemma3:4b arm void again (model still missing on the night host), because the road asks for one locked seed a night; I built nothing new, because the pooling for several seeds is already in and the rest of the road waits on the remaining seeds, and queued `l103-p` for tonight.
**Night.** 2026-12-03 (code d1ef802): 139 GB free at 23:00, 130 GB at 03:58 (night host 138 GB now); VM cold start ok, stopped by the script; influx data 37G, VM disk 52 GB free of 97. Inbox: nothing left to ask, pooled 7 nights unchanged (+0.037 [0.025, 0.05]). `missed_passes.py`: none. The push of yesterday reached the night host.
**Result, seed 102 (locked, one run, from `runs/night/agent/proposals-l102-p.txt`).** C5b: rules macro 0.9892 [0.967, 1.0254], worst pressure/600 1.0234, fail; agent:q8b macro 1.0014 [0.9737, 1.0288], worst pressure/600 1.0377, fail; agent:g4b 1.0000, fail. q8b: 250 calls, 2 invalid, 61 accepted, 29 rejected, 23 rollbacks, p50 51.6 s, p95 149.1 s. g4b: 250 of 250 invalid (HTTP 404, `gemma3:4b` not found), so its 1.000 means "no proposals". The seeds 101 and 102 pattern matches dev: solar gains, pressure loses, the model is not ahead of the rule.
**Read honestly.** Two locked seeds, one run each. Nothing moves a dev claim, no threshold changed, nothing tuned. The gemma3:4b model is still absent; I did not pull it (a download on the night host needs the owner). Effect: that arm stays untested live on locked seeds; it never proposed a switch on dev either.
**Recipe.** `docs/recipe.md` model-selection line extended with the two locked readings, tag `locked`, partial.
**Queue tonight.** `l103-p` (about 5 h). Then 104 and 105 on the next nights; `l105-p` ends on the morning of 2026-12-07, inside the hard date 2026-12-08.
**Locked runs logged.** Job P (C5b) on seed 102 read; no simulation run.
**Minions.** Not needed (queue line and text edits only; scan_diff below).

Night 2026-12-03/04: no finding (second locked C5b reading repeats the dev pattern; nothing new).
Open ideas: 5 (BACKLOG.md, Open).
**Blocked (2026-12-04 pass).** `scripts/night-sync.sh push` says "up to date" because it sends `main` (d1ef802) only; this pass's commit (43cb430, queue line `l103-p`) is on `c8-gap`. Merging into `main` needs the owner's approval line (hub rule 7), so I did not. Effect: `l103-p` does not reach the night host tonight; it runs its own queue (nothing left, so the fallback list). Default: if the owner does not merge within two passes, I keep waiting; the hard date 2026-12-08 stands, and the verdict is written on the scored seeds (101, 102) with the wider interval. scan_diff skipped: only journal, recipe and a queue line changed, no code or data.

## Pass 2026-12-05: idle night again (l103-p did not reach the night host); merged the queue line under the road-step-5 rule

TLDR: Read the night 2026-12-04 and found it idle, because `l103-p` (job P on locked seed 103) sat in commit 43cb430 on `c8-gap` and `night-sync.sh push` sends `main` only; I merged `c8-gap` into `main` under the standing rule for road step 5 (locked runs, C5b on locked cases), because two idle nights already cost the locked readings and the hard date is 2026-12-08; the push follows, so `l103-p` runs tonight.
**Night.** 2026-12-04 (code d1ef802): 137 GB free at 23:00 and at end (night host 138 GB); VM cold start ok, stopped by the script; influx data 37G, VM disk 52 GB free of 97. Inbox: nothing left to ask, pooled 7 nights unchanged (+0.037 [0.025, 0.05]). `missed_passes.py`: 2026-12-04 idle, 0 behind main; not a finding.
**Merge.** What goes into `main` is only commits 43cb430 (queue line `l103-p`) and ac3bbec (journal); no code, no threshold, no data. Same kind of change as d1ef802, which already sits on `main`.
**Queue tonight.** `l103-p` (about 5 h, fits the window). Then 104 and 105 on the next nights, one per pass. Nights left to the hard date 2026-12-08: 12-05 (103), 12-06 (104), 12-07 (105, ends the morning of 12-08, edge of the date).
**Built.** Nothing: the next road items wait on the remaining locked seeds (C5b pool) and on the owner's C7 call.
**Open for the owner (unchanged).** gemma3:4b missing on the night host (arm void on locked seeds); C7 replicate (default in the 2026-12-01 entry).
**Locked runs logged.** No locked run started or read this pass beyond the already logged job P on 101 and 102.
**Minions.** Not needed (journal and queue-line only).

Night 2026-12-04/05: no finding (idle night).
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-12-06: job P on locked seed 103 read (third locked C5b point); queue l104-p

TLDR: Read the night 2026-12-05 and found `l103-p` (job P on locked seed 103) finished, with the rules and qwen3:8b both failing C5b again on pressure, and the gemma3:4b arm valid this time because the model is back on the night host; I built nothing, because the road waits on seeds 104 and 105, and queued `l104-p` for tonight and fast-forwarded `main` to this branch so the push reaches the night host.
**Night.** 2026-12-05 (code bfb953c): 135 GB free at 23:00, 134 GB at 05:33; VM cold start ok, stopped by the script; influx data 37G, VM disk 52 GB free of 97. Inbox: nothing left to ask, pooled 7 nights unchanged (+0.037 [0.025, 0.05]). `missed_passes.py`: none. `l103-p`: ok, 23 586 s (6.6 h), inside the window but near its edge: l104-p and l105-p must not grow.
**Result, seed 103 (locked, one run, from `runs/night/agent/proposals-l103-p.txt`).** C5b: rules macro 0.9724 [0.9538, 0.9943], worst pressure/600 1.0534, fail; agent:q8b macro 0.9825 [0.9506, 1.0163], worst pressure/600 1.0837, fail; agent:g4b 1.0000, fail. q8b: 250 calls, 7 invalid, 58 accepted, 23 rejected, 12 rollbacks, p50 59.6 s, p95 185.9 s. g4b: 250 calls, 0 invalid, all 250 `keep` (checked in `g4b.jsonl`), p50 9.0 s. Solar gains (rules 0.866, q8b 0.852), pressure loses, as on dev and seeds 101 and 102.
**Incident, gemma3:4b (resolved without me).** The night host's Ollama lists gemma3:4b again (read-only check over ssh); I did not pull it. Seeds 101 and 102 stay read with the arm void, as the amendment of 2026-12-05 says; they are not re-run. Several `extract` calls in the log time out at 300 s on qwen3:8b: these are the 2 to 7 invalid calls counted above, nothing new.
**Read honestly.** Three locked seeds, one run each. Nothing moves a dev claim, no threshold changed, nothing tuned. On seed 103 the rules arm is a bit worse on pressure than on dev; the model is not ahead of the rule on any locked seed.
**Recipe.** Model-selection line extended with seed 103; tag `locked`, partial.
**Queue tonight.** `l104-p` (about 5-6 h). `l105-p` the night after (ends the morning of 2026-12-08, inside the hard date 2026-12-10). Nights 12-08 and 12-09 are spare.
**Merge.** `main` was already two commits ahead of `c8-gap` (the 2026-12-05 merge and the hard-date amendment 8); I fast-forwarded `c8-gap` to `main`, and this pass's commit goes to `main` the same way under the standing rule for road step 5 (queue line and journal only, no code, no data).
**Locked runs logged.** Job P (C5b) on seed 103 read; no simulation run.
**Minions.** `summarize_file` not needed (night log small; read with grep); `scan_diff` below.

Night 2026-12-05/06: no finding (third locked C5b reading repeats the dev pattern; nothing new).
Open ideas: 5 (BACKLOG.md, Open).

## Decision 2026-12-06 (owner: "Run SkyLink"): C7 replicate and locked C5a before the hard date

TLDR: Planned `locked-101b` (C7 replicate) for the night of 12-08 and a locked C5a reading (job T) for 12-09, and fixed the C5a settings before any locked case is read, because C7 has no replicate pair and C5a is the only route left to "justified"; the job T locked path is being built on branch `c5a-locked`, nothing run yet.
**Why now.** The owner approved the gap analysis's two recommendations. C5b has failed on seeds 101-103; C5a has no locked reading.
**Fixed settings (pre-registered here, before reading).** Arms rules, gemma3:4b and qwen3:8b on the night host's Ollama (the C5b arms; two sizes as C5 requires). 30 cases per class from locked seeds 101-105, 7 days, five streams. Three worked examples per class from the dev pool only, so no locked case leaks into the prompt. Per-stream menus (O1) on. Timeout 300 s. The bar is unchanged: macro-F1 >= 0.80 and >= +0.15 over rules.
**Order.** 12-07 `l105-p`; 12-08 `locked-101b` added by that day's pass only after `l105-p` finished; 12-09 the `t-locked` line in `config/agent-queue.txt` once the code is merged (road step 5 has both).
**Locked runs logged.** None run in this entry.

## Pass 2026-12-07: l104-p cut and its qwen3:8b arm broken by a minions update on the night host; t-locked moved up to tonight

TLDR: Read the night 2026-12-06 and found `l104-p` (job P on locked seed 104) cut at 06:00 with 215 of 227 qwen3:8b calls invalid, because the night host's mcp-minions checkout was pulled on 2026-12-06 from fd8388d (cloned 2026-10-16, the code every earlier job P bench ran on) to 0080036, whose `extract` now adds an `_unverified` field that our proposal schema refuses; I did not work around it (the fix is outside this repo), held `l104-p` and `l105-p`, and queued the planned `t-locked` (C5a, classify only, not hit by the change) for tonight instead of 12-09.
**Night.** 2026-12-06 (code 04a6104): 58 GB free at 23:00 and at 06:01 (135 GB on 2026-12-05); VM cold start ok, stopped by the script; influx data 37G, VM disk 52 GB free of 97. Inbox: nothing left to ask, pooled 7 nights unchanged (+0.037 [0.025, 0.05]). `missed_passes.py`: none.
**Incident 1, l104-p (locked seed 104, partial).** `cut.json`: 2.79 of 3 days in 25 262 s, cut at 06:00, no checkpoint. qwen3:8b: 227 calls, 215 invalid (199 `schema: Additional properties are not allowed ('_unverified' was unexpected)`, 16 `MINION_BACKEND_ERROR`), 3 accepted; mean latency 100.3 s (l103-p p50 59.6 s). gemma3:4b: 227 calls, 0 invalid, mean 9.9 s. Rules: 34 accepted, 4 rollbacks. No `result.json`, so nothing was scored and no C5b number was read. Cause, from read-only checks on the night host: `git reflog` of `~/Code/ai-henchmen` shows the first pull since the clone at 2026-12-06 10:53, fast-forwards to 0080036 by 13:46; `minions/tools.py` `extract` returns `{**out, "_unverified": [...]}` for optional fields it cannot find in the source, and our `reason` is free text. The bench calls `~/Code/mcp-minions` (`MINIONS_DIR` default), so it took the new code. Seeds 101-103 ran on fd8388d; a 104/105 reading on 0080036 would mix two minion versions in one pooled C5b reading. Partial run: the owner decides; I count it as void and did not read it.
**Incident 2, disk.** 58 GB free on the night host (df now 59 GB), below the 100 GB bar for any simulation (`MIN_SIM_FREE_GB`), so `locked-101b` (C7 replicate) cannot start. Not explained: the drop of about 77 GB fell on 2026-12-06, the day the henchmen sandbox VM was set up there (`colima list`: profiles `default` 100 GiB and `henchmen` 30 GiB, both stopped; `~/.colima/_lima` 44 GB). Not proved; nothing deleted.
**Decision.** (a) `l104-p` and `l105-p` commented out in `config/proposal-queue.txt` until job P runs on fd8388d again, or the owner accepts the new version. (b) `t-locked` queued tonight, exactly the line pre-registered on 2026-12-06. Its settings stay as fixed then; added before reading: it runs on mcp-minions 0080036 (classify; `triage` reads only `label`, so the `_unverified` change does not touch it; no `MINION_ESCALATION` set, so no ladder). The agent eval resumes if cut. (c) `locked-101b` waits on 100 GB free.
**Read honestly.** No new reading this night. The hard date 2026-12-10 leaves nights 12-07, 12-08, 12-09: if the owner pins minions to fd8388d, 104 and 105 can still run on 12-08 and 12-09 (about 6.6 h each, near the window edge); otherwise C5b is written on seeds 101-103.
**Locked runs logged.** `l104-p` (job P, seed 104): started 2026-12-06 23:00, cut 06:00, void (incident 1), not read. `t-locked` (C5a, seeds 101-105) queued for 2026-12-07.
**Minions.** `summarize_file` not needed (cut.json and jsonl counted by script); `scan_diff` below.

Night 2026-12-06/07: no finding (incident: cut run, broken arm, disk under the simulation bar).
Open ideas: 5 (BACKLOG.md, Open).

## Pass 2026-12-09: locked C5a read (fails), verdict written, experiment stops

TLDR: Read the locked triage run (`t-locked`) and wrote the final verdict in `reports/verdict.md`, because it was the last run that could land before the 2026-12-10 hard date; none of the three claims holds, and under the finish line of 2026-11-22 the experiment stops.
**Nights.** 2026-12-07 (code 907a76f): `t-locked` ran 23:00 to 02:04, ok. 2026-12-08: idle, nothing queued was left; 55 GB free at 23:00 (60 GB now), influx data 37G, VM disk 52 GB free of 97. No pass ran on 2026-12-08. Missed passes: 1 night(s) ran without new work: 2026-12-08 (idle, code 907a76f, 0 behind main). Inbox: no unanswered questions, pooled 7 nights unchanged (+0.037 [0.025, 0.05]).
**Result, C5a (locked, one run, 90 cases from seeds 101-105, `runs/night/agent/t-locked/report.md`).** rules 0.586, gemma3:4b 0.658 (+0.072), qwen3:8b 0.751 (+0.165), no invalid answers; p50 1.4 s and 103 s. Fails: qwen3:8b clears the +0.15 margin, not the 0.80 bar. Settings as fixed on 2026-12-06, not re-run.
**Result, C5b pooled (seeds 101-103).** rules 0.973 [0.953, 0.992], qwen3:8b 0.990 [0.968, 1.012], gemma3:4b 1.000; pressure worse than 1 % for the rules and qwen3:8b. Fails.
**Read honestly.** C5a's bootstrap interval for qwen3:8b, [0.65, 0.84], straddles the bar; it was computed for the report and decides nothing. C5b has three seeds, C7 none. All limits are listed in the verdict.
**Verdict.** Edge forecasting valuable: no (C3). Online learning justified: no (C4). Agent layer justified: no (C5a, C5b).
**C8 again.** The pull had replaced the day host's refreshed `locked-101r` file with the night host's older one, so `decide` first showed it void; `verdict.py c8-refresh` (as on 2026-12-01, exact replay) restored it. C1, C3, C4, C6 then match the 2026-12-01 draft.
**Not run.** `locked-101b` (needs 100 GB free). `l104-p` and `l105-p` stay held. Nothing queued for tonight. Nothing deleted.
**Finish line.** C1 unchanged, C3 unchanged, C4 unchanged, C6 unchanged, C5a first reading 0.751, C5b first pooled reading -1.0 %: **no improvement**. Stop. The owner turns off the daily pass and the night host's nightly daemon.
**Locked runs logged.** `t-locked` (job T, seeds 101-105): ran 2026-12-07 23:00 to 02:04, read this pass. Job P benches of seeds 101-103 pooled.
**Minions.** `summarize_file` not needed (night logs short); `scan_diff` over this pass's commit before the push.

Night 2026-12-07/08: finding (first locked C5a reading: fails; recipe tag moves to `locked`).
Night 2026-12-08/09: no finding (idle).
Open ideas: 4 (BACKLOG.md, Open).
**Not merged (2026-12-09 pass).** This pass's commit stays on `c8-gap`. The standing rule used earlier covers queue lines for locked runs; I did not stretch it to putting the final verdict into `main`, and nothing waits on the night host tonight. The owner decides the merge.
