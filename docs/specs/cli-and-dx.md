# CLI & developer experience

> The goal is detectkit-grade DX: a dbt-like CLI, AI-native onboarding
> (the agent guides `abk mcp` serves), single-source developer docs, a chart-first local cockpit
> (the **priority** interface), and orchestration via **Prefect**. The CLI is the
> unit of automation; the cockpit is the unit of exploration.

## 1. CLI commands (`abk`)

> Naming: pip package `ab-analysis-kit`; Python import package `abkit`; **terminal
> command `abk`** (short, like detectkit's `dtk`); assistant skills `abk-*`.

Ported from detectkit's lazy-import Click group (shared flag vocabulary:
`--select/--exclude`, `--from/--to`, `--profile`, `--report`, `--force`).

| Command | Purpose |
|---|---|
| `abk init <name> [--db-type clickhouse\|postgres\|mysql]` | Scaffold `abkit_project.yml`, `profiles.yml` (env-var secrets), `experiments/`, `metrics/`, `sql/`, a **runnable example** + a **Prefect flow/deployment** example, README |
| `abk init-claude` | **Removed** (§5): a hidden name that prints where to go — `abk mcp`, which serves the agent guides to any MCP client — and exits 2, writing nothing |
| `abk run --select <exp> [--metric <m>] [--steps validate,plan,load,state,compute] [--from/--to] [--full-refresh] [--resync-cohort] [--profile] [--report]` | The pipeline: validate → plan → load → SRM → maintain unit-state → compute → persist → optional HTML readout. *(`--metric`, M11 DASH-4a: recompute only that metric's comparison(s) — the metric axis `explore`/`validate`/`plan`/`verify-incremental` already have. The alphas are unaffected (`effective_alphas` reads the config, not the run); the cohort load, the SRM gate and copy-mode `--resync-cohort`'s day-state rebuild stay experiment-level; a scoped `--full-refresh` TRUNCATES the withheld metrics' day state from the first touched day through the end of the series (a stale-but-contiguous day is invisible to the M9 gap check); both day-state effects follow the `state` step and are decided per experiment; `--steps validate` + `--metric` is rejected.)* *(`--resync-cohort`, M8: copy mode only — delete + rebuild the persisted `_ab_exposures` copy through the incremental engine, recovering rows the watermark cannot heal; a documented no-op in the direct/no-copy default. Distinct from `--full-refresh`, which keeps its results-window semantics.)* Streams `VALIDATE → PLAN → LOAD → SRM → STATE → COMPUTE → RESULT` (`STATE` wired write-only in M9 WP3; `--steps state` is a supported standalone token per m9-implementation-plan.md §8 Q4). *(The readout surface is `--report` — tri-state: bare → `reports/<exp>.html`, a directory → `<dir>/<exp>.html`, a `.html` path → that file; emitted best-effort per experiment after its pipeline, even with zero pending cutoffs. A former `readout` `--steps` token was never wired and is superseded by `--report` — m3-implementation-plan.md D8.)* |
| `abk explore --select <exp> [--metric <m>] [--no-serve] [--no-open]` | **PRIORITY:** the localhost cockpit — live `method_params` tuning + the stabilization chart + always-visible A/A calibration + write-back |
| `abk dashboard [--select <sel>]... [--exclude <sel>]... [--window 24h\|7d\|30d\|90d\|all] [--no-open] [--profile NAME]` | (M11) The **project-level** cockpit: one row per selected experiment (verdict, effect + CI, p/α, elapsed, sparkline), lazily filled per row, with Run (whole experiment or one metric) / Unlock / Clean / Explore / Open-report buttons that spawn real `abk` subprocesses and stream their logs, **plus (UI-1) CRUD editing of the experiment YAML** — Edit / Save / Delete per row, New experiment + Reload configs in the header. **A launcher, never a worker** — no route computes a statistic or takes the pipeline lock, so every verdict is `readout.evaluate()`'s over the FULL cumulative series (`--window`/the page's selector bound only the sparkline's x-range); a config write is the operator's own declaration, not a result (§below). Unlike `abk explore` it serves the WHOLE selection, serves a never-run project (its rows are the "press Run" state) and runs no startup orphan scan. Design contract + as-built: [m11-implementation-plan.md](m11-implementation-plan.md) and the editor sub-section below; user docs: `docs/guides/dashboard.md`. |
| `abk ui …` | (UI-2) An **alias** for `abk dashboard`, registered as `cli.add_command(dashboard, name="ui")` — the same callback object, so options and help can never drift. `dashboard` stays the canonical name (`dashboard`/`explore` say WHICH surface you want where `ui` does not); the alias exists because the donor tool calls its project-level cockpit `dtk ui` (and its per-metric sibling `dtk tune`, which abkit ships as `abk explore`). |
| `abk validate --select <exp> [--method <m>] [--metric <m>] [--iterations N] [--family-sweep] [--inject-effect <pct>] [--scoring fpr\|power\|mde] [--report] [--force]` | The A/A false-positive + power matrix (incl. honest peeking FPR) → `_ab_aa_runs` + recommendation. Streams `LOAD → RESAMPLE → SCORE → PERSIST` — a **distinct** stage vocabulary from `abk run`'s config-lint `VALIDATE` step (`--steps validate`): the two never share copy (the word "validate" is deliberately not reused between the config gate and the A/A matrix). Its own out-of-band lock (`process_type='validate'`, D5), cleared by `abk unlock`; exits non-zero on any cell/harness failure; `--report` is best-effort. `--method` (not `--select`) is the method-grid axis (§below). |
| `abk plan --select <exp> [--metric <m>] [--mde <pct>] [--power 0.8] [--alpha 0.05] [--baseline <metric>:mean=..,std=..,n=..]` | Pre-launch power / sample-size planner (no detectkit analog). **Read-only** (no lock, no `_ab_*` writes). Reports required-N / achievable-MDE / achieved-power at the effective two-tier alpha + the projected look count & cost shape + **runtime** (days-to-N from an arrival rate) and **ASN** (average sample number for a sequential design); refuses ratio/bootstrap methods it cannot size honestly. (Runtime/ASN shipped in M6 WP-A — see amendment below.) |
| `abk clean --select <exp> \| --orphaned-experiments [--execute] [--yes]` | Config-hash drift GC (prune `_ab_results` rows whose `method_config_id` the YAML no longer produces; purge removed experiments). Dry-run by default |
| `abk unlock --select <exp> [--profile]` | Clear stale run locks (verbatim from detectkit) |
| `abk test-report <exp> [--profile]` | Send a mock readout through configured channels (connectivity/format check) |
| `abk verify-incremental --select <exp>` | (v2) reconcile the incremental backend vs recompute to tolerance across the whole series; gates `compute.mode=incremental` |

### Selector & two-level naming (must-fix: disambiguate, don't overload)

`--select` resolves **experiments**; `--metric` selects a library metric;
`validate`'s method grid uses a distinct **`--method`** (not polysemous
`--select`). Every uniqueness/selection error **names the namespace** and offers the
fix ("experiment name X collides with experiments/Y.yml" vs "metric name X collides
with metrics/Z.yml — metric and experiment names share one namespace"). The
two-level selector semantics are documented in `cli.md` because detectkit users will
assume the one-level model.

### `abk plan` scope amendment (M5 WP6; m5-implementation-plan.md D10 — runtime/ASN shipped M6 WP-A)

The `abk plan` row's word **"runtime"** — days-to-N from a unit-arrival rate, and the
sequential design's expected/average sample number (ASN) — **shipped in M6 WP-A** (see
the runtime/ASN sub-section below). M5 shipped the **sizing** planner only: required-N /
achievable-MDE / achieved-power (at the effective two-tier
alpha), the projected look count, and the compute cost shape — all read-only. Baseline
per-arm moments come from the latest persisted `_ab_results` row for the control/first-
treatment pair (a `--baseline <metric>:mean=..,std=..,n=..` / `:prop=..,n=..` override
sizes a greenfield experiment; without either, that comparison is reported as
un-sizable, not guessed). The target MDE defaults to the comparison's `min_effect`. Only
the closed-form power families are sized: **ratio** metrics and **bootstrap/resampling**
methods have no versioned power formula and are refused (SKIPPED, never invented math);
CUPED is sized on the raw persisted variance as a flagged conservative upper bound —
its reason ("the covariate correlation is not persisted per row") expired in M9 WP1 and
the fix is PLAN-1 below. A by-design refusal exits zero; a genuine
harness failure (bad selection / `--baseline` / warehouse error) exits non-zero.

