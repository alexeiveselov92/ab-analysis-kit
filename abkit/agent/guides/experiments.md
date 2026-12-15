---
summary: >-
  An experiment YAML: arms and split, control, window and cadence, comparisons, alpha and correction, guardrails.
---

# abkit — Experiment configuration (`experiments/*.yml`)

One YAML file per experiment. The **experiment is the primary entity**: it names
its read-only assignment source, its variants and expected split, the cumulative
window, the cadence, and a list of `comparisons` that bind reusable **metrics**
(see {{guide:metrics}}) to statistical **methods** (see {{guide:methods}}). The experiment
is identified by its `name` field — globally unique across the project, **one
namespace shared with metrics** (the name is the DB key, not the filename).

Files may nest under `experiments/`. Spec: `declarative-config.md §2, §4–§5`.

## Anatomy

```yaml
name: signup_redesign_v2         # required, globally unique (DB key; alnum/_/-)
description: "Onboarding redesign for the signup funnel"   # optional
status: running                  # design | running | concluded | archived (default running)
is_actual: true                  # catalog flag only (persisted to _ab_experiments); NOT read for selection (default true)
tags: [growth, onboarding]       # optional — selectable via `--select tag:<t>` (e.g. tag:actual matches this list); the web filters by them
owner: ana                       # optional — who runs it (name or handle); the `abk serve` web filters by it
external_id: 7f3e2c1a-9b04      # optional — this launch's id in the A/B tool; one abkit experiment = one launch
audience: paywall_viewers        # optional — planning only: who the change reaches (audiences/<name>.yml)

start_ts:   2024-07-01           # required — PINNED left edge of every cumulative window
                                 # (bare date = local midnight; a timestamp is exact)
horizon_ts: 2024-07-15           # required — planner horizon, the EXCLUSIVE right edge
                                 # (this covers July 1..14); also drives the power plan
unit_key:   user_id              # required — randomization + default analysis unit

cadence: 1d                      # cumulative cutoff step (default "1d"); see "Cadence" below
interval_anchor: midnight        # WHERE the cutoffs land: midnight (default) | start |
                                 # an explicit timestamp; see "Cadence" below
data_lag: 0                      # completeness watermark; REQUIRED when cadence < 1d
timezone: UTC                    # interprets bare-date edges, the `midnight` anchor and the
                                 # day lattice; storage is UTC (default UTC)

assignment:                      # READ-ONLY exposure source — abkit never randomizes
  query_file: sql/assignment.sql # or inline `query:` (exactly one, never both)
  added_filters: ""              # optional extra SQL fragment (must start with AND)
  variants: [control, treatment] # the FIRST is control (name_1) unless `control:` says otherwise
  # control: control             # OPTIONAL: which arm is the baseline (default: variants[0]);
                                 # must be one of `variants`
  expected_split: {control: 0.5, treatment: 0.5}   # must cover every variant, sum to 1.0; drives SRM
  # cohort_copy:                 # opt-in (default OFF): persist an incremental,
  #   enabled: true              # append-only _ab_exposures copy instead of
  #   update_column: exposure_ts # re-reading the live source every invocation
  #   batch_interval: 1d         # (grid-anchored closed-interval batches;
  #   maturity_delay: 0          # batch_intervals_per_round_trip: 30 — intervals, not rows)

alpha: 0.05                      # experiment-level significance (unset -> project default)
correction: bonferroni           # none | bonferroni | benjamini_hochberg | holm (unset -> project default)
# contrasts: vs_control          # all_pairs (default) | vs_control — the family this experiment
                                 # CLAIMS: vs_control compares only the g-1 treatments against the
                                 # CONTROL arm (assignment.control, default the first declared
                                 # variant), divides alpha by g-1 instead of C(g,2)
                                 # (≈ +10 points of power at 4 arms), and does NOT compute the
                                 # treatment-vs-treatment pairs at all — so the report's cross-arm
                                 # overview — and explore's Review line, the dashboard row and the
                                 # notification decision line — reads `separation: untested`, and
                                 # under all_pairs those pairs ARE verdicted, as evidence
sequential: {enabled: false, scheme: always_valid}   # opt-in peeking-safe CIs (default OFF)
# incremental_reads: true        # override project.compute.incremental_reads here (unset -> project
                                 # default): eligible closed-form comparisons read `_ab_unit_state`
                                 # day moments instead of re-scanning the fact window. Changes HOW a
                                 # number is computed, never the number; any state gap falls back.

readout:                         # READ-TIME verdict knobs — NEVER enter method_config_id
  stabilization_days: 7          # trailing elapsed-DAYS window for "persistent significance" (default 7)
  guardrail_policy: block        # block (default): regressed guardrail caps WIN at INCONCLUSIVE; warn: keep WIN + caveat

# notify:                        # optional ROUTING for `abk run --notify` (0.7.0). Omitting it does
#   channels: [team_slack]       # NOT silence the experiment — a notified run with no block goes to
#   mentions: [growth-team]      # every configured channel. `on` = the signal kinds this experiment
#   on: [readout]                # sends (default all); it INTERSECTS a channel's own `on:`
#   cooldown_seconds: 86400      # repeat an UNCHANGED stale/calibration_red this often
#                                # (default: announce each distinct condition once). Never
#                                # applies to a verdict — a flip always sends immediately.

comparisons:                     # required — each binds one library metric to one method
  - metric: signup_cr            # references metrics/signup_cr.yml by name
    is_main_metric: true         # primary winner criterion (drives the verdict + two-tier Bonferroni)
    min_effect: 0.01             # optional: business-meaningful effect (enables FLAT vs underpowered)
    desired_direction: increase  # increase | decrease — which sign is GOOD (orients WIN vs LOSE)
    method: {name: z-test, params: {test_type: relative, calculate_mde: true}}
  - metric: arpu
    method: {name: cuped-t-test, params: {test_type: relative, covariate_lookback: 14d}}
  - metric: crash_rate
    is_guardrail: true           # checked for regression only, never for winning
    desired_direction: decrease
    method: {name: z-test, params: {test_type: relative}}
```

