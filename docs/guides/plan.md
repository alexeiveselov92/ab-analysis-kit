# Pre-launch planning (abk plan)

`abk plan` answers one question **before any experiment data lands**: *is this
experiment worth launching, and how big must it be?* It is a read-only power and
sizing calculator that reports, per comparison, the **required sample size**, the
**achievable MDE**, and the **achieved power** — all at the exact effective alpha
your `abk run` and readout will use (cli-and-dx §1).

Think of it as the pre-launch sibling of [`abk validate`](validate.md): validate
audits a *live* cohort's false-positive rate after data lands; plan sizes the
experiment *before* it starts.

## It is strictly read-only

`abk plan` takes **no lock**, writes **nothing** to the `_ab_*` tables, and closes
its own database connection in a `finally`. It only *reads* the latest persisted
baseline moments (and even that is optional — see below). It is safe to run against
a production warehouse at any time, including while a real experiment is live.

This is a deliberate contract, not an accident: sizing must never mutate state.

## What it reports (per comparison)

For each comparison it can size, `abk plan` gives you three numbers:

| Answer | Question it answers |
|---|---|
| **required-N / arm** | How many units per control arm are needed to detect the target MDE at the configured power and alpha, at the experiment's `expected_split` allocation. |
| **achievable MDE** | The smallest effect the *current* sample size could detect — a retrospective bound on what you can already resolve. |
| **achieved power** | The power for the target MDE at the current sample size. |

All three are computed at the **effective per-comparison alpha** — the two-tier
Bonferroni resolve, so main metrics and secondary/guardrail metrics get different
alphas (the header echoes the split). See [Corrections](configuration.md) for the
two-tier scheme.

Each sized line ends with `✓ powered` (current N already meets required-N) or
`✗ underpowered`.

## Where the baseline comes from

Sizing needs per-arm moments — a mean and standard deviation for a `sample` metric,
or a proportion for a `fraction` metric. `abk plan` draws them from one of three
sources, in this order — and the plan line always names the one it used:

1. **`--baseline` override** — for a greenfield experiment with no data yet (or to
   override a stale persisted look), you supply the moments by hand (grammar below).
   An explicit number is the operator's deliberate statement, so it wins.
2. **`--from-history <N d>`** — read each metric over the **N whole days before the
   experiment's start** and derive the moments from that (labeled `history 14d @ …`).
   This is the pre-launch answer: the experiment has enrolled nobody, so the read is
   **population-wide** — it measures everything the metric SQL yields, not the units
   this experiment will actually enroll, and the line says so. When
   `assignment.added_filters` narrows the real cohort, a population read cannot apply
   it, and the line says that too. Strictly better than a hand-typed guess, strictly
   worse than a pilot run. With an **audience** (below) the read measures exactly
   the people the change reaches instead.

   The read is **aggregated in the warehouse**: one row per metric comes back
   (count, mean, variance, and for CUPED the correlation with the pre-period
   value), never the units themselves. When the whole population is too big for
   the warehouse's limits on this user (memory, time), the read retries on a
   **10%, then a 1% sample of units**, chosen by a hash of the unit so every
   subquery of the metric keeps the same people; the count is scaled back up and
   the line says the read was sampled. Moments of a random tenth of a million
   users are as good as the million's for sizing.
3. **Persisted** — the most recent *usable* `_ab_results` row for the control
   (`assignment.control`, default the first declared variant) against the first
   declared treatment (labeled `persisted @ <ts>` in the output). This
   requires at least one `abk run` to have landed. Rows flagged as
   insufficient-data or with a null value are skipped; the latest data-rich look
   wins.

If **none** is available, that comparison is reported
`SKIPPED: no baseline — run abk run first, or pass --baseline ...`. `abk plan`
never guesses a baseline it does not have. A `--from-history` render that fails
skips only *its* comparison, with the failure named on the line. A server that
withholds error text (`abk serve`) still names the two limits a plan meets — "needs
more memory than the warehouse allows this server", "takes longer than the
warehouse allows this server" — so a refused read is never shown as "no data".

The **target MDE** defaults to the comparison's `min_effect` (from the experiment
YAML) and is overridable with `--mde`.

## Audiences — who the change reaches

A history read without an audience measures **everyone the metric sees**: the
wrong people's level and spread, and traffic counted over people the change may
never touch. An **audience** says who the test is about, and the plan then
measures exactly them.