A transcript over the scaffolded example (after one `abk run` has persisted the moments):

```
$ abk plan --select example_signup_test --mde 0.05
  ┌─ example_signup_test: plan · α raw=0.05 → per-comparison 0.05 · power 0.80
  │   example_signup_cr [main · z-test · relative] — baseline prop=0.2 · n=300/300 trials (persisted @ …)
  │     target MDE 5.00% → required 25,580/arm ✗ underpowered · power@MDE 0.06 · achievable MDE 49.26%
  │   example_arpu [secondary · cuped-t-test · relative] — baseline mean=62.86 std=42 · n=300/300 (persisted @ …)
  │     target MDE 5.00% → required 2,804/arm ✗ underpowered · power@MDE 0.15 · achievable MDE 15.31%
  │     ⚠ sized on RAW variance — ρ = 1 leaves no usable residual variance (the covariate
  │       reproduces the metric), so a deflated required-N would be rounding noise
  └─ looks: 14 planned · cadence 1d · horizon 2024-07-15 · ~28 _ab_results rows/full-refresh
Done. 1 experiment(s) planned
```

The effective **per-comparison alpha** (two-tier resolved) heads the tree; each line
reports required-N (vs the current N → powered/underpowered), the achievable MDE at the
current size, and achieved power; a ratio/bootstrap comparison reads `SKIPPED: …` instead.

#### Runtime + ASN (M6 WP-A)

Given a **unit-arrival rate** — derived read-only from the cohort source via
`build_cohort_backend` (distinct units per observed day, whole-cohort window, split to
the control arm): the persisted `_ab_exposures` copy under
`assignment.cohort_copy.enabled`, otherwise (the M8 default) a fresh snapshot of the
live assignment SQL re-executed at invocation time — the documented no-copy
cost/freshness tradeoff; a not-yet-launched experiment is politely skipped — or
supplied with `--arrival-rate <units/day>` (total across arms) — each sizable
comparison also reports:

- **runtime** — `days-to-required-N = required_n / rate` plus the planned horizon length,
  a plain division; and
- **ASN** — for a `sequential.enabled`, sequential-eligible comparison, the always-valid
  design's **average sample number**: the expected control-arm N at which the confidence
  sequence first excludes zero, under the true target effect (H1) and the null (H0). It
  is a deterministic (fixed-seed) Monte-Carlo estimate over the canonical information-time
  Gaussian process of the per-look estimate, crossing the **exact shipped CS boundary**
  (`abkit.stats.sequential`), capped at the planned horizon.

Without an arrival rate BOTH are **SKIPPED with a reason** (a backfilled cohort whose
exposures span ~one instant is underivable) — never invented. A fixed-horizon or
resampling design reports `sequential ASN: n/a` with the reason.