## Variants, split & SRM

- `assignment.variants` lists the arm names; **the first is the control
  (`name_1`)** unless `assignment.control` names another. Names must be unique,
  non-empty, and within the storage key budget.
- `assignment.control` (optional) declares the baseline arm — the one every
  `effect` is measured against and the one the SRM rollup keys its series on.
  Unset, it is the first declared variant, exactly as through `0.8.0`; there is
  no project-level default. Declaring the first variant changes nothing.
  Declaring a **different** arm on an experiment that already has rows
  re-orients every pair containing it to `(control, other)`, so: those pairs'
  persisted rows leave the declared contrast set and are dropped loudly; the
  effect is re-based against the other arm — the negation of the old number on
  the absolute scale, but **NOT** on the relative scale, where the denominator
  swaps arms too (`(m2-m1)/m1` becomes `(m1-m2)/m2`); the next plain `abk run`
  recomputes the whole series (no `--full-refresh` needed, since no look
  carries the re-oriented pair); and the old orientation's rows are never
  deleted, so raw SQL over `_ab_results` sees both (join
  `_ab_experiments.control`). **Prefer reordering `variants` to declaring a
  non-first control on a running experiment.** `abk run --steps validate` warns
  about all of it.
- `expected_split` is the *assigned* share per arm (fractions in `(0,1)` that sum
  to `1.0`, one entry per variant). It is the input to the **SRM gate**: a
  chi-square test (anytime-valid multinomial below `1d` cadence) comparing observed
  arm sizes to this split.
- **SRM is a blocking, non-dropping gate.** On failure the rows are still written
  with `srm_flag` set and `decision_blocked` — the CLI prints a red `SRM FAILED`
  line and no verdict is trusted. Check SRM before believing any effect; fix the
  assignment query or randomization first.
- The assignment SQL is a **read-only** source: it SELECTs `unit_key`, `variant`,
  and an exposure timestamp — abkit never randomizes. By default
  (`assignment.cohort_copy` unset) nothing is persisted: every
  `abk run`/`plan`/`validate`/`explore` invocation re-renders and validates the
  assignment SQL live and metric queries join a deduping subquery over it (the
  no-copy cost/freshness tradeoff — never a stale row, at a render+validate
  query each time). Set `assignment.cohort_copy.enabled: true` to persist an
  append-only incremental copy into `_ab_exposures` instead (worth it for a
  heavy multi-join or a mutating source; in copy mode the assignment SQL must
  reference `{{ ab_added_filters }}` — the copy engine injects batch bounds
  through it, and `abk run --resync-cohort` rebuilds a poisoned copy). Use
  `added_filters` (must start with `AND`) as the only escape hatch for extra
  WHERE conditions.

## Cumulative window, cadence & data_lag

- The analysis window is **pinned-start / moving-end**: `start_ts` never moves;
  each cutoff advances the end through the horizon, producing the stabilization
  series (one point per cutoff, effect + CI over `[start_ts .. cutoff]`).
- Both edges are **timestamps**. A bare date is shorthand for local midnight of
  that day in `timezone`, so `start_ts: 2024-07-01` reads exactly as before; a
  full timestamp (`2024-07-01 14:30:00`) is that exact instant, with no snap.
- `horizon_ts` is the **horizon** and it is EXCLUSIVE — the window is
  `[start_ts, horizon_ts)`. An experiment running July 1..14 inclusive has
  `horizon_ts: 2024-07-15`. It drives the power plan and the sequential
  pre-horizon rule below.
