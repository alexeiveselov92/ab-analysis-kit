---
paths:
  - "abkit/planning/**"
  - "abkit/config/audience_config.py"
  - "abkit/loaders/audience_source.py"
  - "abkit/loaders/exposure_source.py"
  - "abkit/cli/commands/audience.py"
  - "abkit/cli/commands/plan.py"
  - "web/src/platform/views/plan.ts"
  - "web/src/platform/views/audiences.ts"
  - "tests/planning/**"
  - "tests/_helpers/sqlite_warehouse.py"
---

# abkit architecture — audiences for planning

> Who a change reaches, read before launch (the `0.13.0` interstitial). Part of the contributor rules, split out of [architecture.md](../architecture.md) (the always-loaded core) and loaded only when a session touches a matching path. Same rule as the core: this file must never claim unbuilt code exists. Contract: [cli-and-dx.md](../../../docs/specs/cli-and-dx.md) "Audiences for planning", [declarative-config.md §3a](../../../docs/specs/declarative-config.md).

### Facts an assistant must know

- **An audience is joined through the cohort switch, never beside it.**
  `build_audience_backend` (`loaders/exposure_source.py`) wraps the rendered
  audience as a direct-mode cohort source — `unit_id` cast to text per dialect
  (the macro casts the fact-side unit the same way), one `'_abk_population'`
  arm, `entry_ts` as `exposure_ts`, `has_stratum=False` — so the packaged
  macro's INNER JOIN + `event_time >= exposure_ts` measures every metric from
  each person's first entry. A planning read that hand-joins an audience is
  the m8 failure (a knob reaching none of its call sites) in a new place.
  Mutation-probed: a constant `exposure_ts` turns the baseline test red.
- **`AudienceBaselines` is a drop-in for `_HistoryBaselines`** — `moments`,
  `units`, `failures`, `label`, `notes_for` — plus `inflow` and
  `arrival_curve(control_share, share)`. The planner tests for the curve with
  `hasattr`, so a population read keeps the old rate path untouched (the plan
  golden pins it byte for byte).
- **Aggregates only** (`loaders/audience_source.py`): `COUNT(*)` beside
  `COUNT(DISTINCT unit)` is the one-row-per-unit guard (a metric SQL that
  returns several rows per unit is refused, not silently averaged); a fraction
  reads `SUM(count)`/`SUM(nobs)`; a CUPED covariate is a LEFT JOIN of the
  pre-period render with `COALESCE(…, 0)` (absent units → 0, the run's rule),
  and the correlation is `(E[vc] − E[v]E[c]) / √(var_v·var_c)` clamped to
  [−1, 1]. The covariate window is `preperiod_window(lookback, window)` — the
  whole-day lookback BEFORE the history window, not before the start.
- **`ArrivalCurve.tail_rate` excludes day one.** Day one enrols the stock of
  regulars; averaging it in made a curve that had STOPPED growing (5, 5)
  project 2.4 days to more people. The tail is the mean new units over the last
  `min(7, days − 1)` days; `mean_rate` is only for the ASN axis.
- **The inflow is scaled to each metric's coverage** (`AudienceBaselines.coverage`
  → `plan_comparison`): the curve counts every entrant, required-N counts the
  units the metric has rows for (the macro's INNER JOIN drops the rest), so a
  revenue metric over buyers would otherwise get a run time too short by
  1/coverage. The review found it; the fixture's `GHOSTS` (entrants with no
  metric rows) is what makes it observable — with full coverage the scaling
  is a no-op and every test passes without it.
- **A failing audience read is a refusal naming the audience**, never an
  internal error: the inflow read runs outside `moments()`'s per-metric catch,
  so `plan_experiment` wraps it (`PlanningError`, redacted unless the door
  exposes errors). The name `all` is reserved for the population.
- **A share scales ANY stated traffic** (forecast follow-up): an audience's
  curve, a `TrafficForecast`, or `arrival_rate`. It is refused only where it
  would change nothing — `plan_experiment` with no audience and no stated
  traffic ("planned on neither"). A draft whose traffic is the POPULATION
  history applies the share itself and passes `traffic_share=None` on
  (`share_applied`), or the planner would refuse its own caller; with a
  forecast or a typed rate it passes the share through.
- **The plan's three parts come from three places**: whose numbers (the
  audience over `[until − N, until)` — `history_until` moves the window end via
  a `_WindowEnd` grid anchor, so the reader's window code is untouched), how
  many people come (the curve, or a `TrafficForecast` — `per_day` reuses
  `resolve_arrival_rate`, `total`+`days` is `ArrivalCurve.batch`, a curve that
  STOPS, so a short supply is `inf`, never a long number) and the share.
  `ArrivalCurve.per_person` (control units per person who comes, multiplied
  through `scaled`) turns required-N into `people_needed`; `supply` is the
  batch's people, unscaled. `tradeoff_curve` adds `people_needed` per stop.