> **Honest ASN framing (WP-A).** Keep two quantities distinct.
> **(1) The always-valid design's *sample requirement*** — the N needed to reach a given
> power — is **larger** than the fixed required-N, because the Robbins mixture CI is
> deliberately wider than a fixed CI (≈3.0·SE vs 1.96·SE at the anchor). So the CS never
> lets you *design* for fewer units than a fixed test at the same power; that width is the
> price of unlimited peeking.
> **(2) The reported ASN is a *different* thing** — the *expected stopping* N, capped at
> the planned horizon. Its guarantee is stated **strictly against the horizon**: under a
> true effect the sequence usually stops well before the horizon (ASN_H1 ≪ horizon-N when
> well-powered), while under the null it runs essentially to the horizon (ASN_H0 ≈
> horizon-N); ASN shrinks as the true effect grows, floored by the first look's N (a coarse
> cadence forfeits early-stop savings — itself a planning signal).
> ASN vs the fixed required-N is therefore **regime-dependent**: it *exceeds* required-N
> when the horizon comfortably clears the design's power need, but can dip *below* required-N
> in the underpowered / horizon-capped regime (early crossers pulling the capped mean down,
> non-crossers stopping at a horizon ≈ required-N). It is **never** a "sequential concludes
> in fewer samples than the fixed test" claim — the `abk plan` ASN line flags the
> below-required case as a horizon-capped expected-stop so the juxtaposition can't be
> misread. The shipped tests assert only the horizon-framed invariants (ASN_H1 ≪ horizon-N,
> ASN_H0 ≈ horizon-N, ASN monotone in effect), never an ASN-vs-required-N ordering.

```
  │   example_signup_cr [main · z-test · relative] — baseline prop=0.2 · n=10000/10000 trials
  │     target MDE 5.00% → required 1,568/arm ✓ powered · power@MDE 1.00 · achievable MDE 1.98%
  │     runtime ≈ 0.8d to required-N @ 2,000 units/day/arm (assignment source over 30.0 observed days) · horizon 14.0d
  │     sequential ASN ≈ 2,400/arm (≈ 1.2d) at target effect · P(win by horizon) 100% · null ASN ≈ 27,800/arm
```

#### `abk plan` sizing gaps — PLAN-1 (✅ built) / PLAN-2 (✅ built)

Two gaps the architecture already has the inputs for, scheduled as the `0.6.x`
interstitial in [ROADMAP.md](../../ROADMAP.md) (added 2026-07-29 at the maintainer's
request). Both are read-only, touch only `abkit/planning/` + `abkit/cli/commands/plan.py`,
and move **no** `_ab_results` number — so neither is an `ALGORITHM_VERSION` event. PLAN-1
does change a *planner output* (required-N gets smaller), which is a CHANGELOG-and-docs
change, not a silent one.

**PLAN-1 — size CUPED on the persisted covariate correlation.**

*Why it is a gap, not a design choice.* `_plan_comparison` flags every
`requires_covariate` method with "sized on RAW variance — CUPED (ρ not persisted) lowers
required-N further", and `planning/sizing.py`'s docstring gives the same reason. **M9 WP1
made that false**: `_ab_results` persists `corr_coef_1/2` (nullable) on every row, and
`abkit/stats/power.py` has shipped `cuped_adjusted_std(std, ρ)` +
`get_cuped_ttest_{sample_size,mde,power}` since M1 — `validate/scoring.py` already sizes
its achieved-MDE column through the first. So a tested solve and a persisted input sit
unused while every CUPED plan line over-states required-N by the deflation factor
`1/√(1−ρ²)`.

*As designed.*
1. `BaselineMoments` gains an optional `corr_coef: float | None`; `_moments_from_results`
   reads `corr_coef_1` off the SAME latest-usable row it already picks (first declared
   pair, `insufficient_data` skipped), and `--baseline <metric>:mean=..,std=..,n=..,corr=..`
   accepts it for the greenfield path (`parse_baseline_overrides` validates `|ρ| < 1`).
2. `size_comparison` dispatches on `(kind == SAMPLE and corr_coef is not None)` to the
   CUPED solves — **never re-deriving the deflation inline**, so the planner and
   `validate/scoring.py` keep sharing one formula.
3. **`asn_for`/`runtime_for` must consume the same deflated variance** (`_base_variance`),
   or a plan line becomes internally inconsistent: a deflated required-N beside an
   ASN computed on raw variance. This is the one non-obvious step.
4. Fallbacks stay honest and are each a test: a NULL `corr_coef` (a pre-M9 row, or a
   non-CUPED method) keeps the raw-variance bound **and** the note; a persisted `ρ` of 0
   is a legitimate "no reduction", not a missing value; the note's wording changes to
   name the ρ it used, and the stale parenthetical goes.
5. Docs: this section, [docs/guides/plan.md](../guides/plan.md), and the `sizing.py`
   docstring's expired rationale.

*DoD:* a CUPED comparison with a persisted ρ sizes strictly below its raw-variance
required-N and matches `get_cuped_ttest_sample_size` exactly; ρ=NULL reproduces today's
number byte-for-byte (the regression gate); the transcript in this spec and in the guide
is regenerated; no `_ab_results` write anywhere in the diff.

