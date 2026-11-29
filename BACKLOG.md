# Backlog (ranked; shown five at a time)

Triaged with the owner on 2026-10-25: open ideas cut from about 20 to 7. An idea leaves this list only when it is tested or
written off with a reason (stop rule, `docs/success-criteria.md`). New ideas go into **Open**, ranked.

## Open
1. **Locked-seed verdict runs** (seeds 101-105, 7 days, all streams; road step 5). Inputs ready 2026-10-30: C2 measured on
   `dev-c2-1x` (holds), C7 and C8 shown working on dev (`reports/verdict-dev-r.md`). **Paused 2026-10-31**: the night host's disk ran
   out 37 min into `locked-101` and the Docker VM's disk broke. After that, 102-105 and the C7 replicate `locked-101b`, one a night. VM filesystem check done 2026-11-10: `e2fsck -fn` on the unmounted data disk (`/dev/vdb1`) found no errors; the superblock still says "clean with errors" from the single ENOSPC event of 2026-10-30 23:37 (cosmetic; clearing it needs a write, not done). `locked-101r` enabled in config/queue.txt 2026-11-10; it ran 2026-11-10 but fails C8 (raw 0.31% below emitted, no overflow; journal 2026-11-11), void pending the owner: cause first, then rerun 101 or go on to 102. Earlier note: (disk is no longer the block: 127 GB free at 23:00 on 2026-11-02, 128 on 2026-11-03). Job P check done 2026-11-02 (`p1-ci`). C8 amended 2026-11-14 (buffer content at the run's end counts as in flight, `locked-101r` stays void; cause: seed 101's last outage runs to the end of the run); the seed-101 re-run now waits only on the 100 GB disk bar and the owner's go.
2. **Job R, retrospective review (C5d)**: rules arm done on dev seed 3 (iteration 13, R1 0.943). Pilot on 8 windows done for
   Qwen3-14B and gemma-4-e4b, R2-R4 (iterations 16, 19). gemma-4-e4b on 40 windows done 2026-10-31. Qwen3-14B: R3 on 40 and R4 on 32 windows done 2026-11-01. R2 (0.685) and R4 with the summary in a second call (24 windows, 0.881, summaries 0.917) done 2026-11-03. Left: whether job R joins
   the locked runs; default in road step 5 (reported claim outside the verdict rule).
3. **Night host disk: where do 70-90 GB a night go?** Time Machine local snapshots holding the rewritten blocks of the VM's sparse disk is
   the leading explanation, not proved (2026-11-01: 101 to 35 GB in a day with no simulation, 19 snapshots; the VM data disk holds about 92 GB on the host and the VM uses about 59). The owner's call how to change it (it is outside this repo).
4. **Teacher loop.** After 5+ inbox nights: Claude's reviewed answers (`examples.jsonl` on the night host) as the 4B edge model's
   worked examples; does its accuracy on the residue rise night by night? Pre-register first.
