---
paths:
  - "abkit/stats/**"
  - "abkit/validate/**"
  - "abkit/pipeline/readout.py"
  - "abkit/pipeline/analyze.py"
  - "abkit/planning/**"
  - "tests/stats/**"
  - "tests/golden/**"
  - "tests/validate/**"
  - "tests/planning/**"
  - "docs/specs/statistics-*.md"
  - "docs/specs/aa-false-positive-matrix.md"
  - "docs/specs/m13-implementation-plan.md"
---
# abkit architecture — stats

> Statistics: the stats core's numbers, corrections, intervals, A/A instrument. Part of the contributor rules, split out of [architecture.md](../architecture.md) (the always-loaded core) and loaded only when a session touches a matching path. Same rule as the core: this file must never claim unbuilt code exists.

### M4 validate facts an assistant must know

- **`abkit/validate/` is I/O-pure like the runner:** the engine (`panel/resample/
  inject/scoring`) touches only `abkit.stats`; the CLI
  (`cli/commands/validate.py`) resolves the cohort through
  `build_cohort_backend` (M8 — the persisted `_ab_exposures` in copy mode, the
  live assignment source in the no-copy default) and hands `load.py` the
  resulting backend; `load.py` **never writes** (a placebo split is in-memory
  only — in copy mode a persisted shuffle would clobber the real cohort; in
  the default there is no persisted cohort at all); the CLI takes the lock and
  persists.
- **Placebo source = the CALIBRATED CONTRAST's two arms, label-permuted (D1 as
  amended by m14 DEC-5)** over the real one-enumeration grid (`generate_grid` — same as driver/explore). Permuting
  unit→arm labels destroys any true effect ⇒ an exact null. Seeds are
  `derive_seed("aa", experiment, metric, method_config_id, iteration)` — byte-repro,
  no wall-clock (D13); FPR numbers are a deterministic, golden-style invariant.
- **Peeking FPR is the optional-stopping hazard, NOT the readout rule (D3):** the
  share of placebos whose CI **excludes zero at any look** (readout `_build_sig_map`
  significance, pre-horizon refusal OFF, horizon included ⇒ peeking ≥ single-look).
  The stabilized-with-persistence readout rule is the *defense* and is deliberately
  **not** what this column measures; `pipeline/readout.py` is untouched. The
  single-look FPR (horizon only) is reported beside it.
- **One row per cell at the EFFECTIVE alpha (D4/D16):** `run_id =
  "{run_stamp}:{cell_hash}"` (no `ReplacingMergeTree` collapse); the persisted `alpha`
  is `comparison_alpha ∘ effective_alphas` (the SAME resolver the chip/Apply use) — a
  re-derivation would fail `find_calibration`'s `isclose` and read `alpha_mismatch`.
  `--scoring` sets only the Recommended-row objective (the `mode` column); FPR always
  computes so the chip can light. Two-tier: main vs secondary metrics land at
  different alphas.
- **The matrix report reuses the report bundle (D10) — no third JS bundle:** the
  payload `calibration` block (`reporting/calibration.py`, guarded by
  `aa_runs_table_exists()`) fills the reserved slot; `report.ts#buildCalibrationSection`
  renders it; band colors reuse the `--abk-st-*` status tokens (no new hex). Rebuild +
  commit `report.js` on any `web/src/report/**` edit (CI freshness gate — pathspec
  `:(glob)abkit/*/assets/**`).
- **Auto mode mutates `session.aa_rows` in place (D11):** `POST /validate`
  (`tuning/server.py`, own manager under an OUTER try/finally, `'validate'` lock,
  request_id stale-drop, reduced N) greens the live chip without an explore restart;
  the Apply gate is unchanged. Bootstrap A/A stayed an opt-in follow-up (D7);
  sidedness/winsorization are arbitrated-not-implemented (D14).

### M7 vectorization facts an assistant must know

- **`score_cell` and `sweep_family` are dispatchers** on
  `method.supports_vectorized`: the vectorized bodies block-stream
  `vector_resample.iter_blocks × build_arm_batch × from_suffstats_array`; the
  scalar bodies are verbatim code moves — a method without a batch kernel
  (all bootstrap, any new plugin) automatically takes the scalar path.
  A lying flag (`True` without a kernel) raises `ValidateError`, caught
  per cell.
- **Batch-kernel pow terms route through `effects._libm_pow`** — numpy `**`
  is 1 ULP off C-library `pow` and the cancelling delta-method variance sum
  amplifies that to ~1e-4 rel at CI bounds; with libm routing the
  scalar↔batch parity is **bit-exact by construction** (parity tests demand
  exact for all 5 opted-in methods; roster-pinned: t-test, z-test,
  cuped-t-test, paired-t-test, ratio-delta).