**As built.** All five steps shipped as designed, plus one gate the design did not
anticipate. `BaselineMoments` grew `corr_coef` **last** in the field order (every
existing positional construction had to keep its meaning) and two derived properties —
`usable_corr` (the ONE decision every consumer reads) and `sizing_std` (the shared
deflation, so the ASN's `_base_variance` cannot re-implement it). Step 3 is a test, not
a comment: `test_asn_consumes_the_deflated_variance`.

The unanticipated gate is **`MIN_RESIDUAL_VARIANCE_SHARE = 1e-12`**: the design's
implicit `|ρ| < 1` validity rule is not enough, because a covariate that *reproduces*
the metric persists a ρ a hair **below** 1 (float rounding), sails through that check,
and deflates the variance to noise. The project `abk init` scaffolds is exactly that
shape — its synthetic pre-period value is collinear with the experiment value — and the
first ungated implementation printed **`required 10/arm`** for the example experiment,
whose raw-variance requirement is five orders of magnitude larger. So a deflation is
refused once the residual variance share `1 − ρ²` falls below the threshold, on both
paths (persisted ⇒ a note; `--baseline corr=` ⇒ a parse-time error), and the
scaffolded example's own plan line is now the *degenerate* note rather than a fabricated
requirement. That also settles what the notes must say: the four cases (deflated /
no ρ persisted / ρ = 0 / no usable residual variance) are four different facts about
the operator's covariate and each gets its own sentence.

One scope refusal: `corr=` is rejected on a comparison whose method does not apply a
covariate. Sizing a plain `t-test` on a deflated variance promises a reduction the
analysis will never perform, and the refusal happens where the operator typed it.

**PLAN-2 — `abk plan --from-history <interval>`: a baseline for an experiment that has
never run.**

*Why it is a gap.* Sizing needs per-unit moments, and today they come only from a
previous `abk run` of that same experiment or from hand-typed `--baseline`. The
pre-launch case — the one planning is actually for — therefore reads
`SKIPPED: no baseline`.

*The seam already exists.* The CUPED covariate's pre-period load is exactly this render:
`metric_loader.load_covariate_from_preperiod` + `RecomputeBackend.preperiod_covariate`
render the metric's own SQL over a whole-day window with
`ab_apply_exposure_filter=False` (the loader **refuses** the render if that flag is not
false), which is cohort-free by construction — a pre-period precedes exposure. Reaching
it goes through `build_cohort_backend` like every other cohort-adjacent read (the binding
M8→M9 contract).

*As designed.*
1. `--from-history <interval>` (an `N{d,w}` interval, whole days only — the same
   parser `covariate_lookback` uses) renders each **sizable** metric over
   `[tz_midnight(start_ts − interval), tz_midnight(start_ts))` and derives moments from
   the returned `{unit: value}` map. Ratio/bootstrap comparisons stay refused —
   this WP adds a baseline SOURCE, never a power formula.
2. **Moments are computed through the same `SufficientStats` path the pipeline uses**, not
   a hand-rolled `np.std`: `_ab_results.std_1` carries the legacy mixed-ddof convention,
   and two baseline sources that disagree by a ddof would make `--from-history` and the
   persisted path quietly incomparable.
3. Precedence and provenance: explicit `--baseline` > `--from-history` > persisted, and
   the plan line names which one it used (the existing `baseline … (persisted @ …)`
   suffix gains a `(history 14d @ …)` form) — a planning number whose origin is
   invisible is the thing to avoid.
4. **Disclosed limitation, printed as a note:** a cohort-free render measures the whole
   population the metric SQL yields, not the cohort the experiment will actually enroll
   — so an experiment narrowed by `assignment.added_filters` or a segment gets a
   plausible variance, not its own. That is a strictly better input than a hand-typed
   guess and strictly worse than a pilot run; the note says so rather than the plan
   implying precision it does not have.
5. Read-only like the rest of `abk plan`: no lock, no write, and a render failure refuses
   that comparison (SKIPPED with the reason) instead of failing the command.

*DoD:* a never-run experiment plans end-to-end from `--from-history`; the derived
moments equal the pipeline's own for the same window (rel-1e-9, computed through
`SufficientStats`); precedence is pinned in all three combinations; the cohort-free note
appears whenever `added_filters` is set; `abk plan` still takes no lock and writes
nothing (spy-asserted).

**As built — and the premise above is retracted.** "The seam already exists" was
**false**, and it is the load-bearing correction of this WP: the packaged macro
`ab.exposed_units()` ALWAYS emits an `INNER JOIN` on the cohort, and
`ab_apply_exposure_filter=False` removes exactly one predicate
(`event_time >= exposure_ts`). That is correct for CUPED — a covariate is per
*enrolled* unit — and it means the CUPED pre-period render is **not** cohort-free.
For an experiment that has not enrolled anybody, that join returns zero rows: exactly
the case this WP exists for. (`load_covariate_from_preperiod` is sample-only besides —
it extracts the `value` role and a fraction metric declares `count`/`nobs`.)

So the cohort-free render is a NEW capability, `apply_cohort_join=False`, and it does
not remove the join: it swaps the cohort subquery for a **one-row synthetic relation**
(`CROSS JOIN (SELECT '_abk_population' AS _abk_variant, NULL AS _abk_stratum) AS
_abk_exposures`). That keeps the `_abk_exposures` alias alive, so `ab.variant_col()`,
`ab.stratum_col()`, the loader's macro-usage runtime lint and an **unchanged** user
metric SQL all keep working — and `GROUP BY variant` still groups by a relation's
column rather than a bare constant, which PostgreSQL rejects. The macro is a
compatibility surface, so the default render was proven byte-identical to the previous
macro across 12 shapes (copy / direct / covariate / stratum-less × 3 dialects).

