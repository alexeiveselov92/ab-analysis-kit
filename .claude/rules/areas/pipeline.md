---
paths:
  - "abkit/pipeline/**"
  - "abkit/compute/**"
  - "abkit/loaders/**"
  - "abkit/core/**"
  - "abkit/config/**"
  - "abkit/database/**"
  - "abkit/cli/commands/run.py"
  - "tests/pipeline/**"
  - "tests/compute/**"
  - "tests/loaders/**"
  - "tests/core/**"
  - "tests/config/**"
  - "tests/database/**"
  - "tests/e2e/**"
  - "docs/specs/cumulative-intervals.md"
  - "docs/specs/declarative-config.md"
  - "docs/specs/m8-implementation-plan.md"
  - "docs/specs/m9-implementation-plan.md"
  - "docs/specs/m10-implementation-plan.md"
---
# abkit architecture — pipeline

> The pipeline: config, cohort, planner grid, STATE/incremental compute, the DB layer. Part of the contributor rules, split out of [architecture.md](../architecture.md) (the always-loaded core) and loaded only when a session touches a matching path. Same rule as the core: this file must never claim unbuilt code exists.

### M2 pipeline facts an assistant must know

- **Anti-join, not a cursor:** a cutoff is pending iff `end_ts ≤ now_utc −
  data_lag` (watermark computed ONCE per run in Python) and not in
  `list_computed_cutoffs()` (a SET — holes re-plan).
- **Locks:** `_ab_tasks` at `(experiment, "pipeline", "run")`; PG/MySQL claims
  are single-statement atomic, ClickHouse is advisory (read-back tie-break);
  failures are recorded on the lock row before propagating.
- **SRM is blocking-but-non-dropping:** rows are always written with
  `srm_flag`/`decision_blocked`; the CLI prints the red gate line.
- **CUPED covariate = a second render** of the same metric SQL over the fixed
  pre-period window with `ab_apply_exposure_filter=false` (declarative-config
  §3 as amended); loaded once per run, absent units default to 0.
- **Bootstrap rows are byte-stable:** per-row `seed =
  derive_seed(exp, metric, name_1, name_2, end_ts, n_samples)`, identity-excluded.
- **`ci_kind` is always `"fixed"` in M2** (sequential lands M5); paired
  methods are notebook-only. *(The STATE stage, "deliberately not wired"
  through M8, is wired write-only since M9 WP3 — see the M9 facts below;
  the read path stays recompute until WP4.)*

### M13 STAT-1b facts an assistant must know (the declared contrast set)