An audience is one file in the project's `audiences/` folder (`paths.audiences`
in `abkit_project.yml` moves it). Its SQL returns who qualified (`unit_id`) and
when they first did (`entry_ts`) inside the window it is given:

```yaml
# audiences/paywall_android.yml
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

- Several rows per unit are fine; the earliest `entry_ts` counts.
- The built-ins it may use are `data_database`, `ab_start_ts` / `ab_end_ts`
  (the half-open window), `ab_start_date` / `ab_end_date` (its first and last
  calendar day) and `ab_dialect`. The SQL can live in a `query_file:` instead.
- An experiment names its audience with `audience: paywall_android`. It is
  planning-only: it changes no result, no hash and no table.

**Plan on it** with `--from-history` (an audience is a history read):

```bash
abk plan --select paywall_copy --from-history 28d --audience paywall_android
abk plan --select paywall_copy --from-history 28d --audience all --traffic-share 0.3
```

What changes when an audience is used:

- **The cohort is the audience.** The audience is joined where a running
  experiment's assignment is joined, so each metric counts from each person's
  first entry — the experiment's own rule. `added_filters` still cannot be
  applied before launch, and the line says so.
- **Traffic is the audience's day-by-day inflow**, not distinct units divided by
  days: people who come back do not count twice, and the stock of regulars that
  enters on day one is not mistaken for a daily rate. Each metric counts only
  the entrants it has data for (a revenue metric sees buyers), because the
  sample it needs is counted the same way. The run time is read off that
  curve.
- **A CUPED comparison is sized on its covariate correlation**, read over the
  pre-period before the window (the run's own covariate rule) — a population
  read cannot, and sizes it on raw variance.
- **The warehouse returns aggregates only** (counts, sums, variances per metric,
  and the cumulative inflow per day) — never a row per unit.
- **An unknown audience is refused**, never replaced by the population.

`--audience all` forces the population read even when the experiment declares an
audience. `--traffic-share` (0–1] is the part of the traffic the change will
actually reach — of an audience's inflow, of everyone's with `all`, of a
forecast or of `--arrival-rate`. `abk audience list` lists the library with the
experiments that name each audience, and `abk audience check <name> [--days 28]`
prints its day-by-day inflow, so an analyst can see an audience is sane before
anybody plans on it.

## When history is not the answer: a forecast and another period

A plan stands on three things, and each can come from its own place:

| Part | The question | Where it comes from |
|---|---|---|
| **Whose numbers** (the metric's level and spread) | What are these people like? | An audience (or everyone), read from **a period**: the days before the start, or `--history-until DAY` — the N days before another day, e.g. a past campaign like this one |
| **How many units will come** | How many, over what time? | **As in history** (the inflow those people had), or a **forecast**: `--arrival-rate N` per day, or `--forecast-total N --forecast-days K` for N people over K days, with an optional `--forecast-note` |
| **How many of them see the change** | What share reaches it? | `--traffic-share` |

"People" here is the experiment's unit: a test randomized by `club_id` counts
clubs, and the web words every question that way ("How many clubs will enter
the test?").

This is how to plan a test whose people do not exist yet, or are too few today:
a campaign that buys new users, a launch in a new market, a mailing, a season.
Plan on the numbers of people who behave like them (often the previous
campaign's), and state how many will come:

```bash
abk plan --select onboarding_v2 --from-history 28d --audience paid_installs \
  --history-until 2026-09-30 \
  --forecast-total 20000 --forecast-days 5 --forecast-note "paid campaign, PL" \
  --traffic-share 0.6
