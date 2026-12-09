# Skylink Station: the verdict

TLDR: Scored the pre-registered criteria on locked seeds 101-105, because the experiment's hard date is 2026-12-10; none of the three verdict claims holds, although plain online forecasting beats the naive baseline on three of five streams at a small cost.

Written 2026-12-09, after the last run that could land before the hard date. Criteria and rules: `docs/success-criteria.md`,
fixed before the runs; no threshold or verdict rule was changed. Full tables: `reports/verdict-locked.md` (made by
`scripts/verdict.py decide`).

## The three claims

| Claim | Rule | Verdict | Why |
|---|---|---|---|
| Edge forecasting is valuable | C1 and C2 and C3 | **no** | C1 and C2 hold, C3 does not |
| Online learning is justified | C4 | **no** | online beats the frozen model by the required margin on no stream |
| The agent layer is justified | (C5a or C5b) and C5c | **no** (lift not shown) | C5a and C5b both fail; C5c holds |

## Criteria

| | Result on locked seeds | Holds |
|---|---|---|
| C1 accuracy (3 of 5 streams, skill >= 0.10) | temp +0.529 [+0.484, +0.572] (1 h), vibration +0.340 [+0.330, +0.349] (1 s), wind +0.267 [+0.265, +0.270] (30 s); pressure +0.006 and solar +0.025 fail | yes |
| C2 edge budget (measured on a dev-seed run at 1x on the night host) | 0.024 core, 257 MB, p99 step 21.8 ms, against 0.5 core, 512 MB, 50 ms | yes |
| C3 recovery (median <= 15 min per event kind) | too slow on pressure after drift end (25.3 min) and step (32.3), and on solar after drift end (41.3) and step (42.0); the other 12 rows pass | no |
| C4 online vs static | passes on no stream | no |
| C5a triage (macro-F1 >= 0.80 and >= rules + 0.15) | rules 0.586; gemma3:4b 0.658 (+0.072); qwen3:8b 0.751 (+0.165) | no |
| C5b forecast lift (>= 3 %, CI excluding 0, no stream > 1 % worse) | pooled seeds 101-103: qwen3:8b ratio 0.990 [0.968, 1.012], pressure 1.066; gemma3:4b 1.000 (never switched) | no |
| C5c cost | calls do not block the loop; figures below | yes |
| C6 outage (soft target, within 10 %) | best strategy (sorted backfill): 0.923 during the outage, 1.002 afterwards | met |
| C7 reproducibility | **not run** on locked seeds | open |
| C8 data integrity | all five runs account for every point | yes |

**C5a detail.** 90 locked cases, 30 per class, one run, three worked examples per class from dev seeds, per-stream menus. qwen3:8b
meets the margin over the rules and misses the absolute bar by 0.049. A bootstrap over cases (2000 resamples, added for this
report, not part of the pass rule) gives qwen3:8b [0.65, 0.84], so 90 cases cannot place it firmly on either side of 0.80; the
pre-registered rule reads the point value, and it fails. All three classes are not equally hard: both models got all 30 replay
artefacts, qwen3:8b got 25 of 30 real events and 14 of 30 sensor faults. No invalid answers. p50 / p95 latency: gemma3:4b
1.4 / 3.4 s, qwen3:8b 103 / 219 s.

**C5b and C5c detail.** The trailing-MAE rule, for comparison: ratio 0.973 [0.953, 0.992], pressure 1.052. It is ahead of both
models and still short of the 3 % bar. qwen3:8b, 750 calls: 11 invalid, 193 proposals accepted, 72 rejected, 50 rolled back,
p50 54.5 s, p95 168 s. gemma3:4b: valid on seed 103 only (250 calls, p50 9.0 s, p95 12.0 s).

## What is weaker than planned

1. **C5b rests on three seeds, not five.** An update of the model-calling library on the night host broke the qwen3:8b arm of
   seed 104 (run void, not read); seed 105 was held for the same reason and never ran.
2. **The gemma3:4b forecasting arm is void on seeds 101 and 102:** the model was missing on the night host, so 500 of its 750
   calls were refused. Its one valid seed shows no switches.
3. **C7 has no replicate pair:** the planned second run of seed 101 needs 100 GB free disk, and the night host had about 60 GB.
   What there is: the rerun of seed 102 produced the same stream hash and emitted counts as the first, voided run. That covers
   the data half of C7, not the "per-model MAE within 1 %" half, which was shown on dev seeds only.
4. **C5a ran on a newer version of the model-calling library** than the C5b seeds. Its classify call reads only the label, which
   the change does not touch.
5. **Seed 101** (`locked-101r`) counts under the C8 wording amended 2026-11-14 (points still in the link buffer at the end are not
   missing), checked by exact replay.
6. **Not scored on locked seeds:** retrospective review (C5d), escalation (C5e) and slow wear (C9). Their results are `dev` only.

## Hypotheses these runs speak to

- H5 (online with drift detection beats static by >= 15 % after a change): **not supported**.
- H6 (models up to 4B fail triage, with > 5 % invalid answers): the 4B model **failed as guessed**, but none of its answers was invalid.
- H7 (agent proposals give no measurable forecast lift): **supported** for qwen3:8b (-1.0 %, CI includes 0).
- H9 (the River service fits the edge budget with room to spare): **supported**.
- The others were not re-scored for this report.

## What to do with it (short form of `docs/recipe.md`)

1. Check each stream against persistence before building anything. It paid on temperature, vibration and wind, not on pressure or solar.
2. Use a plain online linear model. It is cheap enough that the model servers, not the forecaster, set the hardware budget.
3. Do not expect online learning to react to events. It keeps a model from going stale, no more.
4. Forecast at the edge and key history by event time; replayed data then costs little.
5. Do not let a language model pick forecasting models. A trailing-error rule did better and costs nothing.
6. For alert triage, rules catch replay artefacts; a model helps with the rest but did not reach the bar here, and sensor faults are
   where it is weakest.

## Next experiment (ideas, not part of this verdict)

- Teacher loop: a big model's reviewed answers as the edge model's worked examples (pre-register first).
- Pretrained time-series models against River (hypotheses F1-F7 in `BACKLOG.md`).
- Retrospective review on locked data.
- Why the night host's disk loses tens of GB a night.
- A checked healthy reference for slow wear (moved to the next experiment on 2026-10-25).

## Finish line (amendment of 2026-11-22)

Against the draft of 2026-12-01 on the same locked seeds: C1 unchanged; C3 unchanged; C4 unchanged; C6 unchanged; C5a 0.751 and
C5b -1.0 % are first readings with nothing to compare against. **No improvement**, and the verdict is written, so the experiment stops.
