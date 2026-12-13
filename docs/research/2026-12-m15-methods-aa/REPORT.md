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

## MTH-3 — `ci: bca` (measured, not shipped)

```bash
python -I docs/research/2026-12-m15-methods-aa/aa_bca.py \
  > docs/research/2026-12-m15-methods-aa/aa_bca.json
```

Self-contained (numpy + scipy.special): the option was refused, so the script
imports no abkit code. 4 000 iterations per cell, 1 000 index-resampling
replicates, α = 0.05, σ ≈ 0.0034. Each draw is bootstrapped once and both
intervals are read off the same replicates, so the columns differ only by the
interval rule. Its BCa is the textbook one — checked against scipy's
`_bca_interval` on identical replicates (levels equal to 2e-16).

| Cell | FPR percentile | FPR BCa | BCa false positives with `a` on the estimate's side |
|---|---|---|---|
| n=30/30 identical normal | 0.0532 | 0.0558 | 0.53 |
| n=20/20 lognormal σ=1.0 | 0.0853 | 0.1285 | 0.98 |
| n=40/40 lognormal σ=1.5 | 0.0755 | 0.1490 | 1.00 |
| n=200/200 lognormal σ=1.5 | 0.0772 | 0.1305 | 1.00 |
| n=40/40 lognormal σ=1.5, relative | 0.0855 | 0.1217 | 0.90 |

Readings:

1. **On symmetric data the two agree** — BCa has nothing to correct.
2. **On skewed data BCa doubles the false positives**, and more units do not
   rescue it (13% at 200 an arm).
3. **The last column is the mechanism**: the jackknife acceleration is set by
   the largest unit in either arm, which is also what pulled the estimate off
   zero, so the correction pushes the interval further the same way.
4. **The sign column is ~0.5 for both** (in the JSON): a symmetric error, which
   only the FPR column sees.

Decision: `ci: bca` is not offered (statistics-changes §4.9).

## MTH-5 / D7 — does CUPED's in-sample θ cost coverage at small n?

```bash
PYTHONPATH=. python docs/research/2026-12-m15-methods-aa/aa_cuped.py \
  > docs/research/2026-12-m15-methods-aa/aa_cuped.json
```

10 000 exact-null draws per cell, α = 0.05 (σ ≈ 0.0022); covariate correlation
ρ = 0.8, so CUPED removes 64% of the variance — the setting where θ's
estimation matters most. `cuped-t-test` beside `t-test` on the SAME draws, both
references:

| Cell | t-test normal | CUPED normal | t-test student | CUPED student |
|---|---|---|---|---|
| n=10/10 normal | 0.078 | 0.099 | 0.048 | 0.063 |
| n=20/20 normal | 0.064 | 0.072 | 0.049 | 0.057 |
| n=50/50 normal | 0.056 | 0.055 | 0.051 | 0.051 |
| n=200/200 normal | 0.051 | 0.052 | 0.049 | 0.051 |
| n=30/30 lognormal | 0.053 | 0.056 | 0.039 | 0.043 |

**Reading.** θ's in-sample optimism is real and is an O(1/n) term: +2.1 pp at
10 units per arm, +0.8 pp at 20, nothing measurable from 50 on. Every row
abkit draws a verdict from has at least `limits.min_units_per_arm` units per
arm (default **100**), where the excess is below this instrument's resolution.
**Decision (D7): cross-fitting is not built.** It would add a fold split, a
second θ and a new identity to buy back a cost that the small-sample gate
already keeps out of every verdict; a project that lowers the gate below ~50
should pair CUPED with `reference: student`, which takes the bulk of it back.
The sign column is flat (0.48–0.54) — the cost is symmetric width, not a lean.