```

- **A total answers "enough people?"** — the plan prints how many must come for
  the smallest change worth catching and how many more are needed when the
  forecast falls short (`people_needed` / `people_short` in the JSON). The
  people stop coming after the forecast's last day, so a test that needs more
  never finishes: the run time is `inf`, not a long number.
- **A forecast counts people who come, so it is scaled like history**: by the
  share who see the change, and — with an audience — by the part of the
  audience that has rows for the metric (the units required-N counts).
- **A metric measured some days after entry** (day-7 retention, say) is not
  final until those days have passed. Declare them on the metric —
  `maturity_days: 7` — and every run time the plan gives (the headline, the
  page's curve, "fits the horizon") adds them: the last person needed must
  also be measured. Without the declaration the plan cannot know, and says so
  beside a total forecast.
- **The forecast is saved with the experiment.** A draft writes it as
  `forecast:` in the YAML — with the `share` who see the change — and
  `abk plan --from-history` reuses it as the traffic until the test starts, so
  the plan stays what was agreed.

### After launch: did the people come?

An experiment with a saved `forecast:` is checked against it once a run has
written its looks (`_ab_cohort_looks`): every `abk run` prints a `traffic:` line,
the web shows a check on the experiment's **Checks** tab, and agents call
`get_traffic_check`.

```
traffic: By day 2: 2,800 came of the 4,000 forecast (70%). At this pace the
10,000 people forecast arrive in about 7.1 days instead of 5.
```

"Came" is every version's people at each look (the people who saw the change);
"expected" is the forecast times its share, accrued evenly over its days (a
steady forecast keeps accruing). Within ±10% is **as planned**; below it the
line says what the shortfall means — a slower pace, or a forecast window that
ended with people missing — so you can re-plan with the people who really came.

`--history-until` needs `--from-history` and a day that is not in the future.
`--forecast-total`/`--arrival-rate` are one traffic figure each; giving both is
refused.

## Usage

```bash
# Size every comparison of one experiment from persisted baselines
abk plan --select checkout_flow_v3

# A greenfield experiment with no data yet — supply the baseline by hand
abk plan --select signup_test \
  --baseline signup_cr:prop=0.2,n=300 \
  --baseline arpu:mean=62.86,std=42,n=300

# Size a single comparison at a custom target effect and power
abk plan --select checkout_flow_v3 --metric arpu --mde 0.03 --power 0.9
```

### Flags

| Flag | Meaning |
|---|---|
| `--select <exp>` / `-s` | Experiment selector: a name, path glob, `tag:<tag>`, or `*`. Repeatable; defaults to all. |
| `--metric <m>` | Plan only this one comparison (default: every declared comparison). |
| `--mde <x>` | Target minimum detectable effect, in the comparison's effect units. For a `relative` test that is a fraction (e.g. `0.05` = 5%); for an `absolute` test it is a raw delta. Default: the comparison's `min_effect`. |
| `--power <p>` | Target power in (0, 1). Default: the project statistics default (`0.8`). |
| `--alpha <a>` | Experiment-level significance *before* correction, in (0, 1). The two-tier scheme still divides it. Default: the experiment/project alpha. |
| `--baseline <spec>` | Baseline moments for a metric with no persisted data. Repeatable. |
| `--from-history <N d>` | Derive baselines from the N whole days before the start (population-wide; loses to `--baseline`, wins over persisted rows). |
| `--audience <name>` | Plan on an audience from `audiences/` (needs `--from-history`); `all` forces the population read. Default: the experiment's `audience:`. |
| `--traffic-share <x>` | The part of the traffic the change reaches, in (0, 1]: of the audience's inflow, the population's, a forecast or `--arrival-rate`. |
| `--history-until <day>` | Read the history from the N days BEFORE this day instead of before the start (needs `--from-history`; not a future day) — e.g. a past campaign. |
| `--forecast-total <n>` / `--forecast-days <k>` / `--forecast-note <text>` | A forecast of N people over K days instead of the history's inflow; the plan answers whether they are enough. The note says why (a campaign, a market). |
| `--arrival-rate <n>` | Total units/day across all arms, for the runtime and ASN estimates (default: derived from the cohort source). |
| `--profile <name>` | Profile name (default: `profiles.yml` `default_profile`). |
| `--json` | Print the plan as one JSON document on stdout instead of the tree (see below). |

### The `--baseline` grammar

A `--baseline` spec is `<metric>:<field>=<value>[,<field>=<value>...]`:

- **sample metric** — `<metric>:mean=..,std=..,n=..` (mean and a positive std are
  required; `n` must be positive).
- **fraction metric** — `<metric>:prop=..,n=..` (`prop` must be in `(0, 1)`).
- **optional** — `n_other=..` sets the treatment-arm size; it defaults to `n`.

```bash
abk plan -s arpu_experiment --baseline arpu:mean=12.5,std=8,n=5000
abk plan -s signup_test     --baseline signup_cr:prop=0.1,n=10000,n_other=10000
```

A malformed `--baseline` (missing `n`, a non-numeric value, an unknown field, a
proportion outside `(0, 1)`) is a hard error and exits non-zero, naming the
problem.

## What it refuses to size — and why

`abk plan` sizes **only the closed-form power families** it has a versioned formula
for: continuous metrics (`t-test`, and `cuped-t-test`) via the standardized-effect
solve, and proportions (`z-test`) via Cohen's h. Anything else is reported
`SKIPPED: <reason>` — this is a **by-design refusal, not an error, and the exit
stays 0**. `abk plan` will not invent math it cannot stand behind.

The refusals dispatch on each method's declarative capability (never on a method
name), so:

- **ratio metrics** (e.g. `ratio-delta`) — no closed-form power formula → SKIPPED.
- **bootstrap / resampling methods** (all `*-bootstrap` variants) — no closed-form
  power → SKIPPED. To measure their power empirically, use
  `abk validate --inject-effect` instead (see [Validating with A/A](validate.md)).
  A **draft** may ask for an approximation instead (`plan_draft(...,
  approximate=True)`, which the web's Plan page does): a resampling line is then
  sized as the project's default method for its metric type (`t-test`, with its
  `test_type`), which compares the same averages and agrees closely on groups
  this large. The reply marks the line with `sized_as` and a note; the YAML keeps
  the resampling method. A rank method (`mann-whitney`) stays refused — its effect
  is in different units.
- **paired designs** (`paired-*`) → SKIPPED.

### CUPED is sized on its own covariate correlation

`cuped-t-test` is sized on the **deflated** variance whenever the baseline row carries
a covariate correlation: since `0.4.0` every `_ab_results` row persists `corr_coef_1/2`,
and `0.6.x` uses it, so required-N is `(1 − ρ²)×` the raw-variance number instead of the
old upper bound. The plan line always names the variance it used:

```
⚠ sized on CUPED-deflated variance (ρ = 0.62) — required-N is 0.616× the raw-variance bound
```

Three cases fall back to the raw variance, each with its own note, because a
required-N whose basis you cannot see is the number you would plan a launch around:

| Note | When | What it means |
|---|---|---|
| `no covariate correlation on the baseline row (rows written before 0.4.0 carry none)` | the row predates `0.4.0`, so no ρ was stored | required-N is a **conservative upper bound**; re-run the experiment (or pass `corr=`) to size on the real ρ |
| `the baseline's covariate correlation is ρ = 0 …` | ρ really is zero | a **measurement**, not a missing value: this covariate reduces no variance, so the raw number *is* the answer |
| `ρ = 1 leaves no usable residual variance …` | `1 − ρ² < 1e-12` | the covariate reproduces the metric (a leak, or a synthetic fixture). Deflating would size the experiment to nothing off rounding noise, so the raw bound stands — **check what your covariate is** |
| `the --baseline override carries no 'corr'` | you typed a baseline without `corr=` | add `corr=<ρ>` to size on CUPED; until then the number is an upper bound |