5. **Foundation forecasting models as a zero-shot arm** (added 2026-11-22, owner: "add both to the backlog"; post-verdict only, so it does not touch the locked runs or the finish line). Two open-weights time-series foundation models, probabilistic, run locally: Timestral (Mistral, https://github.com/mistralai/timestral; sizes 5M, 28M, 123M, 209M, the largest 837 MB; modified MIT) and t0 (The Forecasting Company, https://github.com/theforecastingcompany/tfc-t0; MLX runtime for Apple silicon). Claims are theirs, not checked. Plan after the locked verdict: a dev-seed-only comparison of Timestral 28M and t0 against persistence and River, scored as C1 skill (+0.10 bar, CI excluding 0) and against the C2 edge budget (0.5 core, 512 MB RSS: the 209M size will not fit). Criteria fixed before any run; nothing downloaded until then. Counts under the finish line as a next-experiment idea: it resets nothing.
   *Hypotheses, written 2026-11-22 before any run (guesses; direction matters more than size):*
   - **F1** River already needs no training, so the fair comparison is a pretrained model against River, not against a trained model.
   - **F2** On temperature and pressure at long horizons (>= 600 s) a pretrained model matches River within 5 % MAE and may beat it.
   - **F3** At short horizons (<= 10 s) persistence is within 3 % of every model, pretrained ones included; none beats it by 5 %.
   - **F4** Vibration: no pretrained model beats persistence by 5 % at any horizon (as H1).
   - **F5** After a regime change or sensor drift the pretrained model recovers slower than River (River adapts online, a frozen model does not): the C4 test shows a >= 15 % MAE gap in River's favour in the hour after.
   - **F6** Cost: only the smallest sizes (5M, 28M) fit the C2 budget (0.5 core, 512 MB RSS), and only by forecasting in batches, not every second.
   - **F7** Net reading: a pretrained model is a useful starting point on a new sensor with no history, not a replacement for River. Decision after the Skylink verdict, owner: "Let SkyLink finish and then we decide."

## Closed (done)
- **Knowledge or model?** (2026-11-14): O2 on both models: physics text in the hint, e4b +0.011, Qwen3-14B -0.011, neither near the +0.03 bar. Written off with that reason; the 200-escalation-case check was not run, because no arm gained (owner may reopen).
- **ARF cost (H8, RQ5)** (2026-11-02): 10-28x lin_lag at 0.7-1.9 ms per step; wins on vibration, loses on wind (`reports/arf-cost-2026-11-02.md`).
- **Night fallback** (2026-10-29): `nightly.sh` runs `config/default-queue.txt` (dev seeds) when nothing queued ran, logs the commit
  in `runs/night-log.tsv`; the pass lists missed passes with `scripts/missed_passes.py`. See `docs/night-fallback.md`.
- **Bootstrap CI of the macro MAE ratio in `c5b_check`** (2026-10-29): paired on hours across streams; the bench stores
  per-hour sums from now on. The dev job P readings (seeds 1-3) predate it and stay point readings.
- **Base arm and backfill strategies** (RQ1): C6 ratios per phase and C3 recovery on dev seeds 1-3 (iterations 2, 12); both are in
  the verdict pipeline (iteration 18).
- **Drift mechanism that fits increment models**: closed on dev seeds in iteration 8 (C4/H5 not supported). Locked runs report both
  references (frozen and `lin_lag_retrain`).
- **Solar models**: clear-sky ratio, iteration 6; robust learners on the residue, iteration 9 (no win).
- **Cause of the dev-s2-drift raw hole**: the Docker VM disk filled; guard added, disk grown (2026-10-24).
- **Event-window scoring** for C4: built (`event_window_table`, `c4_verdict`) and used in iteration 8.
- **Move the stack to the night host**: done; the stack runs there every night.
- **Agent layer: nightly section and all five streams**: done (iteration 11).
- Standing tasks, not ideas (now only in `docs/daily-loop.md`): keep `docs/recipe.md` current after each night; watch the InfluxDB
  raw data growth (disk watch).

## Written off (2026-10-25, owner, with the reason)
- **Agent in the live stack** (was 3b): C5b is defined on the same replayed data, which the closed-loop bench provides; no verdict needs it.
- **Several horizons per stream for job P** (3c): job P showed no lift on three dev seeds; more horizons would not change the claim.
- **Jobs N and E live, and their scoring** (3a, 3d): no criterion or verdict depends on them; job R already tests the model as a
  summary writer (C5d).
- **Mirror the call log to the Influx `agent` bucket** (3e, second half): cosmetic; the JSONL call log is the record.
- **Post-switch outcome field in the call log** (3f): no criterion reads it.
- **Ontology experiments 2-5** (1c): O1 answered the question (a small station ontology is worth about a model size); the rest refine it.
- **Escalation follow-ups (a)-(c)** (1e): (a) is the inbox run itself (open item 4); (b) and (c) are open items 5 and 6.
- **Checked reference for wear** (1h, C9 follow-up): moved to the next experiment (Water Plant Co, its virtual pump sensors), where a checked reference
  is the central question.
- **Score charts** and **InfluxDB downsampling** (7, 8): presentation only; no finding can come from them.
- **Persist the Node-RED buffer** (9): C8 already voids a run hit by a restart; mitigation for the locked runs: no restarts or
  updates on the night host while they run.