Two more as-built notes. `RecomputeBackend.load_population_window` takes the LOOKBACK,
not a window, so the whole-day pre-period rule keeps exactly one implementation
(`_preperiod_window`, now with two callers — the m10 one-factory discipline).
And the backend for this read is built by `exposure_source.build_population_backend`
rather than `build_cohort_backend`: the M8 §0.5(e) switch exists for reads that JOIN
the cohort, and its direct-mode branch validates an assignment source that, before
launch, is empty — it would raise `EmptyCohortError` on the very experiment being
planned. Backend construction still lives in that one module, so the exception is
visible beside the rule it excepts.

### The `abk dashboard` config editor — UI-1 (✅ built) / `abk ui` — UI-2 (✅ built)

M11 shipped the dashboard as a read-and-launch surface and deferred CRUD config editing
to "phase 2"; UI-1 is that phase, scheduled with UI-2 and PERF-1 as the second `0.6.x`
interstitial in [ROADMAP.md](../../ROADMAP.md) (added 2026-08-02). The editor writes YAML
and nothing else — it computes no statistic, takes no lock, and moves no `_ab_results`
number, so it is not an `ALGORITHM_VERSION` event.

**UI-1 — CRUD YAML editing in the cockpit.**

*Why it is a gap, not a design choice.* The cockpit already enumerates the project, shows
each experiment's YAML and spawns every command that consumes it — so the one thing an
operator has to leave it for is the edit that any of those commands is about to read. M11
also read the configs **once at boot**: an edit made in an editor (or by `abk explore`'s
Apply, which the dashboard itself can spawn) required a restart to appear.

*The routes.* Every request carries `?token=` (the dashboard gates GET as well as POST);
every POST body is JSON.

| Route | Body | Purpose |
|---|---|---|
| `POST /api/experiment/save` | `{select, text, digest?, force?}` | Overwrite one experiment's YAML |
| `POST /api/experiment/create` | `{text, folder?, force?}` | New file — **no `select`**: the name comes from the config's own `name:`, `folder` is an optional subdirectory of `paths.experiments` (charset-checked; absolute, `..` and hidden components refused) |
| `POST /api/experiment/delete` | `{select, digest?}` | Remove the YAML |
| `POST /api/reload` | `{}` | Re-read the project's configs from disk (the "Reload configs" button) |
| `GET /api/experiments` | — | The served selection in the boot payload's shape |
| `GET /api/experiment-source/<name>` | — | The existing source view, now also returning `digest` and `editable` |

*The write order is validate → archive → write*, in `abkit/tuning/config_files.py`:

1. **Validation is BOTH levels** — `ExperimentConfig` (pydantic) **and**
   `validate_experiment_level2`, the §8 matrix that `abk run --steps validate` runs:
   reference integrity, the CUPED rules, the cadence/looks gates over the real grid, and
   the no-DB SQL render smoke. Errors refuse the write; warnings ride back in the reply.
2. The previous file is archived **byte-verbatim** under
   `.history/<name>/` beside the file — the SAME archive tree `abk explore`'s Apply
   writes (the primitives are shared, not duplicated).
3. The write is atomic (temp + `os.replace`), and **the text round-trips verbatim**:
   comments and layout survive, normalized only to end with a newline. This is the
   opposite of Apply, which re-emits a parsed document and loses comments — which is
   precisely why the editor is not built on Apply.

*Refusals* — all 400 with the detail in the body:

- **A stale digest.** The read hands out a sha256 of the file; a save or delete echoes it
  and is refused when the on-disk text no longer matches. This covers a second browser tab
  **and** an `abk explore` Apply on the experiment being edited. It is checked BEFORE the
  text is parsed: a stale buffer has to be reopened either way.
- **A running job.** A save or delete is refused while the dashboard has a running
  run/unlock/clean/explore job on that experiment. A job started from a terminal is
  invisible to this check — the digest catches the explore half of it after the fact.
- **Level-2 findings**, unless `force: true`. `force` downgrades §8 errors to loud
  warnings ("SAVED WITH AN ERROR — `abk run` will refuse this: …"), so the editor is
  usable ON a project that does not lint yet. **Level 1 is never forceable.**
- **A file too large to show** (>512 kB, `_MAX_SOURCE_BYTES`) comes back
  `truncated: true, digest: null, editable: false`, and a save over it is refused
  SERVER-side as well as hidden client-side — `digest` is optional, so the client's
  hidden button is not a gate, and writing the shown prefix back would drop the tail.
- **A duplicate name**, checked over the WHOLE project and across the ONE
  experiment+metric namespace; and **an existing file** for a create.

*The reload seam.* After every successful mutation the server **re-resolves the
selection** (the `--select`/`--exclude` it was started with), re-bakes the boot page, and
returns the refreshed experiment list in the reply — closing M11's read-once-at-boot
limitation; `POST /api/reload` is the manual form. A reload that FAILS (a broken sibling
YAML, a name collision) keeps the previous selection and rides back as a **warning**: the
write has already landed, so it must never become a 500. A create that lands OUTSIDE this
cockpit's `--select` is reported `in_selection: false` with a warning, never silently
missing.

*Delete removes the YAML only.* The experiment's rows in `_ab_results` /
`_ab_unit_state` stay until `abk clean --orphaned-experiments` prunes them, and the reply
says so. The archive is `<name>-<stamp>-deleted.yml`, so the delete is reversible by hand.