A ρ that clears the degeneracy floor can still imply a **>100× drop** in required-N
(`1 − ρ² < 0.01`). That is the measurement, so it is used — and the line adds *"check
that the covariate is not derived from the metric"*, because a covariate built from the
outcome is the usual explanation.

You can also supply ρ by hand for an experiment that has never run:
`--baseline arpu:mean=12.5,std=8,n=5000,corr=0.6`. It is accepted only on a comparison
whose method actually applies a covariate — deflating a plain `t-test` would promise a
reduction the analysis will never perform.

## Reading the output

Output is the same tree style as the rest of the CLI. Here is a full example:

```
┌─ signup_test: plan · α raw=0.05 → per-comparison 0.05 · power 0.80
│   signup_cr [main · z-test · relative] — baseline prop=0.2 · n=300/300 trials (persisted @ …)
│     target MDE 5.00% → required 25,580/arm ✗ underpowered · power@MDE 0.06 · achievable MDE 49.26%
│   arpu [secondary · cuped-t-test · relative] — baseline mean=62.86 std=42 · n=300/300 (persisted @ …)
│     target MDE 5.00% → required 1,727/arm ✗ underpowered · power@MDE 0.21 · achievable MDE 12.01%
│     ⚠ sized on CUPED-deflated variance (ρ = 0.62) — required-N is 0.616× the raw-variance bound
└─ looks: 14 planned · cadence 1d · horizon 2024-07-15 · ~28 _ab_results rows/full-refresh
```

Things worth reading closely:

- The **header** echoes the raw alpha and the two-tier resolve (`main .. /
  secondary ..` when they differ, else `per-comparison ..`) and the target power.
- Each comparison line is tagged `[role · method · test_type]`, where role is
  `main`, `secondary`, or `guardrail`.
