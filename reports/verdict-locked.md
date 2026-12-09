# Verdict pipeline: locked

Runs: locked-101r, locked-102r, locked-103, locked-104, locked-105. Void (C8): none.

## Verdict lines (section 2)

- **Edge forecasting is valuable**: no
- **Online learning is justified**: no
- **The agent layer is justified**: no

## C1 accuracy
C1 holds: 3 of 5 streams pass.

| stream | pass | best River model | h (s) | pooled skill [95% CI] | per-seed mean ± sd |
|---|---|---|---|---|---|
| pressure | no | lin_lag | 60 | +0.006 [+0.003, +0.010] | +0.007 ± 0.007 |
| solar | no | snarimax | 5 | +0.025 [+0.022, +0.027] | +0.025 ± 0.003 |
| temp | yes | lin_rls_slow | 3600 | +0.529 [+0.484, +0.572] | +0.530 ± 0.109 |
| vibration | yes | lin_lag_reset | 1 | +0.340 [+0.330, +0.349] | +0.338 ± 0.046 |
| wind | yes | lin_rls | 30 | +0.267 [+0.265, +0.270] | +0.261 ± 0.025 |

## C2 resource budget
C2 holds: mean 0.024 core, max RSS 256.7 MB, p99 step 21.82 ms, compression >= 60x: yes.

## C3 recovery
C3 does not hold. Backfill strategy taken for link-ups: base-arrival.

| stream / event | pooled events (max) | best median (min) | pass |
|---|---|---|---|
| pressure/drift_end | 15 | 25.3 | no |
| pressure/front | 12 | 3.7 | yes |
| pressure/outage_end | 114 | 1.0 | yes |
| pressure/step | 12 | 32.3 | no |
| solar/drift_end | 10 | 41.3 | no |
| solar/outage_end | 117 | 2.5 | yes |
| solar/step | 11 | 42.0 | no |
| temp/drift_end | 16 | 0.9 | yes |
| temp/outage_end | 117 | 3.5 | yes |
| temp/step | 7 | 5.8 | yes |
| vibration/drift_end | 14 | 0.4 | yes |
| vibration/outage_end | 117 | 10.9 | yes |
| vibration/step | 10 | 13.9 | yes |
| wind/drift_end | 12 | 12.0 | yes |
| wind/outage_end | 118 | 1.5 | yes |
| wind/step | 12 | 0.3 | yes |

Edge control at the same link-ups: 6 of 19 (stream, horizon) rows pass.

## C4 online vs static
C4 does not hold: lin_lag passes on no stream.

## C5 agent lift
- C5A: does not hold
- C5B: does not hold
- C5C: holds

## C6 outage degradation (median MAE ratio base / edge)

| arm / phase | ratio |
|---|---|
| base-arrival/normal | 1.0 |
| base-arrival/outage | 0.976 |
| base-arrival/post | 1.023 |
| base-ignore/normal | 1.0 |
| base-ignore/outage | 1.012 |
| base-ignore/post | 1.061 |
| base-sorted/normal | 1.0 |
| base-sorted/outage | 0.923 |
| base-sorted/post | 1.002 |

Soft target (best strategy within 10 % after the first 10 min): met (base-sorted).

## C7 reproducibility
not run (no replicate pairs)

## C8 integrity
- locked-101r: ok
- locked-102r: ok
- locked-103: ok
- locked-104: ok
- locked-105: ok
