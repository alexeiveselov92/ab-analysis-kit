---
summary: >-
  What abkit is, the load → compute → readout pipeline, the vocabulary (arms, contrasts, looks, verdicts) and the golden rules.
---

# ab-analysis-kit — Overview

ab-analysis-kit (abkit) is a Python library and CLI (`abk`) for **A/B experiment
analysis**. It is **dbt-like**: experiments and their reusable metrics live as
declarative YAML + SQL in a project directory, and you run them with one command.
Core statistics are pure numpy (no pandas). **ClickHouse, PostgreSQL and MySQL**
are all supported — only the connection and the SQL dialect of your metric
queries differ. A directory is an abkit project when it holds an
`abkit_project.yml`; connections live in `profiles.yml` (secrets via `${ENV}` /
`env_var(...)`). The `abk` CLI exits **non-zero on failure**.

## The primary entity is the EXPERIMENT

Unlike a metrics tool, abkit's primary entity is the **experiment**. An
experiment (one YAML) declares its cohort (the assignment source), its variants
and expected split, its window/cadence, and a list of **comparisons** — each
pointing a **metric** (a separate reusable YAML + SQL) at a statistical
**method**. Metrics are a shared library; many experiments reuse one metric.

> **One namespace, globally unique names.** An experiment name and a metric name
> share one namespace and are the **database key** — not the filename. An
> experiment cannot share a name with a metric.

## The pipeline: load → compute → readout

Every `abk run` executes three stages per experiment:

1. **load** — resolves the assignment cohort once per run: by default
   (`assignment.cohort_copy.enabled: false`) the assignment SQL is re-rendered
   and validated live and nothing is persisted; with `cohort_copy.enabled:
   true` an append-only, watermark-resumed incremental copy lands in
   `_ab_exposures`. Then each metric's SQL runs against the source DB over the
   cumulative window (the macro joins the cohort either way). One row per unit
   in, additive aggregates out.
2. **compute** — runs the configured statistical method (t/z-test, CUPED,
   ratio-delta, bootstrap) at each planned cutoff, gates SRM, and writes rows to
   `_ab_results` (the BI contract). Idempotent: already-computed cutoffs are
   skipped (anti-join on `end_ts`, honoring `data_lag`).
3. **readout** — the WIN / LOSE / FLAT / INCONCLUSIVE verdict, a function of
   `_ab_results` and the readout config (two-tier alpha, the read-time family,
   the SRM/horizon gates) — never a column of `_ab_results`. The `readout` step
   (in the default `--steps`; `--steps readout` alone backfills) persists it per
   look to `_ab_readouts` + `_ab_rollups` for BI (and any run that loads the
   cohort writes each arm's units + the SRM per look to `_ab_cohort_looks` —
   descriptive; the verdict's SRM gate is `_ab_results.srm_flag`; the rules a
   verdict is decided under — `stabilization_days`, `guardrail_policy`, the
   effective `guardrail_correction`, per comparison `desired_direction` /
   `min_effect` — sit in `_ab_experiments`); `abk run --report`,
   `abk explore` and `abk dashboard` (one row per experiment, plus the same
   report on demand) compute the same answer live.

Run a subset of stages with `--steps` (e.g. `abk run --steps validate` is the
**config lint** — do not confuse it with `abk validate`, the A/A matrix).

## Project layout

```
my_project/
├── abkit_project.yml      # project config (statistical defaults, limits)
├── profiles.yml           # database connections (secrets via ${ENV})
├── experiments/           # experiment YAML — the PRIMARY entity
│   └── example_signup_test.yml
├── metrics/               # reusable metric YAML (one per metric)
│   ├── example_signup_cr.yml
│   └── example_arpu.yml
├── sql/                   # shared SQL (assignment sources, metric queries)
├── seed/                  # the synthetic example dataset
└── runners/               # orchestration examples (Prefect)
```

## Internal tables (`_ab_*`)

Created automatically on first run (no manual migration); they live in the
profile's `internal_database` / `internal_schema`, separate from the
`data_database` your queries read.