- An **unachievable target** — for example a relative MDE off a proportion near 1,
  or off a zero mean — reports required-N as `∞ (underpowered)` rather than
  crashing the plan.
- The **footer** is the timing/cost companion: the projected look count, the
  cadence, the horizon date, and the cost shape (`~N _ab_results rows/full-refresh`).
  These come from the **same** grid enumeration the pipeline and validator use, so
  the numbers match what a real run will produce.

### Multi-arm experiments

Every declared **control-vs-treatment** contrast is sized, each at its own
allocation ratio from `expected_split`:

```
signup_cr [main · z-test · relative] — baseline prop=0.1 · n=150,000/75,000 (…)
  target MDE 5.00% → required 115,503/arm ✓ powered · power@MDE 0.98 · achievable MDE 3.57%
  control vs t2 (ratio 0.167) — required 269,506/arm ✗ underpowered
  the binding contrast is control vs t2 (269,506/arm) — the timing below is the
  headline contrast's
```

Contrasts sharing an allocation ratio — every contrast, under an even split —
collapse to one line instead of repeating the same numbers:

```
  all 3 declared vs-control contrasts share this allocation ratio, so they size the same
```

Three things are worth knowing about that output:

- **Only the required N is per contrast.** The achievable MDE and the achieved
  power are *retrospective* bounds solved from the observed ratio in the baseline
  you passed, so they are the same for every contrast; printing them per pair
  would be the headline pair's number wearing another pair's name.
- **Each contrast carries its own ✓/✗ powered flag**, and when the binding
  contrast is not the headline the plan names it — the runtime line below
  describes the headline contrast only.
- **Treatment-vs-treatment pairs are NOT sized.** Under the default
  `contrasts: all_pairs` they are in the family and share the alpha, but sizing
  needs the baseline arm's moments and a pre-launch plan has them for the control
  only. The plan says so in a warning; `contrasts: vs_control` drops those pairs
  (and the warning with them).

The calibrated pair is deliberately not `contrast_pairs()[0]`: with a control
declared late in `variants` that entry is a treatment-vs-treatment pair, which
carries no baseline moments.

### The peeking warning

If the projected look count exceeds the project's `warn_looks` without
`sequential.enabled`, the plan warns that peeking inflates the false-positive rate
— and points you at enabling sequential analysis or coarsening the cadence. See
[Sequential analysis](sequential.md) for the always-valid CI that closes this gap.

## Estimating calendar time

The footer's look-count and cost-shape line is one part of the pre-launch timing
companion; **runtime** and **ASN** complete it. Given a **unit-arrival rate**, each
sizable comparison also reports how long the experiment will take:

- **runtime** — `days-to-required-N = required_n / arrival_rate`, plus the planned
  horizon length. The arrival rate is derived **read-only** from the cohort source
  (distinct units per observed day over the whole-cohort window, split to the control
  arm): the persisted `_ab_exposures` copy when `assignment.cohort_copy.enabled:
  true`, otherwise — the default — a fresh snapshot of the live assignment source,
  re-executed at invocation time. Or supply it directly with
  `--arrival-rate <units/day>` (total across arms) for a greenfield experiment with
  no exposures yet.
- **ASN** — for a `sequential.enabled`, sequential-eligible comparison, the always-valid
  design's **average sample number**: the expected control-arm N at which the confidence
  sequence first excludes zero, under the true target effect (H1) and the null (H0). It
  is a deterministic (fixed-seed) Monte-Carlo estimate crossing the *exact* shipped CS
  boundary, capped at the planned horizon.

> **Cost note.** In the default no-copy mode, deriving the arrival rate re-executes
> and re-validates your assignment SQL live, once per `abk plan` invocation — the
> same documented cost/freshness tradeoff every read-only command pays. If your
> assignment source is expensive to join, either pass `--arrival-rate` explicitly or
> opt into `assignment.cohort_copy` so the rate reads the persisted table instead.

Without an arrival rate — neither derivable from the cohort source nor passed via
`--arrival-rate` — both runtime and ASN are **SKIPPED with a reason** (a backfilled
cohort spanning ~one instant is underivable), never invented. A fixed-horizon or
resampling design reports `sequential ASN: n/a`.

