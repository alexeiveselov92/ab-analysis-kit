# abkit architecture — as built

> The contributor/assistant condensation of the system **as it exists in code**.
> This file is the always-loaded CORE: the shape, the package map, the stats
> core and the invariants. The per-area "facts an assistant must know" live in
> [`areas/`](areas/) and load only when a session touches a matching path
> (`paths:` frontmatter) — so the context a session pays for grows with what it
> works on, not with the project's history. This file must never claim unbuilt
> code exists. Release status: the `## Status` line of
> [CLAUDE.md](../../CLAUDE.md); the plan: [ROADMAP.md](../../ROADMAP.md).
> Keep in sync with `docs/` and the agent guides `abk mcp` serves
> (`abkit/agent/`) on every release.

## Where the facts live

| Area file | Loads when a session touches | Holds |
|---|---|---|
| [areas/stats.md](areas/stats.md) | `abkit/stats/`, `abkit/validate/`, `abkit/planning/`, `readout.py`/`analyze.py`, their tests | M4 validate, M7 vectorization, M13 STAT-1…STAT-6 (corrections, intervals, the A/A sign column, the exit gate) |
| [areas/pipeline.md](areas/pipeline.md) | `abkit/{pipeline,compute,loaders,core,config,database}/`, `tests/e2e/` | M2 pipeline, M8 cohort, M9 STATE/incremental, M10 timestamps, PERF-1, STAT-1b contrast set, DEC-1 control, M18 RO-2 cohort per look, RO-3 catalog readout inputs |
| [areas/decisions.md](areas/decisions.md) | `readout.py`, `abkit/{reporting,tuning,notify,validate,planning}/`, `web/src/` | M14 DEC-2…DEC-6 (pair verdicts, the rollup, every surface that reads them), M18 RO-1 (the readout snapshot in the warehouse), RO-4 (the M18 exit gate) |
| [areas/surfaces.md](areas/surfaces.md) | `abkit/{reporting,tuning,notify,cli}/`, `web/` | M3 report/explore, M11 dashboard, UI-1/UI-2 editor, M12 notifications |
| [areas/serve.md](areas/serve.md) | `abkit/{control,serve,mcp,local}/`, `web/src/{dashboard,platform}/`, the serve/mcp guides | M17 APP-1…APP-9 (control layer, MCP, `abk serve`, local path, writes, proposals, the web, the exit gate) |
| [areas/agent.md](areas/agent.md) | `abkit/agent/`, `abkit/mcp/knowledge.py`, `abk mcp`'s command, `tests/agent/` | the agent guides over MCP (`list_guides`/`get_guide`/`query_guides`/`get_config_check`), the project-less start, `--print-config` — `abk init-claude`'s replacement |
| [areas/audiences.md](areas/audiences.md) | `abkit/planning/`, the audience config/loader/CLI, the Plan + Audiences web views, `tests/planning/` | the `0.13.0` audiences for planning: the cohort-switch join, aggregates only, the arrival curve, the refusals |
| [areas/history.md](areas/history.md) | `ROADMAP.md`, `CHANGELOG.md`, `docs/specs/m*-implementation-plan.md` | the milestone status narrative and what shipped when |
| [areas/milestones.md](areas/milestones.md) | same as history | the per-milestone "Done" record that used to sit in CLAUDE.md |

A path-scoped file loads on the first Read/Write/Edit of a matching file. If
the work is about an area but no matching file has been opened yet, **read the
area file before writing code** — the gotchas there are the ones that bit.

## Cross-cutting contracts (every area)

- **Factories, AST-gated:** the planner only through `ExperimentConfig.grid()`
  (`tests/core/test_grid_factory_is_the_only_entry.py`), arm pairs only through
  `contrast_pairs()` (`tests/config/test_contrast_pairs_is_the_only_entry.py`),
  the baseline only through `ExperimentConfig.control`
  (`tests/config/test_control_is_the_only_entry.py`). Every cohort read goes
  through `build_cohort_backend` — honor-system, no gate yet.
