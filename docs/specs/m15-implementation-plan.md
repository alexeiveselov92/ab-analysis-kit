# M15 Implementation Plan — new methods → `0.14.0`

> **STATUS: ✅ shipped as `0.14.0` (2026-12-13)** — MTH-1, MTH-2, MTH-4, MTH-5
> merged; MTH-3 (BCa) measured and withdrawn. An implementation record now.
> Designed 2026-12-13 (MTH-0). Inputs: the contour in
> [ROADMAP.md](../../ROADMAP.md) §M15, the stats-core review
> ([B5/B7/B8/C2](../research/2026-07-multi-arm-and-stats-core/stats-core-review.md)),
> [statistics-changes.md §4](statistics-changes.md) (the v2 list) and a code pass
> at `44b9b2c` (the `0.13.1` cut). Where this document says what the code does
> today, that was read, not remembered. Once a WP ships, its "as built" block
> becomes authoritative where it contradicts the design (the m9–m18 shape).

## 0. Scope, posture & decisions

### 0.1 The problem, in one paragraph

abkit's estimators are large-sample by construction: every closed-form method
reads its interval off the NORMAL distribution, the bootstrap reports the
first-order percentile interval, and nothing tests a hypothesis other than a
difference in means. That is the right default for an experiment with tens of
thousands of units per arm and it is wrong in three places analysts actually go:
**small segments** (a few hundred units, where `z` instead of `t` under-covers),
**heavy-tailed revenue** (where the percentile interval's skew error is the
whole story), and **"did the distribution move at all"** questions (rank tests).
M15 adds each as an **opt-in**: a new param value or a new registry name. No
default moves, so no published series moves.

### 0.2 What the code pass established

1. **Every closed-form interval goes through two kernels** — `effects.normal_test`
   / `normal_test_array` (absolute) and `relative_interval.relative_normal_test`
   (/`_array`) (relative, delta or Fieller) — and the quantile comes from ONE
   place, `effects._two_sided_quantiles`. A reference-distribution switch is
   therefore a `df` argument to four functions, not a fork of five methods.
2. **"Needs per-unit samples" is proxied by "declares a `seed` param"** in at
   least five places (`tuning/recompute._needs_seed`, the planner's refusal,
   `pipeline/state._needs_seed`, `analyze.compare_pairs`, `validate`). True
   today only because every sample-only method is a bootstrap. A deterministic
   sample-only method (a rank test) has no seed, and each proxy would then
   misclassify it: explore would try Tier E from persisted moments, the planner
   would size it with a t-test formula, the STATE writer would materialise it.
