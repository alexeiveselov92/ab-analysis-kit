# M15 methods — the A/A readings

One committed, re-runnable artifact per new option (m15 D9). Each script draws
exact nulls in memory-bounded chunks, scores them through the same kernels
`abk run` uses, and writes its raw JSON beside itself.

## MTH-1 — `reference: student`

```bash
PYTHONPATH=. python docs/research/2026-12-m15-methods-aa/aa_student.py \
  > docs/research/2026-12-m15-methods-aa/aa_student.json
```

40 000 iterations per cell, α = 0.05, `t-test` `test_type: absolute` through
`from_suffstats_array` (bit-identical to the scalar entry — the parity test pins
it), both references scored on the SAME draws, so a difference between the two
columns is the reference and nothing else. σ of an FPR ≈ 0.0011.

| Cell | FPR normal | FPR student | false-positive share below zero (normal / student) |
|---|---|---|---|
| 10/10 normal | **0.0797** | 0.0489 | 0.50 / 0.49 |
| 30/30 normal | **0.0602** | 0.0509 | 0.50 / 0.51 |
| 15/60, sd 3:1, normal | **0.0785** | 0.0510 | 0.50 / 0.49 |
| 100/100 normal | 0.0530 | 0.0502 | 0.49 / 0.49 |
| 30/30 lognormal | 0.0514 | 0.0404 | 0.50 / 0.50 |
| 200/200 lognormal | 0.0483 | 0.0467 | 0.51 / 0.50 |

Readings:

1. **The default is anti-conservative below ~100 units an arm** — 60% too many
   false positives at 10/10, and the unequal-variance cell (the smaller arm
   carrying three times the spread — the Behrens–Fisher case) is as bad as the
   smallest balanced one. `student` is inside ±2σ of nominal in all three.
2. **At 100 units an arm the two have converged** to within 3σ of each other;
   beyond that the option changes nothing a reader would notice.
3. **On a skewed outcome `student` is conservative at 30/30** (0.040) — there the
   skew of the mean's sampling distribution, not the quantile, sets the error, and
   the normal reading's 0.051 is right by a cancellation of two errors. Recommend a
   bootstrap for small skewed arms; MTH-3's BCa is aimed at exactly that.
4. **The sign column is 0.5 everywhere**: a symmetric interval on symmetric data
   leans nowhere, so there is no STAT-2-style one-sided defect to report.
