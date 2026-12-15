# Internal tables (_ab_*)

abkit keeps all of its own state in a small set of **greenfield** tables prefixed
`_ab_`. They are created and maintained for you — you never write DDL by hand —
but you *will* read them: `_ab_results` is the BI contract your dashboards query,
and the rest are useful when you need to understand what a run did, debug a stuck
lock, or audit an A/A calibration.

This page documents the schema **as it exists in code**
(`abkit/database/internal_tables/` + `abkit/database/tables.py`). It is a
reference, not a tutorial — for how results are produced see
[data-contract-and-reporting](../specs/data-contract-and-reporting.md); for the
config that drives it see [declarative-config](../specs/declarative-config.md).

## Greenfield, not `marts.*`

By founding decision, abkit does **not** carry over the legacy
`marts.exp_comparison_results` layout or any of its storage internals
(data-contract-and-reporting §2). The legacy Grafana dashboard is a *reference
only* — it told us what an analyst needs to see and how they decide. The `_ab_*`
schema is designed from scratch to support that decision logic with plain SQL,
owing nothing to the old table shapes.

There are ten internal tables:

| Table | Engine | Primary key | What it is |
|---|---|---|---|
| [`_ab_results`](#_ab_results--the-bi-contract) | `ReplacingMergeTree(created_at)` | `(experiment, metric, name_1, name_2, method_config_id, end_ts)` | The BI contract — one row per comparison per cutoff. |
| [`_ab_readouts`](#_ab_readouts--_ab_rollups--the-decision-per-look) | `ReplacingMergeTree(computed_at)` | `(experiment, metric, name_1, name_2, end_ts)` | The decision per comparison × arm pair × look — written by the `readout` step. |
| [`_ab_rollups`](#_ab_readouts--_ab_rollups--the-decision-per-look) | `ReplacingMergeTree(computed_at)` | `(experiment, metric, end_ts)` | The per-main-metric rollup + the experiment-level readout fields, per look. |
| [`_ab_cohort_looks`](#_ab_cohort_looks--the-cohort-per-look) | `ReplacingMergeTree(computed_at)` | `(experiment, end_ts, variant)` | Units per arm and the SRM as of each look — descriptive, never the gate. |
| [`_ab_exposures`](#_ab_exposures--the-assignment-cohort-copy-optional) | `ReplacingMergeTree(loaded_at)` | `(experiment, unit_id)` | The persisted assignment cohort — **optional, copy-mode only** (`assignment.cohort_copy.enabled: true`); absent by default. |
| [`_ab_tasks`](#_ab_tasks--run-locks) | `MergeTree` | `(experiment, scope, process_type)` | Run locks + idempotency. |
| [`_ab_aa_runs`](#_ab_aa_runs--the-aa-validation-audit-trail) | `ReplacingMergeTree(created_at)` | `(experiment, run_id)` | `abk validate` A/A audit trail. |
| [`_ab_experiments`](#_ab_experiments--the-catalog) | `MergeTree` | `(experiment)` | Informational experiment catalog. |
| [`_ab_notify_states`](#_ab_notify_states--what-each-comparison-last-announced) | `ReplacingMergeTree(updated_at)` | `(experiment, metric, name_1, name_2, method_config_id)` | What `--notify` last announced — the verdict-change dedup, plus the recurring signals' memory. |
| [`_ab_unit_state`](#_ab_unit_state--the-scalability-seam) | `ReplacingMergeTree(version)` | `(source_table, column_set_id, unit_id, day)` | Per-(unit, day) cumulative moments — written by the `state` stage, read only under `compute.incremental_reads`. |

### Where they live

The tables live in the **internal location** you configure in `profiles.yml`,
separate from your source data:

- ClickHouse / MySQL: `internal_database`
- PostgreSQL: `internal_schema`

Fully qualified, that is `<internal_location>.<table>` — e.g.
`abkit_internal._ab_results`. Your fact/event tables live in the *data* location
(`data_database`, or `data_schema` on PostgreSQL) and are only ever read.

The tables are created on demand and idempotently: every CLI invocation that
needs them calls `ensure_tables()`, which creates any `_ab_*` table that does not
yet exist, additively adds any column a newer abkit version has introduced to an
existing table (`ALTER TABLE … ADD COLUMN`; never drops or renames), and is safe
to call repeatedly. On a migrated table the added columns sit at the physical
end (PostgreSQL has no positional `ADD COLUMN`), so storage order may differ
from a fresh install's — harmless: every abkit read is column-name-keyed. Read-only surfaces (a report on a
never-run project, the explore cockpit, the calibration chip) deliberately do
**not** create schema — they guard with existence checks (`results_table_exists`,
`exposures_table_exists`, `aa_runs_table_exists`) so reading never mutates your
warehouse.

### Types across backends

Column types below are given in ClickHouse spelling (`DateTime64(3, 'UTC')`,
`Nullable(Float64)`, `UInt64`, `Bool`, …). The PostgreSQL and MySQL backends map
these to their native equivalents through the generic manager; the semantics are
the same. All timestamps are UTC and are normalised to naive-UTC on the read
path.

### Last-writer-wins dedup — read with the grain

Eight of the tables use `ReplacingMergeTree(<version_column>)`. On ClickHouse a
background merge collapses rows that share a primary key, keeping the one with
the largest version — but that merge is **asynchronous**, so a naive `SELECT *`
can transiently return more than one row per key. Every version stamp comes from
a single strictly-increasing, distinct source (advancing at least 1 ms past the
previous write) so the "latest" is always unambiguous.

- **abkit's own reads** append `FINAL` on ClickHouse (no-op elsewhere) to dedup.
- **Your BI queries** must dedup too: take the row with the max version per key
  (`argMax(...)` / `LIMIT 1 BY <pk>` on ClickHouse, or a window
  `row_number()` filter on PostgreSQL/MySQL). Do not assume one physical row per
  key.
- **PostgreSQL / MySQL** get the same last-writer-wins effect via a version-aware
  upsert that mirrors `ReplacingMergeTree`, so the physical table already holds
  one row per key there.

The version column per table: `created_at` (`_ab_results`, `_ab_aa_runs`),
`loaded_at` (`_ab_exposures`), `version` (`_ab_unit_state`), `updated_at`
(`_ab_notify_states`), `computed_at` (`_ab_readouts`, `_ab_rollups`, `_ab_cohort_looks`). The plain
`MergeTree` tables (`_ab_tasks`, `_ab_experiments`) maintain uniqueness through
their write protocol (atomic claim / synchronous upsert), not a version merge.

---

## `_ab_results` — the BI contract

The one table you will query for dashboards. One row per
`(experiment, metric, variant-pair, method_config_id, end_ts)`, where `end_ts`
is the canonical **exclusive** cutoff of a cumulative window measured from the
experiment start. Idempotency is last-writer-wins on the primary key via the
strictly-monotonic `created_at` version.

A comparison series is the set of rows sharing
`(experiment, metric, name_1, name_2, method_config_id)` ordered by `end_ts`;
each point is cumulative from `start_ts`. `method_config_id` pins the exact
method + identity params, so editing an identity param starts a *new* series
rather than mutating the old one.

Test columns are nullable because a small-sample cutoff can be **demoted**
(`insufficient_data = true`): the row is still written — counts, SRM and window
stay visible — but inference (`pvalue`, `effect`, bounds, `reject`) is withheld
(cumulative-intervals §6.1.4).

**Engine** `ReplacingMergeTree(created_at)` ·
**PK** `(experiment, metric, name_1, name_2, method_config_id, end_ts)`

### Identity

| Column | Type | Purpose |
|---|---|---|
| `experiment` | `String` | Experiment name. |
| `metric` | `String` | Metric name. |
| `is_main_metric` | `Bool` | Drives the verdict; sets the alpha tier. |
| `is_guardrail` | `Bool` | Checked for regression, never for a WIN. |
| `method_name` | `String` | Registered method (e.g. `t-test`, `cuped-t-test`, `ratio-delta`). |
| `method_params` | `String` | Canonical JSON of the method params (single `json_dumps_sorted` path — exact-string BI filters never split a series). |
| `method_config_id` | `String` | Stable hash of method + identity params; the series key. |
| `name_1`, `name_2` | `String` | The variant pair. For a pair containing the control, `name_1` **is** the control (`_ab_experiments.control`); a treatment-vs-treatment pair (`contrasts: all_pairs`, 3+ arms) has a treatment in `name_1`. Since m14 DEC-1 a declared `assignment.control` can re-orient a pair, and the previous orientation's rows are never deleted — so both `(a,b)` and `(b,a)` can coexist. Join `_ab_experiments.control` to tell the live orientation from the abandoned one. |

### Window

| Column | Type | Purpose |
|---|---|---|
| `start_ts` | `DateTime64(3,'UTC')` | Window start (experiment start). |
| `end_ts` | `DateTime64(3,'UTC')` | Cutoff — **exclusive** half-open edge, the canonical key. |
| `window_seconds` | `Int64` | Window length in seconds. |
| `elapsed_days` | `Float64` | Fractional elapsed days — the chart x-axis. |

#### Deriving the calendar day a look covers

The window is a pair of **instants**; there are no `start_date`/`end_date`
columns (they were dropped in `0.5.0` — nothing read them). Group and order by
`end_ts`, which is exact at every cadence including sub-day.

When a dashboard genuinely wants a calendar day, derive it — but mind the two
traps that make the naive form wrong. `end_ts` is **exclusive**, so a daily
cutoff carries the *next* day's midnight; and it is stored in UTC, while the
day a stakeholder means is a day in the **experiment's** timezone. Subtract one
microsecond, then read in that timezone:

| Backend | Column type | Expression |
|---|---|---|
| ClickHouse | `DateTime64(3,'UTC')` | `toDate(end_ts - toIntervalMicrosecond(1), 'Europe/Moscow')` |
| PostgreSQL | `TIMESTAMP(3)` | `((end_ts - interval '1 microsecond') AT TIME ZONE 'UTC' AT TIME ZONE 'Europe/Moscow')::date` |
| MySQL | `DATETIME(3)` | `DATE(CONVERT_TZ(end_ts - INTERVAL 1 MICROSECOND, '+00:00', 'Europe/Moscow'))` |

Substitute the experiment's own `timezone`. Two backend notes: the PostgreSQL
parentheses are load-bearing (the column is `timestamp without time zone`
holding naive UTC, so the first `AT TIME ZONE` *interprets* it as UTC and the
second *converts* it — and `::date` binds tighter than `AT TIME ZONE`, so the
outer pair is required too); MySQL's named-zone `CONVERT_TZ` returns `NULL`
unless the server's `mysql.time_zone%` tables are populated
(`mysql_tzinfo_to_sql`), so use a fixed `'+03:00'`-style offset if they are not
and the zone has no DST.

`toDate(end_ts)` alone is wrong on both counts: a Moscow experiment's
`2024-07-02 00:00 MSK` cutoff is stored as `2024-07-01 21:00 UTC` and would
read as July 1 by luck, while a UTC experiment would read as July 2 — the day
*after* the one it measures.

`start_ts` needs no such care (it is inclusive), but the same timezone shift
applies: `toDate(start_ts, '<experiment timezone>')`.

### Per-arm

| Column | Type | Purpose |
|---|---|---|
| `value_1`, `value_2` | `Nullable(Float64)` | Per-arm metric value (arm 1 / arm 2). |
| `std_1`, `std_2` | `Nullable(Float64)` | Per-arm standard deviation. |
| `cov_value_1`, `cov_value_2` | `Nullable(Float64)` | Per-arm covariate value (CUPED / ratio context). |
| `cov_std_1`, `cov_std_2` | `Nullable(Float64)` | Per-arm covariate standard deviation (`cuped-t-test` only; NULL otherwise and on pre-0.4.0 rows). |
| `corr_coef_1`, `corr_coef_2` | `Nullable(Float64)` | Per-arm value↔covariate correlation (`cuped-t-test` only; NULL otherwise, on pre-0.4.0 rows, and when degenerate). |
| `size_1`, `size_2` | `UInt64` | Per-arm unit counts (always populated). |

### Test

| Column | Type | Purpose |
|---|---|---|
| `alpha` | `Float64` | Effective **post-correction** per-comparison alpha stamped at compute time (see note below). |
| `pvalue` | `Nullable(Float64)` | Test p-value. |
| `effect` | `Nullable(Float64)` | Point estimate of the effect. |
| `left_bound`, `right_bound` | `Nullable(Float64)` | (1−α) confidence-interval bounds. |
| `ci_length` | `Nullable(Float64)` | Interval width. |
| `reject` | `Nullable(Bool)` | Whether **this one comparison** rejects at its own stored `alpha` (≡ CI excludes zero) — a **pre-family** flag. Under `correction: benjamini_hochberg` / `holm` the decision is recomputed over the family at read time and can differ; the readout (report / dashboard / notifications) is the authority there. |
| `mde_1`, `mde_2` | `Nullable(Float64)` | Minimum detectable effect per arm. |

### Integrity

| Column | Type | Purpose |
|---|---|---|
| `srm_flag` | `Bool` | Sample-ratio-mismatch tripped. |
| `srm_pvalue` | `Nullable(Float64)` | SRM chi-square p-value. |
| `decision_blocked` | `Bool` | Verdict withheld (SRM gate is blocking-but-non-dropping — rows are still written). |
| `insufficient_data` | `Bool` | Small-n demotion — inference withheld, counts/SRM kept. |

### Sequence

| Column | Type | Purpose |
|---|---|---|
| `ci_kind` | `String` | `fixed` (default fixed-horizon) or `always_valid` (opt-in sequential — statistics-changes §4). |
| `is_horizon` | `Bool` | This cutoff is the planned horizon. |

### Diagnostics

| Column | Type | Purpose |
|---|---|---|
| `warnings` | `Nullable(String)` | Canonical-JSON array of warnings routed from the stats core (e.g. H5 zero-denominator explanations). |
| `diagnostics` | `Nullable(String)` | Canonical-JSON object of context (θ, bootstrap diagnostics, …). |

### Provenance

| Column | Type | Purpose |
|---|---|---|
| `metric_query` | `String` | The metric SQL as authored. |
| `metric_rendered_query` | `String` | The SQL after Jinja rendering for this window. |
| `watermark_ts` | `DateTime64(3,'UTC')` | Completeness boundary in force for this row. |
| `created_at` | `DateTime64(3,'UTC')` | Strictly-monotonic LWW version. |

**BI notes.** `avg_group_size = (size_1 + size_2)/2` and the `zero_effect = 0`
reference line are **derived in your query**, not stored. Metric *descriptions*
are **not** stored here — they live in `_ab_experiments` / metric YAML and are
joined by BI, so there is one source of truth. Corrections that are applied at
read time — Benjamini-Hochberg and Holm, and the verdict WIN/LOSE/FLAT/
INCONCLUSIVE logic — are **not** on this table: compute-time rows deliberately
carry the raw effective alpha, and a verdict is a property of the whole series
and family, not of one row. The decision per look lives in
[`_ab_readouts` + `_ab_rollups`](#_ab_readouts--_ab_rollups--the-decision-per-look). Two-tier
Bonferroni *is* reflected here: main metrics and secondary metrics land at
different `alpha` values.

---

## `_ab_readouts` + `_ab_rollups` — the decision, per look

The verdict every abkit surface shows — WIN/LOSE/FLAT/INCONCLUSIVE, the
composed significance under a read-time family, the per-metric rollup — is a
function of the persisted `_ab_results` rows and the readout config, not a
column of them (a row cannot carry a property of its whole family, and a frozen
verdict would not follow a `stabilization_days` edit). Since `0.11.0` the
pipeline's **`readout` step** writes that function's answer down, per look, so a
consumer that reads only the warehouse — a BI tool, a notebook, a scheduled
digest — sees the same decision as `abk run --report`, the dashboard and
`get_readout`, without reimplementing it.

**What a row is.** The readout *as of look `t`* is exactly what
`readout.evaluate()` answers over the rows with `end_ts ≤ t` — every row the
live doors read (all `method_config_id`s, so the orphaned-series warning is
included; minus arm pairs the config no longer declares). Each look of the
series gets its own rows, so the history of the decision is queryable: when did
this experiment first read WIN, and did it stay there?

**When it is written.** The `readout` step runs after `compute` (it is in the
default `--steps`) and alone as `abk run --steps readout`, which reads
`_ab_results` only — no cohort, no fact query — and is how you backfill a
concluded experiment after upgrading. Which looks a run rewrites is decided from
PERSISTED state: every snapshot row carries `readout_config_id` (a hash of every
config input the readout reads, plus a code version), and each rollup row
carries `input_digest` (the row count and newest `created_at` of the
experiment's `_ab_results` up to that look). A changed identity rewrites the
whole snapshot; otherwise the step re-evaluates from the earliest look whose
digest moved, appeared or vanished, and does nothing when none did. So rows
written by a run without the step, rows `abk clean` deleted, and a readout-knob
edit that changes no row are all picked up by the next run that includes it. A
failed snapshot write fails the run (the `_ab_results` rows it computed stay);
under `--notify` that means the `error` notice, not a readout message.

**Read with `FINAL`.** Both tables are `ReplacingMergeTree(computed_at)`: an
incremental refresh inserts new versions of the keys it re-evaluated, and a
plain `SELECT` on ClickHouse can see both versions until the background merge.
Dedup as for every other versioned table (above). `computed_at` is one value per
refresh, so all rows a refresh wrote share it.

### `_ab_readouts` — one row per comparison × declared pair × look

**Engine** `ReplacingMergeTree(computed_at)` · **PK**
`(experiment, metric, name_1, name_2, end_ts)`

Every comparison gets rows — main, secondary and guardrail — for every declared
arm pair, at every look, whether or not the pair has a result row at that look.

| Column | Type | Filled for | Meaning |
|---|---|---|---|
| `experiment`, `metric`, `name_1`, `name_2` | `String` | all | The comparison and its arm pair. |
| `end_ts` | `DateTime64(3,'UTC')` | all | The look this readout is as of — equal to `_ab_results.end_ts`. |
| `method_config_id` | `String` | all | The comparison's current identity — join onto `_ab_results` on the full key to get the effect, bounds, p and alpha (they are not copied here). |
| `comparison_role` | `String` | all | `main` \| `secondary` \| `guardrail`. |
| `pair_role` | `String` | all | `vs_control` (a ship decision) \| `treatment_pair` (evidence about two treatments — a WIN on `(B, C)` means C beat B, never "ship C"). |
| `significant` | `Nullable(Bool)` | all | The COMPOSED decision at this look after the read-time family (`benjamini_hochberg`/`holm`); equal to the CI rule under compute-time schemes. NULL when the pair has no informative row at this look. `_ab_results.reject` stays the pre-family flag. |
| `verdict` | `Nullable(String)` | main | `WIN` \| `LOSE` \| `FLAT` \| `INCONCLUSIVE`. |
| `verdict_end_ts` | `Nullable(DateTime64(3,'UTC'))` | main | The row the verdict rests on — earlier than `end_ts` when the pair has no row at this look. |
| `judged` | `Nullable(Bool)` | main | The decision rules ran (false under a failed SRM gate, pre-horizon, or a demoted look). |
| `family_divergence` | `Nullable(Bool)` | main | The read-time family overturned the per-row `reject`. |
| `rationale`, `caveats` | `Nullable(String)` | main | Canonical JSON arrays — the readout's own words. |
| `pair_mde`, `min_effect` | `Nullable(Float64)` | main | The pair's MDE as the FLAT rule reads it (fixed-interval) and the declared threshold. |
| `guardrail_regressed` | `Nullable(Bool)` | guardrail | The regression check the main verdicts for this pair consulted. |
| `readout_config_id` | `String` | all | The identity this row was written under. |
| `abkit_version` | `String` | all | The abkit that wrote it. |
| `computed_at` | `DateTime64(3,'UTC')` | all | Version column — one value per refresh. |

### `_ab_rollups` — one row per main metric × look

**Engine** `ReplacingMergeTree(computed_at)` · **PK** `(experiment, metric, end_ts)`

The per-main-metric rollup (`MetricRollup`) plus the experiment-level readout
fields, denormalised onto every main metric's row. Every experiment has a main
metric, so every look has at least one row here.

| Column | Type | Meaning |
|---|---|---|
| `experiment`, `metric`, `end_ts` | `String`/`DateTime64(3,'UTC')` | The main metric and the look. |
| `leader` | `Nullable(String)` | The arm that beat the control (NULL when none did). |
| `separation` | `String` | `separated` \| `co_leaders` \| `untested` \| `no_leader`. |
| `indistinguishable`, `losers`, `guardrail_regressed` | `String` | Canonical JSON arrays of arm names. |
| `rationale`, `caveats` | `String` | Canonical JSON arrays. |
| `srm_flag`, `srm_pvalue` | `Bool`, `Nullable(Float64)` | The SRM gate as the readout read it from the rows. |
| `leaders_agree` | `Nullable(Bool)` | Whether every main metric names the same leader (NULL with one main metric). |
| `warnings` | `String` | The readout's warnings (JSON array) — e.g. an orphaned result series. |
| `input_digest` | `String` | What the look was computed from (row count \| newest `created_at`); the step's change detector. |
| `readout_config_id`, `abkit_version`, `computed_at` | | The stamps, as above. |

**The latest decision per experiment** (ClickHouse):

```sql
SELECT r.experiment, r.metric, r.name_1, r.name_2, r.verdict, r.rationale,
       res.effect, res.left_bound, res.right_bound
FROM abkit_internal._ab_readouts AS r FINAL
JOIN abkit_internal._ab_results AS res FINAL
  ON  res.experiment = r.experiment AND res.metric = r.metric
  AND res.name_1 = r.name_1 AND res.name_2 = r.name_2
  AND res.method_config_id = r.method_config_id
  AND res.end_ts = r.verdict_end_ts
WHERE r.comparison_role = 'main'
  AND r.end_ts = (SELECT max(end_ts) FROM abkit_internal._ab_rollups FINAL
                  WHERE experiment = r.experiment)
```

---

## `_ab_cohort_looks` — the cohort, per look

**Engine** `ReplacingMergeTree(computed_at)` · **PK** `(experiment, end_ts, variant)`

How many units each arm had **as of each look**, and whether the split was
healthy then — the launch-validation view ("was the split already off on day
3?"). One row per experiment × complete look × declared arm, rewritten by every
`abk run` that loads the cohort (any run with `load`, `state` or `compute` in
`--steps`; a `--steps readout` run does not touch it).

| Column | Type | Meaning |
|---|---|---|
| `experiment`, `end_ts`, `variant` | `String`/`DateTime64(3,'UTC')`/`String` | The arm and the look (`end_ts` joins `_ab_results.end_ts`). |
| `units` | `UInt64` | Units first exposed **before** `end_ts` — the exclusive edge the metric windows use. |
| `expected_share` | `Float64` | The arm's declared `expected_split` share. |
| `srm_kind` | `String` | `chi2` (daily or coarser cadence) \| `sequential_multinomial` (sub-day). |
| `srm_pvalue` | `Nullable(Float64)` | The look's SRM p-value — NULL at a look before any unit was exposed (nothing to test). |
| `srm_flag` | `Bool` | The look's SRM failed at α = 0.001. |
| `e_value` | `Nullable(Float64)` | The sub-day e-process value (NULL for `chi2`). |
| `abkit_version`, `computed_at` | | The abkit that wrote it; the version column. |

The look's SRM is the same on every arm row of that look (denormalised, so a
per-arm query needs no self-join).

- **The counts come from the live assignment source in both cohort modes** —
  never the `_ab_exposures` copy, which trails live by the open bucket plus
  `maturity_delay`.
- **At daily cadence it is the chi-square on that look's own counts; at
  sub-day it is the running anytime-valid e-process**, one value per look, valid
  at every look by construction.
- **Descriptive — it does not gate anything.** The verdict is blocked by
  `_ab_results.srm_flag`, which at daily cadence tests the WHOLE cohort as of
  the run, not as of the look. The two p-values therefore differ at almost
  every look, by design: `_ab_results.srm_flag` decides, `_ab_cohort_looks`
  describes how the cohort got there. (At sub-day in direct mode they are the
  same number.)
- A look or arm that leaves the grid (an edited window, cadence or anchor, a
  retired arm) is deleted by the next run. A look that is merely no longer
  complete (a raised `data_lag`) keeps its last counts until it is complete
  again.
- Every run rewrites every complete look × arm — cheap on ClickHouse; on
  PostgreSQL/MySQL it is one upsert per row, so an hourly experiment over months
  writes a few thousand rows per run.

**Per-arm units over time, with the SRM** (ClickHouse):

```sql
SELECT end_ts, variant, units, expected_share,
       units / sum(units) OVER (PARTITION BY end_ts) AS observed_share,
       srm_pvalue, srm_flag
FROM abkit_internal._ab_cohort_looks FINAL
WHERE experiment = 'my_experiment'
ORDER BY end_ts, variant
```

---

## `_ab_exposures` — the assignment cohort copy (optional)

The persisted per-unit assignment cohort — **optional, copy-mode only**: it
exists only when the experiment sets `assignment.cohort_copy.enabled: true`.
By default (no-copy, the M8 default) abkit never creates or writes this table:
every metric query joins a deduping subquery over your **live** assignment SQL
instead (the `ab_cohort_source` builtin behind the packaged
`ab.exposed_units(...)` macro), re-rendered and re-validated on every
invocation. Either way the cohort is resolved once per run, never re-derived
per interval, and stays **read-only for compute**: the pipeline never writes
back into it and never randomizes. The SRM gate measures the live validated
assignment source, not this table — with one exception: a sub-day experiment in
copy mode reads its per-look counts from here (a known departure, kept because
changing a gate would move SRM verdicts). `_ab_cohort_looks` always counts the
live source.

With copy mode on, the table is written **incrementally and append-only**
(`insert_exposures_incremental`): each run appends only the newly-matured,
grid-anchored closed-interval batches since the last watermark
(`MAX(exposure_ts)`, `FINAL`-deduped, snapped down to its bucket floor) — a
routine run never deletes rows. The one exception is `abk run
--resync-cohort`, which deletes the experiment's copy and rebuilds it from the
experiment start through the same engine — the recovery for rows backfilled
into an already-scanned closed bucket, which the watermark alone silently
misses (the documented copy-mode limitation).

**Engine** `ReplacingMergeTree(loaded_at)` · **PK** `(experiment, unit_id)`

| Column | Type | Purpose |
|---|---|---|
| `experiment` | `String` | Experiment name. |
| `unit_id` | `String` | The randomization unit (user, session, …). |
| `variant` | `String` | Assigned arm. |
| `exposure_ts` | `DateTime64(3,'UTC')` | First-exposure timestamp (drives cumulative counts and the sub-day SRM stream). |
| `stratum` | `Nullable(String)` | Optional stratum label. |
| `loaded_at` | `DateTime64(3,'UTC')` | LWW version (stamped at load). |

---

## `_ab_tasks` — run locks

Run locks + idempotency. Each pipeline run claims a lock row before doing any
work and releases it on exit; a second run against the same experiment finds the
lock held and no-ops. The lock grain is `(experiment, scope, process_type)`:

- `abk run` uses scope `pipeline`, process_type `run`.
- `abk validate` uses scope `pipeline`, process_type `validate` (its own
  out-of-band lock, so a validation and a run can't clobber each other).

A `running` row whose age exceeds its stored `timeout_seconds` is treated as
**stale** and can be overridden — so a process that died mid-run (or a database
restart) never blocks future runs forever. Release is ownership-checked: a run
whose lock aged out and was legitimately stolen will not wipe the new owner's
live row on exit. `locked_by` is a per-claim owner token (`host:pid:nonce`),
which also makes a held lock human-attributable.

**Engine** `MergeTree` · **PK** `(experiment, scope, process_type)`

| Column | Type | Purpose |
|---|---|---|
| `experiment` | `String` | Experiment name. |
| `scope` | `String` | Lock grain — `pipeline` today (the key shape reserves per-metric scopes for later parallelism). |
| `process_type` | `String` | `run` or `validate`. |
| `status` | `String` | `running` \| `completed` \| `failed`. |
| `started_at` | `DateTime64(3,'UTC')` | Claim time (staleness is `now - started_at` vs `timeout_seconds`). |
| `updated_at` | `DateTime64(3,'UTC')` | Last update. |
| `locked_by` | `String` | Owner token `host:pid:nonce`. |
| `error_message` | `Nullable(String)` | Failure detail, recorded before the error propagates. |
| `timeout_seconds` | `Int32` | Staleness horizon for this claim. |

If a run is killed uncleanly and leaves a `running` row behind, clear it with
`abk unlock` — it force-releases the lock (ignoring the age check) and marks the
task `completed` so future runs proceed without `--force`.

---

## `_ab_aa_runs` — the A/A validation audit trail

Written by `abk validate` (the A/A false-positive matrix — a placebo
label-permutation experiment, **not** a linter). One row per scored
`(experiment, metric, method)` cell: empirical false-positive rate vs the nominal
alpha, the honest cumulative-**peeking** FPR over the real cadence grid, power /
achieved-MDE under injected effects, CI coverage, effect exaggeration at stop,
plus a plain-language verdict. When sequential is in play the same measurements
appear again in the `*_sequential` columns, side by side with the fixed-horizon
ones.

This is an **audit trail**: it is informational, never read by the `run`
pipeline, and deliberately **not** pruned by `abk clean` — it is kept forever.
The rows also drive the explore cockpit's calibration chip: the persisted `alpha`
is the same effective post-correction alpha the chip and Apply seam use, so a
matching cell lights the chip as `calibrated`. `run_id` is
`{run_stamp}:{cell_hash}` — one row per cell, no version collapse across cells.

**Engine** `ReplacingMergeTree(created_at)` · **PK** `(experiment, run_id)`

| Column | Type | Purpose |
|---|---|---|
| `experiment` | `String` | Experiment name. |
| `run_id` | `String` | `{run_stamp}:{cell_hash}` — one row per scored cell. |
| `metric` | `String` | Metric name. |
| `method_name` | `String` | Method scored. |
| `method_params` | `String` | Canonical JSON of the method params. |
| `method_config_id` | `String` | Method + identity-param hash. |
| `mode` | `String` | Recommended-row objective: `fpr` \| `power` \| `mde`. |
| `iterations` | `Int32` | Number of placebo iterations. |
| `alpha` | `Float64` | Effective post-correction alpha (matches the run / chip). |
| `injected_effect` | `Nullable(Float64)` | Effect injected for power/MDE modes. |
| `fpr` | `Nullable(Float64)` | Single-look false-positive rate (horizon only). |
| `peeking_fpr` | `Nullable(Float64)` | Cumulative-peeking FPR across all looks. |
| `power` | `Nullable(Float64)` | Power under the injected effect. |
| `achieved_mde` | `Nullable(Float64)` | Achieved minimum detectable effect. |
| `coverage` | `Nullable(Float64)` | CI coverage. |
| `effect_exaggeration` | `Nullable(Float64)` | Effect exaggeration at stop. |
| `tau2` | `Nullable(Float64)` | Frozen mixture variance (sequential). |
| `fpr_sequential` | `Nullable(Float64)` | Single-look FPR under the always-valid CI. |
| `peeking_fpr_sequential` | `Nullable(Float64)` | Peeking FPR under the always-valid CI. |
| `power_sequential` | `Nullable(Float64)` | Power under the always-valid CI. |
| `coverage_sequential` | `Nullable(Float64)` | Coverage under the always-valid CI. |
| `effect_exaggeration_sequential` | `Nullable(Float64)` | Exaggeration under the always-valid CI. |
| `ci_width` | `Nullable(Float64)` | Fixed-horizon CI width. |
| `ci_width_sequential` | `Nullable(Float64)` | Always-valid CI width. |
| `verdict` | `String` | Plain-language verdict for the cell. |
| `details` | `String` | Canonical JSON of supporting detail. |
| `status` | `String` | `success` \| `failed`. |
| `error_message` | `Nullable(String)` | Failure detail when `status = failed`. |
| `created_at` | `DateTime64(3,'UTC')` | LWW version. |

---

## `_ab_experiments` — the catalog

An **informational** catalog: one row per experiment carrying its resolved
metadata (dates, variants, split, cadence, alpha/correction, sequential settings,
tags, config path). The `run` pipeline never reads it back for a decision — it
exists so BI can join human-readable metadata (descriptions, tags, the config
path) to `_ab_results` from one source of truth. It is upserted once per run
(delete + insert), preserving the first-seen `created_at`.

**Engine** `MergeTree` · **PK** `(experiment)`

| Column | Type | Purpose |
|---|---|---|
| `experiment` | `String` | Experiment name. |
| `description` | `Nullable(String)` | Free-text description. |
| `status` | `String` | `design` \| `running` \| `concluded` \| `archived`. |
| `is_actual` | `Bool` | Whether this config is the current one. |
| `start_ts`, `horizon_ts` | `DateTime64(3)` | Experiment window, RESOLVED to naive UTC (`horizon_ts` exclusive) — the same frame as `_ab_results.start_ts`, so a join lines up; use `timezone` to read them back in local time. |
| `unit_key` | `String` | Randomization unit key. |
| `cadence` | `String` | Canonical JSON — scalar or schedule. |
| `interval_anchor` | `String` | `midnight` \| `start` \| an ISO instant — where the cutoff lattice sits. Informational: a date and a midnight timestamp resolve alike but stringify differently. |
| `data_lag_seconds` | `Int64` | Completeness watermark lag. |
| `timezone` | `String` | Experiment timezone. |
| `variants` | `String` | Canonical JSON array (config order). |
| `control` | `Nullable(String)` | The RESOLVED baseline arm — which arm every `effect` in `_ab_results` is measured against, and the value `name_1` carries for every control-containing pair (m14 DEC-1). Always written when the experiment runs, whether or not `assignment.control` was declared, so BI never re-derives the positional convention from the `variants` JSON. Added additively in `0.9.0`, **nullable rather than defaulted** — no literal default could be right for a per-experiment variant name, and `ensure_columns` refuses a NOT-NULL/no-default addition. NULL therefore means exactly one thing: a row written before `0.9.0`. |
| `expected_split` | `String` | Canonical JSON object. |
| `alpha` | `Nullable(Float64)` | Effective alpha. |
| `correction` | `Nullable(String)` | Correction method. |
| `contrasts` | `String` | `all_pairs` \| `vs_control` — the family the alphas were divided by (m13 STAT-1b). `all_pairs` divides by `C(variants, 2)`, `vs_control` by `variants − 1` and writes only the control-vs-treatment pairs, so deriving the divisor from `variants` alone is wrong for a `vs_control` experiment. Added additively in `0.8.0` with `DEFAULT 'all_pairs'`, which is what every pre-`0.8.0` experiment's family was — an upgraded install picks it up on the next run, with no recreate. |
| `sequential_enabled` | `Bool` | Sequential opt-in flag. |
| `sequential_scheme` | `String` | Sequential scheme name. |
| `stabilization_days` | `Nullable(Float64)` | `readout.stabilization_days` — the trailing elapsed-days window over which significance must persist before a verdict is called (m18 RO-3). |
| `guardrail_policy` | `Nullable(String)` | `readout.guardrail_policy` — `block` (a regressed guardrail caps a WIN at INCONCLUSIVE) \| `warn` (the WIN stands with a loud caveat). |
| `guardrail_correction` | `Nullable(String)` | The **effective** guardrail tier, resolved experiment → project the way the run applied it: `inherit` (guardrails share the corrected secondary budget) \| `none` (tested at the raw alpha and out of the family). |
| `secondary_correction` | `Nullable(String)` | The **effective** tier of the OTHER metrics (neither main nor guardrail), resolved the same way: `inherit` (they share the corrected secondary budget) \| `none` (raw alpha, out of the family). NULL = written before `0.14.7`. |
| `readout_config_id` | `Nullable(String)` | The readout identity of the config shown in this row — the hash of every input above. **Equal to `_ab_readouts.readout_config_id` ⇔ the persisted verdicts were decided under these rules.** The catalog is rewritten on every run, the snapshot only by the `readout` step, so after a run without that step (or with it failing) the two differ until the next full run. |
| `comparisons` | `String` | Canonical JSON array, one entry per comparison: `metric`, `is_main_metric`, `is_guardrail`, `method`, `method_config_id`, and since `0.11.0` the two per-comparison readout inputs `desired_direction` (`increase` \| `decrease`) and `min_effect` (`null` when undeclared — then no FLAT verdict is possible). |
| `path` | `String` | `experiments/<name>.yml`. |
| `tags` | `String` | Canonical JSON array. |
| `owner` | `Nullable(String)` | The experiment's `owner:`. NULL = undeclared, or written before `0.14.11`. |
| `external_id` | `Nullable(String)` | The experiment's `external_id:` — this launch's id in the system that assigns the groups, so a result joins to its launch. NULL = undeclared, or written before `0.14.11`. |
| `created_at`, `updated_at` | `DateTime64(3,'UTC')` | First-seen / last-write times. |

**The readout's inputs (`0.11.0`, m18 RO-3).** The five settings `readout.evaluate()`
reads besides the rows — `stabilization_days`, `guardrail_policy`,
`guardrail_correction`, and per comparison `desired_direction` / `min_effect` —
are here so a BI reader of `_ab_readouts` can see the rules a verdict was decided
under, next to the verdict. They describe the CURRENT config, and the snapshot
follows it only once the `readout` step has run — join on `readout_config_id` to
know whether it has:

```sql
SELECT r.*, e.stabilization_days, e.guardrail_policy
FROM _ab_readouts AS r FINAL
JOIN _ab_experiments AS e ON e.experiment = r.experiment
WHERE r.readout_config_id = e.readout_config_id   -- rows decided under these rules
```

An experiment with readout rows and none matching was last run without the
`readout` step since a knob changed; `abk run --steps readout` brings it level.
The four columns were
added additively and are **nullable**, so an upgraded install gains them on the
next run with no recreate; NULL means the row was written before `0.11.0`, and the
next `abk run` (or `abk run --steps readout`) fills it in.

---

## `_ab_notify_states` — what each comparison last announced

The memory behind `abk run --notify`: one row per comparison recording the last
message that actually went out, so a scheduled run every hour is not a message
every hour. Nothing reads it except the notification dispatcher — it is not part
of the BI contract and no number in it is a statistic.

The dedup rule it serves: **a change always sends, an unchanged value never
re-sends.** "Value" is the triple `(last_verdict, last_srm_flag, last_rollup)`,
not the verdict word alone — a pair that is already INCONCLUSIVE (the normal
state before the horizon) keeps that exact word when its sample-ratio gate
breaks, and deduping on the word would swallow the SRM alarm. The third term is
the same argument one arm-count up (m14 DEC-4): at three arms the metric's
leader can flip from B to C with every verdict word unchanged, and the changed
ship decision would go unannounced.

A row is written **only after a channel accepted the message**. If every channel
was down, nothing is recorded and the next run tries again — an announcement
nobody received must not become history.

The same table also holds the two RECURRING signals' memory (`abk run`'s `stale`
and `abk validate`'s `calibration_red`), one row per experiment per kind under
the sentinel key `metric='__stale__' / '__calibration_red__'` with an **empty
arm pair** — which is what keeps it disjoint from every comparison row, since a
variant name cannot be empty. There `last_verdict` holds the condition's
signature (the sorted metric names that were behind, the sorted red cells) and
an EMPTY signature is written when the condition clears, so the same backlog
recurring months later is announced again instead of deduping against a stale
row. These are also the only kinds `notify.cooldown_seconds` applies to.

**Engine** `ReplacingMergeTree(updated_at)` · **PK**
`(experiment, metric, name_1, name_2, method_config_id)`

| Column | Type | Purpose |
|---|---|---|
| `experiment`, `metric`, `name_1`, `name_2` | `String` | The comparison and its arm pair. |
| `method_config_id` | `String` | In the key on purpose: a re-tuned comparison is a different measurement, so it starts a fresh announcement history instead of inheriting the old method's. |
| `last_verdict` | `Nullable(String)` | The verdict last announced — or, on a sentinel notice row, the condition's signature (`""` once it cleared). |
| `last_srm_flag` | `Bool` | Whether that message carried a failed SRM gate. |
| `last_rollup` | `Nullable(String)` | The metric rollup last announced — `"<leader>\|<separation>"` — or NULL when the readout carried none (m14 DEC-4). NULL is what a rollup-free readout signs as AND what every pre-`0.9.0` row holds, so the two compare equal and upgrading does not re-announce every comparison in the project. Added additively, nullable rather than defaulted. Always NULL on a sentinel notice row. Cannot move a two-arm project, where the leader and its separation are both functions of the verdict word already in the signature. |
| `last_notified_at` | `Nullable(DateTime64(3,'UTC'))` | When it was delivered. |
| `notify_count` | `Int32` | How many messages this comparison has produced. |
| `updated_at` | `DateTime64(3,'UTC')` | Version column. |

Deleting a row (or purging the experiment with `abk clean
--orphaned-experiments`) **resets the dedup**: the next notified run announces
the current verdict as if it were new.

---

## `_ab_unit_state` — the scalability seam

The incremental compute path's storage, **not** part of the BI contract. It
holds cumulative per-unit statistical moments, day-bucketed, keyed by
`(source_table, column_set_id, unit_id, day)`.

- **Written** by the pipeline's `state` stage (between `load` and `compute`;
  in the `abk run` default steps): every closed local day of every
  STATE-eligible metric — closed-form (unseeded) comparison, non-stratified,
  no explicit `columns.covariate` role, SQL free of `ab_cov_*` — is rendered
  once and replaced in (replace-not-sum, so re-running a day leaves
  aggregates unchanged; cumulative-intervals §5.2). The series is strictly
  contiguous: every day up to the last materialized one exists, and any
  failure truncates the tail rather than leaving stale rows.
- **Read** only with `compute.incremental_reads: true` (opt-in; scaffolded on
  by `abk init`, library default off): eligible comparisons then load each cutoff as one additive per-unit
  `SUM` over closed days plus, for sub-day cadence, a fact scan of just the
  current-day tail — instead of re-scanning the whole cumulative window. Any
  gap in the materialized series falls back to full recompute for that
  cutoff (with a warning), so a missing day can never become a silent
  undercount.

In v1 the `source_table` key is scoped per `(experiment, metric)` — the
per-day render is cohort-filtered, so the "co-located metrics share one set
of moments" ideal is deliberately deferred. Because no experiment owns these
rows in the `_ab_*` housekeeping sense, `abk clean` deliberately leaves them
alone (as it does `_ab_aa_runs`); a metric-SQL or cohort-config edit orphans
its series, which the next run sweeps.

**Engine** `ReplacingMergeTree(version)` ·
**PK** `(source_table, column_set_id, unit_id, day)`

| Column | Type | Purpose |
|---|---|---|
| `source_table` | `String` | Fact source table. |
| `column_set_id` | `String` | Identifies the column-role set (value/covariate/ratio). |
| `unit_id` | `String` | Randomization unit. |
| `day` | `Date` | Day bucket. |
| `n` | `UInt64` | Unit-day observation count. |
| `sum_value`, `sum_value_sq` | `Float64` | Mean / t-test moments. |
| `sum_cov`, `sum_cov_sq`, `sum_value_cov` | `Float64` | CUPED co-moments. |
| `sum_denominator`, `sum_denominator_sq`, `sum_value_denominator` | `Float64` | Ratio moments. |
| `version` | `DateTime64(3,'UTC')` | LWW version (replace-not-sum: re-running a day leaves aggregates unchanged). |

Moment columns unused by a given column set stay `0`.

---

## How the CLI touches these tables

| Command | Effect on `_ab_*` |
|---|---|
| `abk run` | Claims/releases the `_ab_tasks` lock; upserts `_ab_experiments`; writes `_ab_results`; the `readout` step (default) then refreshes `_ab_readouts` + `_ab_rollups` from `_ab_results`; any run that loads the cohort rewrites `_ab_cohort_looks` last. With `--notify`, reads and writes `_ab_notify_states` (the verdict-change dedup). Reads `_ab_results` for the planner anti-join. With `assignment.cohort_copy.enabled: true` only, appends incrementally to `_ab_exposures` (or rebuilds it with `--resync-cohort`); the no-copy default never touches that table. |
| `abk validate` | Claims its own `_ab_tasks` lock (`process_type=validate`); writes `_ab_aa_runs`. With `--notify`, reads and writes its sentinel row in `_ab_notify_states`. Never writes `_ab_exposures` — a placebo split is in-memory only. |
| `abk explore` | Read-only over `_ab_results`; reads `_ab_aa_runs` for the calibration chip (Auto mode can write `_ab_aa_runs`). |
| `abk plan` | Read-only pre-launch sizing — no internal-table writes. |
| `abk clean` | Prunes orphaned result series (`delete_results`) and, with `--orphaned-experiments`, purges every experiment-keyed table (`_ab_experiments`, `_ab_exposures`, `_ab_results`, `_ab_tasks`, `_ab_notify_states`, `_ab_readouts`, `_ab_rollups`, `_ab_cohort_looks`). Pruning a result series does not rewrite the snapshot itself — the next `abk run` (or `--steps readout`) notices the deleted rows and re-evaluates the looks after them. Never touches `_ab_aa_runs` or `_ab_unit_state`. |
| `abk unlock` | Force-clears a stale/held `_ab_tasks` lock. |
| `abk init` | Scaffold files only — no database access. |

## See also

- [data-contract-and-reporting](../specs/data-contract-and-reporting.md) — the decision logic and results contract in full.
- [declarative-config](../specs/declarative-config.md) — the YAML/SQL and the `ab.exposed_units(...)` assignment macro.
- [cumulative-intervals](../specs/cumulative-intervals.md) — cutoffs, windows, and the `_ab_unit_state` seam.
