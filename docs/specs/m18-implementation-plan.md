# M18 Implementation Plan — the readout in the warehouse → `0.11.0`

> **STATUS: ✅ SHIPPED as `0.11.0` (2026-12-11)** — RO-1…RO-4 merged; an
> implementation record now. Designed 2026-12-10. Written in the M18
> design session (RO-0). Inputs: the contour in [ROADMAP.md](../../ROADMAP.md)
> §M18, the maintainer's four sign-offs (§3 D1–D4), and a code pass at
> `e0125c6` (the `0.10.2` cut). Where this document states what the code does
> today, that statement was read, not remembered; the line anchors are to that
> commit.
>
> Once a WP ships, its "as built" block below becomes authoritative where it
> contradicts the design (the m9–m14 shape).

## 0. Scope, posture & decisions

### 0.1 The problem, in one paragraph

A consumer that reads abkit **only through the warehouse** — it refreshes a
report by re-running SQL over tables, with no agent and no call to abkit's MCP —
cannot show abkit's decision today, because the decision is in no table.
`_ab_results` carries the per-look numbers, and a number is not a verdict: on a
real experiment the bare p-value read significant while `readout.evaluate()`
said INCONCLUSIVE (not stabilized). A report built on the numbers alone
misleads. The rule M18 adopts is the m11/m12 launcher discipline extended to
storage: **whatever a report decides on is persisted by abkit, through
`readout.evaluate()`; a consumer never re-derives a statistic in SQL.**

### 0.2 What the code pass established

1. **`readout.evaluate()` is a pure function of `(experiment config, project
   config, rows)`** (`abkit/pipeline/readout.py:617`). It reads no wall clock;
   the decision at the latest cutoff is a function of the rows up to it. So
   "the readout as of look *t*" is exactly `evaluate(rows with end_ts ≤ t)` —
   deterministic, recomputable, and comparable field for field with the live
   call. This is what makes a persisted snapshot *testable* rather than
   argued.
2. **Cost, measured** (synthetic rows through the real `evaluate`, one call per
   look over the truncated series): a daily series of 90 looks × 3 arms × 10
   metrics under BH takes **0.46 s** for every look; an hourly month (720 looks
   × 3 arms × 5 metrics, BH) takes **17.4 s** and grows quadratically in looks.
   Whole-series rewriting on every run is fine at daily cadence and not at
   hourly, which is why RO-1(c) re-evaluates only from the earliest look
   whose inputs changed.
3. **The per-row composed significance is cutoff-local.** `_build_sig_map`
   (`readout.py:303`) groups rows by cutoff and scores each cutoff's family on
   its own, so the composed decision for a row at `end_ts = t` is the same in
   every `evaluate` call whose rows include cutoff `t`. One full-series call
   yields it for every row.