- **Coverage scales every traffic when an audience is named**, the forecast
  and a typed rate included (both count people who come; required-N counts
  those with metric rows). So `plan_experiment` ALWAYS reads the audience's
  inflow (inside the redacting refusal wrapper) — `coverage()` needs its
  total. Mutation-probed: removing the rate/forecast scaling turns the steady
  forecast test red.
- **`plan_metric_candidates` reads the draft's `history_until` too** — the
  review found the ranking read the days before the START while the plan beside
  it read the other period, with nothing saying so.
- **`forecast:` on an experiment is a pre-launch default**, like `audience:`
  metadata (no hash, no catalog column). It is consulted only when the plan
  reads history (`from_history`) and no `arrival_rate`/forecast option was
  given, so a running experiment's measured cohort never loses to it.
- **`maturity_days` (a metric field) is added in TWO places that must agree**:
  `build_runtime` (the headline `days_to_required_n`) and `plan._days_for`
  (every curve point and `fits_horizon`). An `inf` stays `inf`. The ASN's days
  are NOT shifted (its looks see immature values — the pipeline's problem, not
  the plan's); a note says so. Mutation-probed on both sites.
- **The traffic check is descriptive and reads only persisted looks**:
  `forecast_check.check_forecast` over `_ab_cohort_looks` (every arm summed per
  look — the people who SAW the change), against the forecast × its `share`.
  So a draft SAVES its `traffic_share` inside `forecast:` (`_saved_forecast`),
  and a later plan of the experiment uses that share unless `--traffic-share`
  is given (mutation-probed). `abk run` prints it after the readout and never
  fails on it; reads guard with `cohort_looks_table_exists()` (reading must
  never create schema).
- **`audience:` on an experiment is metadata**: no `method_config_id`, no m9
  state identity, no catalog column (the `owner` precedent). It is consulted
  only by a history read; level 2 refuses an unknown name (it loads the library
  from `project_root` when the caller passes none).
- **The library is lenient, the reference is strict**: `load_audiences` reports
  a broken file and drops both files of a duplicated name (keeping either makes
  a plan depend on discovery order); an unknown name in a plan is refused,
  never replaced by the population.
- **Tests run on a real SQL engine**: `tests/_helpers/sqlite_warehouse.py`
  (ATTACHed schemas, `toString`/`varPop` registered) runs the generated SQL,
  and `test_audience_plan.py` checks it against an independent Python oracle
  over the same rows. The in-memory fake cannot execute SQL, so it could not
  have caught a wrong join or a wrong window.
- **The web sends `share` whenever it is below 100%**, beside an audience, a
  forecast (`total`+`over` or `traffic`, with `note`) or neither; `until` only
  under "Another period". Its default `until` is the UTC date, which is right
  for the form's draft (timezone UTC); an experiment's own zone is checked by
  `_history_anchor` (the window must have CLOSED at local midnight there). The
  audience list is a convenience (a failed `/audiences` read empties it, Plan
  still plans on everyone). The Audiences
  view sits under Metrics (a toggle, `#/audiences`), so the nav marks Metrics.
- **The POPULATION read is an aggregate too** (since `0.14.6`): `_HistoryBaselines`
  wraps `RecomputeBackend.render_population` in `audience_source.moments_sql`, so
  one row comes back per metric; `load_population_window` (per-unit rows into the
  process) is no longer the plan's read. A CUPED comparison now gets its
  correlation from the population pre-period (`render_population_preperiod`) —
  before, a population baseline carried none and was sized on RAW variance.
- **A read the warehouse refuses steps down through `plan.HISTORY_SAMPLES`**
  (every unit, 100‰, 10‰): `ab_unit_sample` makes the macro add
  `<hash>(unit) % 1000 < N` to every `exposed_units()` of the POPULATION render
  only (never a cohort render — `build_builtins` forces 0 there), so the joined
  subqueries keep the same units. `units` and `n` are scaled by `1000/N`, the
  sample rides `history.samples` into the line's note. A data refusal
  (`AudienceReadError`: no rows, duplicate rows) is not retried. The fakes answer
  the wrapper through `fake_db.serve_moments` — a fake that served per-unit SQL by
  pattern cannot execute it.
- **`plan.public_read_failure` is the one wording of a failed history read** (the
  population and the audience reader both): under `expose_errors=False` a memory
  or time limit is named in fixed words, anything else is its type. The web keys
  "Too heavy to read" / "Could not read the history" / "No recent traffic found"
  on those words; in prod the first build called a 4 GB memory refusal "no data".