| Table | Holds |
|---|---|
| `_ab_results` | **The BI contract.** One row per `(experiment, metric, variant-pair, method_config_id, end_ts)` cumulative cutoff: effect, CI, p-value, per-arm stats, SRM flag, `insufficient_data`, `ci_kind`, `is_horizon`. Point BI here. |
| `_ab_exposures` | **Optional** — the persisted assignment cohort copy (unit → variant → exposure_ts), created/written only when `assignment.cohort_copy.enabled: true` (an append-only incremental copy; a routine run never deletes — `--resync-cohort` is the one exception). On the default no-copy path the table does not exist: metric queries and the SRM counts read the live assignment source instead. |
| `_ab_experiments` | Informational experiment catalog (descriptions, variants, the control arm, split, alpha, cadence, tags) for BI joins; the pipeline never reads it back for decisions. |
| `_ab_aa_runs` | The `abk validate` A/A audit trail (per-cell FPR/power at the effective alpha); lights the explore calibration chip. Never pruned by `abk clean`. |
| `_ab_tasks` | Pipeline run/lock bookkeeping — the atomic per-experiment lock (`abk unlock` clears a stale one). |
| `_ab_notify_states` | What `--notify` last ANNOUNCED per comparison (verdict + SRM flag + rollup identity + when), so an unchanged verdict is not re-sent on every scheduled run — plus one sentinel row per recurring signal (`metric='__stale__'`/`'__calibration_red__'`, empty arm pair) holding that condition's signature. Written only after a channel accepted the message; purged with the experiment by `abk clean --orphaned-experiments`, which resets the dedup. Not a BI table. |
| `_ab_unit_state` | Per-(unit, day) cumulative moments, written by the `state` pipeline stage for eligible closed-form metrics. Read on the compute path only with `compute.incremental_reads: true` — opt-in, and what `abk init` scaffolds, though the library default (the key absent) is off; any gap falls back to full recompute. Not a BI table. |

## Glossary

- **effect / relative-effect** — the estimated difference between arms;
  `test_type: absolute` or `relative` (percent lift) is a per-method param.
- **CI** — confidence interval on the effect; a WIN/LOSE needs it to exclude zero
  in one direction **and** be stable (excluding-then-recrossing is not a winner).
- **verdict** — the read-time call: **WIN/LOSE** (significant, stabilized),
  **FLAT** (not significant, adequately powered — needs `min_effect`),
  **INCONCLUSIVE** (otherwise / underpowered). "Significant" is "the CI excludes
  zero" under `correction: none`/`bonferroni`, and the family rule under the
  read-time schemes (`benjamini_hochberg`, `holm`) — where the verdict may
  legitimately differ from the interval shown beside it, and says so in a
  caveat. Also **blocked** (SRM) and
  **insufficient data**. The main metric drives it; guardrails check regression.
- **role** — what a verdict is ABOUT. `vs_control` is a **ship decision**;
  `treatment_pair` is EVIDENCE about two treatments, so a `WIN` on `(B, C)` means
  "C came out ahead of B" and says nothing about either against the baseline —
  never read it as "ship C". Those pairs exist only under `contrasts: all_pairs`.