- **A shape gate is necessary, not sufficient:** each rerouted surface owes a
  behavioural assertion too (DEC-1's review reverted five call sites with a
  wrapper the AST walk could not see, and the gate stayed green).
- **Number discipline:** M7–M12 moved no statistical number; M13 moved no
  DEFAULT; M14 moved one instrument reading (multi-arm A/A power/MDE). Any
  number change is change control (see Invariants and
  [contributing.md](contributing.md)).
- **The launcher discipline:** a surface that shows a verdict calls
  `readout.evaluate()` over persisted rows and recomputes nothing (report,
  dashboard, notifications, the M17 doors).

## The shape

**abkit is detectkit's twin with one organ transplanted:** the `detect` stage
becomes a statistical `compute` stage; the primary entity flips from *metric*
to *experiment*. Declarative YAML + SQL run through `load → compute → readout`.

```
experiment (YAML) ──▶ load ──▶ compute (t/z/CUPED/bootstrap) ──▶ readout
   └ references reusable metrics (YAML + SQL)
```

Donor codebase: `/home/aleksei/wsl_analytics/detektkit` (import package
`detectkit`) — components marked ⟲ in
[architecture.md §4](../../docs/specs/architecture.md) port near-verbatim
(`dtk`→`abk`, `detectkit`→`abkit`).

## Package layout — what exists today