*A rename is allowed* (the YAML's `name:` changed). The file keeps its path; the reply
carries `renamed_from`; the archive is keyed by the OLD name; and the operator is warned
that persisted rows keep the old name (`abk clean --orphaned-experiments`).

**The launcher invariant is RESTATED, not weakened.** M11 wrote it as "computes a
statistic, turns a knob, writes a config or takes the pipeline lock", but the two gates in
`tests/tuning/test_dashboard_server.py` only ever enforced the **lock** clause (an AST scan
proving `dashboard_server.py` never names `acquire_lock`/`release_lock`, plus a spy over
the routes). UI-1 restates it as **"the dashboard computes no statistic and takes no
pipeline lock"**, drops the never-gated "writes no config" clause, and extends the spy to
the editor routes (a new test proves they take no lock AND never call `readout.evaluate`).
The reason this is not a softening: a config write is the operator's own **declaration**,
not a result — no number on the page comes from it, and it cannot block a pipeline. The
part of the invariant that protects the numbers is unchanged and is now gated on more
routes than before. The token gate's hand-maintained POST-route list is AST-checked too
(it had been GET-only).

*The client* (`web/src/dashboard/` → the committed `abkit/tuning/assets/dashboard.js`
bundle, M3 build discipline): the row's `Show YAML` button becomes **`Edit YAML`** and
opens a textarea with **Save**, **Revert** and **Delete…** (whose confirm box names what
is NOT deleted); a level-2 refusal grows a **Save anyway** button, a level-1 one does not;
the header controls gain **New experiment** (a seeded template plus an optional subfolder
field) and **Reload configs**. `Refresh` re-reads the WAREHOUSE for rows, `Reload configs`
re-reads the YAML on DISK — different buttons on purpose.

**UI-2 — `abk ui`.** An alias for `abk dashboard` (table row above): the same Click
callback registered under a second name, so options and help cannot drift. The canonical
name stays `dashboard`.

### The hosted web redesign (✅ built — the `abk serve` page, `web/src/platform/`)

The owner rejected the APP-8 page (the localhost cockpit behind a second door) as a
product: a table of chips, no way to narrow a hundred experiments, no answer to "what did
our tests do to this metric". The redesign is a page of its own, designed from two
people's flows (a product manager: what needs me, can I ship, how long would my idea take;
an analyst: why is it on hold, is the effect real and settled, can I trust this metric, what
failed). The contract:

- **Four places, each one question** — Experiments (what needs me), Metrics (what did our
  experiments do to this metric), Plan (how long would this test take), Activity (what ran,
  what changed) — plus a page per experiment whose first thing is the verdict in plain words.
- **No numbered sections.** Structure is tabs, segmented controls, badges, ⓘ hints and
  click-to-reveal; technical terms live behind the hints.
- **Scales to a hundred experiments**: status tabs with counts, search, tag/owner/metric
  filters, saved views, paging; the filters live in the URL.
- **Tags and an `owner:` field filter the list.** `owner` is a new optional
  `ExperimentConfig` field (metadata: no identity hash, no table column).
- **Two reads were added for it, on both doors**: `query_metric_history` (MCP) / `GET
  …/metrics/{m}/history`, and `GET …/plan` (the plan form over `plan_draft`).
- **The Results tab is every metric at once** (follow-up, after the owner found a
  one-metric picker unusable at 19 metrics): `get_results_overview` (MCP) / `GET
  …/experiments/{e}/results` — one `evaluate()` and one `composed_significance_by_row`
  for the whole page, each comparison's latest control-pair look, its verdict or
  `regressed` and its correction. The full series is read only for the metric a
  reader opens. No sparkline: at table size it showed nothing the opened chart does
  not, and the range bar needed the room.