- **Float aggregates are byte-reproducible only under FIXED blocking + a
  fixed BLAS configuration (D13 as restated in M7)** — block-size and
  thread-count bit-invariance is unachievable in principle (GEMM and even
  `np.sum(axis=1)` round per buffer height). Masks/counts/flags are exact
  under ANY blocking; continuous columns get rtol-1e-12 across blockings.
  Never write a byte-equality assertion on continuous columns across block
  sizes or BLAS thread counts.
- **The parity gates are the milestone's safety net** —
  `tests/validate/test_vector_parity.py` (8 shapes × 50 seeds, env
  `ABKIT_PARITY_SEEDS` raises it; exact counts/curves/warnings, continuous
  rel-1e-9) and `test_family_vector_parity.py` (**exact-only** — every family
  column is a count fraction/exact sum/passthrough); `test_vector_perf.py` is
  the executable perf gate (<10 s reference under coverage). At an *exactly
  solved* CI boundary (|bound| ≲ 1e-15) the engines may legitimately flip one
  decision — pinned, not a bug.
- **Iteration policy (WP6):** `ValidateSettings.iterations=None` → per-cell
  `max(2000, ⌈200/α⌉)` at the cell's EFFECTIVE alpha (family sweep sizes at
  the tightest member alpha); auto-N warns above 100 000, never hard-caps;
  persisted rows record the RESOLVED N. `--family-sweep` is opt-in
  (default off; with `--metric` it is logged-and-skipped; explore Auto mode
  never opts in — the D3 chip keys on per-cell rows only).
- **`decision_log` entries do NOT reach the CLI user** — their only other
  consumer is the Auto-mode JSON reply; any user-facing warning must be
  explicitly echoed as a CLI line (the WP6 round-2 lesson, pinned by
  `test_auto_n_warning_reaches_the_terminal`).

### M13 STAT-1 facts an assistant must know (Holm + the FWER claim)

- **A correction scheme is compute-time or read-time, and the classification
  lives in ONE place** — `stats.correction.READ_TIME_CORRECTIONS` /
  `COMPUTE_TIME_CORRECTIONS`. Never test a scheme by NAME. Three modules did
  (`readout._build_sig_map`, `validate/runner`'s family-budget anchor, and
  `composed_significance` itself). Two of them would have handed `holm` the
  per-row CI rule — a scheme that appears to work while controlling nothing; the
  third (the A/A anchor) would have judged it against the Bonferroni composition
  ≈Σα instead of ≈α, i.e. the instrument would have called a miscalibrated Holm
  family green. The roster gate
  (`tests/pipeline/test_correction_rule.py::TestSchemeRoster`) asserts the union
  of the two sets EQUALS the `CorrectionKind` literal, that every read-time scheme
  has an adjuster that is actually reached, and that every one has an
  operator-facing LABEL — the one per-scheme map the gate itself first forgot, and
  the only one whose absence CRASHED a readout rather than degrading it.
- **BH and Holm share one body in `composed_significance`; only the adjuster
  differs** (`_FAMILY_ADJUSTERS`). The step-up/step-down arithmetic is the entire
  difference between controlling the FDR and controlling the FWER. An unknown
  scheme name still takes the compute-time branch — the config literal is the gate
  that rejects a typo, and raising here would turn a stale persisted string into a
  crashing report.
- **The FWER item moved no number, because the defect was in the CLAIM.** The
  two-tier levels are exactly those of a valid serial-gatekeeping procedure whose
  gate the readout does not enforce (deliberately — it would suppress a secondary
  metric exactly when it is most diagnostic). Main tier at α **per main
  comparison**, secondary tier at α, whole-experiment bound `(M+1)·α` — `2α` at
  the single-main-metric default, **flat in `g` and in the secondary count** and
  linear only in `M`, the number of independent ship decisions declared. `M > 1`
  is legal (the validator asks for *at least* one main metric) and the blind
  re-derivation did not consider it — the review did.
  That is now stated in [statistics-changes.md §4.3](../../../docs/specs/statistics-changes.md);
  the unqualified "FWER ≤ α" is gone.
- **Holm is NOT uniformly more powerful than abkit's two-tier scheme.** Its first
  step is `α/m` over the whole family; the two-tier main tier is `α/P`. The
  two-tier looseness is what the `2α` above pays for. Holm's claim is the honest
  α, and it is uniformly more powerful than a one-step Bonferroni at that α.
- **Fork B (D7) is ratified AND disclosed.** Under a read-time scheme the verdict
  and the interval stored beside it may legitimately disagree; abkit had been in
  that position under BH since M3 without saying so. The divergence is
  **one-directional** (a family rule is never looser than the member's own raw
  alpha — pinned by `test_a_family_rule_never_rejects_more_than_the_stored_interval`),
  so the observable case is an interval excluding zero under a refusing verdict.
  `readout.evaluate()` attaches a caveat AND sets the structured
  `PairVerdict.family_divergence`: the report and the dashboard render `caveats`
  verbatim, notifications render their own sentence off the flag (a message has
  no report to click through to, and sniffing a caveat STRING is how prose
  becomes API), and `abk explore` renders neither — it never calls `evaluate`.
  The "three renderers all show caveats" shortcut was wrong in both directions
  and the review caught it.