- **`ExperimentConfig.contrast_pairs()` is THE arm-pair factory**, m10's
  `grid()` discipline applied to the family: nothing under `abkit/` may
  enumerate variant pairs itself (AST gate
  `tests/config/test_contrast_pairs_is_the_only_entry.py`, allowlisting only the
  factory and stats-core's experiment-agnostic `compare(groups)`). Four modules
  had each carried their own `combinations(variants, 2)` — the analyze stage
  that WRITES the rows plus the report / dashboard / notify filters that decide
  which persisted rows are still declared — and `notify/dispatch.py` had
  predicted the extraction in a comment. Four copies of a constant are style;
  four copies of a **knob-dependent set** are correctness.
- **`contrasts: vs_control` is one declaration with two halves.** The Bonferroni
  divisor becomes `g−1` instead of `C(g,2)` (that is the ≈ +10 points of power
  at four arms) AND the treatment-vs-treatment pairs stop being computed.
  Shipping only the first hands levels bought for `g−1` contrasts to a family of
  `C(g,2)` — a false FWER claim in the dangerous direction; only the second
  leaves the experiment needlessly conservative. `tests/pipeline/
  test_contrast_set.py` exists to make either half-implementation fail, and
  every fixture in it uses **3+ arms** (at two arms `C(2,2) = 1 = g−1` and every
  assertion would pass against a no-op).
- **The control is `ExperimentConfig.control`** — `assignment.control` when
  declared, else the first declared variant (m14 DEC-1, facts below). STAT-1b
  ratified the positional convention and DEC-1 replaced the resolution; D15: the
  family declaration and the `control:` field are different declarations, so
  STAT-1b did not wait for M14.
- **No project-level default, deliberately** (D16). The family a surface reads
  must never depend on whether that surface resolved one, so the factory takes
  no `ProjectConfig` — unlike `correction`/`guardrail_correction`, which are
  policy. `contrasts` also stays OUT of the m9 state identity (it moves which
  pairs are compared, never which units/days are materialised — the
  `interval_anchor` precedent) and out of the `_ab_experiments` catalog row.
- **A narrowed family leaves rows nothing can rewrite**, and two places had to
  learn it: `driver._sequential_mode_changed` now judges declared pairs only (a
  stale pair's `ci_kind` can never be superseded, so it would have forced a
  full-series re-plan on every run, forever), and the stale-pair warning names
  `abk run --full-refresh --from … --to …` — `abk clean` prunes series by
  `method_config_id` and never touched pair-orphaned rows, which was already
  wrong for a renamed arm (and `--full-refresh` without its window bounds is a
  `BadParameter`, so naming the bare flag would have been unrunnable advice).
- **The anti-join is complete at (cutoff × declared pair)**, not merely "was
  this `end_ts` touched" (`list_complete_cutoffs`). WIDENING the family — back
  to `all_pairs`, or by adding an arm — otherwise leaves every historical look
  touched-but-incomplete: the new contrasts exist only from the flip onward
  while the surviving pairs keep an alpha bought for the narrower family, which
  is the anti-conservative direction and silent. Re-planned cutoffs rewrite all
  declared pairs by LWW, so the alpha re-homogenises and the next run plans
  zero; the narrowing direction leaves the old rows *tighter*, never looser
  (`--full-refresh` re-homogenises those).
- **`readout.evaluate()` filters undeclared pairs itself.** The three surface
  copies stay (each owes its own loud line), but the read-time BH family is
  built INSIDE the readout, so a direct caller — a notebook, a future surface —
  would otherwise score a family of `C(g,2)` for an experiment that declared
  `g−1`. The explore cockpit was the fourth reader and the one without a filter;
  it has one now, at session load.
- **A project-level `statistics: {contrasts: …}` is a loud error.** Every
  neighbour in that block has a project default, so the mistake is natural, and
  pydantic's `extra="ignore"` would have accepted the key and changed nothing —
  a silent no-op reads as a broken engine, which is the opposite of what D16
  decided.
- **Every surface that PRINTS a level must name the family**
  (`cli/_output.pairs_phrase`, `plan._correction_note`, the HTML report's arms
  line, and `_ab_experiments.contrasts` for BI): at three arms the two
  families print different alphas off the same arm count, and a divisor the
  operator cannot reconcile reads as a bug. The explore client mirrors the rule
  (not a resolved number) because alpha/correction stay draggable — a page
  dividing by `C(g,2)` against a server dividing by `g−1` would contradict its
  own rows. `_correction_note` is gated on the level having actually MOVED
  (silent under `correction: none` and at two arms) while `pairs_phrase` stays
  loud: one explains a division, the other reports a family.

### M14 DEC-1 facts an assistant must know (the declared baseline)

- **`ExperimentConfig.control` is THE baseline resolver** — the fourth member of
  the family that holds `grid()` (m10), `contrast_pairs()` (m13 STAT-1b) and
  `build_cohort_backend` (m8). AST-gated by
  `tests/config/test_control_is_the_only_entry.py`, which forbids `variants[0]`,
  `variants[1]` **and** `variants[1:]` anywhere under `abkit/` outside the one
  allowed module, scope-checked to two members (`control` and
  `control_reorients_pairs`, the predicate that answers "did a declaration move
  the baseline off the convention?" and cannot be written without the same
  subscript).
- **Why it is its own WP.** Seven sites spelled the convention and they do not
  fail alike: the family factory picks the wrong pairs (silently the wrong
  alphas), `readout.evaluate` verdicts against the wrong baseline, `abk plan`
  sizes against the wrong arm, `validate/runner._share_a` calibrates at the
  wrong split ratio — and **`readout._srm_from_series` fails SILENTLY**, because
  every `(metric, control, treatment)` series lookup misses and a miss is
  indistinguishable there from "no rows yet": `srm_flag=False,
  srm_pvalue=None`, a broken assignment reading healthy. A knob that reaches
  none of its call sites is the m10 `interval_anchor` failure; a knob whose
  missed call site turns a **safety gate quiet** is worse.
- **`treatments` is declaration order with the control REMOVED, not
  `variants[1:]`.** With a mid-list control the arms *before* it are treatments
  too, and a slice would drop them from every verdict the readout issues.
- **`contrast_pairs()` ORIENTS; it never adds or removes.** The family size —
  and therefore the alpha divisor — is untouched, which is what makes M14's
  "no alpha moves" posture structural rather than hopeful. Under the default the
  orientation is a **no-op by construction**: `combinations` over unique
  variants already emits `variants[0]` first in every pair containing it, and
  can never emit it second.
- **An AST gate that models a SHAPE needs a behavioural test beside it.** The
  review's mutation probe reverted five call sites to `list(variants)[0]` — a
  subscript over a Call, invisible to the first draft of the walk — and 312
  tests stayed green. The walk now matches any subscripted expression
  *mentioning* `variants`, and `plan`/`validate`/`test-report` each got an
  assertion that a 3-arm experiment with a declared control sizes, splits and
  labels against the declared arm.
- **The gate's own allowlist was wrong in the same way.** Its first draft
  excused `variants[1]` as "indexing a treatment, which is DEC-1-neutral" — a
  premise true only while the control sits at index 0. Declare `control: b` on
  `[a, b, c]` and `variants[1]` **is** the control. It is forbidden now; the
  first treatment is `treatments[0]`.
- **A declared NON-FIRST control re-bases a running experiment**, and the
  level-2 warning carries all four halves: the re-oriented pairs' rows leave the
  declared set; the effect is the negation of the old number on the ABSOLUTE
  scale but **not** on the RELATIVE one (the denominator swaps arms too —
  `(m₂−m₁)/m₁` becomes `(m₁−m₂)/m₂`, and `test_type: relative` is the common
  configuration); the next **plain `abk run`** recomputes the whole series
  because no look carries the re-oriented pair (`--full-refresh` is not needed,
  and until that run the read-time families are built from the surviving rows
  only, so an interim verdict can be looser than the one that settles); and the
  old orientation's rows are **never deleted** — abkit's surfaces drop them,
  raw SQL over `_ab_results` sees both.
- **`--full-refresh --to <horizon>` leaves the horizon look behind.** `--to` is
  EXCLUSIVE on `end_ts` and since m10 the horizon cutoff's `end_ts` IS
  `horizon_ts`; the bounds are parsed naive and compared against naive-UTC
  `end_ts` while the YAML window is local, so the off-by-one bites on some
  timezones and not others. Inherited from STAT-1b's dashboard note and
  corrected here.
- **`UNDECLARED_PAIR_CAUSES` is one shared string** (`config/experiment_config.py`),
  because FOUR surfaces (readout, report, dashboard overview, explore session)
  each carried their own copy of the cause list and DEC-1 added a third cause. A
  cause list wrong on three surfaces out of four sends the operator hunting a
  rename that never happened.
- **The catalog column writes the RESOLVED control**, not the declared field:
  the question "which arm are these effects measured against" has an answer for
  every experiment, and writing NULL for the positional default would make BI
  re-derive the convention from the `variants` JSON — the re-derivation
  `contrasts` was added to stop. NULL therefore means one thing only: a row
  written before `0.9.0`. `Nullable` rather than defaulted because
  `ensure_columns` refuses a NOT-NULL/no-default addition (STAT-6) and no
  literal default fits a per-experiment variant name.
- **The catalog-migration gate had gone blind to its own class of defect.**
  `_pre_stat1b_experiments_model` derives "0.7.0" as *the current model minus a
  hand-maintained set*, so a column missing from that set is already present in
  the supposedly-old table and its migration is never exercised — measured:
  with `control` absent from the set, declaring it NOT-NULL/no-default (the
  exact shape STAT-1b shipped, which would kill every install's first run) left
  775 tests and the m13 exit gate green. The set is now
  `POST_0_7_0_CATALOG_COLUMNS`, **a WP that adds a catalog column must extend
  it**, and a new test asserts the seeded model is a strict subset of the
  current one.
- **`control` stays OUT of the m9 state identity** — it moves which pairs are
  compared, never which units or days are materialised (the `interval_anchor`
  and `contrasts` precedent) — and out of the `abk init` scaffold (an optional
  field whose default is right is noise in a starter config).
- **The report and explore headers had a sentence that DEC-1 turned into a
  lie.** Both printed `first = control` beside the arms line; with `control: c`
  on `[a, b, c]` that names `a` as the baseline directly above pair blocks
  reading "c vs a". The payload now carries `control`, and one shared
  `baselineNote()` in `web/src/shared/payload.ts` keeps the old sentence
  whenever it is still TRUE (an absent key — every pre-`0.9.0` bake — or a
  control that IS the first arm) and prints `control: <name>` otherwise, so the
  two-arm byte-identity claim survives.

### M8 cohort facts an assistant must know

- **`_ab_exposures` is OPTIONAL — the no-copy default writes nothing.** With
  `assignment.cohort_copy.enabled: false` (the default) no run ever creates
  the table: metric SQL joins a live `MIN(exposure_ts)`-deduped subquery over
  the rendered assignment SQL via the `ab_cohort_source` builtin, re-rendered
  + re-validated on every invocation (the documented cost/freshness tradeoff —
  a late-arriving row is never missed; a render + validation query is paid
  each time).
- **`build_cohort_backend(manager, experiment, project_root, grid,
  with_snapshot=...)`** (`loaders/exposure_source.py`) is **the ONE
  copy-vs-direct switch** every cohort reader goes through — driver, `abk
  plan` arrival rate, `abk validate` load, explore session-load, reporting SRM
  counts. The binding M8→M9 contract (§0.5(e)): no caller, present or future,
  hand-rolls cohort SQL. Read-only callers in copy mode stay query-free
  (`with_snapshot=False` ⇒ snapshot `None`); direct mode renders + validates
  once (cross-variant corruption fails loudly at every surface).
- **The incremental copy engine (`loaders/exposure_copy.py`, copy mode) is
  append-only**: grid-anchored closed-interval buckets
  (`grid.start_ts + k·batch_interval`; the open bucket + rows younger than
  `maturity_delay` are withheld), watermark resume from the FINAL-deduped
  `MAX(exposure_ts)` snapped to its bucket floor, round trips of
  `batch_intervals_per_round_trip` intervals with bounds injected through the
  EXISTING `{{ ab_added_filters }}` hook (required in copy mode — config-lint
  and the engine prove the reference is LIVE via a rendered sentinel; a token
  in a comment cannot pass). A custom `update_column` has no persisted cursor
  and re-scans from the experiment start every run. A routine run never
  deletes; `abk run --resync-cohort` (copy mode only, no-op in direct) deletes
  + rebuilds through the SAME engine — the recovery for the documented
  limitation: a row backfilled into an already-scanned closed bucket is
  silently missed by the watermark.
- **SRM always measures the LIVE validated source** (both modes); in copy mode
  the persisted metrics join trails it by the open bucket + `maturity_delay`,
  and `abk run` warns when a computable cutoff exceeds the copy's coverage
  (align `data_lag >= maturity_delay + batch_interval`).
- **The cross-mode parity gates** (`tests/e2e/test_cohort_mode_parity.py`,
  `tests/pipeline/test_pipeline.py::TestCohortModeParity`,
  `tests/e2e/test_first_run_copy_enabled.py`) pin `_ab_results`/`_ab_aa_runs`/
  the baked explore payload identical across modes (`watermark_ts` is the one
  legitimately differing column) — zero statistical numbers moved in M8.

### M9 facts an assistant must know (shipped: WP1–WP6)

- **WP1 (shipped):** `_ab_results` carries the 4 persisted CUPED covariate
  moments (`cov_std_1/2`, `corr_coef_1/2`, nullable) + the
  `ensure_columns()` additive ALTER-ADD-COLUMN migration primitive (the
  project's first post-release schema change; idempotent, never drops).
- **WP2 (shipped):** `cuped-t-test` is Tier E in explore — covariate
  suffstats reconstruct from the persisted moments for every knob except
  `covariate_lookback` (unconditionally Tier R); pre-migration rows keep the
  old fallbacks.
- **WP3 (shipped): the STATE stage is wired, write-only.**
  `PipelineStep.STATE` sits between LOAD and COMPUTE (`--steps state`
  supported; the `abk run` default was `validate,plan,load,state,compute`
  — m18 RO-1 appended `readout`).
  `pipeline/state.py` renders each STATE-eligible metric per closed local
  day THROUGH the m8 factory backend (`RecomputeBackend.load_window` — never
  a hand-rolled cohort join, both modes parity-tested) and replaces the
  moments via `replace_day_state`. Eligibility: closed-form (unseeded)
  comparison, non-stratified metric, no explicit `columns.covariate` role
  (a snapshot covariate is not day-additive), SQL body free of `ab_cov_*`,
  and the metric DECLARING `state_additive: true` (m9 WP5) — additivity
  cannot be read off SQL (a dead CTE, an outer re-aggregation, a UNION
  branch, an identity `sum()` over a renamed `max()` all look additive), so
  the author promises it and `_role_projections_are_additive` is a
  VETO-ONLY filter that refuses visibly contradicting projections
  (`max(...)`, a constant, `DISTINCT`, `OVER`, multi-branch SQL). The
  scaffolded `example_signup_cr` is exactly the hazard shape — caught by
  WP5's `verify-incremental`, which is the empirical oracle.
  Identity: `source_table = "{experiment}/{metric}"`
  (`compute_state_source_id` — the §5.3 sharing ideal deliberately
  narrowed: the render is cohort-filtered, so cross-experiment sharing
  would clobber) + `column_set_id = compute_metric_state_id(role_map,
  whitespace-normalized SQL, cohort_config)` where `cohort_config` folds in
  the cohort-shaping experiment config (assignment-SQL hash, added_filters,
  unit_key, variants, timezone, start_ts; horizon_ts only when the
  assignment SQL references `ab_end_*`; `interval_anchor` deliberately
  EXCLUDED — it moves cutoffs, never day boundaries) — compose the key ONLY through
  `pipeline/state.state_series_key()`. Any such edit orphans the series and
  the next run sweeps the stale ids. **Every failure path TRUNCATES the
  tail** (`delete_state_days_from`), preserving contiguity — every day
  `<= get_last_state_day()` is materialized, days past it are absent, not
  stale: `--full-refresh --from/--to` deletes from the first touched day
  BEFORE re-rendering through the end of the series (crash mid-refresh ⇒ a
  self-healing prefix); a non-finite moment truncates from the failing day
  (earlier days retained, one-render retry per run, a loud CLI warning).
  Copy mode clamps day-close to the copy's coverage; `--resync-cohort`
  force-rebuilds day state with the copy. WP4's `IncrementalBackend` is the
  (opt-in) reader.
- **WP4 (shipped): `IncrementalBackend` — the opt-in additive read path.**
  With `compute.incremental_reads: true` (project-level, experiment
  override; **default false** until WP5's `verify-incremental` bakes), the
  driver routes each STATE-eligible comparison (the SAME
  `comparison_state_eligible` predicate the WP3 writer uses — bootstrap/
  stratified/explicit-covariate always stay recompute) to
  `compute/incremental_backend.py`: closed days come from ONE
  `per_unit_cumulative` SUM over `_ab_unit_state` (cached per
  `(series, required_last)` — sub-day looks of one day share one read);
  a sub-day tail `[last tz-midnight, end_ts)` renders through the SAME m8
  factory backend (`load_window`); the per-unit totals reshape into the
  UNCHANGED `MetricLoadResult → build_container → SufficientStats` path
  (no new numerical code); the CUPED covariate keeps the one cached
  recompute-side load. **Safety net:** any state gap (absent/trailing/
  truncated series) falls back to full recompute for that cutoff with a
  per-(metric, reason) warning in `RunOutcome.warnings`; a non-finite tail
  falls back too; `--full-refresh`/`--resync-cohort` without the `state`
  step disable incremental reads for the run (stale-in-place state is
  undetectable by the gap check). Arm split: tail units carry the live
  tail render's arm; state-only units join the LOAD snapshot (direct) /
  `_ab_exposures` (copy), with ONE quiet refresh-on-miss re-read
  (`loaders/exposure_source.load_variant_map`) for units enrolled between
  LOAD and the STATE render; still-unmapped units drop (the INNER JOIN
  mirror). **Cross-path parity is rel-1e-9, never byte** (summation order
  differs by design — the M7 lesson); flag-off behavior is untouched.
  **Documented limitation** (m8 copy-mode precedent): an event backfilled
  into an already-materialized day LATER than `data_lag` freezes in day
  state — `data_lag` is the declared SLA; `--full-refresh` re-materializes
  + recomputes; WP5's `verify-incremental` is the drift detector.
- **WP5 (shipped): the reconciliation gate + cost observability.**
  `abk verify-incremental` (`compute/reconcile.py`) loads every
  already-computed cutoff through BOTH backends and diffs the `TestResult`
  dicts at rel-1e-9 — whole-series, read-only, lock-free, non-zero exit on
  divergence, and **never part of `abk run`**. A cutoff the incremental
  read fell back on is reported `unverified`, NOT as a pass (both sides
  ran the same code) — the reader's undeduped `on_fallback` hook gives the
  per-cutoff resolution. Both the driver and the reconciler construct the
  reader through the ONE `build_incremental_backend` factory, so the gate
  certifies the backend the pipeline runs. `abk run --cost-report` prints
  per-stage cost from counters on the manager (`QueryCost`): queries/rows
  returned/seconds everywhere, rows+bytes SCANNED only where the backend
  reports them (ClickHouse progress; PG/MySQL print `n/a`). `abk clean`
  sweeps `_ab_unit_state` series no live `(experiment, metric)` claims —
  selection-INDEPENDENT, since state rows are not experiment-keyed. The
  §7 perf gate (`tests/compute/test_incremental_perf.py`) asserts fact
  rows scanned exactly: `N·D(D+1)/2` recompute vs `N·D` incremental, zero
  inside COMPUTE at daily cadence. Default-flip criteria:
  [cumulative-intervals.md §4.1](../../../docs/specs/cumulative-intervals.md).
- **WP6 (shipped): the exit gate.** `tests/e2e/test_incremental_run.py`
  drives the whole cycle through the CLI over the scaffolded project:
  twice-run byte-stability (and a `--full-refresh` that reproduces every
  number exactly), whole-series `verify-incremental` with **zero
  `unverified` cutoffs**, day state for the declared-additive metric only
  (one row per (unit, day)), CUPED Tier E on every knob but the lookback,
  a real drift → `DIVERGED` → non-zero exit → `--full-refresh` heals, and
  **the milestone's №1 assertion**: flag on vs flag off persists the same
  `_ab_results` — discrete columns exactly, continuous at rel-1e-9, with
  JSON payload columns PARSED before comparison (a CUPED θ differs in its
  last ULP; comparing the serialized strings would demand a property
  IEEE-754 does not offer). The ClickHouse leg
  (`tests/e2e/test_first_run_clickhouse.py`, Docker-gated) migrates a real
  **pre-M9 `_ab_results`** in place and reconciles the additive path
  against real SQL — the two claims the in-memory fake cannot settle.
- **Identity normalization (WP6 R1 fix):** compose state identity ONLY
  through `state_series_key()`, and hash SQL ONLY through
  `normalize_sql_for_identity()` — whitespace is formatting OUTSIDE quoted
  spans and DATA inside them (`'Summer  Sale'` ≠ `'Summer Sale'`), and
  comments are scanned as spans so an apostrophe in `-- don't sum` cannot
  open a phantom literal. A blanket `" ".join(sql.split())` let a semantic
  literal edit reuse stale day state — reproduced as a real divergence at
  the exit gate.
- **Catalog lookups are dialect-folded (WP6 R1 fix):** `table_exists` /
  `list_columns` compare `information_schema` STRINGS, while schema/table
  names reach the DDL unquoted — so PostgreSQL stores them lower-cased.
  Both go through `_catalog_name` (identity by default, `.lower()` on
  PostgreSQL; MySQL keeps the case deliberately). Without it a
  mixed-case `internal_schema` made every lookup miss, so `ensure_columns`
  never ran and an existing install silently skipped the M9 migration.

### M10 facts an assistant must know (shipped: WP1–WP5)

*(The WP4 lock-split and WP5 memo contracts live with the cockpit they change
— see the M3 explore facts above. What follows is the window/schema half.)*

- **An experiment's window is a pair of INSTANTS, and the config keys say so.**
  `start_date`/`end_date` are **gone**, renamed `start_ts`/`horizon_ts` with no
  aliases (D1) — an old key fails validation with a message naming the new one.
  Each accepts a bare date **or** a full timestamp (`2024-07-01 14:30:00`) and
  the union is type-PRESERVING (`date | datetime`) — which matters because
  `str(field)` reaches the m9 state-identity hash, so a re-parse that flipped
  the type would orphan every materialized series. Discrimination always tests
  `isinstance(value, datetime)` FIRST, because `datetime` subclasses `date` and
  the `date` branch would otherwise swallow both. A raw int/float is REJECTED
  rather than read as a Unix timestamp (`start_ts: 20240101` unquoted would be
  1970-08-23).
- **A bare date is local midnight of THAT day for BOTH edges (D6)**, so
  `horizon_ts` is the **EXCLUSIVE** right edge and the config value equals
  `grid.horizon_ts` exactly — one vocabulary, no `+1 day` translation anywhere.
  Porting a pre-m10 config shifts the horizon by one day
  (`end_date: 2024-07-14` → `horizon_ts: 2024-07-15`); every other number stays
  byte-identical (pinned by the exit-gate golden captured at `f85371d` over 22
  window shapes) **with two disclosed exceptions**: `horizon_seconds()` (below)
  and — for a `start_ts` on a local calendar day that never existed, which
  tzdata puts on exactly 3 dates between 1970 and 2036 (1993-08-21 Kwajalein,
  1994-12-31 Enderbury/Kanton/Kiritimati, 2011-12-30 Apia/Fakaofo; 7 zone
  entries counting aliases, all historical) — the pre-m10 series' ZERO-LENGTH
  opening look, which the m10 planner drops because it keeps cutoffs strictly
  after the start.
- **`interval_anchor` decides WHERE the cutoff lattice sits** (D2): `midnight`
  (the default the scaffold writes out — local midnight of the opening day,
  i.e. whole calendar days, the pre-m10 rule), `start` (count from the start
  instant), or an explicit local instant that MAY precede the start (the first
  window is then legitimately partial — config-lint notes it, never errors).
  One engine rule: **cutoffs = `anchor + k·cadence`, kept strictly after the
  segment's left edge**. Day-or-coarser steps hold the anchor's local
  wall-clock time across DST; sub-day steps stay absolute-duration. A
  whole-day `until` bound is compared in DAY space only while the anchor shares
  `start_ts`'s wall clock — off-phase it reads as elapsed seconds.
- **`ExperimentConfig.grid()` is THE factory** — nothing under `abkit/` may
  call `generate_grid` directly (AST gate:
  `tests/core/test_grid_factory_is_the_only_entry.py`). This is m8's
  `build_cohort_backend` discipline applied to the planner, and it exists
  because the new knob reached NONE of the eight hand-copied call sites; one of
  them passed `timezone` positionally as the 4th argument, so any parameter
  inserted before `tz` would have silently re-bound it.
- **`horizon_seconds()` is true elapsed time**, not a nominal day count, so it
  now agrees with `grid.horizon_ts − grid.start_ts`, which it contradicted
  pre-m10. The law, measured against the pre-m10 code across 19 window shapes:
  it differs from the old value by exactly **the UTC-offset change between the
  window's local edges**, and by nothing anywhere else. Not "±1h across DST" —
  that is wrong in both halves: the delta is −30 min in Australia/Lord_Howe, −2h
  in Antarctica/Troll, −24h across Pacific/Apia's 2011 line jump, and +1h with
  **no DST on either side** (Moscow's 2014 permanent +4→+3 shift). Consumers:
  config-lint's cadence gate — where a sub-day cadence sitting between the two
  lengths can flip accept↔reject — and the readout's pre-horizon rationale line.
  No persisted column derives from it.
- **A sub-day start never sums pre-experiment facts:** the STATE stage clamps
  the opening day's render window to `grid.start_ts`, and the CUPED pre-period
  stays WHOLE-DAY (`[midnight(D − lookback), midnight(D))`) instead of gaining
  a partial trailing day. `tz_midnight_utc` now REJECTS a `datetime` rather
  than silently dropping its time — but credit it with only the ONE M9 surface
  that actually reached it, the STATE stage's day-loop seed. The other two
  failed LOUDLY: `IncrementalBackend` compared a `date` against a `datetime`,
  which raises `TypeError` on every cutoff.
- **Both breaking schema changes of the whole track ship in `0.5.0`, with one
  recreate instruction** (§0.3): `_ab_results.start_date`/`end_date` are
  **dropped** — group BI by `end_ts`, and derive the calendar day a look covers
  as `end_ts − 1µs` read in the EXPERIMENT timezone (both corrections matter:
  `end_ts` is exclusive AND stored in UTC — `TestTimezoneDates` transcribes the
  recipe to Python and gates each correction separately against a real Moscow
  and a real New York run; the three dialect SQL forms in
  `docs/reference/internal-tables.md` are documentation, executed by no test) —
  and the
  `_ab_experiments` window is renamed + widened to `DateTime64(3)` holding the
  **RESOLVED** window in naive UTC (the same frame as `_ab_results.start_ts`,
  so a BI join lines up), plus an `interval_anchor` `String` column.
- **A type change is not auto-migratable, and the refusal is the upgrade
  path.** `ensure_columns` is ADD-only, so a pre-m10 `_ab_experiments` makes
  `ensure_tables()` raise a `ValueError` naming `DROP TABLE …` + the CHANGELOG.
  That failure now reaches the terminal as a CLI error line in **both**
  `abk run` and `abk unlock` (it used to escape the driver's handler as a
  traceback). Upgrading `_ab_results` is backend-asymmetric: PG/MySQL declare
  the dropped columns `DATE NOT NULL` so an omitting INSERT errors loudly,
  while **ClickHouse fills them with the type default and silently stamps
  `1970-01-01`** — the one silent path, which is why the recreate note is
  explicit about it.
- `interval_anchor` is deliberately **NOT** folded into the m9 state identity
  (it moves cutoffs, never day boundaries); the window fields ARE, so the
  rename orphans every existing `_ab_unit_state` series once — the next run
  re-materializes and `abk clean` sweeps the stale ids.

### PERF-1 facts an assistant must know (the additive read path, made loud)

- **`AdditiveReadStatus` (`pipeline/_types.py`) is the whole surface**, and it is
  PURE — `hint()` takes no config and no warehouse, so the rules about when
  abkit nags are unit-tested without a DB. The driver fills it on every run that REACHES COMPUTE
  (eligibility is measured even with the flag off — that is the point; a
  `--steps …,state` run that stops before COMPUTE reports nothing, since
  eligibility is resolved per comparison inside that loop) and
  `abk run` echoes `hint()` through `outcome.warnings`, because that is the
  channel which reaches the terminal (the M7 `decision_log` lesson).
- **An ABSENT `compute.incremental_reads` and an explicit `false` are different
  things**, distinguished by pydantic's `model_fields_set` (the field is still a
  plain `bool`; nothing that reads it changed). They resolve identically — only
  the first is *undecided*, and only the first is nagged. Without the
  distinction the warning could never be answered, and an unanswerable warning
  is just a different silence. An experiment-level override counts as declared
  iff it is not `None`.
- **The threshold is LOOKS, not days** (`MIN_LOOKS_TO_MATTER = 6`).
  cumulative-intervals §4.1 states it in days because it assumed a daily grid;
  the recompute scan is quadratic in looks and an hourly cadence re-reads the
  window 24× a day. `series_looks` is `len(computed) + len(pending)` — disjoint
  by construction — maxed over the eligible comparisons.
- **`_stage_cost` is variadic and `compute.additive` is a SLICE, not a sibling.**
  An eligible look's measured delta lands in both `"compute"` and
  `"compute.additive"`; summing the two printed lines double-counts. Every
  COMPUTE load for an eligible comparison goes through the same `cost_stages`
  tuple, the sequential τ² load included.
- **Fallback extent comes from `on_fallback`, never from the warnings.** The
  reader's `_warn_once` is deduped per (metric, reason), so it can name the
  cause but can never say how many looks paid for it; `on_fallback` fires at
  most once per `load_cutoff` (the reader returns the recompute result
  immediately after), so counting calls counts cutoffs.
- **`abk init` writes `incremental_reads: true`; the library default is still
  `false`.** The two differ on purpose (§4.2): the scaffold's seed data never
  backfills, and the flag guards exactly one thing — a backfill later than
  `data_lag` freezing in day state — which is the operator's ingestion SLA.
- **The scaffold flip made the M9 parity gate vacuous and the suite stayed
  green.** `test_incremental_run`'s "flag off" leg used to turn the flag ON by
  *not* appending a `compute:` block, so leg 4 compared the incremental path
  against itself. Both legs now call
  `tests/_helpers/scaffold.py::set_incremental_reads`, which asserts the edit
  landed AND re-parses to confirm, and each leg proves from `--cost-report`
  output which path it actually took. Any new test scaffolding a project must
  state the flag rather than rely on silence.

### M18 RO-2 facts an assistant must know (`_ab_cohort_looks`)

- **Counted beside the SRM gate, WRITTEN last** (`driver._write_cohort_looks`,
  at both completed exits, after COMPUTE and READOUT). A descriptive table must
  not be able to cost a run its `_ab_results` rows — the review reproduced a
  write placed in the LOAD stage doing exactly that. A new write in the driver
  belongs after the results, not where its inputs happen to be computed.
- **The counts are the LIVE snapshot in both modes** (`live_count_stream` over
  `snapshot.by_unit`, the shared `core.exposure_counting` math). The sub-day
  GATE in copy mode still reads `get_exposure_count_stream` (the persisted copy)
  — a pre-existing departure kept because moving a gate moves verdicts (m18 D4);
  a named follow-up. In direct mode the gate and the table read one stream.
- **Descriptive, never the gate**: at daily cadence `_ab_results.srm_flag` tests
  the whole cohort as of the RUN; the table's chi-square tests each look's own
  counts. They differ at almost every look by design — the test pins that
  divergence rather than letting it read as a bug.
- **Delete what left the GRID in one statement** (`computed_at <` this write's
  stamp, triggered by a stored look outside `grid.cutoffs` or an undeclared
  arm). Not "no longer complete": a raised `data_lag` keeps the looks. One
  delete per look was one ClickHouse mutation each.
- **Non-finite SRM values are NULL** (`_finite`, the `enrich._clean` contract):
  the e-process saturates to `inf`, MySQL refuses it, and unmapped the worst-SRM
  experiment failed every run. Anything new that persists a statistic owes the
  same mapping — the fake DB accepts `inf`, so no test will notice for you.

### M18 RO-3 facts an assistant must know (the readout's inputs in the catalog)

- **A catalog addition is FIVE edits now, not three**: the model, the emitter,
  `_EXPERIMENT_FIELDS`, `POST_0_7_0_CATALOG_COLUMNS` — and the two
  release-comparison gates (`test_m13_exit_gate.py`'s catalog test,
  `test_multi_arm_decisions.py`'s `RO3_CATALOG_VALUES`), which compare the row
  against a released capture and fail on any undeclared column OR JSON key.
  Declare each WITH its value (DEC-6's `ADDED_VALUES` rule).
- **Those gates' fixtures declare no readout knob**, so every added value there
  is a DEFAULT and a constant-writing emitter passes them. Pin a new catalog
  field on a non-default value elsewhere (`test_catalog_record_carries_the_readout_inputs`).
- **The catalog writes the EFFECTIVE `guardrail_correction`** through
  `analyze.effective_guardrail_correction` — the resolver `effective_alphas`
  uses — and the driver must pass it: `catalog_record()` alone falls back to the
  raw experiment field, which is NULL for every experiment that inherits, and
  NULL in this column means "written before 0.11.0".
- **`owner` and `external_id` are catalog columns for readers outside abkit**
  (`0.14.11`), not readout inputs: they stay OUT of `readout_config_id` and out
  of the m9 state identity. `external_id` is a LABEL — the cohort is still
  whatever the assignment SQL picks — so level 2 warns when the id is not in
  `added_filters` or the assignment SQL (a label naming one launch while the
  filter picks another joins results to the wrong launch, quietly).
- **The catalog is upserted on EVERY run, the snapshot only by `readout`** —
  so anything the catalog says about the readout can be ahead of
  `_ab_readouts`. `_ab_experiments.readout_config_id` (the identity of the
  catalog's own config) is the join that tells BI whether it is; a new readout
  input belongs in `readout_snapshot.readout_config_id` AND in the catalog.

### M15 MTH-4 facts an assistant must know (the clustered-fraction warning)

- **`analyze.trials_per_unit_note` is a RUN warning, never a row warning**: a
  `fraction` metric with any unit at `nobs > 1` gets one line per metric per run
  in `RunOutcome.warnings`. Putting it in the row would rewrite every existing
  multi-trial series (a warning is a persisted cell — m13 STAT-3).
- **The fix it names is an equivalence, not an estimator**: `ratio-delta` over
  count/nobs per unit IS CR0 with the unit as the cluster, exactly
  (`tests/stats/test_cluster_robust.py`). The synthetic `conversion` metric is
  multi-trial, so a test asserting an EMPTY `outcome.warnings` on it will fail.
