---
summary: >-
  Pre-launch sizing with `abk plan`: required N, achievable MDE, power, run time, drafts.
---

# abk plan — pre-launch sizing

`abk plan` answers "**is this experiment worth launching, and how big must it
be?**" *before* any data lands — read-only, at the same effective two-tier alpha
the run and readout will use. It is the pre-launch sibling of `abk validate`
(which needs a live cohort). Spec: `cli-and-dx.md §1`.

**Strictly read-only.** No lock, no `_ab_*` writes, its own DB connection closed
in a `finally`. Safe to run against a production warehouse any time.

## What it reports (per comparison)

| Answer | Question |
|---|---|
| **required-N** / arm | Sample per control arm to detect the target MDE at the configured power + alpha (at the experiment's `expected_split` allocation). |
| **achievable MDE** | The smallest effect the *current* sample size could detect (retrospective bound). |
| **achieved power** | Power for the target MDE at the current size. |

All three are computed at the **effective per-comparison alpha** — the two-tier
Bonferroni resolve (main metrics vs secondary/guardrail get different alphas),
shown in the tree header. Plus a footer line: the **projected look count**,
cadence, horizon date, and the **cost shape** (`~N _ab_results rows/full-refresh`)
from the *same* grid enumeration the pipeline uses.

## Where the baseline comes from

Sizing needs per-arm moments (mean+std for `sample`, proportion for `fraction`):

1. **`--baseline` override** (wins) — for a greenfield experiment with no data yet.
   Grammar: `<metric>:mean=..,std=..,n=..` (sample) or `<metric>:prop=..,n=..`
   (fraction). Optional `n_other=..` sets the treatment arm (defaults to `n`);
   optional `corr=..` sizes CUPED.
2. **`--from-history <N d>`** — the N whole days before the start, for an experiment
   that has never run. **Population-wide** (there is no cohort yet), so `n` counts
   everyone the metric SQL yields and `assignment.added_filters` cannot be applied —
   both stated on the line. Tell the user it is indicative, not the experiment's own.
   The warehouse aggregates it (one row back per metric); a population too big for
   the warehouse's limits is read on a 10%, then a 1% hash sample of units, scaled
   back up — the line then says "read from a 10% sample of units".
   **With an audience** (`--audience <name>`, or the experiment's `audience:`) it
   measures exactly the people the change reaches instead — see below.
3. **Persisted** — the latest usable `_ab_results` row for the control/first-
   treatment pair (source shown as `persisted @ <ts>`). Requires at least one
   `abk run` to have landed.

Without any of them, that comparison is reported **un-sizable — not guessed**. The
**target MDE** defaults to the comparison's `min_effect` (override with `--mde`).

## Audiences — who the change reaches

An audience is a YAML + SQL file in `audiences/` (`paths.audiences`) returning
`unit_id` and `entry_ts` (first qualification; several rows per unit are fine)
inside `{{ ab_start_ts }}`..`{{ ab_end_ts }}` (half-open). Allowed built-ins:
`data_database`, `ab_start_ts`, `ab_end_ts`, `ab_start_date`, `ab_end_date`,
`ab_dialect`. An experiment names one with `audience: <name>` (planning only — no
hash, no table, no result changes).

```yaml
name: paywall_android
description: Opened the paywall in the Android app
owner: growth
tags: [paywall, android]
sql: |
  SELECT user_id AS unit_id, min(event_time) AS entry_ts
  FROM {{ data_database }}.events
  WHERE event = 'paywall_open' AND platform = 'android'
    AND event_time >= '{{ ab_start_ts }}' AND event_time < '{{ ab_end_ts }}'
  GROUP BY user_id
```

With an audience the history read (needs `--from-history`):

- joins the audience where the assignment would be joined, so each metric counts
  from each person's FIRST ENTRY (the experiment's own rule);
- takes traffic from the audience's **day-by-day inflow** (returning people are not
  double-counted; day one's stock of regulars is not taken as a daily rate), and
  counts for each metric only the entrants that metric has rows for — the same
  people its required sample is counted in;
- sizes CUPED on the covariate correlation from the pre-period before the window;
- asks the warehouse for aggregates only.

`--audience all` forces the population read; `--traffic-share x` (0–1] is the part
of the traffic the change reaches — of the inflow, a forecast or `--arrival-rate`
(refused only when there is no audience and no stated traffic: it would change
nothing). An unknown audience is refused, never replaced
by the population. Before planning on a new audience, `abk audience check <name>`
(or MCP `query_audience_inflow`) shows its people per day. When no audience fits,
the plan is a rough upper bound — say so, and offer to draft one (an analyst
reviews it like any config change).

**When history is not the traffic** — a campaign that brings new people, a new
market, a mailing, a season — plan on the numbers of people who behave like them
(an audience; `--history-until DAY` reads a past period such as the previous
campaign) and state the traffic as a forecast: `--forecast-total N
--forecast-days K` (or `--arrival-rate` per day). A total answers "enough
people?": how many must come and how many more are needed. Ask the person for
the forecast; never invent one. The forecast is saved in the experiment as
`forecast:` (with its `share`) and reused by later plans before launch. A
metric measured days after entry (day-7 retention) declares `maturity_days: 7`
on the metric, and every run time the plan gives adds them. After launch,
`get_traffic_check` (and `abk run`'s `traffic:` line) holds the cohort against
the saved forecast — "by day 2: 2,800 came of the 4,000 forecast" — so a short
supply is caught while there is time to re-plan.

## Flags

| Flag | Meaning |
|---|---|
| `--select <exp>` / `-s` | Experiment selector (name, glob, `tag:<t>`, `*`; repeatable). |
| `--metric <m>` | Plan only this one comparison. |
| `--mde <x>` | Target MDE in the comparison's effect units (relative ⇒ a fraction like `0.05`; absolute ⇒ a raw delta). Default: `min_effect`. |
| `--power 0.8` | Target power. Default: the project statistics default. |
| `--alpha 0.05` | Experiment-level alpha *before* correction; the two-tier scheme still divides it. Default: experiment/project alpha. |
| `--baseline <spec>` | Greenfield baseline moments (repeatable; see above). |
| `--from-history <N d>` | Population baselines from the N whole days before the start (see above). |
| `--audience <name>` / `all` | Read the history for an audience instead of the population (needs `--from-history`; default: the experiment's `audience:`). |
| `--traffic-share <x>` | The share (0, 1] of the traffic — inflow, forecast or `--arrival-rate` — the change reaches. |
| `--history-until <day>` | Read the history from the N days before this day, not before the start (needs `--from-history`) — e.g. a past campaign. |
| `--forecast-total <n>` `--forecast-days <k>` [`--forecast-note`] | N people over K days instead of the history's inflow: the plan answers whether they are enough (`people_needed`/`people_short`). |
| `--arrival-rate <units/day>` | Total units/day across arms, for the **runtime** (days-to-required-N) + always-valid **ASN** estimates. Default: derived read-only from the cohort source — the persisted `_ab_exposures` copy under `assignment.cohort_copy.enabled`, otherwise (the default) a fresh snapshot of the live assignment source re-executed at invocation time (the documented no-copy cost/freshness tradeoff); without arrival data both are skipped. Must be `> 0`. |
| `--profile` | Profile name (default: `profiles.yml` `default_profile`). |

## What it refuses (honest, never invented math)

Only the closed-form power families are sizable. A comparison is reported
`SKIPPED: <reason>` (not an error, exit stays 0) when the method has no versioned
power formula:

- **ratio** metrics (e.g. `ratio-delta`) — no closed-form power → SKIPPED.
- **bootstrap / resampling** methods — no closed-form power; measure power with
  `abk validate --inject-effect` instead → SKIPPED.
- **paired** designs — SKIPPED.

**CUPED** (`cuped-t-test`) is sized on its **own covariate correlation**: rows have
persisted `corr_coef_1/2` since `0.4.0`, so required-N is `(1 − ρ²)×` the
raw-variance number and the note names the ρ it used. Three cases fall back to the
raw variance, each saying which: **no ρ on the row** (written before `0.4.0` — the
number is then a conservative upper bound), **ρ = 0** (a measurement: this covariate
reduces nothing), and **`1 − ρ² < 1e-12`** (the covariate reproduces the metric — a
leak or a synthetic fixture; a deflated N would be rounding noise). Pass
`corr=` inside `--baseline` to size a never-run experiment; it is accepted only on a
comparison whose method actually applies a covariate.

## Reading the output

Each sized line ends with `✓ powered` (current N ≥ required-N) or
`✗ underpowered`. An unachievable target (e.g. a relative MDE off a near-1
proportion, or off a zero mean) shows required-N as `∞ (underpowered)` rather
than crashing the plan.

```
┌─ example_signup_test: plan · α raw=0.05 → per-comparison 0.05 · power 0.80
│   example_signup_cr [main · z-test · relative] — baseline prop=0.2 · n=300/300 trials (persisted @ …)
│     target MDE 5.00% → required 25,580/arm ✗ underpowered · power@MDE 0.06 · achievable MDE 49.26%
│   example_arpu [secondary · cuped-t-test · relative] — baseline mean=62.86 std=42 · n=300/300 (persisted @ …)
│     target MDE 5.00% → required 2,804/arm ✗ underpowered · power@MDE 0.15 · achievable MDE 15.31%
│     ⚠ sized on RAW variance — ρ = 1 leaves no usable residual variance (the covariate
│       reproduces the metric), so a deflated required-N would be rounding noise
└─ looks: 14 planned · cadence 1d · horizon 2024-07-15 · ~28 _ab_results rows/full-refresh
```

For a **>2-arm** experiment EVERY declared vs-control contrast is sized at its
own allocation ratio, each with its own ✓/✗ powered flag; contrasts sharing a
ratio collapse to one line, and when the BINDING contrast is not the headline the
plan names it (the runtime line describes the headline only). Only `required_n`
is per contrast — the achievable MDE is a retrospective bound, identical for all
of them. Treatment-vs-treatment pairs (`contrasts: all_pairs`) share the alpha
but are NOT sized: a pre-launch baseline exists for the control arm only, and the
plan says so. If the look count
exceeds `warn_looks` without `sequential.enabled`, it warns that peeking inflates
the false-positive rate (enable sequential or coarsen the cadence).

## Timing companion (look count, cost shape, runtime & ASN)

The footer look-count + cost-shape line is the pre-launch timing/cost companion.
**Runtime and ASN** ship too: given a **unit-arrival rate** — derived read-only from
the cohort source (the persisted `_ab_exposures` copy under
`assignment.cohort_copy.enabled: true`, otherwise a live re-render + re-validation
of the assignment SQL at invocation time — the default no-copy cost/freshness
tradeoff; distinct units per observed day, whole-cohort window, split to the
control arm) or supplied with `--arrival-rate <units/day>` — each sizable comparison
also reports **runtime** (`days-to-required-N = required_n / rate` plus the horizon
length) and, for a `sequential.enabled`, sequential-eligible comparison, the **ASN**
(the always-valid design's *average sample number* — the expected control-arm N at
which the confidence sequence first excludes zero under H1/H0, a fixed-seed Monte-Carlo
capped at the horizon). Without an arrival rate BOTH are SKIPPED with a reason (a
backfilled cohort spanning ~one instant is underivable) — never invented; a
fixed-horizon or resampling design reports `sequential ASN: n/a`. ASN is the expected
*stopping* N against the horizon, **not** a lower sample requirement than the fixed
required-N (the mixture CI is wider — the price of peeking).

## Exit codes

A **by-design refusal** (ratio/bootstrap/no-baseline SKIPPED) exits **0**. A
genuine harness failure — bad selection, malformed `--baseline`, a grid over
`max_looks`, or a warehouse read error — exits **non-zero**.