- **The caveat is gated on the latest row being `_informative`.** A demoted row's
  reason is the small-sample gate; blaming the correction for it would be a
  different lie. (Mutation-probed: removing the gate turns the demoted-row test
  red.)
- **The readout's rationale is scheme-aware** (`_sig_phrase`/`_quiet_phrase`).
  Saying "CI excludes zero" under a family rule names a per-comparison fact as the
  reason for a family-level decision — the two can part company in both directions
  once the family moves.
- **`_ab_results.reject` is the PRE-family flag** (D12) — redocumented, never
  renamed (published BI contract). The composed decision is not on `_ab_results`:
  under a read-time scheme it is a property of the family, and a per-row copy would
  go stale the moment a metric was added or the contrast set narrowed. Since m18
  RO-1 it IS persisted — as `_ab_readouts.significant`, in a snapshot stamped with
  `readout_config_id` and rewritten when the family moves, which is the staleness
  answer the original reason lacked. Two documents
  had called it "abkit's composed decision", which is the
  Grafana-disagrees-with-the-product failure this WP existed to prevent.
- **Under a read-time scheme FLAT is withheld when the pair's own interval
  excludes zero**, and its power claim carries an "optimistic" caveat. "Nothing
  rejected" stops implying "the interval covers zero" the moment a family rule
  decides, and FLAT is the one verdict that asserts absence rather than declining
  to call — the divergence caveat excuses a WITHHELD call, never an opposite one.
  The MDE behind it is solved at the row's raw alpha, which the family threshold
  is never looser than.
- **A `guardrail_correction: none` guardrail leaves the READ-TIME family too**
  (`readout._untiered_metrics` → `_build_sig_map`). D8's declaration is two halves
  — raw alpha, and out of the divisor — and at read time the family IS the
  divisor, so honouring only the first made D8 a silent no-op under BH/Holm while
  the docs promised it loosens the level for the metrics that remain. Resolve the
  declaration the way `analyze.effective_alphas` does (experiment, then project),
  never a second way.
- **`secondary_correction: none` (`0.14.7`) is D8 for the third role**, with the
  same two halves: the OTHER metrics (`analyze.is_other` — neither main nor
  guardrail) get `TwoTierAlphas.other` = the raw alpha AND leave `metrics_count`,
  so the guardrails alone share the tier. The half a partial implementation drops
  is the divisor — the guardrails would stay exactly as weak as before, the
  opposite of the point — and `tests/pipeline/test_secondary_correction.py` fails
  without it (mutation-checked). `comparison_alpha` answers `other` after the
  guardrail check and before the `secondary is None` fallback; the read-time
  family drops the others through the same `_untiered_metrics`. The knob is in
  `readout_config_id` and in the catalog (effective value, the RO-3 rule).
- **A read-time family whose rows carry MIXED alphas is warned about.** The rule
  compares each member's adjusted p to that member's OWN stored alpha, so the
  family is controlled at the loosest of them. Reachable because alpha is outside
  `method_config_id`: lowering it never re-plans, and a scoped `abk run --metric …
  --full-refresh` rewrites one metric's rows at the new level.
- **`abk run` / `abk validate` print their alpha block through the one
  `_output.alpha_lines`.** Both used to print `secondary alpha: … (÷P×k non-main
  metrics)` under a read-time scheme — a divisor beside a level nothing was
  divided by. The rule that a level-printing surface must know the scheme applies
  to all three surfaces, not just the one the plan named.
- **`plan._correction_note` takes the resolved scheme as a REQUIRED argument.**
  Under a read-time scheme every level it prints is the raw alpha, so a caller
  that forgot to pass it would print the most misleading header of the three.

### M13 STAT-2 fact an assistant must know (the A/A sign column)

- **`fpr_negative_share` is the only column that can identify an ESTIMATOR.**
  Several relative-effect formulas share an *identical rejection set at the null*,
  so their measured FPRs agree to the last false positive — the FPR column is
  structurally blind to them. The share of false positives falling BELOW zero is
  not, and the lean it detects grows as α shrinks, i.e. it is worst in the
  corrected tier. Denominator is the HITS, not the iterations; `None` when nothing
  was significant (0.5 there would be a claim about data that does not exist).
- **It is an EXACT parity field**, not a continuous one: a ratio of two
  block-invariant mask counts. It is classified as such in
  `tests/validate/test_vector_parity.py`, whose roster gate forces every new
  `CellScore` field to be consciously classified.
- **It reaches the operator through the VERDICT** (`runner._sign_lean_note`),
  never the decision log — the M7 WP6 lesson. It is silent unless the departure
  clears two gates (≥100 false positives, ≥3 standard errors of `sqrt(0.25/hits)`)
  because a noisy claim about the estimator trains the operator to ignore it. The
  sigma form is deliberate: a fixed percentage would fire constantly on small
  cells and never on large ones.