> **ASN is not a smaller sample requirement.** The reported ASN is the expected
> *stopping* N, stated **against the horizon**: under a true effect the sequence usually
> stops well before the horizon (ASN ≪ horizon-N when well-powered); under the null it
> runs essentially to the horizon. The always-valid design's *sample requirement* (the N
> to reach a given power) is actually **larger** than the fixed required-N, because the
> mixture CI is deliberately wider — that width is the price of unlimited peeking.

## As JSON, and as a library

`abk plan --json` prints ONE document: `{project_root, plans, failed, warnings,
refused}`. Each entry of `plans` is what the library's
`abkit.planning.plan_experiment(...)` returns (`ExperimentPlan.to_dict()`), the
same shape the MCP plan tools return. Per comparison it carries:

| Field | Meaning |
|---|---|
| `sizing.required_n` / `required_n_control` | Control-arm units the target needs (`required_n_control` is the binding contrast's, the max over every declared vs-control pair). |
| `required_n_total` | Every arm together, at the declared split. |
| `runtime.days_to_required_n` | `required_n / rate`. |
| `fits_horizon` | Whether the arrival rate collects the binding required-N before the horizon — the question a PLAN asks. `null` without a rate or a target. |
| `powered_at_baseline_n` | The tree's ✓/✗: whether the sample the baseline was measured on already reaches required-N — the question for a RUNNING experiment. |

An unreachable target is the string `"inf"` (JSON has no infinity; `null`
already means "not computed"). `start`/`horizon` are UTC instants (`Z`), the window being `[start, horizon)`.
A refusal of the request (an unknown `--metric`, a grid over `max_looks`) still
prints one document, with `refused` set, and exits 2.

The library has two more entries the CLI does not expose:

- `plan_draft(draft, …)` plans an experiment that **does not exist yet** from a
  `DraftExperiment` — metrics, arms and split, timezone, intended start,
  duration, and EITHER `traffic_per_day` OR `from_history: true`. It is
  validated as `abk run --steps validate` would validate it (minus the SQL
  render), and it returns the experiment YAML with the assignment query left as
  a marked placeholder that every load refuses until someone writes it. With
  `from_history`, traffic is the DISTINCT units in the main metric's population
  over a window equal to the planned duration, divided by that duration — an
  upper bound on exposure. A draft may name an `audience` (it implies
  `from_history`; traffic is then that audience's measured inflow), a
  `forecast` (`{per_day}` or `{total, days}`, plus a `note`) when history is
  not the traffic, a `history_until` day to read the numbers from another
  period, and a `traffic_share`, the part of the traffic the change reaches.
  The forecast is written into the draft's YAML as `forecast:`. A draft also
  takes `guardrail_correction` and `secondary_correction` (`none` keeps the
  correction on the main and safety metrics only), and each comparison its own
  role, method, `min_effect` and `desired_direction`.
- `method_choices(project)` lists, per metric type, the methods a plan can size:
  `exact` (a power formula), `approx` (sized as the type's default) or `none`
  (refused) — the web's method menu.
- `plan_metric_candidates(draft, metrics, …)` ranks metrics by the relative
  effect the planned duration could detect, to help choose the primary metric.
  A CUPED metric is ranked on the correlation its pre-period shows in history;
  ratio and resampling methods are listed as not rankable; guardrails are chosen
  for harm, not sensitivity, so the ranking says nothing about them.

A method a draft does not name comes from `statistics.method_defaults` (see
[Configuration](configuration.md)).

## Exit codes

- A **by-design refusal** — a ratio/bootstrap/paired method, or a comparison with
  no baseline — is `SKIPPED` and the command **exits 0**. These are informational,
  not failures.
- A **genuine harness failure** exits **non-zero**: an out-of-range
  `--alpha`/`--power`/`--mde`, a `--metric` that matches no declared comparison, a
  malformed `--baseline`, a cadence grid that exceeds `max_looks`, or a warehouse
  read error. An **empty selection** is *not* a failure — it prints `Nothing
  selected.` and exits 0.

## See also

- [Validating with A/A](validate.md) — the post-launch FPR/power audit, and
  `--inject-effect` for measuring bootstrap/paired power the planner refuses to size.
- [Configuration](configuration.md) — `min_effect`, `expected_split`, the two-tier
  correction, and the `sequential` and `limits` blocks the plan reads.
- [Sequential analysis](sequential.md) — enabling always-valid CIs when the plan
  warns about peeking.
- [Quickstart](../getting-started/quickstart.md) — running the pipeline once so the
  planner has a persisted baseline to size from.