3. **The pipeline always hands a method per-unit containers** (`analyze.build_container`
   builds a `Sample` from the loaded arrays; the incremental backend reshapes
   per-unit totals into the same path). So any sample-only method runs in
   `abk run` unchanged; only the suffstats consumers (explore Tier E, `abk
   validate`'s panel engine, the planner) need the capability.
4. **`abk validate` scores through `from_suffstats`** (scalar) or
   `from_suffstats_array` (vector). A sample-only method fails each cell with
   its own `StatsError` — exactly what the bootstrap family has done since M4
   (D7 there). The A/A evidence for sample-only methods therefore comes from a
   committed research script, the m13 revalidation precedent, not from the
   matrix.
5. **The analysis unit IS the randomization unit for every sample metric**: the
   packaged macro joins facts to the cohort and the metric SQL aggregates per
   `unit_key`. The one place clustering leaks in is a **fraction metric whose
   `nobs` counts trials within a unit** (sessions per user): `build_container`
   sums `count`/`nobs` across units and `z-test` treats every trial as
   independent — the textbook cluster error, with an FPR above α.

### 0.3 Decisions

| # | Decision |
|---|---|
| D1 | **Student-t is a param, not a method**: `reference: normal \| student` on the five mean/ratio methods (`t-test`, `cuped-t-test`, `paired-t-test`, `paired-cuped-t-test`, `ratio-delta`). Welch–Satterthwaite df for two independent arms (on each method's own per-arm variance-of-mean terms), `n − 1` for paired designs. Under `test_type: relative` the same df is used (delta: `effect ± t·SE`; Fieller: `c = t²`). Identity-bearing; default `normal` ⇒ byte-identical. |
| D2 | **`student` declares `asymmetric_values`** — the flag's contract is "the CI is not `effect ± z·SE`", which a `t` quantile satisfies. So the sequential refusal (level 2), validate's omitted sequential column, explore's α-tier gap and the planner note follow with no new surface code (the STAT-4 pattern). The planner note's wording is generalised from "score-type" to "not a normal-quantile interval". |
| D3 | **A new capability, `requires_samples: ClassVar[bool]`**, set on the bootstrap base and on every rank method. Every "needs per-unit data" decision reads it; `seed` keeps meaning only "derive a per-row seed". The proxies in §0.2(2) are swept in the WP that introduces the first seedless sample-only method, with a roster test that fails if a module asks the seed question to mean the samples question. |
| D4 | **`mann-whitney` is a new registry name** with a coherent pair: effect = Cliff's δ = `P(T > C) − P(T < C)` (∈ [−1, 1], 0 under the null, ties half), interval and p-value from ONE Wald statistic on the unconditional (DeLong / Brunner–Munzel) variance, normal reference. Coherent by construction (`0 ∉ CI ⟺ p < α`), valid off the null (the conditional permutation variance is not), O(N log N) via mid-ranks. `test_type` is `absolute` only — δ has no relative form. Refused by the planner (no versioned power formula), STATE-ineligible, explore Tier S. |
| D5 | **BCa is a param on the bootstrap mean family**: `ci: percentile \| bca` on `bootstrap`, `paired-bootstrap`, `poisson-bootstrap`, `paired-poisson-bootstrap`; `stat: mean` only (the jackknife of a median is inconsistent — refused, not approximated). Bias-correction `z0` from the replicates (ties half), acceleration from the closed-form leave-one-out jackknife over every unit. **The p-value moves with the interval**: it is the BCa interval inverted at 0 (closed form), so `0 ∉ CI ⟺ p < α` — the STAT-4 coherence rule. `pvalue_kind` beside `bca` is refused. Default `percentile` ⇒ byte-identical. |
| D6 | **Cluster-robust SE ships as a diagnosis plus an equivalence, not a new estimator.** A cluster-randomized design is a ratio metric per cluster (`unit_key` = the cluster, numerator = Σ outcome, denominator = members), and `ratio-delta`'s delta-method variance IS the CR0 cluster-robust variance of a difference in means — proven by a test against a direct sandwich computation. The new code is the diagnosis of §0.2(5): a fraction metric with any unit carrying `nobs > 1` gets a persisted row warning naming the fix (`ratio-delta` over `count`/`nobs` per unit). |
| D7 | **Cross-fitted CUPED is decided by measurement.** abkit's covariate is a pre-period render, so CUPAC's leakage case (a model fitted on the outcome period) cannot arise through the covariate role; what remains is θ's in-sample optimism, O(1/n). The A/A research artifact measures CUPED coverage at small n; if it is nominal, cross-fitting is dropped with the measurement as the record. CUPAC is documented as "any pre-period prediction in the covariate SQL". |
| D8 | **The M14 hand-offs stay named and deferred** (MCB / best-subset, the planner's per-contrast achievable MDE, the pair-aware calibration chip, the adjusted SRM residual), and so does the `statsmodels < 0.15` pin: lifting it is a sizing-number change for non-converged solves, which deserves its own change control rather than riding a methods milestone. |
| D9 | **A/A evidence is one committed, re-runnable artifact** (`docs/research/2026-12-m15-methods-aa/`): per new option, FPR, two-sided coverage and the false-positive sign share (STAT-2's column) on heavy-tailed and small-n synthetic data, run in memory-bounded chunks. Each WP's numbers land in its statistics-changes entry. |
| D10 | **No `ALGORITHM_VERSION` moves.** Every addition is a new identity (a non-default param or a new name); existing identities compute byte-identically, pinned by the exit gate against a `v0.13.1` capture. |

## 1. Work packages

| WP | Content | PR |
|---|---|---|
| MTH-0 | This plan | — |
| MTH-1 ✅ | `reference: student` (D1, D2): `df` through the four kernels, the five methods, batch parity, the planner note | as built §2 |
| MTH-2 ✅ | `requires_samples` (D3) + `mann-whitney` (D4) | as built §2 |
| MTH-3 ✅ | `ci: bca` (D5) — **measured and withdrawn**: BCa doubles the false positives on skewed data | as built §2 |
| MTH-4 ✅ | The cluster diagnosis + the CR0 equivalence (D6) | as built §2 |
| MTH-5 ✅ | The exit gate: the `v0.13.1` compatibility capture, the A/A artifact (D9, D7's measurement), the docs | as built §2 |

Each WP follows the plugin checklist ([contributing.md](../../.claude/rules/contributing.md)):
known-answer tests against an independent reference (scipy/statsmodels or a
direct formula), dual entry where the math allows, `test_identity.py` hashes,
batch parity for anything vectorized, a statistics-changes entry, CHANGELOG.

## 2. As built

### MTH-1 — `reference: student`

Authoritative record: [statistics-changes.md §4.7](statistics-changes.md). Deltas
from the design:

1. **D1 is amended: the variance changes too.** The design said Welch df "on each
   method's own per-arm variance-of-mean terms", i.e. the legacy ddof-0 ones.
   Under `student` every ddof-0 per-arm term becomes `n − 1` (`effects.bessel`);
   ddof-1 terms and CUPED's θ are untouched. Half the small-sample bias is the
   variance, and the scipy agreement (rel-1e-12) is only possible with it.
2. **The refusals needed their own words, not just the flag.** D2's "no new
   surface code" held for the GATES; the SENTENCES said "asymmetric", which is false
   of a t interval. `BaseMethod.student_only_interval` selects the wording at the
   five places that print it (config-lint, the CI-inversion error, validate's skip
   note, the plan's sizing note and ASN line); the STAT-3/STAT-4 sentences stay
   byte-identical under the plan golden.
3. **The helpers run through numpy even for scalars** (`effects._scalar_or_array`):
   an `n = 1` arm in Python float arithmetic raised `ZeroDivisionError` where the
   batch row NaN-poisons — found by the parity sweep, which now runs every mean
   method under both references.
4. **Explore needed nothing**: knobs are derived from `param_specs`, and the knob's
   tier is E (suffstats reconstruct exactly), so a `reference` drag recomputes
   through the method itself.

### MTH-2 — `requires_samples` + `mann-whitney`

Authoritative record: [statistics-changes.md §4.8](statistics-changes.md). Deltas:

1. **D4 is amended: the reference is t.** The A/A measured the normal reading at
   6.2% FPR on 20/20; Brunner–Munzel's own t (Welch–Satterthwaite df over the two
   placement variances, MTH-1's `df` keyword) reads 5.4%. The method matches
   scipy's `brunnermunzel` default at rel-1e-10.
2. **The seed proxies were FOUR modules, and two needed both questions.**
   `tuning/recompute` keeps `_needs_seed` for seed derivation and the reusable
   instance, and reads `requires_samples` for the knob tiers, Tier E and the
   α-inversion guard; `planning/plan` and `planning/draft` decide on
   `requires_samples` and keep the seed only to choose the WORD ("resampling" vs
   "rank") — the bootstrap refusal text is pinned by the plan golden;
   `pipeline/state` reads the capability alone; `pipeline/analyze`'s seed check is
   the seed question and stays. `abk validate` had no proxy: it scores through
   `from_suffstats`, so a sample-only cell fails with its own `StatsError` (the
   bootstrap precedent). The AST gate allowlists the four legitimate seed probes by
   (module, function) and is proven to bite.
3. **The closed-form roster in `tests/stats/test_parametric_methods.py` is now
   derived from `requires_samples`**, not from "not a bootstrap subclass" — the same
   proxy, one level down in the tests.
4. **A named follow-up, not fixed here**: the bootstrap refusal advises
   "measure it with `abk validate --inject-effect`", which cannot score a
   sample-only method. The sentence is pinned by the plan golden; correcting it is
   its own change.

### MTH-3 — `ci: bca`: measured, not shipped

Authoritative record: [statistics-changes.md §4.9](statistics-changes.md).

1. **D5 is withdrawn by D9's own instrument.** The interval was built to the
   design and checked piece by piece against independent references (an explicit
   jackknife, scipy's `_bca_interval`, a bisection over α for the inverted
   p-value) — and on skewed A/A data it read 12–15% false positives at α = 0.05
   against the percentile default's 8%.
2. **The cause is structural, not a defect of the build**: under the null the
   difference of two identical arms has zero true acceleration, and the jackknife
   estimate is dominated by the same extreme unit that moved the estimate, so the
   two co-move (98–100% of BCa's false positives on skewed cells).
3. **Nothing ships** — no param, no code path, no CHANGELOG entry. The A/A
   script is self-contained so the record stays re-runnable without the code.

### MTH-4 — the cluster diagnosis + the CR0 equivalence

Authoritative record: [statistics-changes.md §4.10](statistics-changes.md).

1. **D6 is amended: the diagnosis is a RUN warning.** The design said "a
   persisted row warning"; that is a persisted cell on every existing
   multi-trial fraction series, which D10 forbids. `analyze.trials_per_unit_note`
   is pure (kind + loaded arrays → a sentence or `None`) and the driver appends
   it once per metric per run to `RunOutcome.warnings`, the channel that reaches
   the terminal.
2. **The equivalence is exact**, because `ratio-delta` has no mixed-ddof debt:
   rel-1e-9 against a hand-written CR0 sandwich and statsmodels' clustered
   covariance without its correction, on member-level data the method never sees.
3. **The synthetic warehouse's `conversion` already was the case** (2–4 trials a
   unit per day — "the blocker fixture"), so the pipeline test needed no new
   fixture; `arpu` (sample) and `ctr` (ratio) prove the silence.

### MTH-5 — the exit gate

1. **D10 is measured against the RELEASE.** `tests/e2e/_m15_baseline.py` ran
   unchanged in a `v0.13.1` worktree and captured every registered method over
   fixed inputs — at its defaults and at each non-default value of every param it
   declared, one at a time (12 methods, 49 cases, refusals included as their
   exception type) — into `tests/e2e/fixtures/methods_golden_0_13_1.json`. At
   HEAD `tests/e2e/test_m15_exit_gate.py` reproduces every case field for field
   (discrete exact, floats at rel-1e-9, `method_config_id` exactly), asserts the
   registry grew by exactly `mann-whitney` and each existing schema by exactly
   `reference` (appended last, on the five mean methods), and asserts the
   capture's case list is still HEAD's enumeration minus the added params — so a
   knob value M15 touched cannot sit outside it. A 1e-8 shift in the CI quantile
   turns 18 cases red.
2. **Method-level, not pipeline-level, on purpose.** The pipeline surfaces are
   reproduced against older releases by the m14 and m18 gates in the same suite;
   what neither exercises is the methods across their PARAMS — the place every
   M15 WP changed code (`df` through the four kernels, `requires_samples`,
   `normal_test`'s warning order).
3. **D7 is decided by measurement: no cross-fitting.** CUPED's in-sample θ costs
   +2.1 pp FPR at 10 units an arm and nothing measurable from 50; the default
   small-sample gate is 100
   ([the A/A report](../research/2026-12-m15-methods-aa/REPORT.md)).
4. **D9's arbitration, the whole milestone**: `reference: student` and
   `mann-whitney` shipped on their A/A tables; BCa was refused on its own;
   cluster-robust inference shipped as a diagnosis plus an equivalence, not an
   estimator; cross-fitting was not built. No `ALGORITHM_VERSION` moved.
