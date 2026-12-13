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

## MTH-2 — `mann-whitney`

```bash
PYTHONPATH=. python docs/research/2026-12-m15-methods-aa/aa_mann_whitney.py \
  > docs/research/2026-12-m15-methods-aa/aa_mann_whitney.json
```

20 000 iterations per cell, α = 0.05, σ ≈ 0.0015. Every cell is a null for
Cliff's δ (identical arms, or two symmetric distributions about one centre); the
method's kernel `cliffs_delta` and its t rule are scored beside scipy's textbook
`mannwhitneyu` (permutation variance) on the SAME draws.

| Cell | FPR `mann-whitney` | FPR textbook MWU | false-positive share below zero |
|---|---|---|---|
| n=20/20 identical normal | 0.0537 | 0.0500 | 0.51 |
| n=100/100 identical lognormal | 0.0537 | 0.0532 | 0.49 |
| n=50/50 sd 1 vs 3, same centre | 0.0527 | 0.0707 | 0.52 |
| n=30/120 sd 1 vs 3, same centre | 0.0478 | 0.0099 | 0.51 |
| n=120/30 sd 1 vs 3, same centre | 0.0501 | 0.1362 | 0.51 |
| n=200/200 rounded counts (ties) | 0.0510 | 0.0506 | 0.49 |

Readings:

1. **Where the arms share a distribution, both are calibrated** — the textbook
   test's home ground, ties included.
2. **Where a change moves the spread without moving the centre, the textbook test
   is not a test**: 1.0% when the larger arm is the wider one, 13.6% when the
   smaller arm is — a factor of thirteen between two designs that differ only in
   which arm got more traffic. `mann-whitney` reads 4.8% and 5.0%.
3. **The normal reference was measured first and rejected**: 6.2% at 20/20 on
   identical normals. The t reference (Brunner–Munzel's own) reads 5.4%; it stays
   slightly liberal at small identical arms (≤ 2.5σ), a known property of the test.
4. **The sign column is 0.5 everywhere** — a symmetric statistic on a symmetric
   null leans nowhere.