```
abkit/
  __init__.py            # __version__ (single source; numpy-free import path)
  cli/                   # ✅ M2: main (lazy Click group), _output (tree style),
    commands/            #   init/run/unlock/clean (M2), explore (M3), validate (M4),
                         #   ✅ M5: plan (read-only pre-launch power/sizing);
                         #   ✅ M11 DASH-6: dashboard (the project-level cockpit
                         #   launcher; DASH-4a added `run --metric`)
  control/               # ✅ M17 APP-1: the control layer every door calls —
                         #   project (ProjectHandle, DbPool, load_project,
                         #   DoorWording), registry, queries, actions (each
                         #   takes an Actor; every attempt an ActionEvent),
                         #   commands (the job argv + selector), actor, errors,
                         #   serialize. Never imports stats/cli (AST-gated)
  control/ (APP-5)       # roles (RoleBook), confirm (Confirmer), platform
                         #   (PlatformStore, JobRecorder: _ab_jobs/_ab_audit_log),
                         #   writes (the hosted write set, WriteContext)
  control/ (APP-6)       # forge (GitHubStore — the `pr` mode store),
                         #   proposals (ConfigChange, ConfigStore, LocalStore,
                         #   fill_assignment), checkout (CheckoutRefresher:
                         #   fetch + ff-only, then reload)
  serve/                 # ✅ M17 APP-4: app (the Gate: one token per door,
                         #   lifespan-only bypass, /health), api_v1 (strict
                         #   query + body), settings, budget, projects, server;
                         #   ✅ APP-8: web (the `/` shell + `/report/<p>/<e>`),
                         #   api_v1's web reads + POST writes + CSRF,
                         #   assets/platform.js (the fourth bundle)
  local/                 # ✅ M17 APP-7a: the local exploratory path — files
                         #   (read/write per-unit CSV|Parquet, normalize_strata),
                         #   sidecar, settings (method_settings, settings_for),
                         #   compare (compare_file, compare_segments,
                         #   ExploratoryResult); opens no warehouse
  mcp/                   # ✅ M17 APP-3: declarations (THE tool table, both doors),
                         #   server (the stdio door, FastMCP over control.reads),
                         #   errors; the SDK is the optional `serve` extra
                         #   + knowledge (the guide tools, resources, prompts)
  agent/                 # the agent guides `abk mcp` serves (init-claude's
                         #   replacement): instructions.md, guides/, workflows/,
                         #   the pure loader (list/get/search, token render)
  core/                  # ✅ M2: interval (N{s,m,h,d,w}), models (TableModel +
                         #   version_column LWW), period_planner (THE grid — one
                         #   enumeration for validator gates AND the anti-join);
                         #   ✅ M10 WP1: date|datetime anchors + interval_anchor
                         #   (cutoffs = anchor + k·cadence, kept after start_ts);
                         #   reachable ONLY via ExperimentConfig.grid() (AST gate)
  config/                # ✅ M2: project/profile/experiment/metric/method models,
                         #   validator L1+L2 (§8 matrix), discovery/selector;
                         #   ✅ M14 DEC-1: assignment.control + the ONE baseline
                         #   resolver ExperimentConfig.control/.treatments
                         #   (AST gate) + UNDECLARED_PAIR_CAUSES;
                         #   audience_config (the audiences/ library, `0.13.0`)
  database/              # ✅ M2: generic CH/PG/MySQL managers + try_acquire_lock
    internal_tables/     #   + the greenfield _ab_* schema & mixins (see below)
  loaders/               # ✅ M2: query_template (ab_* built-ins, StrictUndefined,
    templates/           #   incl. ab_cohort_source — M8 WP3), the packaged
                         #   abkit_assignment.jinja macro, metric_loader;
                         #   ✅ M8: exposure_source (build_cohort_backend — the ONE
                         #   copy-vs-direct switch every cohort reader uses, WP2/WP4)
                         #   + exposure_copy (the append-only incremental engine,
                         #   WP5); exposure_loader's full-reload path is dead from
                         #   the driver since WP5 (external callers only);
                         #   ✅ M9 WP3: state_loader (per-day moment extraction);
                         #   audience_source (aggregate-only audience reads) +
                         #   exposure_source.build_audience_backend (`0.13.0`)
  compute/               # ✅ M2: recompute_backend (v1 full-window strategy;
                         #   ✅ M9 WP3: load_window — the STATE day render);
                         #   ✅ M9 WP4: incremental_backend (the opt-in
                         #   additive read path over _ab_unit_state);
                         #   ✅ M9 WP5: reconcile (the verify-incremental
                         #   cross-backend diff engine)
  pipeline/              # ✅ M2: driver (lock→load→SRM→plan→compute→persist),
                         #   ✅ M18 RO-1: readout_snapshot (the `readout` step —
                         #   evaluate() per look → _ab_readouts/_ab_rollups,
                         #   readout_config_id + the digest rule);
                         #   ✅ M18 RO-2: cohort_looks (per-arm units + SRM
                         #   per look → _ab_cohort_looks, written last);
                         #   analyze, enrich, _types; worker pool;
                         #   ✅ M9 WP3: state (the write-only STATE stage)
  reporting/             # ✅ M3: builder (the §5.3 terse payload + verdicts;
                         #   ✅ M14 DEC-3: ship_decisions — the ship-decision
                         #   filter; since DEC-4 its one caller is the CLI line),
    assets/report.js     #   html_report (hardened bake), the committed bundle;
                         #   ✅ M4: calibration.py (the payload calibration block)
  tuning/                # ✅ M3: session (bounded Tier-S cache), recompute
    assets/explore.js    #   (Tiers E/α/S/R + D3 calibration), config_writer
    assets/dashboard.js  #   (Apply seam + .history + orphans), server (WP6:
                         #   ✅ M4 POST /validate Auto mode), payload, html;
                         #   ✅ M11: jobs (the subprocess registry, DASH-1),
                         #   overview (the one-row-per-experiment shaper,
                         #   DASH-2), dashboard_server (the launcher server —
                         #   DASH-3 page/stats routes + DASH-4 job routes),
                         #   html.render_dashboard_html, the committed
                         #   dashboard.js bundle (DASH-5);
                         #   ✅ UI-1: config_files (the editor's CRUD seam —
                         #   validate both levels → archive verbatim → atomic
                         #   write; owns the archive/atomic primitives
                         #   config_writer now imports) + the editor routes
                         #   and reload_selection in dashboard_server
  validate/              # ✅ M4: the pure A/A engine (panel/resample/inject/
                         #   scoring), load (placebo panel + denser-early grid
                         #   subsample), runner (cell enum + effective alpha +
                         #   select + verdicts), persistence/result/run_id
                         #   (per-cell _ab_aa_runs rows, D4), _types;
                         #   ✅ M5: family (D9 composed FWER/FDR union-cohort sweep);
                         #   ✅ M7: vector_resample (block-streamed GEMM engine) +
                         #   score_cell/sweep_family dispatchers w/ verbatim scalar
                         #   fallback; opt-in --family-sweep; per-cell auto-N
  planning/              # ✅ M5: sizing (pure required-N/MDE/power over stats.power) —
                         #   read-only, refuses ratio/bootstrap; ✅ M17 APP-2:
                         #   plan (plan_experiment → ExperimentPlan, preflight,
                         #   PlanLimits — the engine `abk plan` prints) + draft
                         #   (plan_draft, plan_metric_candidates); no click;
                         #   audience (AudienceBaselines, audience_inflow) +
                         #   sizing.ArrivalCurve (`0.13.0`)
  notify/                # ✅ M6: BaseChannel/ReadoutData/factory + 5 channels
                         #   (✅ M12 NTF-4: +discord/teams/googlechat/ntfy = 9)
                         #   (`abk test-report`'s synthetic smoke test);
                         #   ✅ M12 NTF-1: dispatch (the `abk run --notify` seam —
                         #   persisted rows → readout.evaluate → one payload per
                         #   verdict) + factory.ROUTING_KEYS; ✅ NTF-3: cooldown
                         #   (the pure dedup rule); ✅ NTF-5: the recurring half
                         #   of both (dispatch_stale / dispatch_calibration_red
                         #   + should_announce_recurring). `dispatch` is NOT
                         #   re-exported from the package __init__: it pulls in
                         #   config+pipeline, and `test-report` must resolve a
                         #   channel without either
  stats/                 # ✅ M1: the pure numpy core (details below);
                         #   ✅ M7: supports_vectorized + from_suffstats_array
                         #   (5-method roster) + effects._libm_pow batch kernels;
                         #   ✅ M10 WP5: the bootstrap _resample/_finalize split
                         #   + supports_resample_memo (6 classes; pure refactor)
    sequential/          # ✅ M5: the always-valid confidence sequence
                         #   (confidence_sequence, mixture τ², apply.to_always_valid;
                         #   ✅ M7: *_array siblings)
  utils/                 # stdlib-only: json_utils (canonical hash path),
                         #   datetime_utils (naive-UTC), env_interpolation;
                         #   ✅ M10 WP4: warn_scope (thread-scoped warning
                         #   capture — catch_warnings is process-global)
web/                     # ✅ M3: the dev-only TS toolchain (never wheel-shipped)
  src/shared/            #   chart.ts (canvas primitives + TOKEN_FALLBACKS —
                         #   THE brand-token layer), payload.ts (lockstep types)
  src/report/ src/explore/  # the renderers → committed assets (build.mjs)
  src/dashboard/         #   ✅ M11 DASH-5: the third renderer + its payload
                         #   types; cockpit.ts (over a Backend) + dashboard.ts
                         #   → abkit/tuning/assets/dashboard.js (localhost)
  src/platform/          #   ✅ the web redesign: the hosted `abk serve` web —
                         #   main.ts (shell, hash router) → abkit/serve/assets/
                         #   platform.js; views/{experiments,experiment,
                         #   metrics,plan,activity}.ts, api.ts (RowStore),
                         #   format.ts (judge: buckets + plain words), charts.ts
  test/                  #   jsdom smoke suites + type-checked fixtures
tests/
  stats/ golden/         # M1 (incl. test_purity.py; golden rel-1e-9)
  core/ config/ database/ loaders/ pipeline/ cli/ e2e/   # M2
  reporting/ tuning/     # M3 (+ cli/test_explore_command.py, the report/
                         #   explore e2e gates in tests/e2e/)
  validate/              # M4 (+ cli/test_validate_command.py, the validate-
                         #   matrix exit-gate e2e in tests/e2e/)
  stats/sequential/ planning/  # ✅ M5 (+ validate/test_family_sweep.py,
                         #   pipeline/test_correction_rule.py, cli/test_plan_command.py,
                         #   the sequential-matrix exit-gate e2e in tests/e2e/)
                         # ✅ M7: stats/test_vectorized_parity.py + test_normal_path_golden.py,
                         #   validate/test_vector_{resample,parity,perf}.py,
                         #   validate/test_family_vector_parity.py (exact-only)
                         # ✅ M10: core/test_grid_factory_is_the_only_entry.py,
                         #   core/test_period_planner.py::TestIntervalAnchor,
                         #   database/test_tables_contract.py (the _ab_experiments
                         #   catalog contract), tuning/test_session_cache_lock.py,
                         #   docs/test_no_stale_window_keys.py, and the exit gate
                         #   e2e/test_sub_day_anchors_and_explore.py (+ its
                         #   fixtures/window_golden_pre_m10.json, captured from
                         #   the pre-M10 code — regenerate ONLY from f85371d)
                         # ✅ M11: tuning/test_{jobs,overview,dashboard_server}.py,
                         #   cli/test_dashboard_command.py, the exit gate
                         #   e2e/test_dashboard_session.py (a real server over
                         #   live HTTP + a real `abk` child), and web/test/
                         #   smoke-dashboard.mjs
                         # ✅ UI-1: tuning/test_config_files.py + the editor
                         #   route class in test_dashboard_server.py + the
                         #   editor legs of the dashboard-session exit gate
  _helpers/fake_db.py    # in-memory manager with SQL-backend semantics
  _helpers/synthetic_ab.py  # SyntheticWarehouse (3 metric kinds, shuffle mode,
                         #   seed_null_events — the exact-null A/A fixture)
```