### M13 STAT-3a facts an assistant must know (the asymmetric_ci guard)

- **Nothing may recover an SE from a CI without saying whose CI it is.**
  `sequential.se_from_ci_length`, its array sibling and `to_always_valid` all take a
  **required, keyword-only `method`**, and call the one gate
  `sequential.require_symmetric_ci`. That is a structural forcing function, not a
  convention: a new call site does not run until it names its method. The premise
  being enforced is that the interval is `effect ± z·SE` — for anything else the
  "SE" is the mean half-width over `z`, which `sequentialize` then centres a
  symmetric sequence on, with no NaN and no exception.
- **`BaseMethod.asymmetric_ci` is deliberately NOT a `ClassVar`**, unlike its four
  capability siblings. STAT-3 ships Miettinen–Nurminen as an identity-flagged
  **param** on `z-test`, so the class default stays symmetric and a class-level flag
  would sail straight through the configuration it exists to catch — a guard that
  cannot fire. A subclass narrows `self.asymmetric_ci` from `self.params` after
  `super().__init__()`; every entry takes an INSTANCE and handing a class in raises
  `TypeError` rather than being answered `False`. `driver._sequential_tau2` held only
  a class and now binds the method the way `analyze_cutoff` does.
- **There are TWELVE entry points, not the design's eleven.**
  `tuning/recompute._alpha_inverted_bounds` (explore's Tier α) never calls the
  helper — it open-codes `se = (right − left) / 2z` and re-derives a *symmetric*
  normal CI at the new α from persisted numbers, in a tier already labelled
  "approx" so the drift would not read as a fault. It takes the same refusal.
  `tests/stats/sequential/test_ci_inversion_is_the_only_entry.py` fails on any new
  open-coded inversion (a CI width divided by a **quantile** — a `/2` half-width is
  not one, and `readout`'s FLAT check and explore's `ci_half` chip legitimately do
  that) and on any guarded call missing its method; both rules are derived from the
  source and both are proven to bite on hostile fixtures.
- **An asymmetric method is not blocked — it declares `supports_sequential = False`**
  and its series stays fixed with no error, because that flag has always *meant* a
  symmetric CI and every eligibility gate already tests it. The refusal fires only
  for a method claiming both.
- **The refusal reaches the operator on each surface**: `AsymmetricCIError` is a
  `StatsError`, so validate's per-cell isolation reports a FAILED CELL carrying its
  reason (not a quietly missing sequential column), `abk run` fails the experiment
  with the message on the outcome, and explore raises out of the recompute.
- **A test that flips a method capability must patch `get_method_class("t-test")`,
  never an imported `TTest`.** `tests/stats/test_registry_factory.py` reloads the
  ttest module, after which the imported symbol is an object the registry no longer
  resolves to — invisible when the test file runs alone, a failure two suites later.

### M13 STAT-3 facts an assistant must know (the score proportion interval)

- **`interval: pooled | score` on `z-test` changes the INTERVAL and nothing else.**
  The p-value branch is untouched code, because dropping MN's `N/(N−1)` factor
  (Farrington–Manning, D11) makes `Z(0)` the pooled z the p-value already computed.
  So "no p-value moves" is an equality assertion in the tests, not a tolerance one —
  and it must stay that way: applying a variance correction factor to the interval
  alone breaks the coherence at a relative `1/(2N)` from the boundary, which is the
  one failure the whole construction exists to prevent.
- **The math is ONE pure module** (`abkit/stats/proportion_score.py`), array-in /
  array-out; the scalar entry wraps its four counts in a **length-1 batch**. That is
  why scalar↔batch parity is an equality and not an rtol — there is no second
  transcription to drift. `test_ztest_parity` is parametrized on `interval` for
  exactly that reason; do not "optimise" the scalar path into its own arithmetic.
- **The closed-form constrained MLE is a SEED, not the answer.** The published
  trigonometric cubic root loses ~1e-12 to cancellation, and it does so on the
  sparse tables the score interval is FOR (the root is small relative to
  coefficients of order `N`). Newton on `dℓ/dp̃₁` — ratios, not differences of large
  numbers — brings it to ~1e-16. `MLE_NEWTON_STEPS = 0` is a live mutation probe:
  five tests go red.
- **The reference for the MLE is the LIKELIHOOD, never a second root-finder.** Two
  wrong references were tried first and both are instructive: a bisection on the
  score equation converges to the wrong endpoint whenever the maximum sits ON a
  feasible boundary (any empty cell), and a golden-section search over the
  likelihood is derivative-free, so it cannot beat `√ε ≈ 1e-8` — it *looked* like
  evidence against the closed form. The objective test (the root beats its
  neighbours and both endpoints) is also the ONLY one that catches a transposed
  cubic coefficient, because that error vanishes at `δ = 0` and the coherence and
  null tests sail past it.
- **Endpoints come from a fixed-iteration bisection over the FEASIBLE range**, never
  a tolerance loop and never an expansion scan. Fixed work is what gives byte
  reproducibility (the M7 D13 discipline). The ratio scale searches
  `v = θ/(1+θ) ∈ (0,1)`, which maps the whole positive line into a bounded bracket,
  so `θ → ∞` needs no cap. **A root-find that finds no crossing lands on the
  feasible boundary** — that IS the derivation's required fallback, not an error
  branch, and it is what makes `θ_L = 0` (an empty treatment arm cannot exclude a
  −100% lift) and `[−1, 1]` real answers instead of NaN.
- **`supports_sequential` is the WRONG vehicle for a param-switched refusal, and
  the reason is narrower than it first looks.** Of its eight readers, FIVE take the
  `ClassVar` off the class (`plan`, `recompute`'s `av_pairs`, `analyze`, `driver` ×2)
  and would be blind to a per-instance narrowing; the three in `validate/scoring.py`
  read the bound INSTANCE and would see it. Do not repeat the overbroad form of this
  claim — the three that would have seen it are exactly the ones that mattered, and
  believing otherwise is what left `abk validate` unguarded. The refusal therefore
  ships where the contradiction is STATIC: `sequential.enabled` + an asymmetric
  interval is a **level-2 config error** naming both knobs, refused with the SAME
  sentence at the explore knob state and at the explore Apply seam (one helper,
  `config.validator.asymmetric_interval_conflict` — a rule spelled differently per
  surface is a rule an operator cannot learn once). The explore refusal is decided
  off the experiment's `sequential.enabled`, never off the baked rows: a toggle
  flipped but not yet re-run leaves every row `fixed`, so a row-based test would let
  Apply write the pair `abk run` refuses. `AsymmetricCIError` is the backstop under
  all three, and its explore test is now a DIRECT call on `_alpha_inverted_bounds` —
  the caller skips the tier, so a guard nobody can reach is a guard nobody notices
  deleting.
- **`abk validate` DEGRADES, it does not refuse — STAT-3a's contract is amended
  here.** `_cell_tau2` is the first substantive statement of BOTH scoring engines
  and runs unconditionally (the D8 peeking column is measured side-by-side even with
  `sequential.enabled` off), so a refusal there fails EVERY cell of the comparison.
  A failed cell carries no FPR, `find_calibration` counts only successful rows, and
  explore's D3 chip would sit at `uncalibrated` forever — with the command it names
  being the one that cannot clear it. The gate is therefore `not
  supports_sequential OR asymmetric_ci → no sequential column`, exactly what
  bootstrap already gets, and the skip NOTE names which of the two reasons applied
  (one helper for both engines; "τ² could not be anchored" is false here and would
  send the operator to look at their data).
- **Explore's α tier answers with a GAP for an asymmetric method**, not an "approx"
  point, and the gap is REPORTED in `engine_warnings` — a chart that quietly loses
  points is the one degradation this engine must never do silently. Tier E is tried
  first and reconstructs an ordinary fraction row exactly, so in practice the gap is
  rare; it is NOT universal, because `_invert_fraction` refuses a degenerate row
  (`p ∈ {0, 1}` ⇒ `std = 0`) — which is precisely the boundary table STAT-3 made
  reportable. The guard also sits BELOW the NULL-row pass-through, whose contract is
  that an H5-NULLed row rides along under ANY same-identity knob state.
- **The `±CI` chip renders `[low, high]` for an asymmetric interval.** The server
  sends the SHAPE (`ci_symmetric` + the bounds), not a formatted string; `ci_half` is
  half the interval's WIDTH and is a `±` radius only when the interval is centred.
  The report, the dashboard and the notifications already rendered bounds — explore
  was the one surface that would have contradicted the rule this WP itself wrote
  into the packaged operator docs.
- **`abk plan` is the third surface that must know the estimator** (STAT-1's rule
  about levels, applied to intervals): it suppresses the ASN, because `abk run`
  refuses that mode, and says its sizing is Wald-based. §6(b) is measured, not
  assumed: the score and Wald half-widths differ by `C·z²/n_arm` with C stable in n
  to three digits — 4.01 at a 5% baseline, 0.060 at 30%. The bind that resolves the
  interval shape also makes `abk plan` the first surface to validate method params
  at all.
- **The relative branch keeps H5.** A lift over a zero baseline is undefined
  whatever the interval method, so the double-empty table's headline improvement
  (`p = 1` beside the Wilson zero bound `±z²/(n+z²)` instead of a NaN row) is
  visible under `test_type: absolute` only.
- **The identification rule WARNS and never suppresses**, and it is stated in
  CONVERSIONS: the half-width law `z·√(1/x₁ + 1/x₂)` reads counts, so ten times the
  traffic at a tenth of the rate buys nothing. It fires only under `interval: score`
  — a warning is a persisted cell, and `0.8.0`'s byte-compatibility claim covers the
  whole row, not just the numbers in it.

### M13 STAT-4 facts an assistant must know (the Fieller relative interval)

- **`interval: delta | fieller` is one shared `ParamSpec` adopted by FIVE methods**
  (`t-test`, `cuped-t-test`, `paired-t-test`, `paired-cuped-t-test`, `ratio-delta`)
  and dispatched in ONE place — `stats/relative_interval.py`'s
  `relative_normal_test` / `relative_normal_test_array`, which replaced the
  `relative_delta_effect` + `normal_test` pair each method used to compose itself.
  `z-test` is deliberately NOT an adopter: STAT-3's ratio-scale score interval is
  the exact analogue for proportions, and Fieller would be a normal-theory
  approximation of it. The roster is DERIVED from the registry in the test, so a
  sixth adopter cannot go untested.
- **The p-value moves under `fieller`, and that is the change.** It becomes the
  ABSOLUTE comparison's p-value bit-for-bit (same expression, same operand order —
  the test asserts `==`), because "θ = 0" and "μ₂ − μ₁ = 0" are one hypothesis and
  Fieller inverts that test: `0 ∈ set ⟺ C ≤ 0 ⟺ |a| ≤ z√V_a`. Keeping the Wald p
  beside an inverted-test interval would have rebuilt the incoherence the WP
  removes. The reported LIFT is untouched — Fieller's `R̂·g/(1−g)` centre shift
  belongs to the confidence set's geometry, not to the estimator.
- **The defect delta has is ONE-SIDED, and that is why STAT-2 shipped first.**
  Two-sided coverage is nominal (0.0495) while the tails are 0.0168/0.0327 at a
  control-mean CV of 5% — and every abkit verdict is a one-sided claim. The
  imbalance does not depend on the true effect, so an A/A run at the null measures
  the live experiment's error faithfully **and still reports "calibrated"**: the
  FPR column reads 0.0498 for delta and 0.0499 for Fieller. `fpr_negative_share`
  is the column that can tell them apart (0.66 vs 0.50, matching the derivation's
  `0.5 + φ(z)z²·CV₁√w₁/α` to 0.005).
- **An unbounded answer is reported as MISSING BOUNDS, never as a wide interval.**
  `g = z²V̂_b/b² ≥ 1` means no bounded confidence set for a ratio exists at that
  level (Gleser–Hwang: guaranteed coverage *requires* unbounded sets with positive
  probability, so delta's always-finite interval has guaranteed coverage zero).
  The effect and the p-value still ride; `readout._informative` already treats
  NULL bounds as a gap. The disclosed cost: such a comparison can reject on the
  absolute scale and not be called a WIN.
- **An unbounded row is the first row that carries a valid p-value with NULL
  bounds** — before STAT-4 the two were always NULL together. `_informative` keys
  on the bounds, so it is skipped; under a COMPUTE-time correction that is right
  (it cannot exclude zero), but under BH/Holm it also leaves the family and
  shrinks `m` for its siblings, which is the anti-conservative direction. Pinned
  as behaviour (`tests/pipeline/test_fieller_interval_end_to_end.py`), not fixed:
  relaxing `_informative` is a readout-wide semantics change — the stabilization
  scan reads the same predicate — and is STAT-6's to weigh.
- **Five causes of missing bounds, five sentences.** H5-undefined denominator,
  H5-unstable, degenerate variance, unbounded (`A ≤ 0`), and EMPTY (`A > 0` with
  no crossing — reachable only through a non-PSD moment triple, i.e. the same
  mixed-ddof anomaly `normal_test` reports as a negative variance). The
  unbounded-vs-empty split is decided through the exported
  `relative_interval.leading_coefficient`, never by re-deriving `b² − z²V_b` at
  the call site.
- **`interval: fieller` beside `test_type: absolute` is REFUSED at construction.**
  Declared on the spec (`ParamSpec.relative_only`) and enforced once in
  `BaseMethod._validate_shared_params`. The param is identity-bearing, so an inert
  acceptance would fork `method_config_id` and split a published series for no
  numeric reason — the STAT-1b silent-no-op failure in miniature.
- **`ParamSpec.asymmetric_values` is where `asymmetric_ci` now comes from.** STAT-3
  resolved the flag in `ZTest.__init__`; with a second param-switched interval
  across five classes that becomes five copies of a knob-dependent fact.
  `BaseMethod.__init__` folds every spec's declaration into the bound instance, so
  the whole STAT-3a surface (level-2 config error, `abk validate`'s omitted
  sequential column, explore's α-tier gap, the `[low, high]` chip) follows with
  **no new surface code** — verified by adding a real-config leg to
  `tests/validate/test_asymmetric_ci_refusal.py`, whose earlier probes could only
  `setattr` the flag because no value method could declare it.
- **`abk plan`'s sizing is CLOSER under Fieller, not further.**
  `get_ttest_mde`'s relative branch sizes the absolute difference and divides by
  the control mean — the null-variance rule, which is Fieller's own rejection
  boundary. So the planner has disagreed with the DEFAULT all along. The
  asymmetric-interval note therefore claims a difference in **half-widths**
  (`O(z²/N)`, true for both inverted intervals) rather than "the two rules
  differ", which was never true for Fieller.
- **The textbook `s = B + sign(B)√disc` root pairing is deliberately NOT used**,
  and the discriminant's cancellation-free form deliberately IS. Both were
  measured: the pairing buys nothing (2.3e-15 vs 3.3e-15 relative to the interval
  width, and it is the worse of the two in three of four probed regimes), while
  the naive `B² − AC` costs a factor of 30 and would cross rel-1e-9 at
  `|z_stat| ≈ 10⁴`. The keeper has a Decimal-referenced gate; the dropped one had
  no test that could justify it, which is why it is gone rather than commented.

### M13 STAT-6 facts an assistant must know (the exit gate)

- **A byte-compatibility gate must compare against the RELEASE, not against
  HEAD.** `tests/e2e/_m13_baseline.py` runs unmodified in a `v0.7.0` worktree —
  which is only possible because the scaffold assets and `tests/_helpers/` are
  byte-identical between the two, a fact the file states and that was *checked*,
  not assumed. Regenerating the golden from HEAD would make the gate compare
  HEAD with itself (the M10 window-golden discipline). The comparison is
  discrete-exact / continuous-at-rel-1e-9 / JSON-parsed **even though the two
  surfaces are byte-identical on one machine**: byte reproducibility holds only
  under a fixed BLAS configuration (M7 D13), and CI is not that machine. Rows
  are ordered by a DISCRETE key for the same reason — sorting by whole-row
  content would let a last-ULP difference reorder the list and compare
  mismatched pairs.
- **Adding a column to `_ab_experiments` is THREE edits, and the catalog writer
  is the one that gets forgotten.** The model (`tables.py`), the emitter
  (`ExperimentConfig.catalog_record`), and `_ExperimentsMixin._EXPERIMENT_FIELDS`
  — whose projection is a **whitelist**, so a missing field is dropped in
  silence. STAT-1b did the first two; `contrasts` shipped unwritten and the docs
  describing it were ahead of the code. `upsert_experiment` now refuses a record
  carrying fields it would drop (the check `save_results` has always made in the
  other direction), and `test_every_catalog_record_key_is_a_column` is a real
  three-way EQUALITY — its previous form asserted one containment while its
  docstring claimed all three.
- **An additive column must be nullable OR defaulted, and a `String` column is
  neither by default.** `ensure_columns` refuses a NOT-NULL/no-default addition
  on every backend, so `ColumnDefinition("contrasts", "String")` would have made
  the first `0.8.0` run of every installed project fail with a "drop and
  recreate" instruction — for a column whose own comment promised it needed
  none. `default="all_pairs"` fixes it and is factually right for historical
  rows (the knob did not exist before `0.8.0`). The in-memory fake now models
  DEFAULT read-back, so a test cannot pass against semantics no backend has.
- **A defaulted `String` column MUST carry `max_length`.** MySQL maps an unsized
  `String` to `TEXT`, and MySQL rejects a **literal DEFAULT on TEXT** (error
  1101) — so the fix above would have turned a broken migration into a broken
  `CREATE TABLE`, on the one backend this repo has no container for. Sized ⇒
  `VARCHAR(n)` ⇒ legal. PostgreSQL has no such restriction, which is why the
  gate (`tests/database/test_sql_managers.py::TestDefaultedColumnsAreDialectSafe`)
  is **dialect-keyed** rather than banning TEXT everywhere, and derives its
  column list from `INTERNAL_TABLES`.
- **A complete-null family sweep cannot separate Holm from one-step
  Bonferroni** — "at least one rejection" is `min p ≤ α/m` under both, since
  Holm's first step IS the one-step level and no later step is reached
  (measured identical to the last digit at 20 000 iterations). The power claim
  is only measurable with true effects present, where Holm's family error over
  the surviving nulls reaches α and the one-step rule stops at half of it. The
  exit-gate sketch's own item ("Holm's FWER ≈ α") would not have caught this: a
  one-step rule satisfies it too.
- **The new-number goldens anchor on a DIFFERENT ALGORITHM**
  (`tests/golden/m13_reference.py`): `brentq` on the constrained likelihood and
  on `|Z| = c` for the score interval, `numpy.roots` for Fieller, the step-down
  definition for Holm — each case asserted against both the reference and a
  literal, because a reference living in the test tree can be edited alongside
  the engine. Boundary tables are deliberately absent: both references are
  root-finders, valid only where the constrained maximum is interior, and the
  objective-function KATs in `tests/stats/` are what covers those.
- **The batch A/A revalidation is a committed, re-runnable artifact**
  (`docs/research/2026-08-m13-revalidation/`): the script, its raw JSON, and the
  report. Its two instrument-level readings: `interval: score` is invisible to
  the FPR column *by construction* and shows up in COVERAGE (relative scale
  90.7% → 93.3% against a nominal 95%), and `interval: delta` is invisible to
  BOTH two-sided columns while two thirds of its false positives fall below zero
  — the blindness STAT-2 exists to fix, reproduced end to end.

### M15 MTH-1 facts an assistant must know (`reference: student`)

- **`df` is a keyword on the four kernels** (`normal_test`, `normal_test_array`,
  `relative_normal_test`, `relative_normal_test_array`; Fieller's `_critical`).
  `None` runs the untouched normal code — never route the default through the t
  branch "with df = inf": `stdtrit(inf, p)` is not bit-equal to `ndtri(p)`.
- **Under `student` the VARIANCE changes, not only the quantile**: every ddof-0
  per-arm term is multiplied by `n/(n−1)` (`effects.bessel`), ddof-1 terms
  (`np.cov`-shaped covariances) are left alone, CUPED's θ is untouched. That is
  what makes `t-test`/`paired-t-test` equal scipy's Welch/paired tests at
  rel-1e-12 — the known-answer tests use scipy, not the method's own moments.
- **`bessel`/`welch_df`/`paired_df` go through numpy for scalars too**, then back
  to a float: Python float division raises at `n = 1` where the batch row
  NaN-poisons. Products, never `**` (numpy's pow is 1 ULP off libm), so
  scalar↔batch parity stays an EQUALITY — swept for every mean method under both
  references in `test_vectorized_parity.py`.
- **`student` sets `asymmetric_ci` but is WORDED as a Student-t reference.** The
  flag means "not `effect ± z·SE`", which a t interval satisfies; the sentence
  "asymmetric" is false of it. `BaseMethod.student_only_interval` picks the
  wording at every printing site; a new surface that refuses on `asymmetric_ci`
  must do the same, and the STAT-3/STAT-4 sentences must stay byte-identical (the
  `abk plan` golden pins them).
- **An arm with < 2 units is `STUDENT_DF_WARNING`, checked BEFORE the variance
  gate** — its unbiased variance is inf/NaN, and "non-finite variance" would send
  the reader to their data.
- **The A/A artifact is `docs/research/2026-12-m15-methods-aa/`** (one script per
  option, chunked, run under `ulimit -v`): the default reads 8% FPR at 10/10, the
  option 4.9%; on lognormal 30/30 the option is conservative (4.0%).

### M15 MTH-2 facts an assistant must know (`requires_samples`, `mann-whitney`)

- **`requires_samples` is THE "can moments serve it?" flag** (ClassVar; bootstrap
  base + `mann-whitney`). Explore's tiers/Tier E/α-inversion, the planner, the
  draft ranking and the STATE writer read it. "Declares a `seed`" answers only
  "derive a per-row seed" — `tests/stats/test_mann_whitney.py` AST-gates every
  other use, allowlisted by (module, function). A new sample-only plugin needs the
  flag and nothing else; a test roster that says "closed-form" must derive from it.
- **`mann-whitney` is Brunner–Munzel, not the textbook test**: the unconditional
  placement variance and a t reference (MTH-1's `df` keyword). The permutation
  variance is a test only of IDENTICAL distributions — measured 13.6%/1.0% FPR on a
  same-centre, unequal-spread null; the method reads 5.0%/4.8%. The known answer is
  scipy's `brunnermunzel(control, treatment)` (positive when treatment sits higher)
  at rel-1e-10.
- **Its own `test_type` spec has one choice, `absolute`** — δ has no lift form, and
  every surface formats an effect off `test_type`. Not the shared
  `TEST_TYPE_PARAM`, whose default is `relative`.
- **It routes around moments by construction**: the plan refuses it ("rank method
  — no versioned power formula"), validate fails its cells with a `StatsError`,
  explore recomputes it in Tier S. Tier S labels points `exact` too — to prove a
  path, compare a cached engine with a cold one (the cold one must return no
  `exact` point).
- **The A/A artifact** is `docs/research/2026-12-m15-methods-aa/aa_mann_whitney.py`
  (pure-python loop, ~2 min at 20 000 a cell; run it under `ulimit -v`).

### M15 MTH-3 fact an assistant must know (BCa was measured and refused)

- **Do not re-propose BCa for a two-arm difference without beating
  `aa_bca.py`'s table.** Built, matched scipy at 2e-16, and read 12–15% FPR at
  α = 0.05 on skewed nulls (percentile: 8%): the null difference has zero true
  acceleration, and the jackknife estimate is set by the same extreme unit that
  moved `θ̂`, so the correction pushes away from zero. The sign column cannot
  see it (symmetric error); only the FPR does.

### M15 MTH-5 facts (the exit gate)

- **`tests/e2e/test_m15_exit_gate.py` reproduces every method × param value
  from a real `v0.13.1` capture** (`_m15_baseline.py`; regenerate only from the
  tag). A new param on an existing method goes in `ADDED_PARAMS`, appended LAST.
- **Cross-fitted CUPED was measured unnecessary** (`aa_cuped.py`): +2.1 pp at
  10/arm, nil from 50; the small-sample gate is 100.