4. **SRM today is not "as of the look" at daily cadence.** The χ² branch
   (`abkit/pipeline/driver.py` SRM gate) tests the WHOLE live cohort at run
   time — the cohort through NOW, not through `end_ts` — and stamps that one
   result on every row the run writes. The sub-day branch already computes
   per-look counts and one e-process verdict per look
   (`core.exposure_counting.count_stream` over the LOAD snapshot in direct
   mode; in copy mode `_ExposuresMixin.get_exposure_count_stream`, which reads
   the persisted copy — a pre-existing departure from m8's "SRM measures the
   LIVE source", see RO-2). Per-look counts at any cadence are that machinery
   generalised, not new math.
5. **The readout's own inputs are not in the catalog.** `ComparisonConfig.
   desired_direction` / `min_effect` and `ReadoutConfig.stabilization_days` /
   `guardrail_policy` (`abkit/config/experiment_config.py:423-485`) reach
   neither a column nor the `comparisons` JSON (`catalog_record`, `:1055`).
6. **Three call sites, two row sets.** `notify.dispatch.load_experiment_readout`
   (`notify/dispatch.py:89-115` — also what MCP `get_readout` calls, via
   `control/reads.py:154`) and `tuning/overview.py:552-565` load ALL of the
   experiment's rows (every `method_config_id`) and drop undeclared pairs
   before `evaluate()`, so `evaluate()`'s orphaned-series warning can appear
   there. `reporting/builder.py:428-450` loads per CURRENT `method_config_id`
   and applies the report window, so it never sees orphans and can be
   windowed; `cli/commands/run.py:531` reads the baked report payload. The
   verdicts agree across the two sets (`_filter_rows` drops orphaned series
   either way); the `warnings` do not. Every surface stays live (§0.4(4)), and
   the snapshot is defined against the first set (RO-1(e)).

### 0.3 The posture: nothing already persisted moves

- **No `_ab_results` row, no alpha, no verdict moves.** The readout is persisted
  exactly as `evaluate()` issues it; the SRM gate inside it keeps reading the
  rows' own `srm_flag`/`srm_pvalue` stamps (D4). No `ALGORITHM_VERSION` moves.
- **Existing tables change only additively**: new nullable columns on
  `_ab_experiments` (RO-3) and new keys inside its `comparisons` JSON. The JSON
  change *is* a moved persisted string, so the exit gate enumerates it with
  declared values (the DEC-6 `ADDED_VALUES` rule) rather than tolerating it.
- **Three new tables**, all experiment-keyed, all rewritten by `abk run`.
- **The m17 doors are untouched** — they keep calling `evaluate()` live; a test
  pins the persisted latest look equal to what they return.

### 0.4 Reversing a recorded decision — and keeping its reason

The readout and the rollup were "never persisted" (data-contract-and-reporting
§1, m3 D5(f), m13 D12, m14 D10), because a stored decision goes stale the
moment a metric or the contrast set moves, and BI then disagrees with the
product. M18 keeps the reason and changes the mechanism:

1. **A snapshot, not an archive** (D1). The tables hold what abkit says *now*
   about every computed look, rewritten by every `abk run` that could have
   changed it. A metric added, a contrast set narrowed, a control re-declared, a
   readout knob edited — each changes the readout identity (RO-1(c)) and forces
   a whole rewrite on the next run, so a stale row cannot survive a run.
2. **Every row is stamped** with `computed_at`, the `abkit_version` that wrote
   it, and `readout_config_id` — the hash of every config input `evaluate()`
   reads. A consumer (and the exit gate) can tell a snapshot computed under a
   different configuration from the current one.
3. **What is still not persisted:** an archive of what a surface *showed* on a
   given day under the configuration of that day. That is a different table
   with different staleness semantics (append-only, never rewritten), and
   nobody has asked for it (§0.5).
4. **The live doors stay live.** MCP `get_readout`, the dashboard, notifications
   and the report keep calling `evaluate()`; the snapshot is for consumers that
   cannot call abkit. Two paths to one answer is acceptable only because the
   exit gate pins them equal at every look.

### 0.5 What M18 is not

- **Decision steps** (+1 / +3 / +7 days, the horizon). With the readout
  persisted per look, a consumer picks its own checkpoints from the looks abkit
  already computes. abkit declares steps only if a consumer needs them in the
  config — confirm with the consumer first.
- **An archive** of past readouts (D1) — backlog, a separate table if wanted.
- **Pre-launch A/A on a historical window** — an extension of the A/A
  instrument; weighed in M15.
- **The fixed interval kept beside the always-valid one** under
  `sequential.enabled` — backlog, only if a consumer turns sequential mode on.
- **Changing the SRM gate** to the per-look counts (D4).
- **Outside abkit:** the consumer's warehouse view over the `_ab_*` tables, and
  upgrading the deployed abkit to a version that writes them.

## 1. Work packages

Order: RO-1 → RO-2 → RO-3 → RO-4. RO-2 and RO-3 do not depend on RO-1's code
and may swap; RO-4 needs all three. ~5–6 sessions including this one.

### RO-1 — the readout snapshot: `_ab_readouts` + `_ab_rollups` + the `readout` step

**(a) Two tables, one per grain (D2).** Both `ReplacingMergeTree(computed_at)`
on ClickHouse, keyed as below; generic DDL through `internal_tables/` like every
other `_ab_*` table.

`_ab_readouts` — one row per **experiment × metric × declared pair × look**,
for EVERY comparison (main, secondary, guardrail — D3). Key `(experiment,
metric, name_1, name_2, end_ts)`.

| Column | Filled for | Meaning |
|---|---|---|
| `experiment`, `metric`, `name_1`, `name_2`, `end_ts` | all | the grain; `end_ts` is the LOOK the readout is as of, equal to the `_ab_results.end_ts` of that look |
| `method_config_id` | all | the current identity — the exact join key onto `_ab_results` |
| `comparison_role` | all | `main` \| `secondary` \| `guardrail` |
| `pair_role` | all | `vs_control` \| `treatment_pair` (`PairVerdict.role`) |
| `significant` | all, NULL when the row is not informative | the COMPOSED decision after the read-time family (BH/Holm); equals the CI rule under compute-time schemes. `_ab_results.reject` stays the pre-family flag (m13 D12) |
| `verdict` | main | WIN \| LOSE \| FLAT \| INCONCLUSIVE |
| `verdict_end_ts` | main | `PairVerdict.end_ts` — the pair's latest row at or before the look, which can be earlier than `end_ts` when the pair has no row at that look |
| `judged` | main | the rules ran (m14 DEC-2) |
| `family_divergence` | main | `PairVerdict.family_divergence`, copied — it is gated on the rules having run (pre-horizon, SRM-gated and demoted verdicts carry `false`), so it is NOT re-derived for other rows, where it would be a second definition |
| `rationale`, `caveats` | main | canonical JSON arrays, verbatim |
| `pair_mde`, `min_effect` | main | `PairVerdict.mde` (the fixed-interval `pair_mde`, read-time fallback included — under `sequential.enabled` FLAT is judged on the always-valid half-width instead, so this is not always the quantity FLAT compared) and the declared threshold |
| `guardrail_regressed` | guardrail | the regression check the verdicts consult for this pair |
| `readout_config_id`, `abkit_version`, `computed_at` | all | the stamps (§0.4) |

Numbers already on `_ab_results` (effect, bounds, p, alpha) are **not copied** —
the key matches, and a second copy is a second thing to keep equal.

`_ab_rollups` — one row per **experiment × main metric × look**. Key
`(experiment, metric, end_ts)`. Carries `MetricRollup` verbatim (`leader`,
`separation`, `indistinguishable`, `losers`, `guardrail_regressed`,
`rationale`, `caveats` — arrays as canonical JSON) plus the experiment-level
readout fields **denormalised** onto every main metric's row: `srm_flag`,
`srm_pvalue` (the readout's gate view, from the rows), `leaders_agree`,
`warnings`. Every experiment has at least one main metric (validator), so every
look has at least one rollup row. Plus the three stamps.

**The look set** of a snapshot is the distinct `end_ts` over the rows the
readout reads (RO-1(e)) after `_filter_rows` — the declared pairs of the
current identity. A look that leaves `_ab_results` leaves the snapshot.

**(b) The `readout` step — and the driver restructure it needs.** A new
`PipelineStep.READOUT`, appended to the default `--steps`
(`validate,plan,load,state,compute,readout`) and runnable alone (`--steps
readout`). It reads `_ab_results` only — no warehouse fact query, no cohort
render — so it can backfill a concluded experiment after the upgrade and
refresh the snapshot after a readout-knob edit, which changes no row and plans
no cutoff (a plain `abk run` with nothing pending must still rewrite it).
Today's driver cannot host it as is, so RO-1 owns three changes to
`run_experiment`:
- the early `skipped` return when LOAD, STATE and COMPUTE are all absent
  (`driver.py:238-245`) becomes a **readout-only path**: take the pipeline
  lock, upsert the catalog row, run READOUT, release — no LOAD, no SRM;
- the `if COMPUTE not in steps: return` (`driver.py:459-461`) must fall
  through to READOUT when it is selected;
- READOUT runs after COMPUTE under the same lock, and a run whose explicit
  `--steps` omit it says so in one line ("the readout snapshot was not
  refreshed") — `validate,plan,load,state,compute` is the documented `0.10`
  default and sits in operators' schedulers, so the omission is the expected
  upgrade state, not an exotic flag. The CHANGELOG's upgrade note names it.

**(c) What a run re-evaluates — derived from PERSISTED state, never from what
this run remembers writing.** The readout at look `t` is a function of the rows
with `end_ts ≤ t` and the configuration (§0.2(1)), so a look's snapshot is
current iff neither moved. Each `_ab_rollups` row stores `input_digest`: the
`(row count, max created_at)` of ALL the experiment's `_ab_results` rows at that
`end_ts` (every `method_config_id`, every pair — the set RO-1(e) reads). Each
READOUT step runs one `GROUP BY end_ts` over the experiment's rows and compares:
- the stored `readout_config_id` differs from the current one, or the snapshot
  is empty ⇒ **every look** is re-evaluated (a whole rewrite);
- otherwise `L0` = the earliest look whose digest differs, is new, or vanished
  from `_ab_results`; every look `≥ L0` is re-evaluated and earlier looks are
  kept; a vanished look's rows are deleted;
- no such look ⇒ nothing to do (the step says so).

Why not "the earliest `end_ts` this run wrote" (the first draft): it misses
every change a run did not make itself — rows written by an earlier run that
stopped before READOUT (a failure, or the old explicit `--steps` string),
rows DELETED with nothing written back (`abk clean` pruning an orphaned series
removes the warning `evaluate()` carried; a `--full-refresh` after a widened
`data_lag` deletes looks it does not re-plan), and a concurrent writer on
ClickHouse, whose lock is advisory. The digest sees all three, and the next
run heals whatever a crashed one left. (Review finding 1.)

`readout_config_id` hashes everything `evaluate()` reads, RESOLVED and in
ORDER: the ordered `comparisons` (metric, roles, `method_config_id`,
`desired_direction`, `min_effect`), the ordered `variants` and the resolved
`control` (under `vs_control` a treatment reorder keeps the pair set but moves
the rollup tie-break and the verdict order), the declared pair set
(`contrast_pairs()`), `stabilization_days`, `guardrail_policy`, the effective
`correction` and `guardrail_correction`, the window, cadence and `timezone`
(`horizon_seconds()` feeds the pre-horizon rationale), `sequential.enabled`,
and **`READOUT_VERSION`** — a constant in `readout.py` bumped whenever the
decision code changes (`MIN_STABLE_CUTOFFS`, `WEEKLY_CYCLE_DAYS`, a rationale
string, `pair_mde`'s defaults), because a code change moves readouts with no
config change at all. Composed in ONE helper — the m9 `state_series_key()`
lesson: a hand-composed identity drops a field. A roster test enumerates the
config fields `evaluate()` reaches and fails on one the helper does not hash.

**(d) Writing without a gap, and without a mutation per run.** One
`computed_at` per swap (not a per-row version), shared by every row the step
writes.
- **Incremental** (identity unchanged): INSERT only. The grain set at the
  re-evaluated looks is stable — the pair and comparison sets are in the
  identity — so `ReplacingMergeTree(computed_at)` replaces by key on ClickHouse
  and the version-guarded upsert replaces in place on PostgreSQL/MySQL. The
  only DELETE is for a vanished look, which is rare. A per-run
  `ALTER TABLE … DELETE` on ClickHouse (a mutation, `mutations_sync=1`) is the
  anti-pattern this avoids. (Review finding 7.)
- **Whole rewrite** (identity changed or snapshot empty): INSERT the new
  snapshot, THEN delete this experiment's rows older than its `computed_at` —
  that is where a grain leaving the declared set (a narrowed family, a dropped
  metric) disappears. On PostgreSQL/MySQL both statements share one transaction
  where the manager offers it.
- **What a reader sees.** With `FINAL` (or `argMax` by `computed_at`) on
  ClickHouse, never an empty or doubled experiment. Plain SQL without `FINAL`
  can see two versions of a key until merge — the same rule as `_ab_results`,
  and `docs/reference/internal-tables.md` says so for the new tables.

**(e) One row set, and the significance comes out of the readout.** The step
reads exactly what `load_experiment_readout` reads — it REUSES that function,
it does not re-describe the set — so the persisted `warnings` equal what MCP
`get_readout`, notifications and the dashboard see (orphaned-series warning
included). The report is compared on verdicts and rollups only: it reads a
narrower set and can be windowed (§0.2(6)). The per-row composed decision comes
from a small public function beside `evaluate()` sharing `_build_sig_map`
(never re-implementing it). `evaluate()`'s return value and
`ExperimentReadout.to_dict()` do NOT change, so the m17 door payloads are
byte-identical.

**(f) Failure.** A readout write that fails fails the experiment's run (non-zero
exit) and leaves the `_ab_results` rows it computed in place; the next run's
digest comparison (c) re-evaluates exactly the looks left stale. A stale
snapshot is the M18 failure mode, and a quiet one is worse than a red run. The
consequence under `--notify` is deliberate and stated in the docs: a `failed`
outcome sends the `error` notice and no readout message (m12 NTF-2), even though
the results were computed.

**(g) Housekeeping.** All three new tables join `EXPERIMENT_KEYED_TABLES`, so
`abk clean --orphaned-experiments` purges them. The docs that say "never
persisted" are reversed in the same PR, keeping the reason (§0.4):
data-contract-and-reporting §1 and §5, the `readout.py` module and
`MetricRollup` docstrings, `.claude/rules/areas/decisions.md` and `stats.md`,
`docs/reference/internal-tables.md` (+ the BI recipes), and the packaged
operator rules.

**Tests that must bite.** For every look of a two-arm and a four-arm series,
under `bonferroni` and `benjamini_hochberg`: persisted == `evaluate(rows ≤ t)`
field for field. A readout-knob edit + a plain run with nothing pending
rewrites the snapshot. A `--metric` run under BH re-scores another metric's
`significant`. Narrowing `contrasts` removes the stale pairs' rows. The
incremental rule evaluates only looks `≥ L0` (counted, not timed).

**As built (RO-1).** Authoritative where it differs from the design above.
- **The digest is cumulative.** `input_digest` is `count|max(created_at)` over
  every `_ab_results` row with `end_ts ≤` the look, not over the rows AT it. A
  readout reads every earlier row, including rows at an `end_ts` that is not a
  snapshot look (an orphaned series on another cadence feeds the
  orphaned-series warning at every later look); a per-`end_ts` digest misses
  both their insert and their `abk clean`. The narrow input query
  (`results_look_inputs`: identity columns + `created_at`, `FINAL`) replaces the
  `GROUP BY end_ts`, so the look set and the digests come from one read without
  loading result payloads.
- **One row-set definition, inverted.** (e) said the step reuses
  `load_experiment_readout`; that function lives in `notify/` and returns a
  readout, not rows. The definition moved to
  `readout_snapshot.readout_input_rows`, and `load_experiment_readout` calls
  it — one definition, owned by the pipeline.
- **The stored state reads both tables.** The digest comes off `_ab_rollups`,
  written after `_ab_readouts` (the commit marker); the identities and looks
  also come off `_ab_readouts`, because a whole rewrite overwrites every rollup
  key while a grain that left the declared set is removed only by the delete —
  a run that died before it would otherwise leave rollups reading current and
  the old pair's rows forever (review, reproduced). A foreign identity in either
  table forces a rewrite; a readouts-only look reads as moved or vanished. The
  PostgreSQL/MySQL "one transaction" of (d) is not implemented: the state read
  makes the next run finish an interrupted rewrite on every backend, which a
  transaction would give on two of three.
- **`READOUT_VERSION`'s scope is wider than `readout.py`**: a change to
  `composed_significance`, the MDE solvers or a method's `ParamSpec` defaults
  that moves a readout bumps it too.
- `ReadoutRefresh.describe()` is the `readout: …` line `abk run` prints;
  `--cost-report` gains a `readout` stage.

### RO-2 — `_ab_cohort_looks`: per-arm units and SRM as of each look

One row per **experiment × look × arm**. Key `(experiment, end_ts, variant)`.
Columns: `units` (exposed with `exposure_ts < end_ts`), `expected_share`, and
the look's SRM denormalised onto each arm row — `srm_kind`
(`chi_square` | `sequential_multinomial`), `srm_pvalue`, `srm_flag`, `e_value`
(sub-day only) — plus `computed_at`, `abkit_version`.

- **Counts come from the LIVE validated cohort in both modes**:
  `count_stream(bucket_timestamps(snapshot.by_unit))` over the LOAD snapshot
  that `build_cohort_backend(..., with_snapshot=True)` returns in direct AND
  copy mode. Cross-mode parity then holds by construction (the m8 rule: SRM
  measures the live source). The persisted copy (`get_exposure_count_stream`)
  is NOT used: it trails live by the open bucket + `maturity_delay` and misses
  a late backfill permanently. The existing sub-day copy-mode gate does read
  it — a pre-existing departure that feeds a VERDICT gate, so changing it would
  move SRM verdicts and is out of M18 (D4); RO-2 records it as a named
  follow-up. (Review finding 6.)
- **SRM per look**: the χ² test on that look's counts at daily-or-coarser
  cadence, the existing e-process result at sub-day (already one per look).
- **Descriptive only (D4).** The readout's SRM gate keeps reading the rows'
  stamps; RO-2 moves no verdict. The consequence is systematic, not rare: at
  daily cadence a row's stamp is the whole cohort at RUN time, while the
  per-look SRM is the cohort through that look's `end_ts`, so the two p-values
  differ at essentially every look (they coincide in spirit only for the newest
  look of a nightly run). `docs/reference/internal-tables.md` says which column
  decides what: the row stamp gates the verdict, the per-look row describes the
  cohort.
- Written in the LOAD/SRM stage (it needs the cohort, which `--steps readout`
  does not load), for every complete look each run — counting is
  `O(units · log looks)`, cheap at any cadence. INSERT only (the arm × look
  grain is stable; RMT / the upsert replace by key), a DELETE only for a look
  that left the grid — the RO-1(d) rule.
- The dashboard's missing SRM culprit (m14 DEC-6, a structural exception: its
  row has no cohort counts) gets its data source here; wiring the culprit onto
  the row is NOT in this WP — note it as a follow-up.

**As built (RO-2)** — `abkit/pipeline/cohort_looks.py` (counting + records +
the refresh), `abkit/database/internal_tables/_cohort_looks.py`; tests in
`tests/pipeline/test_cohort_looks.py`. Deltas from the text above, each from
the WP's review:

- **Counted in the LOAD/SRM stage, WRITTEN last** — after COMPUTE and the
  readout step, at both completed exits. Written where the text says, a
  failing write (finding below, a transient error) aborted the run before
  COMPUTE with zero `_ab_results` rows, including the SRM-flagged rows the gate
  exists to write (reproduced). A failure still fails the run, as RO-1(f).
- **What left the grid goes in ONE statement**: `computed_at <` this write's
  stamp, issued only when the stored key set holds a look outside the CURRENT
  GRID or an undeclared arm. A delete per look was one synchronous ClickHouse
  mutation each — 722 for an hourly two-month experiment moved to a 2h cadence
  (reproduced). The trigger is read from the table, so a crash between the
  insert and the delete heals on the next run.
- **"Left the grid" means the grid, not "no longer complete"**: a raised
  `data_lag` keeps the now-incomplete looks' last counts (the write set is the
  complete looks, the keep set every cutoff).
- **A saturated e-value is NULL**: the e-process reaches `inf` once its log
  Bayes factor passes ~709 — ordinary for a broken split, and a running max —
  and MySQL refuses `inf`, so the experiment with the worst SRM failed every
  run (reproduced). `srm_pvalue = 0` and `srm_flag` still say it.
- **`srm_kind` is the code's own vocabulary**, `chi2` | `sequential_multinomial`
  (`SrmResult.kind`), not the `chi_square` written above.
- In direct mode the sub-day gate now reads the same `live_count_stream` the
  table does (one computation, the same calls as before — byte-identical).

### RO-3 — the readout's inputs in `_ab_experiments`

- New nullable columns `stabilization_days`, `guardrail_policy`, and the
  effective `guardrail_correction` (resolved experiment → project, the way
  `analyze.effective_alphas` resolves it).
- `desired_direction` and `min_effect` go into each `comparisons` JSON entry
  (they are per comparison; a column would need a second grain).
- The STAT-6 three-edit rule: the model, `catalog_record`, and
  `_ExperimentsMixin._EXPERIMENT_FIELDS` — plus `POST_0_7_0_CATALOG_COLUMNS`
  (the DEC-1 lesson: a column missing from that set is never migration-tested).
  A defaulted `String` needs `max_length` (MySQL TEXT); nullable avoids it.

**As built (RO-3)** — `catalog_record` (emitter), `tables.py` (model),
`_ExperimentsMixin._EXPERIMENT_FIELDS` (whitelist), the driver passing
`analyze.effective_guardrail_correction` (the one experiment → project
resolution, now shared with `effective_alphas`); tests in
`tests/pipeline/test_catalog_readout_inputs.py` (the effective value through a
real run) and `tests/config/test_experiment_config.py` (every input on a
NON-default value). Deltas:

- **The two release-comparison gates had to learn the additions** — the m13
  gate (vs `v0.7.0`) and the m14 gate (vs `v0.8.0`) both compare the catalog row
  against a released capture, so a new column or JSON key fails them unless
  declared. Each addition is declared WITH its value (the DEC-6 `ADDED_VALUES`
  rule); the m14 comparator's JSON recursion now passes the declared values
  down, which it did not before (no JSON key had been added since).
- **The gates' fixtures declare no readout knob**, so there every added value is
  a default — a constant-writing emitter would pass them. That is why the
  non-default unit test exists; RO-4's gate should run a fixture that declares
  them.
- The columns are sized (`max_length=16`) although nullable, so MySQL gets a
  `VARCHAR`, like `control`.
- **A fourth column, `readout_config_id`** (review finding, reproduced). The
  catalog is upserted on EVERY run, the snapshot only by the `readout` step, so
  a knob edit followed by `--steps load,compute` (or a failed READOUT) left the
  catalog describing rules `_ab_readouts` was not decided under — silently. The
  catalog now carries the identity of its own config (`readout_config_id`
  composed in the driver, passed into `catalog_record`); equality with
  `_ab_readouts.readout_config_id` is the BI test. RO-4's gate should assert it.
- **Non-finite `min_effect` / `stabilization_days` are refused at validation**
  (`allow_inf_nan=False`). `.inf` passes `gt=0`; it already failed RO-1's
  identity hash at READOUT, and RO-3 moved that failure to the start of every
  run (the catalog JSON), where MySQL would also refuse an `inf` Float64.

### RO-4 — the exit gate + `0.11.0`

`tests/e2e/test_m18_exit_gate.py`, with the DEC-6 / STAT-6 discipline:

1. **Persisted == live at every look**: two-arm and four-arm, `bonferroni` and
   `benjamini_hochberg` (a gate must run the configuration its claim is about),
   daily and sub-day, both cohort modes.
2. **Every door agrees at the latest look**: MCP `get_readout`, the dashboard
   row and the notification payload field for field (warnings included — same
   row set, RO-1(e)); the report at its default window on verdicts and rollups.
3. **Reproduction against the release, not HEAD**: a baseline module that runs
   unchanged in a `v0.10.2` worktree; every table that existed reproduces field
   for field except an ENUMERATED addition set, each addition declaring its
   expected value.
4. **Staleness**: a readout-knob edit, a re-declared control, a narrowed family,
   a `--metric` run, an `abk clean` of an orphaned series, a run with the old
   explicit `--steps` string followed by a default one, and a `READOUT_VERSION`
   bump each produce the snapshot a fresh whole rewrite would.
5. **The ClickHouse leg** (real `FINAL`, real mutation): no reader between write
   and delete sees an empty or doubled experiment.
6. Docs in all three bodies, CHANGELOG, ROADMAP; then the `0.11.0` cut.

**As built (RO-4)** — `tests/e2e/test_m18_exit_gate.py` (legs 1–4),
`tests/e2e/_m18_baseline.py` + `fixtures/readout_golden_0_10_2.json` (the
release capture), the ClickHouse leg in `tests/e2e/test_first_run_clickhouse.py`,
and the parity helper moved to `tests/_helpers/readout_parity.py` so the RO-1
unit tests and the gate compare the tables one way. Deltas:

- **A production fix.** The review found, on a real server, that
  `clickhouse_driver` renders a `datetime` parameter without its fraction: the
  rewrite's `computed_at < %(c)s` compared against a truncated second and, with
  both writes in one second, deleted nothing. The first draft of leg 5 was
  green over it — a `READOUT_VERSION` bump keeps every key, so `FINAL` folded
  the old rows away. The ClickHouse manager now binds a millisecond-precise
  naive `datetime` as a string literal (`_bind`); the leg pins the version
  clock inside one second and counts PHYSICAL rows after the delete. It is red
  on the unfixed manager, on `<=` and on a no-op delete.
- **The release capture summarises two tables.** `_ab_exposures` and
  `_ab_unit_state` verbatim were 3.5 MB per capture; each is a digest over its
  discrete keys plus per-group row counts and numeric sums (rel-1e-9). Explore
  is not re-captured — the m14 gate reproduces it and M18 does not touch it.
  The golden was regenerated by the reviewer in a fresh `v0.10.2` worktree and
  is byte-identical.
- **The parity helper checks every row**, not only the main metric's:
  `method_config_id`, `comparison_role`, `pair_role` (read off the live
  verdict for that pair) and `significant` against
  `composed_significance_by_row`. Three hostile record edits (NULL
  significance, one comparison's id on every row, a flipped pair role off the
  main metric) passed the gate and the RO-1 file before.
- **SRM was constant in every fixture** (equal arms ⇒ `srm_flag=False`,
  `srm_pvalue=1.0`), so writing those constants passed. A two-run fixture with
  late arrivals opens the gate mid-series.
- **Leg 2 calls MCP `get_readout` for real** (a duck-typed handle over the
  in-memory tables) and compares the notifications field for field with the
  payload the door's verdicts make. The report's warnings are its builder's
  own sentences, not the readout's — held to naming the same condition.
- **Four of the staleness scenarios take the oracle's own path** (a whole
  rewrite), so for them the comparison proves the old rows left; each scenario
  now asserts its mode, `metric_run` corrects warehouse facts so a decision
  field moves (not just the digest), and an eighth scenario reaches the
  vanished-look delete no other one did.
- Mutation-probed: 16 hostile edits to the snapshot, the catalog, the doors
  and the notifications, each red; 4 more on the ClickHouse leg.

## 2. Dependency graph

```
RO-0 (this doc) ──▶ RO-1 ──┐
                 ├─▶ RO-2 ──┼──▶ RO-4 ──▶ 0.11.0
                 └─▶ RO-3 ──┘
```

## 3. Decisions (signed off 2026-12-10)

- **D1 — a snapshot, no archive.** The tables hold what abkit says now about
  every computed look, rewritten by every run that could change it, never
  empty in between. An archive of what was shown under past configurations is
  backlog, as a separate append-only table.
- **D2 — one table per grain.** `_ab_readouts` (pair × look), `_ab_rollups`
  (main metric × look, experiment-level fields denormalised), `_ab_cohort_looks`
  (arm × look). A single wide table with grain-dependent NULL columns was
  rejected for the consumer's SQL.
- **D3 — every comparison, not only main metrics.** Each `_ab_readouts` row
  carries the composed significance after the read-time family and, for a
  guardrail, its regression flag; verdict fields are filled for main metrics.
  Without it a metrics-forest view under BH/Holm shows the pre-family `reject`.
- **D4 — per-look SRM is descriptive.** The readout's SRM gate is unchanged, so
  M18 moves no verdict; the per-look counts and SRM serve the launch-validation
  view. The divergence from the row stamps (systematic at daily cadence, RO-2)
  is documented, not fixed.

Recorded without a separate sign-off (session defaults): the `readout` step and
its incremental rule (RO-1(b)(c)); fail-the-run on a readout write failure
(RO-1(f)); the three stamps (§0.4); the doors stay live (§0.4(4)).

## 3a. Design review log

One adversarial pass over this document against the code at `e0125c6`
(2026-12-10): 13 findings — 1 BLOCKER, 6 MAJOR, 6 MINOR — all folded in above.
The BLOCKER was the first draft's incremental rule (`L0` from what the run
wrote), replaced by the persisted per-look input digest (RO-1(c)). The MAJORs:
`READOUT_VERSION` in the identity; one row set for the snapshot and the doors
(RO-1(e)); the driver restructure `--steps readout` needs (RO-1(b));
`family_divergence` copied for main rows only; RO-2 counts from the live
snapshot in both modes; insert-only incremental writes instead of a ClickHouse
mutation per run (RO-1(d)). Verified as holding: `evaluate()` reads no wall
clock, watermark or `created_at`; `_build_sig_map` is cutoff-local; the
stabilization scan, `_srm_from_series`, the guardrail check and `pair_mde`
read only rows at or before the pair's latest; the config anchors in §0.2(5).

## 4. Open questions

None blocking. For the consumer's session, not abkit's: which looks its reports
pick as decision steps (§0.5), and the warehouse view that exposes the new
tables.

## 5. Inter-milestone collisions

- **M15 (new methods)** adds estimators, not readout inputs; a new method reaches
  the snapshot through `evaluate()` unchanged. A method without an MDE keeps
  `mde` NULL there as it does on the report.
- **M16 (owned randomization)** writes cohorts through the exposures path, so
  `_ab_cohort_looks` sees them through `build_cohort_backend` like any other.
- **The m14 hand-off "pair-aware calibration chip"** is unaffected: the snapshot
  persists no calibration state.