Every module in the map above exists; M3's WP9 (PG/MySQL testcontainers + the
two-process lock race) is deferred to a Docker-equipped environment.

## The stats core (`abkit.stats`) — the implemented system

**Purity invariant (hard):** numpy/scipy/statsmodels + stdlib only; never
config/DB/Jinja/click. Sole intra-package import: `abkit.utils.json_utils`.
Enforced by `tests/stats/test_purity.py`.

### Data model (`samples.py`)

- `Sample` (per-unit values, optional `covariate`, `strata`), `Fraction`
  (count/nobs), `RatioSample` (numerator/denominator pairs).
- `SufficientStats`, `RatioSufficientStats`, `PairedSufficientStats`,
  `JointMoments` — closed-form entry; **mixed-ddof convention preserved from
  legacy**: `np.var`-shaped terms use ddof=0, `np.cov`-shaped terms ddof=1.
  Merges are Welford/Chan-stable (`accumulate.py`).
- `align_paired` aligns paired samples by unit.

### Methods — a plugin registry (13 registered)

| Family | Registry names |
|---|---|
| Parametric (`from_suffstats` + `from_samples`) | `t-test`, `paired-t-test`, `z-test`, `cuped-t-test`, `paired-cuped-t-test`, `ratio-delta` |
| Bootstrap (vectorised block-streaming engine) | `bootstrap`, `paired-bootstrap`, `poisson-bootstrap`, `paired-poisson-bootstrap`, `post-normed-bootstrap`, `paired-post-normed-bootstrap` |
| Rank (`from_samples` only, deterministic; m15) | `mann-whitney` |