- `cadence` is the cutoff step. Either a **duration scalar** (`"1h"`, `"30m"`,
  `"1d"`, or integer seconds) or a **coarsening schedule** — a dense-early list
  that must be strictly coarsening with strictly increasing `until` bounds (only
  the last segment may omit `until` and run to the horizon):

  ```yaml
  cadence:
    - {every: 1h, until: 48h}    # hourly for the first two days
    - {every: 1d}                # daily thereafter
  ```

- `interval_anchor` decides **where** the cutoff lattice sits (`cadence` decides
  how far apart the points are). Cutoffs are `anchor + k*cadence`, kept strictly
  after `start_ts`. Three forms:

  | value | meaning |
  |---|---|
  | `midnight` (default when absent) | local midnight of the day the window opens — whole calendar days, what BI dashboards read |
  | `start` | count from the start instant: a 14:00 start ⇒ 14:00 cutoffs |
  | an explicit timestamp | align to an external cycle (e.g. 3-day windows at 00:00 MSK on a UTC warehouse) |

  The anchor MAY precede `start_ts` — the forward snap is what makes that
  well-defined, and the first window is then legitimately partial. Note
  `midnight` anchors to the experiment's OWN opening day, not to a global
  cycle: two experiments starting a day apart get interleaved 3-day lattices.
  Use the explicit form when the cycle must be shared. Day-or-coarser steps hold
  the anchor's local wall-clock time across DST; sub-day steps are absolute.
- `data_lag` is the completeness watermark: a cutoff is analyzed only once
  `end_ts <= now() - data_lag`. **Required when cadence < 1d** (declare your
  ingestion SLA). At daily cadence the default `0` reproduces the legacy
  whole-day-excluding-today behavior.

## Comparisons (metric x method)

Each entry binds one library metric to one method. Rules the validator enforces:

- **At least one `is_main_metric: true`** — it drives the verdict and the two-tier
  Bonferroni (main vs secondary metrics get different post-correction alphas).
- `is_main_metric` and `is_guardrail` cannot both be true. A guardrail is checked
  for regression only; `guardrail_policy` decides whether a regressed guardrail
  blocks a WIN.
- Each metric may be bound **at most once** per experiment (no duplicates).
- `method` is `{name, params}` — see {{guide:methods}} for the 13 registered methods and
  their params. `method_config_id` is a hash of the method name + its non-default
  **identity** params; `alpha` is post-correction, experiment-level, and never part
  of the identity. **Editing an identity param orphans the prior results series**
  (recompute, then `abk clean --select <exp>` to prune).
- **Always write `desired_direction`** on every comparison. The default `increase`
  calls any rise a WIN — backwards for a cost metric (refunds, payouts). An omitted
  one is a level-2 warning, and the web words its change only as higher/lower.
- `min_effect` and `desired_direction` are **read-time verdict inputs**, not method
  params — they never enter `method_config_id`. `min_effect` (in the units of this
  comparison's persisted effect) enables the FLAT verdict; without it, flat cannot
  be distinguished from underpowered.

Verdicts per comparison: **WIN / LOSE / FLAT / INCONCLUSIVE** (plus blocked-on-SRM
and insufficient-data states). `_ab_results` is the stable BI contract table.

## Sequential analysis (opt-in, default OFF)

Fixed-horizon CIs are only valid **at** the planned horizon — reading the daily
series early and stopping ("peeking") inflates the false-positive rate. Therefore:

- With `sequential.enabled: false` (the default), the readout **withholds WIN/LOSE
  and FLAT before the horizon** (FLAT is equally a stop decision) — the pre-horizon
  series is informational only.
- Set `sequential: {enabled: true}` on a sequential-eligible method to get
  **always-valid (peeking-safe) confidence sequences**, so WIN/LOSE can be read
  before the horizon. Toggling it re-plans the series (a bare `abk run` re-plans).
- `scheme: always_valid` is the only implemented scheme. `scheme: alpha_spending`
  (group-sequential) is **not implemented** and fails cleanly at validate time —
  use `always_valid`.

## Validate & size before you trust or launch

- **`abk validate`** runs the A/A false-positive + power **matrix** (placebo
  label-permutation splits on the experiment's own cohort): it answers "is FPR ~=
  alpha?" (single-look **and** the honest peeking rate), plus power, achieved-MDE,
  and coverage; it persists `_ab_aa_runs` and lights the explore calibration chip.
  It is **not** a config lint — the config lint is `abk run --steps validate`.
- **`abk plan`** is read-only pre-launch sizing (required-N / achievable-MDE /
  achieved-power at the effective two-tier alpha; CUPED sized on raw variance). It
  refuses ratio and bootstrap methods (no versioned power formula).

## Minimal valid example

```yaml
name: pricing_test
start_ts:   2024-07-01
horizon_ts: 2024-07-15
unit_key:   user_id
assignment:
  query_file: sql/assignment.sql
  variants: [control, treatment]
  expected_split: {control: 0.5, treatment: 0.5}
comparisons:
  - metric: signup_cr
    is_main_metric: true
    method: {name: z-test, params: {test_type: relative}}
```