- **The plan page answers as you type** (follow-up, after the owner found the first
  form "not obvious"): no Estimate button; the reply carries a per-comparison `curve`
  (`planning.plan.tradeoff_curve` — the run time at each `api_v1.PLAN_CURVE` stop,
  the plan's own solve at another target), so the slider and a days-vs-change chart
  move without a request; the smallest change is shown concretely ("24.6% now →
  25.8%"); one-click tips shorten the test; a name field feeds the draft's YAML.
- **Light and dark, a phone layout (bottom navigation, cards), installable**
  (`/manifest.webmanifest`).
- **The launcher discipline holds**: every verdict is the server's `readout.evaluate()`;
  the page maps it to words and never recomputes a number.

The localhost `abk dashboard` is unchanged; giving it the same design is a follow-up.

### Audiences for planning (✅ shipped in `0.13.0`)

The owner's question: a metric's SQL carries no experiment condition, so a pre-launch
history read measures **everyone the metric sees** — the wrong people's level and
spread, and traffic counted over people a change may never reach. An **audience** is a
fourth config object beside experiments and metrics ([declarative-config.md §3a](declarative-config.md))
that says who a test is about. The contract:

- **The audience plugs in where the assignment does.** `build_audience_backend`
  (`loaders/exposure_source.py`) wraps the rendered audience as a direct-mode cohort
  source (`'_abk_population'` as the arm, `entry_ts` as `exposure_ts`), so the packaged
  macro measures each metric from each person's first entry — the experiment's own rule,
  through the one cohort switch, with no new join.
- **Aggregates only** (`loaders/audience_source.py`): one query per metric returns
  count, distinct units (the one-row-per-unit guard), mean/variance or successes/trials,
  and for a CUPED comparison the covariate moments over the pre-period before the window
  (the run's own whole-day lookback). The inflow is one query of cumulative
  first-entries per day edge. Never a row per unit.
- **Traffic is a curve, not a rate** (`planning.sizing.ArrivalCurve`): cumulative
  control-arm units per day after the split and the share; `days_for` interpolates and
  extrapolates at the tail rate, which excludes day one (it enrols the stock of
  regulars). Each comparison scales it to its metric's coverage (the share of
  entrants the metric has rows for — required-N counts only those).
  `RuntimePlan.arrival` carries it; the JSON gains `runtime.inflow`.
- **Refuse, never substitute**: an unknown audience is refused (never the population), a
  failing audience SQL is a refusal naming it, `all` is not an audience name, a
  `traffic_share` that would change nothing (no audience and no stated traffic) is
  refused, `--audience` without `--from-history` is refused.
- **The plan's three parts, each with its own source** (the forecast follow-up, same
  release). The owner's case: a test on people a campaign will bring, who are not in the
  history yet or too few. The design is deliberately GENERIC — "a purchase" is one
  reason among a market launch, a mailing or a season:
  - *whose numbers* — the audience, over the window `[until − N, until)`;
    `history_until` (`--history-until`) moves its end off the start
    (`plan._history_anchor`: a `_WindowEnd` grid anchor at the day's local midnight,
    so the reader's window code is unchanged); never a future day;
  - *how many people come* — the history curve, OR a `TrafficForecast`
    (`config/experiment_config.py`): `per_day` (a steady flow, the old
    `--arrival-rate` path) or `total` + `days` (a batch: `ArrivalCurve.batch`, a curve
    that STOPS after K days, so a short supply answers `inf`, never a long number), with
    an optional `note`;
  - *the share who see it* — `traffic_share`, which now scales ANY stated traffic
    (forecast or `arrival_rate`), not only a measured inflow.
  A batch answers in PEOPLE: `people_needed = required_n / per_person` (control units per
  person who comes: control share × reach × coverage, accumulated by `scaled`) and
  `people_short`; each `curve` point carries `people_needed` too, so the web's slider
  says "enough" or "N more" without asking again. **Coverage applies to every traffic
  when an audience is named** — a forecast counts people who come, the metric counts the
  ones with rows — so `plan_experiment` always reads the inflow (inside the refusal
  wrapper). The experiment's `forecast:` is a PRE-LAUNCH default: consulted only by a
  history read without an explicit traffic option, and a draft writes it into the YAML.
  **The two follow-ups (same release):** a metric's `maturity_days` is added by
  `build_runtime` and `plan._days_for` — so the headline, every `curve` point and
  `fits_horizon` include it (`runtime.maturity_days` in the JSON; the ASN's days do
  not, and a note says so); and **the traffic check after launch**
  (`planning/forecast_check.py`, pure): the cohort is `_ab_cohort_looks` summed over
  arms per look, the expectation is the forecast × its `share`, accrued evenly over
  its days (a total stops after them); ±10% is on track, and a shortfall is worded as
  what it means for the plan (a slower pace, or people who never came). It is
  DESCRIPTIVE — no verdict reads it. Surfaces: `abk run`'s `traffic:` line after a
  readout (fail-soft), MCP/API `get_traffic_check`
  (`/api/v1/…/experiments/{e}/traffic`), the web's Checks tab. Surfaces: `abk plan --forecast-total/--forecast-days/
  --forecast-note/--history-until`; MCP `plan_experiment` `forecast`/`history_until` and
  the draft's fields; `/api/v1` `forecast_*`/`history_until` (experiment) and
  `total`/`over`/`note`/`until` (the plan form); on the web "Numbers from" (days before
  the start / another period) and "How many people will come?" (as in history /
  forecast, in total or per day, a reason) with "Of them N% will see the change".
- **Surfaces**: `abk plan --audience/--traffic-share`; `abk audience list|check`; MCP
  `list_audiences`, `get_audience` (SQL only with `--expose-sql`), `query_audience_inflow`
  (`warehouse_cost`); `/api/v1/…/audiences[/{a}[/inflow]]` and `audience`/`share` on the
  plan routes; on the web a "Who does the change reach?" picker on Plan (with "All users
  of the metric" marked as a rough estimate beside a share %) and an Audiences view under
  Metrics.
- **No statistical number moved**: the sizing formulas are untouched; an audience only
  changes which people the moments and traffic are read for.

## 2. The explore cockpit (priority interface)

The detectkit-`tune` port — see [data-contract-and-reporting.md §5](data-contract-and-reporting.md).
Key DX commitments (from the quorum):
- **Calibration always visible**, Apply gated when uncalibrated (no silent
  mis-calibration footgun).
- **Basic / Advanced knob disclosure** — default view shows the method picker
  (CUPED is chosen there as the `cuped-t-test` variant), `test_type`, and alpha;
  the full ~9-knob surface is opt-in (the median user is an analyst, not a
  statistician).
- **Live recompute via the Python `from_suffstats` path** (one source of truth for
  the math; no JS stats fork; no DB round-trip).
- **Orphan detection** — warn at run/explore when an experiment has >1
  `method_config_id` for a metric (the BI chart will show duplicate stabilization
  lines) and offer `clean`.
- **Web-first, framework-free** renderer (baked payload + self-contained JS) so it
  can later embed in a full app.

## 3. Orchestration via Prefect (the automation path)

abkit is orchestration-friendly by design (the legacy system ran on Prefect):

- `abk init` scaffolds a **runnable Prefect flow + deployment** (`runners/` /
  `deployments/`) that calls `abk run --select tag:actual` on a cadence — so an
  analyst schedules experiments to recompute daily with no human in the loop.
- The **CLI is the unit of automation**: a Prefect task = an `abk` invocation.
  Nothing about the pipeline assumes interactivity; locks are self-healing for
  unattended runs; failures surface via the CLI's non-zero exit (the orchestrator's
  own alerting then fires). Automatic project-level error *notification* on a failed
  run is a post-M6 item; the shipped connectivity/format smoke is `abk test-report`,
  which sends a mock readout through the configured channels — not an on-failure
  alerter.
- The same flow works under cron or any orchestrator; Prefect is the documented
  first-class path.

## 4. BI integration (connect your own)

`_ab_results` is a stable, BI-friendly warehouse table; teams connect **Grafana /
Lightdash / Metabase / Superset** to it. We ship **tool-agnostic reference SQL** you
paste into any of them (`docs/examples/bi/queries.sql` — headline scoreboard, the
effect+CI stabilization chart, significance-vs-effective-alpha, MDE/power, cross-
experiment board, freshness, config-drift), the optional SRM panel
(`srm_panel.sql`), and **one importable Grafana dashboard** (`grafana_dashboard.json`,
ClickHouse) that wires the core recipes together — the portable SQL recipes are the
first-class deliverable, not a per-tool importable file for each of the four. abkit
owns the numbers, not the dashboard. ([data-contract-and-reporting.md §3](data-contract-and-reporting.md))

## 5. The agent guides over MCP & single-source developer docs

> **Superseded design (kept as history below the line).** `abk init-claude`
> shipped in M6 as a near-verbatim port of detectkit's command: a packaged asset
> tree copied into the user's repository as Claude Code files (a managed
> `CLAUDE.md` block, `.claude/rules/ab-analysis-kit/`, `.claude/skills/abk-*`).
> It was **removed** after detectkit replaced its own the same way (detectkit's
> RFC 0005): the copy froze at the version that wrote it, only one vendor's agent
> read it, and it was a third hand-kept body of the docs.

**As built now.** The texts live in `abkit/agent/` — `instructions.md` (the short
always-on summary, sent as the MCP server's instructions), `guides/*.md` (9
references) and `workflows/*.md` (8 step-by-step procedures), each with a
one-line `summary:` frontmatter. They are vendor-neutral (no `.claude/` path, no
"skill", no `init-claude`; gated by `tests/agent/test_agent_guides.py`) and
cross-reference each other with `{{guide:x}}` / `{{workflow:x}}` tokens that
`abkit.agent.render` turns into topic names. `abkit.agent` is pure (packaged files
only) and nothing in the pipeline or `abkit.cli.main` imports it.

- **Served by `abk mcp` and `abk serve`'s `/mcp`**: `list_guides`,
  `get_guide(topic, section)`, `query_guides(query)` (named for the read-verb
  rule — detectkit calls it `search_guides`) and `get_config_check(yaml, kind)`,
  a level-1 schema check that writes nothing and refuses YAML anchors (the
  proposal door's input checks, since the hosted door serves it to remote
  callers). Every guide is also a resource `abkit://guides/<topic>` and every
  workflow a prompt (`abkit.mcp.knowledge.WORKFLOW_PROMPTS`).
- **`abk mcp` starts outside a project** with an empty `ProjectRegistry`
  (`allow_empty=True`): every project tool answers `registry.NO_PROJECT`, and the
  file tools refuse until `--files-root` names a root. `--print-config` prints the
  `mcpServers` entry with absolute paths.
- **`abk init-claude` stays as a hidden name** that accepts any old options,
  prints `INIT_CLAUDE_REMOVED` (where to go, which old files are safe to delete)
  and exits 2, writing nothing.

---

*History — the M6 design of `init-claude`:* source of truth was a packaged asset
tree `abkit/cli/assets/claude/` (`CLAUDE.section.md`, `rules/*.md`,
`skills/<skill>/SKILL.md`); three idempotent writes (the managed block, the rules,
the skills); `CLAUDE.section.md` was the thin always-loaded index whose domain
gotchas now close the `overview` guide.

**One story, three authored bodies (as built).** Domain truth is not machine
cross-generated from a single Markdown source. Three bodies are authored **separately,
each for its audience**, and kept telling **one** story by **human review** — not by
lockstep generation (a CI drift gate to enforce it lands in WP9):

1. the **agent guides** `abkit/agent/` (instructions + guides + workflows), served
   live by `abk mcp`, so an upgrade reaches the agent with no re-run;
2. the **user-facing `docs/` tree** (guides + reference), published to the site at
   `abkit.pipelab.dev`; and
3. the **contributor truth** — `.claude/rules/` (this repo's `architecture.md` +
   `contributing.md`) plus `docs/specs/`, which additionally holds the
   migration/quality contract (baseline, changes, A/A matrix, data contract, this spec)
   so the whole project is auditable.

The **only mechanical sync** is `docs/` → the published site: the website mirrors
detectkit's Astro `website/` + `sync-docs.mjs`, which copies the `docs/` pages into the
build. The assistant assets vs the `docs/` prose are deliberately written for different
readers (terse rule vs. narrative guide), so they are reconciled by **human review**
today — the guides are kept honest by `tests/agent/test_agent_guides.py` (the exact
topic set, every cross-reference resolves, no vendor words) and the cross-body drift
gate `tests/docs/test_docs_single_source.py` (every guide has a docs home).

## 6. First-run experience (must-fix)

The A/B empty path is longer than detectkit's, so `abk init` ships a **fully
working example** — `example_signup_test.yml` + a real `assignment.sql` + a real
metric SQL against a documented **synthetic/seed dataset** — so
`abk init && abk run --select example_signup_test` produces a real result (and an
HTML report) on a fresh machine, not a placeholder-table error. The scaffolded metric carries an
annotated comment block explaining pinned-start / moving-end Jinja semantics and the
one-row-per-unit contract.

## 7. Contributor docs

`CLAUDE.md` (repo root) is the contributor/AI guide (mirrors detectkit's): it points
at `.claude/rules/architecture.md` and `.claude/rules/contributing.md` as the
single source for dev context, lists the test/lint/release commands, and states the
invariants (keep `abkit.stats` pure; methods are plugins; the DB manager stays
generic; keep the renderer framework-free; keep the agent guides in sync on
release). See [ROADMAP.md](../../ROADMAP.md) for milestones.