- One method = one `BaseMethod` subclass + `@register` (+aliases). The
  pipeline/DB/CLI never special-case a method name.
- `create_method(name, alpha=0.05, params={...})` — `alpha` is the effective
  **post-correction** per-comparison alpha; it is experiment-level and never
  enters `method_config_id`.
- Param schemas are declarative `ParamSpec`s (`base.py`): typed, defaulted,
  identity-flagged; validated at construction (`MethodParamError`).
- **Quarantined legacy-broken branches** raise `QuarantinedMethodError`
  (never silently substituted): PoissonPostNormed, PairedPostNormed relative,
  PostNormed absolute — see [statistics-changes.md §3](../../docs/specs/statistics-changes.md).
- Entry points: `compare(groups)` → all pairwise, `compare_pair(g1, g2)`,
  and the dual entry `from_samples(s1, s2)` ≡ `from_suffstats(st1, st2)`.

### Identity (`method_config_id`)

`sha256(method_name + json_dumps_sorted(non-default identity params) +
ALGORITHM_VERSION appended only when > 1)` — byte-exact-tested. `seed` is
identity-**excluded** for all bootstrap methods; re-runs stay byte-stable via
deterministic per-row seeds (`rng.derive_seed` from row identity). Editing an
identity param orphans the prior results series.