- **rollup** — the per-main-metric arm summary the readout composes at read time
  (never stored): **leader** (the best-effect arm AMONG THOSE THAT BEAT THE
  CONTROL — arms that lost are never ranked), **separation** (`separated` /
  `co_leaders` / `untested` / `no_leader`, where `no_leader` also covers "the SRM
  gate failed" and "nothing could be judged yet" — read the rationale for which),
  plus **leaders_agree** when two main metrics name different arms. abkit reports
  the disagreement and does not break the tie: no metric priority is declared.
- **SRM (sample-ratio-mismatch)** — a χ² gate (anytime-valid multinomial below 1d
  cadence): observed arm split ≠ expected split ⇒ randomization/cohort is broken. At 3+ arms
  the CLI line, the report chip and the explore chip also name WHICH arm the
  mismatch sits in (the `abk dashboard` row does not — it has no cohort counts).
  A **hard, blocking** gate — check it before trusting any effect.
- **CUPED** — variance reduction using a pre-period covariate; abkit renders the
  SAME metric SQL a second time over a whole-day `covariate_lookback` window (no
  extra SQL). Sized on raw variance.
- **cadence** — the spacing of cumulative cutoffs (`1d`, or a coarsening schedule
  `[{every: 1h, until: 48h}, {every: 1d}]`). Window start is PINNED; end moves.
- **interval_anchor** — WHERE that lattice sits: `midnight` (default — local
  midnight of the opening day) | `start` | an explicit timestamp. Cutoffs are
  `anchor + k*cadence`, kept after `start_ts`.
- **horizon** — the planned end (`horizon_ts`, EXCLUSIVE); fixed-horizon CIs are
  only valid here. `is_horizon` marks the row where a WIN/LOSE/FLAT may be called.
- **data_lag** — the watermark: a cutoff is pending only once late data has
  landed (`end_ts ≤ now − data_lag`). Required when cadence < 1d.
- **method_config_id** — hash of the method + its non-default **identity** params
  (`alpha` and `seed` excluded). Editing an identity param starts a NEW series
  and orphans the old rows (recompute, then `abk clean`).
- **two-tier alpha** — main vs secondary metrics get different post-correction
  (Bonferroni) alphas. The **read-time** schemes (`benjamini_hochberg` = FDR,
  `holm` = FWER) instead leave the raw alpha on every row and decide over the
  whole family at read time — so `reject` is then the pre-family flag, not the
  verdict.
- **always-valid / sequential** — opt-in (`sequential: {enabled: true}`)
  peeking-safe CIs. **Default OFF**: without it the readout WITHHOLDS WIN/LOSE
  AND FLAT before the horizon (FLAT is equally a stop decision). `scheme: alpha_spending` (group-sequential) is NOT
  implemented — a future item; it refuses cleanly with no version promise.

## Gotchas that bite

- **Check SRM before trusting any effect.** A sample-ratio-mismatch (observed arm
  split ≠ assigned split) means the randomization or the cohort query is broken;
  abkit flags it (`srm_flag`) and blocks the decision. A significant effect on top of
  an SRM-failed experiment is not trustworthy — fix the assignment first.
- **The daily series is peeking-prone; sequential is opt-in, NOT the default.** The
  cumulative fixed-horizon CIs are only valid at the planned horizon — reading them
  early and stopping ("peeking") inflates the false-positive rate. Enable
  `sequential: {enabled: true}` on a sequential-eligible method for always-valid
  (peeking-safe) CIs; by default it is **off** and the readout withholds WIN/LOSE
  before the horizon.
- **Experiment AND metric names are globally unique — one namespace.** A name is the
  database key, not the filename. An experiment cannot share a name with a metric.
- **Editing `method_params` orphans the prior results.** Method identity
  (`method_config_id`) is a hash of the method + its non-default identity params;
  changing one starts a *new* series and strands the old rows. After retuning, recompute
  and run `abk clean --select <exp>` to prune the orphaned series.
- **Every metric SQL must be one row per unit and join the cohort macro.** Import it
  with `{% import 'abkit_assignment.jinja' as ab %}` and join `ab.exposed_units(...)`;
  the loader guards one-row-per-unit and the cumulative window. Don't hand-roll the
  assignment join.
- **Sum/count metrics are additive; medians/quantiles are not.** `sample`/`fraction`
  metrics accumulate over the cumulative window; a median or quantile is not additive
  and is not a supported metric shape — model the additive quantity instead.
- **`_ab_results` is the BI contract.** It is the stable, documented table teams point
  Grafana / Lightdash / Metabase / Superset at. Read from it; abkit owns the numbers.

## Database access for the agent (recommended, not required)

abkit itself connects to
the warehouse directly via its drivers — it **never** needs an MCP to run. But you
assist far better with **read access to the same database** (e.g. a database MCP for
the project's ClickHouse / PostgreSQL / MySQL): you can sanity-check a metric's SQL
returns one row per unit, inspect the assignment cohort, confirm arm sizes before
worrying about SRM, and read the `_ab_results` / `_ab_aa_runs` tables to explain a
verdict — instead of asking the user to run every query by hand. Without it, fall
back to the `abk explore` cockpit (which reads persisted results and recomputes
live) and to asking the user. This access is optional and separate from the
`profiles.yml` connection abkit uses for the pipeline.