### Results & supporting modules

- `TestResult` (`result.py`): `method_name`, `method_params`, `alpha`,
  `pvalue`, `effect`, `ci_length`, `left_bound`, `right_bound`, `reject`,
  plus per-arm stats, optional `effect_distribution`, `warnings`,
  `diagnostics`, `to_dict()`.
- `srm.py`: `srm_check(observed_counts, expected_split, alpha=0.001)` +
  `srm_culprit` (the m14 DEC-5(c) per-arm decomposition) →
  `SrmResult` (chi-square gate).
- `correction.py`: `adjust_alpha`, `two_tier_alphas` (the legacy two-tier
  Bonferroni keyed off `is_main_metric`, plus the m13 D8 `guardrail_alpha`
  pass-through), the read-time family adjusters `benjamini_hochberg` and
  `holm_adjusted` behind `composed_significance`'s `_FAMILY_ADJUSTERS` dispatch
  (m13 STAT-1), `n_comparisons`.
  **The guardrail tier is two changes, not one** (`guardrail_correction: none`,
  resolved in `analyze.effective_alphas`): a guardrail is tested at the RAW alpha
  AND it stops counting towards `metrics_count`, which loosens alpha for the
  screening metrics remaining in the tier. `two_tier_alphas` deliberately does
  not derive one from the other — it cannot see which comparisons are guardrails,
  so the caller that excludes them is the caller that passes `guardrail_alpha`.
  `comparison_alpha` tests the guardrail tier BEFORE the `secondary is None`
  fallback: an experiment whose only non-main comparisons are guardrails has
  `metrics_count == 0`, and the old fallback would hand it the MAIN (tightest)
  alpha. That ordering is invisible at two arms, where `main == raw` — the k=0
  test uses THREE.
- `power.py`: power/MDE (t-test, CUPED-deflated, proportions).
- Default p-value stays the **baseline sign p-value**; `(#extreme+1)/(n+1)`
  is opt-in `pvalue_kind: plugin` (statistics-changes §2).

### Gotchas that will bite you

- Never "fix" the mixed ddof, the sign p-value, or θ's `np.cov` ddof=1 — they
  are the captured baseline, golden-tested at rel-1e-9.
- **Never change a number silently**: deviation ⇒ `ALGORITHM_VERSION` bump +
  [statistics-changes.md](../../docs/specs/statistics-changes.md) entry +
  CHANGELOG + A/A validation.
- Stratification uses Hamilton apportionment; Poisson bootstrap is mean-only
  (guarded); zero denominators → NaN + warning (H5), never an exception.

## Invariants (do not violate)

1. `abkit.stats` stays pure (numpy/scipy/statsmodels only).
2. Never change a number silently (version bump + changes entry + A/A).
3. Methods are plugins; nothing special-cases a method name.
4. The DB manager stays generic (`table_name`-keyed); `_ab_*` semantics live
   in `internal_tables/` only.
5. Greenfield storage — never copy the legacy `marts.*` schema.
6. Renderer stays framework-free (baked payload + self-contained JS).
7. Keep the agent guides (`abkit/agent/`), `docs/`, and these rules in sync on release.
