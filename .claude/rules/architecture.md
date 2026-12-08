# abkit architecture — as built

> The contributor/assistant condensation of the system **as it exists in code**.
> Reflects: **M1–M14 shipped, plus M17's first two cuts (latest `0.10.1`)** and
> **BOTH `0.6.x` interstitials released** —
> the `abk plan` one (PLAN-1 as `0.6.1`, PLAN-2 as `0.6.2`), `0.6.3` (the
> `paths.experiments` selection fix), and the cockpit/perf one as `0.6.4`:
> **UI-1** (the dashboard's YAML editor), **UI-2** (`abk ui`) and **PERF-1**
> (the additive read path made discoverable; the scaffold flipped to
> `incremental_reads: true`). All tagged and on PyPI.
> **M13 shipped as `0.8.0`** — STAT-1c, STAT-2, STAT-1b, STAT-1, STAT-3a,
> STAT-3, STAT-4 and the STAT-6 exit gate are merged and released, STAT-5 was
> dropped (D13), and **no default moved**: every new estimator and scheme is
> opt-in, so a project that changes nothing reproduces `0.7.0` row for row.
> M3's WP9 testcontainers hardening deferred to a Docker-equipped environment.
> **M12 shipped as `0.7.0`** (notifications): NTF-1…NTF-6 are merged and
> released — the send seam (`abk run --notify`), the
> urgent half (srm/error), the dedup state machine, four more channels (nine in
> total), the two recurring signals (`stale`, `calibration_red` — the latter
> behind `abk validate --notify`), and the exit gate + `verdict_change`. The
> milestone's implementation record is
> [m12-implementation-plan.md](../../docs/specs/m12-implementation-plan.md) §7.
> **M14 shipped as `0.9.0`** — DEC-1…DEC-6 merged and released, the multi-arm
> decision layer on every surface (the cut also pinned `statsmodels<0.15`:
> `0.15.0` returns `nan` from a non-converged `solve_power`). Its record is
> [m14-implementation-plan.md](../../docs/specs/m14-implementation-plan.md).
> **M17 is in progress: APP-1…APP-4, APP-7a and APP-7b are merged and released
> as `0.10.0`** —
> `abkit/control/`, the layer every door calls; planning as an API; `abk mcp`,
> the stdio MCP door; `abk serve`, the hosted read-only door; and the local
> exploratory path (`abkit/local/`, `abk export`, `get_unit_query`, signed
> settings, the local file tools — facts below). APP-5 (hosted writes) is merged
> too, and so are APP-6's `local` half (config proposals + the checkout
> refresh) and APP-8 (the web on the platform), released with the bounded
> render as `0.10.1`; APP-6's `pr` half is merged (only its real-repository run
> waits for the bot account) and APP-9 (`0.10.2`) is not built yet.
> Design contracts for what is being *built next* (M17 first — reordered
> 2026-11-29 — then M18, added 2026-12-07, then M15, M16)
> live in [docs/specs/](../../docs/specs/) + [ROADMAP.md](../../ROADMAP.md);
> this file must never claim unbuilt code exists.
> Keep in sync with `docs/` and the packaged `init-claude` payload
> (`abkit/cli/assets/claude/`) on every release.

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
                         #   (AST gate) + UNDECLARED_PAIR_CAUSES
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
                         #   ✅ M9 WP3: state_loader (per-day moment extraction)
  compute/               # ✅ M2: recompute_backend (v1 full-window strategy;
                         #   ✅ M9 WP3: load_window — the STATE day render);
                         #   ✅ M9 WP4: incremental_backend (the opt-in
                         #   additive read path over _ab_unit_state);
                         #   ✅ M9 WP5: reconcile (the verify-incremental
                         #   cross-backend diff engine)
  pipeline/              # ✅ M2: driver (lock→load→SRM→plan→compute→persist),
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
                         #   (plan_draft, plan_metric_candidates); no click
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
                         #   types; ✅ m17 APP-8: cockpit.ts (the renderer,
                         #   over a Backend) + two entries — dashboard.ts →
                         #   abkit/tuning/assets/dashboard.js (localhost) and
                         #   platform.ts → abkit/serve/assets/platform.js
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

### M3 reporting/explore facts an assistant must know

- **Two point vocabularies, never mixed:** the baked report series uses TERSE
  keys (`t/ed/e/lo/hi/p/rj/s1…/hz/blk/ins` — `web/src/shared/payload.ts`);
  `/recompute`+`/reload` replies use FULL names (`server._result_json`).
  Timestamps are ms-epoch ints everywhere; NaN/±inf → null.
- **Explore reads persisted rows (D2):** one lock-free session-load pass fills
  the bounded Tier-S cache (`EXPLORE_CACHE_BUDGET`); over budget ⇒ honest
  suffstats-only degradation, never a partial cache. Recompute tiers: E exact
  suffstats, α-inversion (approx), S from the cache, R = warehouse reload via
  `POST /reload` (its own manager, serialized). **Since m10 WP4 the
  serialization is scoped:** `heavy_lock` covers `/reload`+`/validate`+`/apply`
  only, `/recompute` runs concurrently, the Tier-S cache is reached ONLY
  through `ExploreSession`'s `cache_lock`-guarded accessors (AST-gated), and
  `/recompute` re-checks staleness AFTER computing. Warning capture in
  `_compare`/`analyze`/A-A scoring goes through `utils/warn_scope` — never
  `catch_warnings`, which is process-global.
- **Tier-S bootstrap draws are memoized (m10 WP5).** Every bootstrap method
  splits into `_resample` (the replicates — alpha-free) and `_finalize` (CI +
  verdict at ONE alpha); the base class composes `from_samples` from the two
  and `supports_resample_memo` declares the capability (the M7
  `supports_vectorized` pattern — the engine falls back to the verbatim
  `_compare` otherwise). The engine memoizes the outcome on the session under
  `BootMemoKey(metric, name_1, name_2, end_ts, generation, method, resolved
  params)` — **compose it ONLY through `ExploreSession.boot_memo_key()`**
  (AST-gated, the m9 `state_series_key` discipline). Alpha is absent on purpose;
  dropping any other field collides — across metrics, across arm pairs, across
  the identity-EXCLUDED `seed` (which IS the draw), and across two methods that
  share a param set (`bootstrap` / `post-normed-bootstrap`). `max_block_bytes`
  and `pvalue_kind` ride along as belt-and-braces only: both are draw-invariant
  (measured), so they cost at most a missed hit — narrowing the key behind a
  declarative `ParamSpec` flag is a named follow-up. `generation` is
  `install_cutoff`'s per-cutoff counter, returned by `cached_entry()` in the
  same critical section as the entry, so a resample that lost the race to a
  `/reload` is unreachable rather than stale. `boot_memo` is reached only
  through the session's `boot_memo_lock` accessors (same AST gate as the
  cache), and the two locks are never nested.
- **The client mirrors `analyze.effective_alphas`** over
  `payload["explore"]["experiment"]` (raw alpha/correction/counts baked by
  `tuning/payload.py`) — keep `explore.ts#effectiveAlpha` and that block in
  lockstep (pinned by `tests/tuning/test_explore_bundle.py`).
- **The D3 calibration gate** keys by `(metric, method_config_id, EFFECTIVE
  alpha)`; on an empty `_ab_aa_runs` every Apply takes the `confirm_uncalibrated`
  path — server-enforced, client-mirrored. `abk validate` / Auto mode (M4)
  populate the rows that flip the chip to `calibrated`.
- **Committed bundles are build artifacts:** edit `web/src/**`, run
  `cd web && npm run build`, commit the changed `abkit/*/assets/*.js` in the
  same PR (CI diffs freshness, greps the §4 marker classes
  `abk-prehorizon`/`abk-insufficient`/`abk-srm-fail`, and asserts the wheel
  ships both bundles). All colors go through `TOKEN_FALLBACKS` — the CI hex
  loop rejects a page-shell hex missing from the token layer.
- **request_id stale-drop:** ids are a single global on the server; the client
  seeds from `Date.now()` (and re-seeds after a two-tab 409) — never restart
  the counter at 0/1.

### M4 validate facts an assistant must know

- **`abkit/validate/` is I/O-pure like the runner:** the engine (`panel/resample/
  inject/scoring`) touches only `abkit.stats`; the CLI
  (`cli/commands/validate.py`) resolves the cohort through
  `build_cohort_backend` (M8 — the persisted `_ab_exposures` in copy mode, the
  live assignment source in the no-copy default) and hands `load.py` the
  resulting backend; `load.py` **never writes** (a placebo split is in-memory
  only — in copy mode a persisted shuffle would clobber the real cohort; in
  the default there is no persisted cohort at all); the CLI takes the lock and
  persists.
- **Placebo source = the CALIBRATED CONTRAST's two arms, label-permuted (D1 as
  amended by m14 DEC-5)** over the real one-enumeration grid (`generate_grid` — same as driver/explore). Permuting
  unit→arm labels destroys any true effect ⇒ an exact null. Seeds are
  `derive_seed("aa", experiment, metric, method_config_id, iteration)` — byte-repro,
  no wall-clock (D13); FPR numbers are a deterministic, golden-style invariant.
- **Peeking FPR is the optional-stopping hazard, NOT the readout rule (D3):** the
  share of placebos whose CI **excludes zero at any look** (readout `_build_sig_map`
  significance, pre-horizon refusal OFF, horizon included ⇒ peeking ≥ single-look).
  The stabilized-with-persistence readout rule is the *defense* and is deliberately
  **not** what this column measures; `pipeline/readout.py` is untouched. The
  single-look FPR (horizon only) is reported beside it.
- **One row per cell at the EFFECTIVE alpha (D4/D16):** `run_id =
  "{run_stamp}:{cell_hash}"` (no `ReplacingMergeTree` collapse); the persisted `alpha`
  is `comparison_alpha ∘ effective_alphas` (the SAME resolver the chip/Apply use) — a
  re-derivation would fail `find_calibration`'s `isclose` and read `alpha_mismatch`.
  `--scoring` sets only the Recommended-row objective (the `mode` column); FPR always
  computes so the chip can light. Two-tier: main vs secondary metrics land at
  different alphas.
- **The matrix report reuses the report bundle (D10) — no third JS bundle:** the
  payload `calibration` block (`reporting/calibration.py`, guarded by
  `aa_runs_table_exists()`) fills the reserved slot; `report.ts#buildCalibrationSection`
  renders it; band colors reuse the `--abk-st-*` status tokens (no new hex). Rebuild +
  commit `report.js` on any `web/src/report/**` edit (CI freshness gate — pathspec
  `:(glob)abkit/*/assets/**`).
- **Auto mode mutates `session.aa_rows` in place (D11):** `POST /validate`
  (`tuning/server.py`, own manager under an OUTER try/finally, `'validate'` lock,
  request_id stale-drop, reduced N) greens the live chip without an explore restart;
  the Apply gate is unchanged. Bootstrap A/A stayed an opt-in follow-up (D7);
  sidedness/winsorization are arbitrated-not-implemented (D14).

### M13 STAT-1 facts an assistant must know (Holm + the FWER claim)

- **A correction scheme is compute-time or read-time, and the classification
  lives in ONE place** — `stats.correction.READ_TIME_CORRECTIONS` /
  `COMPUTE_TIME_CORRECTIONS`. Never test a scheme by NAME. Three modules did
  (`readout._build_sig_map`, `validate/runner`'s family-budget anchor, and
  `composed_significance` itself). Two of them would have handed `holm` the
  per-row CI rule — a scheme that appears to work while controlling nothing; the
  third (the A/A anchor) would have judged it against the Bonferroni composition
  ≈Σα instead of ≈α, i.e. the instrument would have called a miscalibrated Holm
  family green. The roster gate
  (`tests/pipeline/test_correction_rule.py::TestSchemeRoster`) asserts the union
  of the two sets EQUALS the `CorrectionKind` literal, that every read-time scheme
  has an adjuster that is actually reached, and that every one has an
  operator-facing LABEL — the one per-scheme map the gate itself first forgot, and
  the only one whose absence CRASHED a readout rather than degrading it.
- **BH and Holm share one body in `composed_significance`; only the adjuster
  differs** (`_FAMILY_ADJUSTERS`). The step-up/step-down arithmetic is the entire
  difference between controlling the FDR and controlling the FWER. An unknown
  scheme name still takes the compute-time branch — the config literal is the gate
  that rejects a typo, and raising here would turn a stale persisted string into a
  crashing report.
- **The FWER item moved no number, because the defect was in the CLAIM.** The
  two-tier levels are exactly those of a valid serial-gatekeeping procedure whose
  gate the readout does not enforce (deliberately — it would suppress a secondary
  metric exactly when it is most diagnostic). Main tier at α **per main
  comparison**, secondary tier at α, whole-experiment bound `(M+1)·α` — `2α` at
  the single-main-metric default, **flat in `g` and in the secondary count** and
  linear only in `M`, the number of independent ship decisions declared. `M > 1`
  is legal (the validator asks for *at least* one main metric) and the blind
  re-derivation did not consider it — the review did.
  That is now stated in [statistics-changes.md §4.3](../../docs/specs/statistics-changes.md);
  the unqualified "FWER ≤ α" is gone.
- **Holm is NOT uniformly more powerful than abkit's two-tier scheme.** Its first
  step is `α/m` over the whole family; the two-tier main tier is `α/P`. The
  two-tier looseness is what the `2α` above pays for. Holm's claim is the honest
  α, and it is uniformly more powerful than a one-step Bonferroni at that α.
- **Fork B (D7) is ratified AND disclosed.** Under a read-time scheme the verdict
  and the interval stored beside it may legitimately disagree; abkit had been in
  that position under BH since M3 without saying so. The divergence is
  **one-directional** (a family rule is never looser than the member's own raw
  alpha — pinned by `test_a_family_rule_never_rejects_more_than_the_stored_interval`),
  so the observable case is an interval excluding zero under a refusing verdict.
  `readout.evaluate()` attaches a caveat AND sets the structured
  `PairVerdict.family_divergence`: the report and the dashboard render `caveats`
  verbatim, notifications render their own sentence off the flag (a message has
  no report to click through to, and sniffing a caveat STRING is how prose
  becomes API), and `abk explore` renders neither — it never calls `evaluate`.
  The "three renderers all show caveats" shortcut was wrong in both directions
  and the review caught it.
- **The caveat is gated on the latest row being `_informative`.** A demoted row's
  reason is the small-sample gate; blaming the correction for it would be a
  different lie. (Mutation-probed: removing the gate turns the demoted-row test
  red.)
- **The readout's rationale is scheme-aware** (`_sig_phrase`/`_quiet_phrase`).
  Saying "CI excludes zero" under a family rule names a per-comparison fact as the
  reason for a family-level decision — the two can part company in both directions
  once the family moves.
- **`_ab_results.reject` is the PRE-family flag** (D12) — redocumented, never
  renamed (published BI contract). The composed decision is not persisted at all:
  under a read-time scheme it exists only at read time, and a stored copy would go
  stale the moment a metric was added or the contrast set narrowed. Two documents
  had called it "abkit's composed decision", which is the
  Grafana-disagrees-with-the-product failure this WP existed to prevent.
- **Under a read-time scheme FLAT is withheld when the pair's own interval
  excludes zero**, and its power claim carries an "optimistic" caveat. "Nothing
  rejected" stops implying "the interval covers zero" the moment a family rule
  decides, and FLAT is the one verdict that asserts absence rather than declining
  to call — the divergence caveat excuses a WITHHELD call, never an opposite one.
  The MDE behind it is solved at the row's raw alpha, which the family threshold
  is never looser than.
- **A `guardrail_correction: none` guardrail leaves the READ-TIME family too**
  (`readout._untiered_metrics` → `_build_sig_map`). D8's declaration is two halves
  — raw alpha, and out of the divisor — and at read time the family IS the
  divisor, so honouring only the first made D8 a silent no-op under BH/Holm while
  the docs promised it loosens the level for the metrics that remain. Resolve the
  declaration the way `analyze.effective_alphas` does (experiment, then project),
  never a second way.
- **A read-time family whose rows carry MIXED alphas is warned about.** The rule
  compares each member's adjusted p to that member's OWN stored alpha, so the
  family is controlled at the loosest of them. Reachable because alpha is outside
  `method_config_id`: lowering it never re-plans, and a scoped `abk run --metric …
  --full-refresh` rewrites one metric's rows at the new level.
- **`abk run` / `abk validate` print their alpha block through the one
  `_output.alpha_lines`.** Both used to print `secondary alpha: … (÷P×k non-main
  metrics)` under a read-time scheme — a divisor beside a level nothing was
  divided by. The rule that a level-printing surface must know the scheme applies
  to all three surfaces, not just the one the plan named.
- **`plan._correction_note` takes the resolved scheme as a REQUIRED argument.**
  Under a read-time scheme every level it prints is the raw alpha, so a caller
  that forgot to pass it would print the most misleading header of the three.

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

### M13 STAT-2 fact an assistant must know (the A/A sign column)

- **`fpr_negative_share` is the only column that can identify an ESTIMATOR.**
  Several relative-effect formulas share an *identical rejection set at the null*,
  so their measured FPRs agree to the last false positive — the FPR column is
  structurally blind to them. The share of false positives falling BELOW zero is
  not, and the lean it detects grows as α shrinks, i.e. it is worst in the
  corrected tier. Denominator is the HITS, not the iterations; `None` when nothing
  was significant (0.5 there would be a claim about data that does not exist).
- **It is an EXACT parity field**, not a continuous one: a ratio of two
  block-invariant mask counts. It is classified as such in
  `tests/validate/test_vector_parity.py`, whose roster gate forces every new
  `CellScore` field to be consciously classified.
- **It reaches the operator through the VERDICT** (`runner._sign_lean_note`),
  never the decision log — the M7 WP6 lesson. It is silent unless the departure
  clears two gates (≥100 false positives, ≥3 standard errors of `sqrt(0.25/hits)`)
  because a noisy claim about the estimator trains the operator to ignore it. The
  sigma form is deliberate: a fixed percentage would fire constantly on small
  cells and never on large ones.

### M13 STAT-3a facts an assistant must know (the asymmetric_ci guard)

- **Nothing may recover an SE from a CI without saying whose CI it is.**
  `sequential.se_from_ci_length`, its array sibling and `to_always_valid` all take a
  **required, keyword-only `method`**, and call the one gate
  `sequential.require_symmetric_ci`. That is a structural forcing function, not a
  convention: a new call site does not run until it names its method. The premise
  being enforced is that the interval is `effect ± z·SE` — for anything else the
  "SE" is the mean half-width over `z`, which `sequentialize` then centres a
  symmetric sequence on, with no NaN and no exception.
- **`BaseMethod.asymmetric_ci` is deliberately NOT a `ClassVar`**, unlike its four
  capability siblings. STAT-3 ships Miettinen–Nurminen as an identity-flagged
  **param** on `z-test`, so the class default stays symmetric and a class-level flag
  would sail straight through the configuration it exists to catch — a guard that
  cannot fire. A subclass narrows `self.asymmetric_ci` from `self.params` after
  `super().__init__()`; every entry takes an INSTANCE and handing a class in raises
  `TypeError` rather than being answered `False`. `driver._sequential_tau2` held only
  a class and now binds the method the way `analyze_cutoff` does.
- **There are TWELVE entry points, not the design's eleven.**
  `tuning/recompute._alpha_inverted_bounds` (explore's Tier α) never calls the
  helper — it open-codes `se = (right − left) / 2z` and re-derives a *symmetric*
  normal CI at the new α from persisted numbers, in a tier already labelled
  "approx" so the drift would not read as a fault. It takes the same refusal.
  `tests/stats/sequential/test_ci_inversion_is_the_only_entry.py` fails on any new
  open-coded inversion (a CI width divided by a **quantile** — a `/2` half-width is
  not one, and `readout`'s FLAT check and explore's `ci_half` chip legitimately do
  that) and on any guarded call missing its method; both rules are derived from the
  source and both are proven to bite on hostile fixtures.
- **An asymmetric method is not blocked — it declares `supports_sequential = False`**
  and its series stays fixed with no error, because that flag has always *meant* a
  symmetric CI and every eligibility gate already tests it. The refusal fires only
  for a method claiming both.
- **The refusal reaches the operator on each surface**: `AsymmetricCIError` is a
  `StatsError`, so validate's per-cell isolation reports a FAILED CELL carrying its
  reason (not a quietly missing sequential column), `abk run` fails the experiment
  with the message on the outcome, and explore raises out of the recompute.
- **A test that flips a method capability must patch `get_method_class("t-test")`,
  never an imported `TTest`.** `tests/stats/test_registry_factory.py` reloads the
  ttest module, after which the imported symbol is an object the registry no longer
  resolves to — invisible when the test file runs alone, a failure two suites later.

### M13 STAT-3 facts an assistant must know (the score proportion interval)

- **`interval: pooled | score` on `z-test` changes the INTERVAL and nothing else.**
  The p-value branch is untouched code, because dropping MN's `N/(N−1)` factor
  (Farrington–Manning, D11) makes `Z(0)` the pooled z the p-value already computed.
  So "no p-value moves" is an equality assertion in the tests, not a tolerance one —
  and it must stay that way: applying a variance correction factor to the interval
  alone breaks the coherence at a relative `1/(2N)` from the boundary, which is the
  one failure the whole construction exists to prevent.
- **The math is ONE pure module** (`abkit/stats/proportion_score.py`), array-in /
  array-out; the scalar entry wraps its four counts in a **length-1 batch**. That is
  why scalar↔batch parity is an equality and not an rtol — there is no second
  transcription to drift. `test_ztest_parity` is parametrized on `interval` for
  exactly that reason; do not "optimise" the scalar path into its own arithmetic.
- **The closed-form constrained MLE is a SEED, not the answer.** The published
  trigonometric cubic root loses ~1e-12 to cancellation, and it does so on the
  sparse tables the score interval is FOR (the root is small relative to
  coefficients of order `N`). Newton on `dℓ/dp̃₁` — ratios, not differences of large
  numbers — brings it to ~1e-16. `MLE_NEWTON_STEPS = 0` is a live mutation probe:
  five tests go red.
- **The reference for the MLE is the LIKELIHOOD, never a second root-finder.** Two
  wrong references were tried first and both are instructive: a bisection on the
  score equation converges to the wrong endpoint whenever the maximum sits ON a
  feasible boundary (any empty cell), and a golden-section search over the
  likelihood is derivative-free, so it cannot beat `√ε ≈ 1e-8` — it *looked* like
  evidence against the closed form. The objective test (the root beats its
  neighbours and both endpoints) is also the ONLY one that catches a transposed
  cubic coefficient, because that error vanishes at `δ = 0` and the coherence and
  null tests sail past it.
- **Endpoints come from a fixed-iteration bisection over the FEASIBLE range**, never
  a tolerance loop and never an expansion scan. Fixed work is what gives byte
  reproducibility (the M7 D13 discipline). The ratio scale searches
  `v = θ/(1+θ) ∈ (0,1)`, which maps the whole positive line into a bounded bracket,
  so `θ → ∞` needs no cap. **A root-find that finds no crossing lands on the
  feasible boundary** — that IS the derivation's required fallback, not an error
  branch, and it is what makes `θ_L = 0` (an empty treatment arm cannot exclude a
  −100% lift) and `[−1, 1]` real answers instead of NaN.
- **`supports_sequential` is the WRONG vehicle for a param-switched refusal, and
  the reason is narrower than it first looks.** Of its eight readers, FIVE take the
  `ClassVar` off the class (`plan`, `recompute`'s `av_pairs`, `analyze`, `driver` ×2)
  and would be blind to a per-instance narrowing; the three in `validate/scoring.py`
  read the bound INSTANCE and would see it. Do not repeat the overbroad form of this
  claim — the three that would have seen it are exactly the ones that mattered, and
  believing otherwise is what left `abk validate` unguarded. The refusal therefore
  ships where the contradiction is STATIC: `sequential.enabled` + an asymmetric
  interval is a **level-2 config error** naming both knobs, refused with the SAME
  sentence at the explore knob state and at the explore Apply seam (one helper,
  `config.validator.asymmetric_interval_conflict` — a rule spelled differently per
  surface is a rule an operator cannot learn once). The explore refusal is decided
  off the experiment's `sequential.enabled`, never off the baked rows: a toggle
  flipped but not yet re-run leaves every row `fixed`, so a row-based test would let
  Apply write the pair `abk run` refuses. `AsymmetricCIError` is the backstop under
  all three, and its explore test is now a DIRECT call on `_alpha_inverted_bounds` —
  the caller skips the tier, so a guard nobody can reach is a guard nobody notices
  deleting.
- **`abk validate` DEGRADES, it does not refuse — STAT-3a's contract is amended
  here.** `_cell_tau2` is the first substantive statement of BOTH scoring engines
  and runs unconditionally (the D8 peeking column is measured side-by-side even with
  `sequential.enabled` off), so a refusal there fails EVERY cell of the comparison.
  A failed cell carries no FPR, `find_calibration` counts only successful rows, and
  explore's D3 chip would sit at `uncalibrated` forever — with the command it names
  being the one that cannot clear it. The gate is therefore `not
  supports_sequential OR asymmetric_ci → no sequential column`, exactly what
  bootstrap already gets, and the skip NOTE names which of the two reasons applied
  (one helper for both engines; "τ² could not be anchored" is false here and would
  send the operator to look at their data).
- **Explore's α tier answers with a GAP for an asymmetric method**, not an "approx"
  point, and the gap is REPORTED in `engine_warnings` — a chart that quietly loses
  points is the one degradation this engine must never do silently. Tier E is tried
  first and reconstructs an ordinary fraction row exactly, so in practice the gap is
  rare; it is NOT universal, because `_invert_fraction` refuses a degenerate row
  (`p ∈ {0, 1}` ⇒ `std = 0`) — which is precisely the boundary table STAT-3 made
  reportable. The guard also sits BELOW the NULL-row pass-through, whose contract is
  that an H5-NULLed row rides along under ANY same-identity knob state.
- **The `±CI` chip renders `[low, high]` for an asymmetric interval.** The server
  sends the SHAPE (`ci_symmetric` + the bounds), not a formatted string; `ci_half` is
  half the interval's WIDTH and is a `±` radius only when the interval is centred.
  The report, the dashboard and the notifications already rendered bounds — explore
  was the one surface that would have contradicted the rule this WP itself wrote
  into the packaged operator docs.
- **`abk plan` is the third surface that must know the estimator** (STAT-1's rule
  about levels, applied to intervals): it suppresses the ASN, because `abk run`
  refuses that mode, and says its sizing is Wald-based. §6(b) is measured, not
  assumed: the score and Wald half-widths differ by `C·z²/n_arm` with C stable in n
  to three digits — 4.01 at a 5% baseline, 0.060 at 30%. The bind that resolves the
  interval shape also makes `abk plan` the first surface to validate method params
  at all.
- **The relative branch keeps H5.** A lift over a zero baseline is undefined
  whatever the interval method, so the double-empty table's headline improvement
  (`p = 1` beside the Wilson zero bound `±z²/(n+z²)` instead of a NaN row) is
  visible under `test_type: absolute` only.
- **The identification rule WARNS and never suppresses**, and it is stated in
  CONVERSIONS: the half-width law `z·√(1/x₁ + 1/x₂)` reads counts, so ten times the
  traffic at a tenth of the rate buys nothing. It fires only under `interval: score`
  — a warning is a persisted cell, and `0.8.0`'s byte-compatibility claim covers the
  whole row, not just the numbers in it.

### M13 STAT-4 facts an assistant must know (the Fieller relative interval)

- **`interval: delta | fieller` is one shared `ParamSpec` adopted by FIVE methods**
  (`t-test`, `cuped-t-test`, `paired-t-test`, `paired-cuped-t-test`, `ratio-delta`)
  and dispatched in ONE place — `stats/relative_interval.py`'s
  `relative_normal_test` / `relative_normal_test_array`, which replaced the
  `relative_delta_effect` + `normal_test` pair each method used to compose itself.
  `z-test` is deliberately NOT an adopter: STAT-3's ratio-scale score interval is
  the exact analogue for proportions, and Fieller would be a normal-theory
  approximation of it. The roster is DERIVED from the registry in the test, so a
  sixth adopter cannot go untested.
- **The p-value moves under `fieller`, and that is the change.** It becomes the
  ABSOLUTE comparison's p-value bit-for-bit (same expression, same operand order —
  the test asserts `==`), because "θ = 0" and "μ₂ − μ₁ = 0" are one hypothesis and
  Fieller inverts that test: `0 ∈ set ⟺ C ≤ 0 ⟺ |a| ≤ z√V_a`. Keeping the Wald p
  beside an inverted-test interval would have rebuilt the incoherence the WP
  removes. The reported LIFT is untouched — Fieller's `R̂·g/(1−g)` centre shift
  belongs to the confidence set's geometry, not to the estimator.
- **The defect delta has is ONE-SIDED, and that is why STAT-2 shipped first.**
  Two-sided coverage is nominal (0.0495) while the tails are 0.0168/0.0327 at a
  control-mean CV of 5% — and every abkit verdict is a one-sided claim. The
  imbalance does not depend on the true effect, so an A/A run at the null measures
  the live experiment's error faithfully **and still reports "calibrated"**: the
  FPR column reads 0.0498 for delta and 0.0499 for Fieller. `fpr_negative_share`
  is the column that can tell them apart (0.66 vs 0.50, matching the derivation's
  `0.5 + φ(z)z²·CV₁√w₁/α` to 0.005).
- **An unbounded answer is reported as MISSING BOUNDS, never as a wide interval.**
  `g = z²V̂_b/b² ≥ 1` means no bounded confidence set for a ratio exists at that
  level (Gleser–Hwang: guaranteed coverage *requires* unbounded sets with positive
  probability, so delta's always-finite interval has guaranteed coverage zero).
  The effect and the p-value still ride; `readout._informative` already treats
  NULL bounds as a gap. The disclosed cost: such a comparison can reject on the
  absolute scale and not be called a WIN.
- **An unbounded row is the first row that carries a valid p-value with NULL
  bounds** — before STAT-4 the two were always NULL together. `_informative` keys
  on the bounds, so it is skipped; under a COMPUTE-time correction that is right
  (it cannot exclude zero), but under BH/Holm it also leaves the family and
  shrinks `m` for its siblings, which is the anti-conservative direction. Pinned
  as behaviour (`tests/pipeline/test_fieller_interval_end_to_end.py`), not fixed:
  relaxing `_informative` is a readout-wide semantics change — the stabilization
  scan reads the same predicate — and is STAT-6's to weigh.
- **Five causes of missing bounds, five sentences.** H5-undefined denominator,
  H5-unstable, degenerate variance, unbounded (`A ≤ 0`), and EMPTY (`A > 0` with
  no crossing — reachable only through a non-PSD moment triple, i.e. the same
  mixed-ddof anomaly `normal_test` reports as a negative variance). The
  unbounded-vs-empty split is decided through the exported
  `relative_interval.leading_coefficient`, never by re-deriving `b² − z²V_b` at
  the call site.
- **`interval: fieller` beside `test_type: absolute` is REFUSED at construction.**
  Declared on the spec (`ParamSpec.relative_only`) and enforced once in
  `BaseMethod._validate_shared_params`. The param is identity-bearing, so an inert
  acceptance would fork `method_config_id` and split a published series for no
  numeric reason — the STAT-1b silent-no-op failure in miniature.
- **`ParamSpec.asymmetric_values` is where `asymmetric_ci` now comes from.** STAT-3
  resolved the flag in `ZTest.__init__`; with a second param-switched interval
  across five classes that becomes five copies of a knob-dependent fact.
  `BaseMethod.__init__` folds every spec's declaration into the bound instance, so
  the whole STAT-3a surface (level-2 config error, `abk validate`'s omitted
  sequential column, explore's α-tier gap, the `[low, high]` chip) follows with
  **no new surface code** — verified by adding a real-config leg to
  `tests/validate/test_asymmetric_ci_refusal.py`, whose earlier probes could only
  `setattr` the flag because no value method could declare it.
- **`abk plan`'s sizing is CLOSER under Fieller, not further.**
  `get_ttest_mde`'s relative branch sizes the absolute difference and divides by
  the control mean — the null-variance rule, which is Fieller's own rejection
  boundary. So the planner has disagreed with the DEFAULT all along. The
  asymmetric-interval note therefore claims a difference in **half-widths**
  (`O(z²/N)`, true for both inverted intervals) rather than "the two rules
  differ", which was never true for Fieller.
- **The textbook `s = B + sign(B)√disc` root pairing is deliberately NOT used**,
  and the discriminant's cancellation-free form deliberately IS. Both were
  measured: the pairing buys nothing (2.3e-15 vs 3.3e-15 relative to the interval
  width, and it is the worse of the two in three of four probed regimes), while
  the naive `B² − AC` costs a factor of 30 and would cross rel-1e-9 at
  `|z_stat| ≈ 10⁴`. The keeper has a Decimal-referenced gate; the dropped one had
  no test that could justify it, which is why it is gone rather than commented.

### M13 STAT-6 facts an assistant must know (the exit gate)

- **A byte-compatibility gate must compare against the RELEASE, not against
  HEAD.** `tests/e2e/_m13_baseline.py` runs unmodified in a `v0.7.0` worktree —
  which is only possible because the scaffold assets and `tests/_helpers/` are
  byte-identical between the two, a fact the file states and that was *checked*,
  not assumed. Regenerating the golden from HEAD would make the gate compare
  HEAD with itself (the M10 window-golden discipline). The comparison is
  discrete-exact / continuous-at-rel-1e-9 / JSON-parsed **even though the two
  surfaces are byte-identical on one machine**: byte reproducibility holds only
  under a fixed BLAS configuration (M7 D13), and CI is not that machine. Rows
  are ordered by a DISCRETE key for the same reason — sorting by whole-row
  content would let a last-ULP difference reorder the list and compare
  mismatched pairs.
- **Adding a column to `_ab_experiments` is THREE edits, and the catalog writer
  is the one that gets forgotten.** The model (`tables.py`), the emitter
  (`ExperimentConfig.catalog_record`), and `_ExperimentsMixin._EXPERIMENT_FIELDS`
  — whose projection is a **whitelist**, so a missing field is dropped in
  silence. STAT-1b did the first two; `contrasts` shipped unwritten and the docs
  describing it were ahead of the code. `upsert_experiment` now refuses a record
  carrying fields it would drop (the check `save_results` has always made in the
  other direction), and `test_every_catalog_record_key_is_a_column` is a real
  three-way EQUALITY — its previous form asserted one containment while its
  docstring claimed all three.
- **An additive column must be nullable OR defaulted, and a `String` column is
  neither by default.** `ensure_columns` refuses a NOT-NULL/no-default addition
  on every backend, so `ColumnDefinition("contrasts", "String")` would have made
  the first `0.8.0` run of every installed project fail with a "drop and
  recreate" instruction — for a column whose own comment promised it needed
  none. `default="all_pairs"` fixes it and is factually right for historical
  rows (the knob did not exist before `0.8.0`). The in-memory fake now models
  DEFAULT read-back, so a test cannot pass against semantics no backend has.
- **A defaulted `String` column MUST carry `max_length`.** MySQL maps an unsized
  `String` to `TEXT`, and MySQL rejects a **literal DEFAULT on TEXT** (error
  1101) — so the fix above would have turned a broken migration into a broken
  `CREATE TABLE`, on the one backend this repo has no container for. Sized ⇒
  `VARCHAR(n)` ⇒ legal. PostgreSQL has no such restriction, which is why the
  gate (`tests/database/test_sql_managers.py::TestDefaultedColumnsAreDialectSafe`)
  is **dialect-keyed** rather than banning TEXT everywhere, and derives its
  column list from `INTERNAL_TABLES`.
- **A complete-null family sweep cannot separate Holm from one-step
  Bonferroni** — "at least one rejection" is `min p ≤ α/m` under both, since
  Holm's first step IS the one-step level and no later step is reached
  (measured identical to the last digit at 20 000 iterations). The power claim
  is only measurable with true effects present, where Holm's family error over
  the surviving nulls reaches α and the one-step rule stops at half of it. The
  exit-gate sketch's own item ("Holm's FWER ≈ α") would not have caught this: a
  one-step rule satisfies it too.
- **The new-number goldens anchor on a DIFFERENT ALGORITHM**
  (`tests/golden/m13_reference.py`): `brentq` on the constrained likelihood and
  on `|Z| = c` for the score interval, `numpy.roots` for Fieller, the step-down
  definition for Holm — each case asserted against both the reference and a
  literal, because a reference living in the test tree can be edited alongside
  the engine. Boundary tables are deliberately absent: both references are
  root-finders, valid only where the constrained maximum is interior, and the
  objective-function KATs in `tests/stats/` are what covers those.
- **The batch A/A revalidation is a committed, re-runnable artifact**
  (`docs/research/2026-08-m13-revalidation/`): the script, its raw JSON, and the
  report. Its two instrument-level readings: `interval: score` is invisible to
  the FPR column *by construction* and shows up in COVERAGE (relative scale
  90.7% → 93.3% against a nominal 95%), and `interval: delta` is invisible to
  BOTH two-sided columns while two thirds of its false positives fall below zero
  — the blindness STAT-2 exists to fix, reproduced end to end.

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

### M14 DEC-2 facts an assistant must know (the decision layer)

- **`evaluate()` verdicts every DECLARED pair, and `PairVerdict.role` says
  which is which.** `vs_control` is a ship decision; `treatment_pair` is
  evidence about two treatments and says nothing about either against the
  baseline. A `WIN` on `(B, C)` means "C beat B in the desired direction",
  never "ship C" — and the distinction is a FIELD because three renderers need
  it (the STAT-1 `family_divergence` lesson: a fact several surfaces need is
  API, not something each re-infers from `name_1 == control`).
- **`_pair_verdict` is reused with ZERO decision-logic changes** — it never
  needed the first arm to be the baseline. Its parameters were renamed
  `control`/`treatment` → `name_1`/`name_2` (and `_guardrail_statuses`'s with
  them), because a parameter called `control` holding a treatment is a name
  this codebase does not keep.
- **Verdict ORDER is load-bearing.** Every control-anchored verdict comes
  first, in the exact sequence `0.8.0` emitted them, then the treatment pairs —
  so the `0.8.0` list is a literal PREFIX. That is what keeps `verdicts[0]` on
  the same pair even when a declared `assignment.control` puts a treatment pair
  FIRST in `contrast_pairs()`. Since DEC-4 that is no longer the dashboard
  headline, but the order is load-bearing twice over: `ship_decisions` yields a
  literal `0.8.0` prefix, and `_headline_verdict` falls back to `ship[0]` when
  no arm won.
- **The read-time family does not move, structurally.** `_build_sig_map` is
  built from ROWS, and the treatment-pair rows were already in it under
  `all_pairs` — so verdicting a row already in the family cannot move a
  threshold. Verified by diffing `evaluate()` against a live `main` module
  across 8 configurations: every control-anchored verdict identical field for
  field, `rationale` and `caveats` strings included.
- **THREE surfaces had to be held control-anchored in the same WP**
  (`notify/dispatch.py`, `reporting/builder.py`, `tuning/overview.py`). All
  three iterate `readout.verdicts` unconditionally, so without the filter a
  three-arm experiment would have tripled its notification volume (and minted
  dedup state rows for pairs nobody asked about) and rendered a `WIN` on a
  `B vs C` card as a ship recommendation — on the report AND in explore's
  Review mode, which renders every matching verdict. Their own pre-existing
  tests caught it: 10 failures in exactly those three places.
  **DEC-3 released the `reporting/builder.py` one and DEC-4 released the rest**
  — do not re-add a filter in either place, it would silently undo the WP.
  What survives is not a hold: `overview.py` still narrows to ship decisions for
  the HEADLINE candidates and the row's `guardrail_regressed` OR (a regression
  between two treatments says nothing about harm relative to control), and
  `notify/dispatch.py`'s filter is permanent under D7 — a treatment pair is
  evidence, and a three-arm experiment must not triple its message volume.
- **`guardrail_policy: block` does not cap a treatment pair**, and the reason
  is not taste. The cap fires on WIN and never on LOSE, while "B is ahead of C"
  is a WIN stored one way and a LOSE stored the other — so leaving it on made
  the rollup's separation claim depend on the ARBITRARY declaration order of
  the arms. Measured: identical data and an identical guardrail regression gave
  `separated` under one `variants` order and `co_leaders` under another.
- **`_leader_beats` reads the VERDICT WORD, not raw significance** — the word
  already carries the SRM gate, the pre-horizon refusal, the demotion gate, the
  stabilization scan and the family rule, so re-deriving from signs would be a
  second, looser decision rule for a pair whose verdict is sitting right there.
  It takes no `desired_direction`: `_pair_verdict` has already resolved the
  word against it, and applying it twice flips the answer on a `decrease`
  metric.
- **The rollup classifies each other arm into THREE states, not two**: beaten,
  undecided (we looked, they did not separate) and **untestable** (no rows, a
  demoted latest look, or pre-horizon). Collapsing the last two reported
  measured non-separation about a pair nobody compared — reachable with no
  config edit, since the treatment pair holds the two smallest arms and demotes
  first. `untested` outranks `co_leaders` when both apply.
- **`PairVerdict.judged` is what makes that possible.** It is the same flag the
  Fork B caveat is gated on (`family_consulted` — set immediately before the
  significance rules run), exposed: "the rules ran", whatever they concluded. A
  quiet-but-underpowered INCONCLUSIVE is judged; an SRM-gated one is not. The
  alternative was reading `rationale` STRINGS, which is how prose becomes API.
- **`separation` has a FOURTH state, `no_leader`**, which the design's table did
  not have. Without it the commonest experiment in the world — nobody won —
  reads `separated`, because `indistinguishable` is empty. `untested` would be
  the opposite lie.
- **A rollup never speaks over a gate.** Under a failed SRM gate it names the
  gate instead of reporting "no arm beat control"; pre-horizon it says nothing
  could be judged yet. That is the DEC-1 `_srm_from_series` failure mode one
  level up — a broken assignment reading as an ordinary null result.
- **`losers` and `indistinguishable` are disjoint by construction.** An arm the
  baseline beat is not a candidate for leadership, and listing it as an
  unresolved co-leader put the same arm in both fields of one payload — two
  fields of one rollup contradicting each other, which no renderer can paper
  over.
- **The unreachable control-pair guard RAISES.** `(control, treatment)` is
  always in `contrast_pairs()` (enumerated over 2–5 arms × every declaration ×
  both `contrasts` values), so a `continue` there would drop a ship decision in
  silence and shift the dashboard's headline to another pair.

### M14 DEC-3 facts an assistant must know (the report reads the decision layer)

- **Opening the payload opened THREE readers, not the one the WP is named
  after.** `payload["verdicts"]` is read by `report.ts`, by `tuning/payload.py`
  (the report payload rides into the cockpit VERBATIM — except this key now) and
  by `cli/commands/run.py`'s `Report →` line. The latter two print the verdict
  WORD with nothing beside it, so both hold at control-anchored through the one
  `reporting.builder.ship_decisions` until DEC-4. This is DEC-2's
  three-surfaces lesson one level down; the payload keys added are `role` on
  every verdict plus `rollups` and `leaders_agree`, all ADDITIVE (no
  `PAYLOAD_VERSION` bump — the `contrasts`/`control` precedent).
- **`ship_decisions` is the one place the rule is written FOR A BAKED PAYLOAD,
  and it is honor-system.** `tuning/overview.py` and `notify/dispatch.py` filter
  `PairVerdict` OBJECTS off the readout instead (DEC-2's holds) — two forms, two
  types, and unlike `grid()` / `contrast_pairs()` / `ExperimentConfig.control`
  there is no AST gate. An absent `role` reads as `vs_control`: every payload
  baked before `0.9.0` is control-anchored by construction.
- **A seam is only a hold if the surface still CALLS it.** Reverting
  `_emit_experiment_report` to the pre-DEC-3 inline join left all fifteen CLI
  tests green, because they exercised the extracted `_verdict_note` directly.
  The DEC-1 lesson restated: a rerouted surface owes a behavioural assertion at
  the surface (here, a monkeypatched sentinel asserted on the printed line).
- **`isMultiArm(payload)` is the ONE gate behind every DEC-3 affordance** — the
  overview, the pair selector, the evidence group and the leaders chip. Four
  ad-hoc gates left the §0.2 two-arm claim resting on a coincidence in one of
  them (the selector's `blocks.length > 1` is false at two arms anyway) and on a
  derivation in another (a `treatment_pair` verdict cannot exist below three
  arms). `leaders_agree` is why the gate is not decorative: with two main
  metrics and two arms both rollups name the same single treatment, so the chip
  would fire on a tautology, on a page `0.8.0` rendered without one.
- **"Byte-identical at two arms" means the rendered DOM, not the file.** The
  payload gains keys and the injected stylesheet grows, so the baked HTML
  differs; what was measured (same payload through the `main` bundle and this
  one) is that `mount.innerHTML` is character-for-character identical and every
  `0.8.0` payload field reproduces. DEC-6's gate must be written that way.
- **The renderer must not re-word a decision the readout already worded.** A
  static separation label mapped `no_leader` to "no arm beat the control" — but
  that state also covers a FAILED SRM GATE and "nothing judged yet", each worded
  differently by the readout precisely because a rollup must not speak over a
  gate. The chip now NAMES THE STATE and is suppressed when there is no leader;
  the claim is `rollup.rationale`, rendered verbatim. Same rule, second
  instance: `indistinguishable` merges "compared and undecided" with "could not
  be compared", so its members are tagged **`not separated`**, never
  `co-leader` — which would assert measured parity about a pair nobody
  measured. (Named limitation: the payload cannot express that split.)
- **The arm table does not rank.** `desired_direction` is deliberately not in
  the payload; a renderer sorting by effect would put the leader LAST on a
  `decrease` metric. Declaration order, with the leader named by its chip.
- **The pair selector's default falls back to whatever HAS data.** DEC-1's
  documented window — a control declared on a running experiment — leaves every
  control-anchored pair present-but-EMPTY while the old treatment pairs hold the
  series, so an orientation-only default opened three empty boxes and hid three
  real charts.
- **A hidden canvas fits to zero, and jsdom cannot see it.** Revealing a block
  re-fits the charts it owns (tracked by the `charts.slice(first)` each block
  appended). jsdom has no 2D context, so the whole suite takes the fallback path
  and `charts` is EMPTY — deleting the re-fit left every test green. The gate is
  `renderWithCanvas` in `web/test/smoke.mjs`, which stubs the context and a
  layout where a canvas under a `hidden` ancestor measures zero.
- **A report gets printed.** `hidden` blocks and collapsed `<details>` do not
  reach paper, and before DEC-3 nothing on the page could hide a CHART — an
  `@media print` rule reveals both, because the interactive default is about
  scrolling, not about what the document contains.

### M14 DEC-4 facts an assistant must know (the other surfaces)

- **The dashboard headline is a ROLLUP, and the pair behind it is the leader's
  own vs-control verdict.** `readout.verdicts[0]` is dead as a headline — at
  three arms it presented an arbitrary arm as the experiment's result on the
  project-level cockpit. Config order stays the METRIC convention (D2 refused to
  invent a metric priority, so no "worst-of" rule across metrics is available);
  what changed is which ARM inside that metric answers. Every stat cell follows
  it, the sparkline and the demotion chip included — the mutation that left them
  on `ship[0]` survived 769 tests before the review.
- **The row's multi-arm gate counts DISTINCT TREATMENTS among the ship
  decisions.** Testing for a `treatment_pair` verdict is WRONG: under
  `contrasts: vs_control` no such pair is ever computed, so a three-arm row
  would move its cells to the leader while rendering nothing that says which arm
  they belong to. The report and the CLI gate on `arms.length`; the row has no
  arm count, and the treatment count is the exact, config-independent
  equivalent.
- **`guardrail_regressed` stays ORed over the SHIP decisions only**, and
  `leader`/`separation` on the row describe the HEADLINE metric — the same
  scope as `rationale`/`caveats`, so every top-level cell talks about one thing.
  `rollups` carries the rest.
- **The dedup signature is a TRIPLE now**, and both halves of the third term are
  deliberate. `rollup_signature` includes the LEADER only when the rollup
  `separated` it: the leader is a raw argmax, the one term the stabilization
  scan does not smooth, so under `co_leaders` — where the rollup is *saying the
  arms are indistinguishable* — keying on which polled higher flips the
  signature on about half the runs of a genuinely tied pair.
- **A state row written before `0.9.0` DROPS the term.** Every `0.9.0` readout
  signs a non-null rollup and every stored row holds NULL, so a naive comparison
  makes the first upgraded run re-announce 100% of the dedup population, most of
  it textually identical to what was already delivered. The next announcement
  writes a signature and dedup resumes at full strength.
- **`arm_count` gates the channel line and lives on the payload**, so all nine
  channels get it from `build_context()` — the NTF-4 rule that content comes
  from `build_context`, never from a donor-shaped alert object, paying off
  again. `rollup_rationale` rides too, because `no_leader` covers three facts
  and a channel that synthesized prose for it said "No arm beat the control" to
  every young three-arm experiment. The whole line is suppressed under a failed
  SRM gate: `srm_flag` is the experiment-wide gate while a verdict is judged on
  its own pair's latest row, so a leader CAN be named while the gate is red.
- **The rollup on a message is the verdict's OWN metric** (`_rollup_for`), never
  the experiment's first — a message about `orders` carrying `revenue`'s leader
  would name an arm the reader cannot find in the numbers beside it.
- **Explore's verdicts and rollup are BAKED** — the report payload rides into
  the explore payload at page build, so they do not follow a knob turn while
  every chart on the page does. Review is the one panel where a live knob and a
  stale recommendation sit inches apart, so the PAGE says so, not just the
  source. `tuning/payload.py` must never re-acquire a `ship_decisions` filter.
- **Remembering the pair-selector INDEX is remembering the pair.** `builder.py`
  computes `contrast_pairs()` once per experiment and hands the same ordered
  list to every metric entry, so index i is the same `(c, t)` everywhere in one
  payload. The clamp on metric switch defends that invariant, not an observed
  shape.
- **The CLI line is the rollup, not the words.** Per-pair verdicts with an arm
  suffix do not survive a legal config: `ship_decisions` is metric-blind, so at
  two main metrics the same arm prints twice with contradictory verdicts, and at
  five arms the line passes 160 characters.
- **A `var(--abk-*)` reference nothing defines is invisible to every other
  gate**, and in a SHORTHAND it drops the whole property rather than one colour
  — the `arm vs arm` pill lost its box that way. `tests/tuning/
  test_brand_token_references.py` is the gate; two invented tokens shipped in
  one WP before it existed.

### M14 DEC-5 facts an assistant must know (the supporting instruments)

- **The A/A placebo is the calibrated CONTRAST, not the cohort.** Pooling every
  arm sized a design nobody runs: at three even arms 1/3-vs-2/3 over three arms'
  units against a live 1/2-vs-1/2 over two. The FPR column is blind to it (a
  null is a null at any n) and power/achieved-MDE are not — one column wide, and
  it is the column the Recommended row reads. The STAT-2 lesson in a second
  place: an instrument can be blind along one axis while wrong along another.
- **This is M14's ONE exception to "no persisted number moves."** Multi-arm
  `_ab_aa_runs` power/achieved-MDE/coverage change. It is an INSTRUMENT reading,
  not a `_ab_results` number and not a method's math, so no `ALGORITHM_VERSION`
  applies — but a CHANGELOG entry does, and it says so plainly.
- **`calibrated_contrast()` is a SELECTOR, not a fourth factory** — it picks one
  pair out of `contrast_pairs()`, never enumerates, so the STAT-1b AST gate has
  nothing to say. Not `contrast_pairs()[0]`: with a late-declared control that
  entry is a treatment pair.
- **The arm filter preserves `variants()` order, not `arms` order**, and
  `_share_a`'s denominator is the pair. Both exist so a two-arm run is unmoved,
  and at two arms the pair IS the split — the byte-identity claim rests on that
  coincidence, so assert it rather than assume it.
- **The disclosure rides the VERDICT and is silent at two arms** (the M7 WP6
  lesson again). Silent because `_ab_aa_runs.verdict` is PERSISTED: leaking the
  suffix at two arms moves a `0.8.0` string, and the mutation that did so
  survived the whole suite before the review.
- **The calibration LOOKUP does not know about the pair.** A `0.8.0` multi-arm
  green row still matches and still lights explore's D3 chip, on numbers measured
  for a design the engine no longer runs. Re-run `abk validate` after upgrading.
  *(DEC-5 recorded this as "`cell_hash` does not know about the pair" — true, but
  not the cause: `find_calibration` matches on `(metric, method_config_id,
  alpha)` and never reads the hash, so widening it fixes nothing. See the DEC-6
  facts below for the decision and the real fix's shape.)*
- **`abk plan` sizes the RATIO, not the arm.** `achievable_mde`/`achieved_power`
  come off `moments.observed_ratio` and never see `plan_ratio`, so only
  `required_n` is that contrast's — printing the others per pair was the
  headline's number under another pair's name. The collapse test is on the
  RATIOS: with no target MDE every `required_n` is `None`, and a numeric test
  called a 60/30/10 split "even".
- **A plan can be ✓ powered on its headline and unpowered on a declared
  contrast.** Each line carries its own flag, and the binding contrast is named
  beside the runtime it does not describe.
- **`srm_culprit` is a DECOMPOSITION, never a second gate**, and it is
  **chi-square only**: the sub-day e-process flag is a running MAX over earlier
  looks, so decomposing the CURRENT counts of a since-rebalanced cohort named an
  arm at noise magnitude in the OPPOSITE direction, as the diagnosis.
- **A Pearson residual is not a z-score.** Its null sd is `√(1−p)`, so the "σ"
  the first draft printed overstated by up to 30%; the ~N(0,1) quantity is the
  ADJUSTED residual, which under a strongly uneven declared split can name a
  DIFFERENT arm (~14% of imbalanced draws). Named follow-up, not a silent swap.
- **Three surfaces read one server-computed culprit** (report, explore, CLI) —
  the DEC-2 `role` rule. **The dashboard is the exception, structurally**: its
  row reads `_ab_results`, whose `size_1`/`size_2` are metric units (trials, for
  a fraction metric), so a culprit derived from them would be a second diagnosis
  that can contradict the report.

### M14 DEC-6 facts an assistant must know (the exit gate)

- **`tests/e2e/_m14_baseline.py` runs UNCHANGED in a `v0.8.0` worktree**, which
  is the whole reason the gate can compare against the release instead of against
  HEAD (the STAT-6/M10 discipline). It uses only entry points whose signatures
  are identical at both ends (`run_experiment`, `build_report_payload`,
  `build_experiment_row`, `dispatch_experiment_signals`, `run_validation`,
  `evaluate`, plus the session/factory helpers `load_session`,
  `build_explore_payload`, `aa_run_records` and `ChannelFactory` — checked, not
  assumed: none of them moved a `def` line), reads no field M14 added, and seeds its own per-arm lifts rather
  than calling `synthetic_ab.seed_all_events` (which lifts only the arm literally
  named `treatment`). **Regenerate the golden ONLY from a released checkout.**
- **"Byte-identical" is the WRONG claim for a rendering surface, and the gate says
  so in code.** `assert_reproduces` demands that every `0.8.0` field reproduce and
  that the ONLY differences be an enumerated set of added paths
  (`ADDED_TWO_ARM`, normalised so `verdicts[3].role` and `verdicts[0].role` are
  one entry). A second test asserts every declared addition is actually PRODUCED —
  otherwise the set is a wish list, the DEC-3 dead-hold failure one level up.
- **An ADDED key is exempt from value comparison, so every added path must DECLARE
  its expected value** (`ADDED_VALUES`, with a roster test that fails on any path
  declaring neither a value nor a structured assertion). Three paths were free
  before that: `_ab_experiments.control` could name the LAST arm to BI,
  `report.control` could print `control: treatment` above pair blocks reading
  "treatment vs control" (the DEC-1 header lie, restored), and
  `report.srm.culprit` could name a nonexistent arm on a GREEN gate. Any future
  key added to a rendered surface owes the same.
- **The gate pins every LIST's length, because a per-item assertion cannot see a
  doubled or filtered list.** Deleting DEC-2's `role == "vs_control"` filter from
  `dispatch` — the entire content of D7 — left all 27 tests green (12 messages
  instead of 6); so did `treatment_pairs + treatment_pairs` (18 verdicts instead
  of 12). The four-arm verdict lists are compared as a PREFIX, which is also the
  only thing anywhere that pins DEC-2's ordering rule.
- **The cockpit is a RELATION to the report payload, not a document.**
  `build_explore_payload` returns `dict(report_payload)` plus one `explore` key,
  so capturing `explore["explore"]` captures the one subtree M14 never touches —
  and a `ship_decisions` filter re-added in `tuning/payload.py`, which the rules
  above forbid in italics, passed the whole gate while every arm-vs-arm card
  vanished from Review mode. The capture records the PASS-THROUGH (which report
  keys arrived intact) and the cockpit's own verdict list. Third instance of the
  DEC-4 lesson: explore is the surface whose behaviour deletions survive.
- **A capture is only coverage if something READS it.** The four-arm half captured
  seven surfaces and compared three; `report`/`notify`/`explore`/`_ab_experiments`
  were dead weight in a 1 MB fixture, hiding α = 0.5 on every four-arm
  notification and a reverted `guardrail_regressed` scope. A test now asserts the
  capture's key set equals the compared set.
- **A gate must run the CONFIGURATION its claim is about.** §0.2 point 1 is stated
  about `benjamini_hochberg`/`holm`, and the fixtures took the default
  `bonferroni` — where the family is resolved at COMPUTE time and no read-time
  family exists at all, so the claim was measured exactly where it is trivially
  true (and both read-time caveats were unreachable, which is why every golden
  verdict carries `caveats: []`). There is a `four_arm_bh` capture now.
- **"Both inside the budget" is not "the column did not move."** At 300 A/A
  iterations the two arm counts' FPRs differed by 2.4 σ on nothing but the draw
  and crossed the budget, so the gate reported an inflated instrument for a
  correct engine. The assertion is `|Δ| < 3σ_diff` with `σ_diff = √2·√(α(1−α)/N)`
  — two different placebo pools carry two variances — at N = 1000.
- **A one-character arm name makes every substring assertion a tautology.**
  `"c" in text` is true of `"conversion"` and of `"control"`, so a message reading
  "Leader on arpu: control" passed; and `context["metric"] in
  context["rollup_display"]` is satisfied by the formatter that interpolates it.
  Whole rendered STRINGS are compared now, and the fixture gives the two main
  metrics DIFFERENT leaders so a first-rollup implementation cannot look correct.
- **An exit-gate golden needs an explicit pre-commit exemption.**
  `check-added-large-files --maxkb=500` bites only at commit time (CI runs no
  pre-commit), so it would have ambushed whoever next REGENERATED the fixture,
  long after the PR that added it. The hook excludes
  `tests/e2e/fixtures/*.json`; the golden is also kept small on its own terms (SQL
  columns compared as digests, seven looks at four arms).
- **The four-arm fixture's leader is deliberately NOT the first declared
  treatment.** With them coincident, `0.8.0`'s dashboard headline and HEAD's
  leader agree by accident and DEC-4's fix becomes invisible to the gate.
- **A deliberate move is asserted with its DIRECTION, never merely tolerated.**
  The multi-arm A/A achieved MDE must GROW by ≈`√1.5` at four arms (measured
  1.20) with power falling and both FPRs still inside the same budget; the
  dashboard headline must move to the leader while the first treatment's own
  `0.8.0` number is still present on the page. A gate that only allowed these to
  differ could not tell either from a regression.
- **The A/A leg declares `correction: none`** so both arm counts score at α=0.05.
  Under the default divisor the four-arm cell sits at α/6, where 300 iterations
  resolve the FPR to ±2 hits and the verdict STRING becomes a coin flip.
- **m12's fail-soft dispatcher hides a broken test as happily as a broken
  channel.** Handing `channels_cfg` plain dicts instead of
  `NotificationChannelConfig` objects made every send fail at `cfg.model_dump()`,
  which m12 renders as one echo line and zero messages — a "successful" capture
  with an empty notification surface. The capture now asserts the echo is silent
  AND that something was received.
- **The pre-session brief's scaffold-parity check pointed at a path that does not
  exist** (`abkit/cli/assets/project/`): the scaffold is generated inline by
  `abkit/cli/commands/init.py`, which DOES differ from `v0.8.0` — one comment on
  the example `variants:` line. Inert (a YAML comment reaches no hash), and the
  scaffold leg proves it rather than assuming it. **A vacuous `git diff` check
  reads exactly like a passing one.**
- **The two limitations M14 recorded are decided, not open.** The calibration
  chip's pair-blindness stays DOCUMENTED — the real fix is an additive
  `_ab_aa_runs` contrast column compared inside `find_calibration`, with NULL
  meaning "written before `0.9.0`, warn rather than trust", which is a new
  persisted column plus a new gate rule in the WP whose posture is that nothing
  moves. The dashboard's missing SRM culprit stays a STRUCTURAL exception (its row
  has no cohort counts, and the `_ab_exposures` table `get_exposure_counts()`
  reads is only maintained in copy mode).

### M7 vectorization facts an assistant must know

- **`score_cell` and `sweep_family` are dispatchers** on
  `method.supports_vectorized`: the vectorized bodies block-stream
  `vector_resample.iter_blocks × build_arm_batch × from_suffstats_array`; the
  scalar bodies are verbatim code moves — a method without a batch kernel
  (all bootstrap, any new plugin) automatically takes the scalar path.
  A lying flag (`True` without a kernel) raises `ValidateError`, caught
  per cell.
- **Batch-kernel pow terms route through `effects._libm_pow`** — numpy `**`
  is 1 ULP off C-library `pow` and the cancelling delta-method variance sum
  amplifies that to ~1e-4 rel at CI bounds; with libm routing the
  scalar↔batch parity is **bit-exact by construction** (parity tests demand
  exact for all 5 opted-in methods; roster-pinned: t-test, z-test,
  cuped-t-test, paired-t-test, ratio-delta).
- **Float aggregates are byte-reproducible only under FIXED blocking + a
  fixed BLAS configuration (D13 as restated in M7)** — block-size and
  thread-count bit-invariance is unachievable in principle (GEMM and even
  `np.sum(axis=1)` round per buffer height). Masks/counts/flags are exact
  under ANY blocking; continuous columns get rtol-1e-12 across blockings.
  Never write a byte-equality assertion on continuous columns across block
  sizes or BLAS thread counts.
- **The parity gates are the milestone's safety net** —
  `tests/validate/test_vector_parity.py` (8 shapes × 50 seeds, env
  `ABKIT_PARITY_SEEDS` raises it; exact counts/curves/warnings, continuous
  rel-1e-9) and `test_family_vector_parity.py` (**exact-only** — every family
  column is a count fraction/exact sum/passthrough); `test_vector_perf.py` is
  the executable perf gate (<10 s reference under coverage). At an *exactly
  solved* CI boundary (|bound| ≲ 1e-15) the engines may legitimately flip one
  decision — pinned, not a bug.
- **Iteration policy (WP6):** `ValidateSettings.iterations=None` → per-cell
  `max(2000, ⌈200/α⌉)` at the cell's EFFECTIVE alpha (family sweep sizes at
  the tightest member alpha); auto-N warns above 100 000, never hard-caps;
  persisted rows record the RESOLVED N. `--family-sweep` is opt-in
  (default off; with `--metric` it is logged-and-skipped; explore Auto mode
  never opts in — the D3 chip keys on per-cell rows only).
- **`decision_log` entries do NOT reach the CLI user** — their only other
  consumer is the Auto-mode JSON reply; any user-facing warning must be
  explicitly echoed as a CLI line (the WP6 round-2 lesson, pinned by
  `test_auto_n_warning_reaches_the_terminal`).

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
  supported; the `abk run` default is `validate,plan,load,state,compute`).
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
  [cumulative-intervals.md §4.1](../../docs/specs/cumulative-intervals.md).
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

### M11 dashboard facts an assistant must know (shipped: DASH-1…DASH-7)

- **The dashboard COMPUTES NO STATISTIC and TAKES NO PIPELINE LOCK — this is
  the milestone's binding invariant, as restated by UI-1.** M11 wrote it as
  "computes a statistic, turns a knob, writes a config or takes the pipeline
  lock"; the fourth clause was never gated, and UI-1 (the YAML editor) drops
  it — a config write is the operator's own declaration, not a result, so no
  number on the page derives from it and it cannot block a pipeline. What the
  gates enforce is unchanged and is the real invariant. Gated twice, because
  one gate cannot see the other's hole: an AST scan proves
  `tuning/dashboard_server.py` never names the lock API (and the gate is proven
  to BITE on a hostile source), and a spy proves no helper takes it either —
  over **every job route** (`TestLauncherOnly`) and, since UI-1, over **every
  editor route**, which additionally proves `readout.evaluate` is never called
  there. The read-only `check_lock` probe behind a row's `locked` chip does
  run — that is the distinction. The token gate's POST route list is now
  AST-checked against `_route_post` too; M11 checked only the GET list, which
  left the routes that MUTATE covered by a hand-maintained list nothing
  verified.
- **A verdict on the page is `readout.evaluate()`'s over the FULL cumulative
  series.** `_ab_results` rows are cumulative looks from a fixed start, not a
  plain time series, so windowing them is not "a shorter series" — it is a
  truncated stabilization history: filtering the left edge read a 14-day daily
  WIN as INCONCLUSIVE and inverted a 6h-cadence series into a WIN the full
  readout refuses. `?window=`/`--window` therefore bounds **only the
  sparkline's x-range**, never the verdict. Two more shape rules: rows for an
  arm pair the config no longer declares are dropped **before** the series
  lookup (they still enter the BH family and would tighten the threshold — the
  `builder.py` discipline), and an experiment with **no rows of its own** must
  never reach `evaluate()` — zero rows rendered INCONCLUSIVE, i.e. a verdict
  about *data* on a row nobody computed. `verdict: null` + `error: null` is
  "no data — press Run"; with `error` set it is the error chip.
- **`insufficient` is the HEADLINE look's own persisted cell**, read through
  the readout's `_flag` (the report's `_flag01` is a bare `bool()` and
  disagrees on a `"0"` string cell) over the UNWINDOWED pair series, so no
  display window can move it and the chip cannot contradict the rationale
  beside it. The §4 markers ride the chip and a one-line note:
  `abk-srm-fail` / `abk-insufficient` / `abk-prehorizon` — a verdict taken
  early **under an always-valid sequence is deliberately NOT marked**.
- **The token gates EVERY request, GET included** (unlike `abk explore`, which
  gates only POSTs) — `GET /` enumerates the project and `GET /api/stats/…`
  reads the warehouse. Authorization runs **before** routing (a 403 is not a
  path oracle) and compares **bytes**: `compare_digest` refuses a non-ASCII
  `str`, so `?token=α` would raise before the handler's wrapper and never be
  answered. The token is never baked into the page (the client reads
  `location.search`). The gate's own coverage is machine-checked: the
  `parametrize` list is asserted against an **AST extraction of what
  `_route_get` actually dispatches on** (DASH-4's review found that list rotted
  once already — a new file-serving route was simply missing from it and would
  have shipped ungated), so the list is only as honest as that extraction.
- **The server never shuts itself down** (AST-gated over the module, the gate
  itself proven to bite on the explore server's copy-paste shape — and to
  ALLOW `server.jobs.shutdown()`, the registry teardown): `abk explore`'s
  Apply is terminal, the dashboard has no terminal action. It serves until
  Ctrl-C and then terminates every job it spawned.
- **`tuning/jobs.py` is the subprocess registry.** `JOB_KINDS` /
  `PIPELINE_KINDS` are validated **whitelists** at both entry points (the
  donor's blacklist let a typo fall UNDER the gate); `spawn_pipeline` is the
  one-at-a-time gate (`400` while a pipeline job runs), `spawn_deduped` is the
  atomic per-experiment dedup (`running_job_for()` + `spawn()` is check-then-act
  — a double-clicked Explore started two cockpits each rewriting the YAML from
  its own snapshot); `snapshot(offset=)` counts **absolute** line indices, so a
  job chattier than the 5000-line buffer keeps streaming and discards are
  disclosed as `dropped`/`truncated`. A spawn racing `shutdown()` raises
  `JobManagerClosed` (⇒ **503**, "busy" is what `None` means) and kills **and
  reaps** the child it just created.
- **Every button spawns `sys.executable` through a bootstrap that drops the CWD
  from `sys.path`.** `-m` puts the child's CWD (the operator's project root) on
  `sys.path[0]`, where a stray `click.py` breaks every button and an `abkit/`
  directory runs a *different* abkit than the one serving the page — neither of
  which happens when you type `abk`. Consequence: **every spawned job needs an
  installed abkit**; `abk dashboard` warns once at startup, and only on the
  CONJUNCTION of two probes (a `sys.path` search with the CWD dropped, then the
  `sys.meta_path` finders that answer for a strict editable install) — dist-info
  metadata is NOT a signal, a checkout whose install was removed keeps it.
- **`--select` is the experiment's YAML path** (glob metacharacters `*?[`
  escaped, not abandoned), and every job route **re-resolves** it through
  `select_experiments` — the child's own resolver — before spawning, answering
  400 unless it lands on exactly the clicked experiment. Two reasons, both
  silent otherwise: a bare name resolves file-first, so a file named after
  another experiment shadows it; and `abk run/unlock/clean` meet an unmatched
  selector with "Nothing selected." and **exit 0**, which would show a green,
  successful job that computed nothing.
- **`dashboard.js` is the third committed bundle** and obeys the M3 build
  discipline verbatim (edit `web/src/dashboard/**` → `cd web && npm run build`
  → commit the asset in the same PR; the marker/hex/freshness gates cover it by
  glob). It is named in **two** hardcoded wheel namelists — `.github/workflows/
  ci.yml` and `tests/e2e/test_release_readiness.py` — and a missing bundle now
  RAISES rather than degrading to a "run npm build" note (a `pip install` user
  cannot fix that).
- **`abk run --metric <m>` (DASH-4a) is the CLI capability the per-metric Run
  button needs.** The alphas are invariant **by construction** —
  `effective_alphas()` derives the two-tier scheme from the *config's*
  comparison list, never from what a run computes — and that is the WP's #1
  pinned assertion. The one thing a narrowed run must still touch outside its
  filter is **day state**: a stale-but-contiguous `_ab_unit_state` day is
  invisible to the M9 gap check (it detects ABSENCE only), so a scoped
  `--full-refresh` **truncates** the withheld metrics' series from the first
  touched day onward instead of leaving it; the cohort load, the SRM gate and
  copy-mode `--resync-cohort`'s rebuild stay experiment-level.

### UI-1 / UI-2 facts an assistant must know (the dashboard's editor)

- **`tuning/config_files.py` is the editor's seam, and it is NOT
  `config_writer.py`.** Apply (explore) merges a *structured* edit and RE-EMITS
  the parsed document, so comments die and the archive is the recovery (D4);
  the editor round-trips the operator's raw TEXT, so comments and layout
  survive (normalized only to end with a newline). The two share only the
  filesystem primitives — `archive_config_text` / `atomic_write_bytes` /
  `stamp` now live in `config_files` and `config_writer` imports them, so both
  surfaces land in the SAME `<dir>/.history/<name>/` tree.
- **Order is validate → archive → write, and validation is BOTH levels.**
  Level 1 is `ExperimentConfig`; level 2 is `validate_experiment_level2`, the
  §8 matrix `abk run --steps validate` runs (reference integrity, CUPED rules,
  the cadence/looks gates over the real grid, the no-DB SQL render smoke). The
  metric library is re-read from disk **per save** rather than taken from the
  boot snapshot, and leniently — a metric that fails to parse is simply absent,
  so a broken metric cannot block an unrelated experiment's save.
- **`force` overrides level 2 and NOTHING else.** A file pydantic rejects
  cannot be served as a row, so level 1 is never forceable; level 2 is a
  statement about the whole PROJECT, and an editor that refuses until the
  project is coherent is unusable in the situation it is opened for. A forced
  save returns its findings as `SAVED WITH AN ERROR — abk run will refuse
  this: …`.
- **The digest is the concurrency token, and it is checked BEFORE the text is
  parsed.** `GET /api/experiment-source` hands out a sha256 of the file;
  `save`/`delete` echo it and are refused on a mismatch. Two writers make that
  ordinary: a second tab, and an `abk explore` Apply — which the dashboard can
  itself spawn on the experiment being edited. A **truncated** read (>512 kB,
  `_MAX_SOURCE_BYTES` — the same constant on both sides) returns
  `digest: null, editable: false`: a digest over a prefix would let a save
  write the prefix back and drop the tail. A stale buffer has to be reopened
  either way, which is why the digest is reported before a parse error.
- **A save/delete is refused while the cockpit has a running job on that
  experiment** (`_refuse_if_busy`, over the `JOB_KINDS` whitelist). Not a lock —
  a lock is exactly what this server may not take; it is the narrow check a
  launcher CAN make, over the jobs it started itself. A job started from a
  terminal is invisible to it, and the digest catches the explore half of that
  after the fact.
- **The boot snapshot is gone: `reload_selection()` is the re-derivation
  seam.** Every mutation route calls it, `POST /api/reload` is the manual form
  (M11's named follow-up), and it re-resolves the cockpit's OWN
  `--select`/`--exclude` — which is why `build_dashboard_server` takes
  `selectors`/`excludes` and `abk dashboard` passes them: re-deriving them
  server-side would silently widen an edited page to the whole project. It
  **never raises**: the write has already landed, so a broken sibling YAML or a
  name collision keeps the previous selection and rides back in `warnings`
  ("restart the dashboard"), rather than reporting a successful save as a 500.
  `experiments` / `_by_name` / `metrics` / `html` are written and read under
  `selection_lock` and re-baked together.
- **Delete removes the YAML only** (`-deleted.yml` tombstone in the archive);
  `_ab_results` / `_ab_unit_state` rows stay until `abk clean
  --orphaned-experiments`, and the reply says so. A **rename** keeps the file's
  path, archives under the OLD name, and warns that the persisted history does
  not follow. Name uniqueness is checked over the WHOLE project and across the
  ONE experiment+metric namespace (cli-and-dx §1), never against the served
  selection.
- **UI-2: `abk ui` is `cli.add_command(dashboard, name="ui")`** — the same
  callback object, so options and help cannot drift. `dashboard`/`explore` name
  the surface where `ui` does not, so the canonical name stays.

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

### M12 NTF-1 facts an assistant must know (the notification send seam)

- **`abkit/notify/dispatch.py` computes nothing.** It loads the persisted rows,
  calls `readout.evaluate()` — the function `build_report_payload` and the
  dashboard already call — and copies each `PairVerdict` field onto a
  `ReadoutData`. This is the M11 launcher discipline applied to a second
  surface: a message that re-derived a number could disagree with the report
  about the same experiment, and the operator would have no way to tell which
  was right.
- **Two `on:` filters, INTERSECTED.** `NotificationChannelConfig.on` (what a
  channel accepts) and `ExperimentConfig.notify.on` (what an experiment sends)
  answer different questions; `passes_filter` requires both, so neither can
  re-open what the other closed. Both accept all six `SignalKind`s
  (`abkit/config/signals.py` — a leaf module, because both config models need
  the literal and neither may import the other's dependency tree). Only
  `readout` fires until NTF-2.
- **A declared field on `notification_channels` reaches the channel
  constructor unless the factory strips it.** The block is `extra="allow"`, so
  every sibling key is a kwarg — and because `on:` is *declared*,
  `model_dump()` emits `on: None` even for a config that never writes it.
  Without `ChannelFactory.ROUTING_KEYS`, adding the field alone breaks **every**
  channel, `abk test-report` included (18 tests red under the mutation probe).
  The gate is `test_every_declared_field_is_classified`: declared fields minus
  `type` must EQUAL `ROUTING_KEYS`, so a future routing key cannot be added
  without classifying it.
- **D1 (signed off 2026-08-02): `--notify` is the switch, `notify:` is only
  routing.** An experiment with no block — or a block with no `channels` —
  sends to every configured channel. `--notify` with *no* configured channels
  prints a loud line: silence there is indistinguishable from a broken flag.
- **Fail-soft is doubled on purpose** (§0.4 point 1): `dispatch` catches per
  channel (one bad channel cannot block the rest) and `run.py` wraps the whole
  call (a failure before any channel — a warehouse read, a config surprise —
  cannot fail the run). A simplify pass must not collapse them.
- **Nothing is sent about an experiment nobody computed.**
  `load_experiment_readout` returns `None` for a missing results table, zero
  rows, or rows only for undeclared arm pairs — the m11 DASH-7 finding in
  message form (`evaluate()` over zero rows answers INCONCLUSIVE, a verdict
  about *data*). A `completed` outcome notifies a readout; a `failed` one
  notifies an **error notice** instead (NTF-2), and that path is deliberately
  NOT gated on rows — the absence of a result is what it reports. `locked` and
  `skipped` stay silent: neither produced a new look, and neither is a failure.
- **NTF-2: a notice is a `ReadoutData` with `kind` set, not a second payload
  type.** `NOTICE_KINDS` (`error`/`calibration_red`/`stale`) means *nothing was
  measured*, so every renderer branches once and omits the effect/CI/p block
  rather than printing `N/A` — a crashed run showing "Effect: N/A · Flat" is a
  claim about the experiment where the truth is that abkit never looked. The
  kind rides ON the payload because `verdict_color()` is called deep inside each
  channel's payload builder, where a `send_notice(notice, kind)` argument could
  not reach it — the plan's two-argument signature would have been a second
  source of truth. `send_notice` refuses a verdict payload loudly.
- **No sixth brand hex.** The five tokens in `docs/design/brand-tokens.md` are
  VERDICT tokens; a notice is not a verdict, so all three notice kinds reuse
  `--srm` `#B23A6B` — the one token that already means "no trustworthy result,
  look at this" — and the word + emoji carry the distinction
  (`BaseChannel._NOTICE_PRESENTATION`). A designer adding a real error token
  later changes that one map.
- **SRM is a RE-CLASSIFICATION, never a re-evaluation or a second message.**
  `signal_kinds_for()` answers `("readout", "srm")` for an SRM-failed readout
  and delivery asks "does ANY kind pass both filters", so a channel accepting
  both still receives exactly one message.
- **NTF-3: the dedup signature is `(verdict, srm_flag)` — a TRIPLE since m14
  DEC-4, which appends the rollup identity — and it lives in
  `_ab_notify_states`.** `notify/cooldown.py` is the pure rule (no DB, no
  config): a change always announces, an unchanged value never re-announces
  (D2). Deduping on the verdict WORD alone is the trap — a pre-horizon pair says
  INCONCLUSIVE either way, so a newly broken SRM gate would be silenced on the
  experiments most likely to need the alarm. `cooldown_seconds` is not consulted
  here at all; `is_in_cooldown` exists for a future recurring kind, and the
  config field is deliberately NOT added until one needs it.
- **State is recorded only after a channel ACCEPTED the message** — `_deliver`
  returns per-payload success counts for exactly this. An announcement that
  reached nobody must not become history: nothing re-derives what was never
  sent, so the flip would be lost permanently.
- **`_ab_notify_states` is in `EXPERIMENT_KEYED_TABLES`**, so `abk clean
  --orphaned-experiments` purges it — a deleted-and-reused experiment name would
  otherwise inherit the old announcement history and have its first verdict
  deduped away. `states` is a REQUIRED keyword on
  `dispatch_experiment_signals` (explicit `None` disables dedup) so no caller
  can turn the quiet off by forgetting it.
- **NTF-4: nine channels, and three of the four new ones bend a rule the others
  do not.** Discord's embed colour is a DECIMAL int and a mention inside an embed
  never pings (it rides in top-level `content` with `allowed_mentions`, and is
  stripped from the body so handles do not print twice); Teams takes a NAMED
  Adaptive Card colour (`Good`/`Attention`/…), so it is the one channel where the
  brand hex cannot be passed through, and its Workflows path posts as the flow's
  identity (no per-message bot name/avatar); Google Chat Cards v2 ignore `\n` and
  need `<br>`, so every string is HTML-escaped THEN converted; ntfy caps the body
  in BYTES, not characters. All four still take their CONTENT from
  `build_context()` — never a donor-shaped alert object — so a notice renders as
  a notice everywhere for free.
- **The ntfy priority override is deliberately partial**: it raises only
  LOSE/SRM/error/calibration_red. A WIN is good news, and a channel must not be
  configurable into buzzing a phone at 3am over one.
- **The notify block sits BEFORE the report block in `run.py`'s outcome loop**,
  because the report block's `if report_path is None: continue` would skip
  everything after it. Both share one lazily-built manager, now honestly named
  `readback_*` rather than `report_*`.
- **NTF-5: the backlog warning was measured against the WATERMARK, and routing
  it is what exposed that.** The watermark is wall-clock − `data_lag` and never
  stops advancing; an experiment's cutoffs stop at its horizon. So a finished,
  fully computed series reported "now − horizon" of backlog, growing daily —
  invisible as a printed warning, an alarm about every finished experiment once
  notified. `backlog_seconds` now takes `last_due_cutoff(grid, watermark_ts)`
  ("the newest look this run could already have computed"). The §0.4 "zero new
  detection" clause has this limit: routing a signal is a test OF the signal.
- **`stale` is RETROSPECTIVE and its wording is load-bearing.** PLAN detects the
  gap, COMPUTE drains it in the same run, so by delivery it is closed — the news
  is that the SCHEDULE slipped (a run that never fired, was locked out, failed).
  A "still behind" flag is dead code by construction (the loop drains `pending`);
  the presentation word is "Schedule fell behind", not NTF-2's placeholder "Data
  is stale". The condition rides `RunOutcome.backlog` (`BacklogEntry`), not the
  warning string: the prose carries a lag that drifts every run.
- **The two RECURRING kinds (`stale`, `calibration_red`) dedup on a SIGNATURE,
  not on the message.** `should_announce_recurring` is D2's shape for a condition
  that outlives the run: a changed signature always announces, an unchanged one
  waits for `notify.cooldown_seconds` (the field NTF-3 withheld until something
  consulted it) — and `None` ≠ `0`, because `is_in_cooldown` mutes NEITHER, so
  deferring to it alone would make the DEFAULT re-announce every run. The
  signature is WHICH things are wrong (metrics behind; red cells keyed
  `metric·method_config_id`, never the method NAME — one metric can carry two
  cells of one method), never the lag or the FPR.
- **A cleared condition is written back as an EMPTY signature.** Not a violation
  of NTF-3's "only what a channel accepted becomes history": that rule protects
  an ANNOUNCEMENT, and this records an OBSERVATION nobody had to receive.
  Without it the stored signature outlives the condition and the second outage —
  months later, same metric — dedups against the first and is never sent.
- **Notice state rows share `_ab_notify_states` under `notice_state_key(kind)`**
  (`metric='__stale__'`, empty arm pair; compose it ONLY there). The
  `_ab_aa_runs` `__family__` precedent — but the sentinel NAME is not the
  guarantee (`MetricConfig` accepts underscores), the EMPTY arm pair is, since a
  variant name cannot be empty.
- **`abk validate` has its own `--notify`**, best-effort on `--report`'s terms,
  inside the lock's try; it dispatches even when nothing is red, because that is
  how a previously announced failure gets cleared. Explore-Apply calibration-red
  stays out of scope (`tuning/server.py` has no diff).
- **NTF-6: `verdict_change` is the NARROW view of a readout, not a synonym for
  "was delivered".** It rides the same payload (`ReadoutData.verdict_changed`,
  routing-only — no channel renders it) and is decided where the dedup state is
  READ, because that is the only place the previously announced verdict exists.
  False for a first-ever announcement and for a readout re-sent because its SRM
  gate moved — both are delivered without the word moving, and collapsing them
  into `verdict_change` would make the filter mean "readout" with extra steps.
- **The M12 exit gate is `tests/e2e/test_notify_pipeline.py`**: three
  experiments in ONE `abk run --notify` (healthy / 90-10 `expected_split`
  against 50-50 data / a warehouse raising only for the experiment whose
  `added_filters` carry a marker), proving cross-invocation dedup through the
  real table, urgent-vs-routine routing, exit codes untouched by a raising
  channel, and one channel per kind. Its roster test DERIVES coverage from the
  file's own `on: [...]` configs — a hand-written set of covered kinds passes by
  being edited, which is exactly how `verdict_change` stayed unemitted.
- **Two `abk run`s of one experiment cannot double-notify** — `_ab_tasks` makes
  the second `locked`, and `locked` notifies nothing — and the notify block runs
  in the MAIN thread after the worker pool joins, so `--workers N` does not
  reintroduce the race. `run` and `validate` CAN overlap (different locks, m4
  D5) but write disjoint state rows.

### M17 APP-1 facts an assistant must know (the control layer)

- **`abkit/control/` is the ONE layer every door calls.** `abk dashboard` is
  the first door; stdio `abk mcp` (APP-3) and hosted `abk serve` (APP-4) are
  the next two. `queries.py` holds the reads, each wrapping an existing seam
  (`overview.build_experiment_row_safe`, `reporting.build_report_payload`, the
  job registry). `actions.py` holds the mutations, each taking an `Actor`:
  jobs through `tuning/jobs.py` with `commands.py`'s argv, and the editor
  through `tuning/config_files.py`. The dashboard module is transport only:
  the token, body parsing, the status map and the baked page.
- **The layer never imports `abkit.stats` or `abkit.cli`, and never names the
  lock write API — `clear_lock` (the force-release `abk unlock` uses) included,
  and in any spelling: attribute, bare name, `getattr` string** (`tests/control/test_control_gates.py`, each rule with a
  hostile fixture). The import rule is about DIRECT imports: `overview` →
  `readout` → `stats` is the named-seam path it permits. There is no "statistic
  only via evaluate" gate to extend — that was a myth the m17 review killed.
- **Nothing in the pipeline, the stats core or `cli.main` imports it**,
  checked in a FRESH interpreter, with a positive control (importing
  `abkit.tuning` DOES load it) so the probe cannot pass by seeing nothing.
- **Tuning imports inside `control/` are deferred to call time, on purpose.**
  `abkit.tuning.__init__` imports the dashboard server, which imports
  `control`, so a module-level `from abkit.tuning…` here makes `import
  abkit.control` circular whenever it is a process's FIRST abkit import — the
  `abk serve` case. Gated (`test_control_imports_first_without_a_cycle`).
- **Every expected failure is a `ControlError`, including the seams'.**
  `config_files` refuses with a plain `ValueError`, the window check with
  `UnknownWindowPreset`, a closing registry with `JobManagerClosed`. Each is
  re-raised as a `ControlError` with its message unchanged
  (`UnavailableError` is the 503). A door mapping only `ControlError` to "the
  caller's fault" would otherwise report a stale digest as a server bug. The
  400-class errors also subclass `ValueError`, which keeps every dashboard
  reply byte-identical. `NotFoundError` does not, so a name in a PATH answers
  404. An unknown name in a BODY is `InvalidRequestError` (400), the DASH-4
  rule. A server-side `OSError` during a write stays unexpected (500).
- **The pool is K `(manager, InternalTablesManager)` pairs, one thread per
  pair** (D12). The dashboard's is `DbPool.single(...)` over the pair it
  opened, guarded by the server's own `db_lock`, so `TestDbLock` and "the
  render holds the lock" kept their meaning untouched. A waiter takes
  WHICHEVER slot frees first (a fixed-slot wait starved it while another slot
  sat free), `checkout(wait=False)` answers busy at once — the hosted shape —
  and `close()` never closes a connection a call still holds: that call closes
  it on the way out. The statement timeout and eviction
  are APP-4's (they need `--tool-timeout`); the platform-table registration at
  checkout is APP-5's.
- **`load_project(root, …)` relaxes four CLI rules** (§0.3): an ABSOLUTE root
  (a relative one is refused, not resolved against the cwd), `ControlError`
  instead of click, an empty project is a project (and a project with a broken
  YAML opens empty with a warning, so one bad file cannot drop it off a
  multi-project server), and `profiles.yml` is optional (no pool ⇒ only
  database questions raise `NotReadyError`). It opens no connection, but a
  slot's FIRST checkout builds a manager, and the CH/PG managers run
  `CREATE … IF NOT EXISTS` — "never runs DDL" holds only at load.
- **Job builders take the interpreter prefix as an argument.** The dashboard
  passes its module-level `_CLI_PREFIX`, read at call time, so one patch there
  still points every route at a stub `abk`. A default bound at definition time
  would have been invisible to that patch.
- **The declared-pair filter is `ExperimentConfig.split_declared_rows`**, which
  returns `(kept, dropped)` and words nothing. Its four readers keep their own
  reaction (report counts per metric, dashboard warns once, explore names
  `UNDECLARED_PAIR_CAUSES`, notify is silent). Source-gated so a fifth inline
  copy fails a test.
- **Every route is asserted to CALL the layer**
  (`tests/control/test_dashboard_routes_through_control.py`): each layer entry
  is replaced by a sentinel and the route must answer with it, over a table
  checked against an AST extraction of the dispatchers. The dashboard's own
  suite proves parity; it cannot prove the route still uses the layer (the
  m14 DEC-3 lesson).
- **An `ActionEvent` is emitted for every ATTEMPT** (`outcome` ok / refused /
  error) through `ProjectHandle.on_action`, so APP-5's audit has one path, not
  a second one for failures. A sink that raises is swallowed: the job already
  exists, and surfacing the sink's error would hide the `job_id` (the retry
  then meets a `ConflictError`). Reload is not an action — it writes nothing.
- **Door wording is a handle field, `DoorWording`.** The layer's refusals are
  shared, but "press Reload configs" is a dashboard button. `DASHBOARD_WORDING`
  is the dashboard's phrasing byte for byte; `GENERIC_WORDING` names no
  dashboard, page or button. A new door supplies its own.
- **A job's environment drops `ABK_SERVE_*`** (`commands.subprocess_env`) —
  the server's tokens and secrets never reach an `abk run` child.

### M17 APP-2 facts an assistant must know (planning as an API)

- **`abk plan` is a printer over `planning.plan.plan_experiment`.** The engine
  bodies were MOVED, not rewritten: a refusal raises `PlanningError(message,
  param_hint)` and the CLI maps it to the `click.BadParameter` /
  `ClickException` it always raised (`_plan_comparison` stays importable from
  the CLI module as that mapping wrapper). The text is pinned BYTE FOR BYTE by
  `tests/cli/test_plan_golden.py` — 41 scenarios covering every printer
  branch, captured on the pre-change commit. **Regenerate it ONLY from a
  checkout whose planner predates the change under test** (a worktree, with
  `PYTHONPATH` at it: the venv's editable install otherwise imports HEAD).
- **`preflight(...)` holds every refusal that needs no warehouse** (option
  ranges, the metric filter, `max_looks`, the door's `PlanLimits`), and every
  entry calls it — an MCP door building `PlanOptions` itself cannot hand
  `brentq` a power of 2. `abk plan` runs it BEFORE opening a connection, so a
  typo is refused as a typo while the warehouse is down.
- **Limits refuse, never clamp** (m17 D12): a shorter history window is a
  different baseline, fewer looks a different design, a candidate subset a
  ranking that reads as the whole. `max_looks` also bounds the ASN's memory
  (`ASN_TRAJECTORIES × looks` floats per array). `expose_errors=False`
  withholds an underlying error's text — a driver can quote SQL, a missing file
  names a server path.
- **Two "powered" questions, named apart in the JSON.**
  `powered_at_baseline_n` is the tree's ✓/✗ (is the sample the baseline was
  measured on already enough — a running experiment's question; a draft
  reports `null`). `fits_horizon` is a plan's (does the arrival rate collect
  the binding contrast's required-N before the horizon). `required_n` is per
  CONTROL arm; `required_n_total` is every arm.
- **A draft is an `ExperimentConfig` with `UNFILLED_ASSIGNMENT`**, admitted
  only through the `ALLOW_UNFILLED_ASSIGNMENT` validation context; every
  ordinary load refuses it, `resolve_arrival_rate` refuses to derive a rate
  from it (the backstop), and level 2 runs with `render_smoke=False`. The
  parity DoD (a draft equal to an experiment plans identically) is pinned on a
  three-arm, 60/30/10, declared-control, Holm fixture — the two-arm even one
  hid split, control and orientation.
- **History traffic is DISTINCT units** (`_HistoryBaselines.units`), never a
  fraction metric's `n`, which is its TRIALS. A metric whose `nobs` is
  sessions would otherwise shorten every runtime by sessions-per-user.
- **`statistics.method_defaults` must take its key's input kind** and build in
  the registry, or the project fails to load; it is imported lazily (the
  config module stays numpy-free) and touches no hash.

### M17 APP-3 facts an assistant must know (the stdio MCP door)

- **`abkit/mcp/declarations.py` is THE tool table** for both doors (stdio now,
  hosted in APP-4). A door registers `for_door(door)` and nothing else;
  `tests/mcp/test_declarations.py` asserts registered == declared, with the
  annotations, through a real `list_tools`. Adding a tool is one row plus one
  implementation in `build_server`; a declared-but-unimplemented tool fails at
  build.
- **Naming is the gateway's read ceiling**: a read tool starts with
  `list_|get_|query_|plan_` and carries `readOnlyHint`; a write tool may not,
  and needs a role above reader. `naming_violations` is a pure function with a
  hostile table proving it bites.
- **Agent replies come from `control/reads.py`**, never `queries.py` — ISO
  timestamps with `Z`, NaN → null, ±inf → `"inf"` (`serialize.to_jsonable`),
  and a `note` wherever a number is easy to misread (cumulative looks,
  per-control-arm sizing, `treatment_pair` is not a ship decision).
- **One error path**: `build_server`'s `call` turns a `ControlError` into a
  `ToolError` carrying its message, and ANY other exception into "internal
  error (<Type>)" with the traceback on stderr — an unexpected exception's text
  is unvetted (a path, a warehouse value) and must not reach the agent. FastMCP
  prefixes every tool error with "Error executing tool <name>:" and wraps ALL
  exceptions, so an "is it an error" assertion cannot tell the mapping is
  there; the tests pin the redaction instead. `reads` turns a `PlanningError`
  into an `InvalidRequestError` naming the argument.
- **A mutation probe needs a green baseline.** APP-3's first probe pass ran
  over a test that was already failing, and reported every mutation "red" for
  the wrong reason — two survived once the test was fixed. The probe script
  now asserts the unmutated suite is green before mutating anything.
- **The SDK is imported only when a server is built**; `abk mcp` probes it
  BEFORE opening any project. Isolation is checked in a fresh interpreter
  (`tests/mcp/test_isolation.py`, with a positive control), and stdout
  cleanliness over a REAL stdio pipe — an in-process session cannot see a
  stray `print` corrupt the protocol.
- **A door's connection is opened READ-ONLY**: `load_project`'s pool calls
  `create_manager(profile, ensure_locations=False)`, so no `CREATE
  DATABASE/SCHEMA IF NOT EXISTS` — the review caught a `readOnlyHint` tool
  issuing DDL on its first call, which on a read-only warehouse user fails on
  privileges before `IF NOT EXISTS` is consulted. The ordinary call path is
  untouched (`ProfilesConfig.create_manager` passes the flag only when False,
  so every existing test double keeps its signature).
- **stdout is guarded, not trusted**: `run_stdio` gives the protocol its own
  duplicate of fd 1, then points fd 1 and `sys.stdout` at stderr. A stray
  print > 8 KB flushes WITHOUT a newline, glues onto the next JSON-RPC message,
  and the SDK client drops it and hangs; a REAL stdio client also silently
  skips small non-JSON lines, so only a subprocess that prints a LARGE block
  mid-call can test this (`tests/mcp/test_review_pins.py`).
- **`expose_sql` governs every SQL-bearing text**, not just `get_metric`:
  `reads._limits` sets `PlanLimits.expose_errors` from it, a failed row's
  `error` is reduced to its type, and a connection failure never quotes the
  driver (host, user). The library default (`PlanLimits()`) still exposes —
  the CLI is the operator's own terminal.
- **`ProjectHandle.plan_limits` / `expose_sql` are the door's policy.** stdio
  sets neither: a local agent plans against the operator's own warehouse.
  `warehouse_cost` is declared on the `plan_*` tools for APP-4's per-identity
  budget.

### M17 APP-4 facts an assistant must know (the hosted door)

- **The Gate decides the DOOR by path and admits it only with THAT door's
  token** (`ABK_SERVE_MCP_TOKEN` → `/mcp`, `ABK_SERVE_WEB_TOKEN` → `/api/v1`;
  they must differ; a door with no token is closed). Identity comes from a
  per-door header the service TRUSTS — safe only behind the gateway, which the
  guide's first paragraph says. Only `lifespan` passes untouched: a websocket
  is closed (1008) before any door. A TestClient cannot prove that (the MCP
  app closes an unknown websocket too), so `TestGateUnit` spies on the doors.
- **`/health` names nothing**: `{status, version}` — no project names, no
  mode flag (detectkit's leaked both).
- **The hosted door is `build_server(..., door="hosted", policy=CallPolicy)`**
  — the same table and error path as stdio; the policy adds the timeout
  (`anyio.fail_after` + `to_thread.run_sync(abandon_on_cancel=True)` — without
  `abandon_on_cancel` the timeout cannot fire until the thread returns), the
  identity (read from `mcp.server.lowlevel.server.request_ctx`), the budget
  for `warehouse_cost` tools, and a log line.
- **A timed-out call's query is ended by the DATABASE**: every pooled
  connection gets `set_statement_timeout(tool_timeout)` (ClickHouse
  `max_execution_time`, PostgreSQL `statement_timeout`, MySQL
  `max_execution_time`); a backend without one warns at open. A pair held past
  2× the timeout is closed on release and reopened lazily (`evict_after`).
  A backend that REJECTS the variable (MariaDB, old MySQL) still serves; it
  warns once per project.
- **The hosted handle never waits for a pool slot** (`ProjectHandle.pool_wait
  = False`, honoured by every `reads` checkout). If it waited, each request
  under load would park a thread until its own timeout, then run its query
  for a client that already had a 504. A full pool is `BusyError` → 503
  at once.
- **`InflightLimit` caps abandoned threads.** `abandon_on_cancel` frees the
  caller and not the thread. The permit is released BY THE WORKER, so a
  timed-out call keeps counting until its query really ends.
- **A 504 is the door's own deadline only** (`scope.cancel_called`). A
  `TimeoutError` raised inside the work is that call's failure: a 500, or an
  internal tool error.
- **The Gate also refuses**:
  - `GET`/`DELETE /mcp` (405: the door is stateless);
  - a doubled identity header (400: the gateway must replace the header, and
    an append would let the caller choose who they are);
  - an MCP body over `--max-body` (413, counted across chunks).
- **The budget answers 429 + `Retry-After`** (`RateLimitedError`), not 409.
- **`/api/v1` answers with the SAME `control.reads` as the MCP tools**, GET
  only, project always in the path; strict query strings (unknown / repeated /
  malformed → 400 naming what the route takes); 504 on timeout; a bug is a 500
  naming its type.
- **The image's context rules are `Dockerfile.dockerignore`**; the root
  `.dockerignore` is the website's and stays untouched (BuildKit prefers the
  per-Dockerfile file). The image is non-root, installs `serve`, and is
  published by `image.yml` on a `v*` tag.

### M17 APP-7a facts an assistant must know (the local path)

- **`pipeline.analyze.compare_pairs` is the ONE per-pair body.**
  `analyze_cutoff` and `abkit.local` both call it. Never re-implement a test,
  the seed rule or the `min_units_per_arm` gate on the local side: parity holds
  by construction. The paired-design refusal is in it, because a local settings
  dict never passed level 2.
- **A file reproduces only in the pipeline's unit order.** `to_loaded` re-sorts
  each arm by `str(unit)` (the `load_metric` order the bootstrap indexes), so a
  caller's unsorted file computes the same draw. Floats are written with
  `repr` and read back as the same double.
- **A stratum's TYPE matters.** `np.unique` sorts, and `"10" < "2"`. The
  sidecar carries `stratum_type`, and `normalize_strata` maps warehouse types
  order-preserving and injective (NUMERIC to a number, a date to ISO text, a
  UUID to text) or refuses. Reading int strata as strings is a different draw,
  and a test proves that it is.
- **The export certifies the file READ BACK, not the load.** Only a read-back
  sees a round-trip defect. The header follows the settings
  (`uses_covariate`/`has_stratum`), never the data, because an empty cutoff
  carries no covariate array.
- **The pair is written atomically.** Temporary names are renamed into place,
  and the old sidecar is removed first. A test kills the second rename and
  asserts that no old sidecar survives beside new data.
- **`reproduces_row` is a self-consistency check of an UNSIGNED pair.**
  - `True`/`False` only for an unchanged file (`file_sha256`) under its own
    settings and columns; otherwise `None`.
  - `False` means the install computes differently, or the recorded rows were
    edited. It is evidence about the install, not about the warehouse.
  - A p-value is compared with `abs_tol=0`.
- **The exploratory marker is fields, and none of them can be set by a caller:**
  `exploratory`, `decision_valid` and `settings_verified` are all
  `init=False`.
- **A local result marks itself exploratory**, with `decision_valid=False` as a
  field (D10).
- **`abk export` is read-only like `verify-incremental`.**
  - It opens the connection with `ensure_locations=False` and takes no lock.
  - It calls `build_cohort_backend(with_snapshot=False)`.
  - It refuses the always-valid mode, and refuses a bare-date `--at` (a date in
    the config is local midnight; a cutoff here is UTC).

### M17 APP-7b facts an assistant must know (the server half)

- **`get_unit_query` returns SQL, never rows.** `render_cutoff` is exactly what
  `load_cutoff` executes; a test captures the executed SQL and compares it.
  The CUPED pre-period is a SECOND query plus a structured `join_rule`, and
  `compare_file(covariate_file=...)` applies it with the pipeline's rule. A
  single joined SQL would need per-dialect join semantics nothing here tests.
- **`build_cohort_backend(render_only=True)`** is the factory's render-only
  mode: no `validate_and_snapshot`, one `LIMIT 1` probe at most (zero in copy
  mode), and an EMPTY cohort is refused, never rendered. It is still the one
  switch; no caller renders cohort SQL itself.
- **Signing: `control/signing.py`, stdlib HMAC.**
  - The key never leaves the server, so a local result reports
    `settings_verified=None`.
  - The signature covers `{project, settings}`: one key serves every project,
    and the same experiment and metric names can exist in two of them.
  - `get_settings_check` answers `verified` (issued here, unaltered) and
    `current` (re-resolved against the config: a signature outlives an alpha
    or method change).
  - Neither proves a number was computed with the settings.
- **`ProjectHandle.expose_errors`** splits error redaction from
  `expose_sql`. `None` follows `expose_sql` (stdio's one switch). The hosted
  door pins it `False`, so `--expose-sql` there never un-redacts error text.
- **The local file tools are stdio-only** (`STDIO` in the declaration table,
  and over HTTP the hosted door answers "unknown tool").
  - Names: `get_file_info`, `query_file_comparison`, `query_file_segments`,
    renamed from the plan's `describe_file`/`compare_file`/
    `compare_file_segments` for the read-verb gate.
  - Every path is confined to `--files-root`: the data file, its sidecar, a
    `covariate_file`, a `sidecar` argument.
  - The default root is the served project's root, never the cwd (a desktop
    client may start the server in `/`). `/` and the home directory are
    refused.
  - Files are bounded before reading (512 MB; 20 M Parquet rows).
  - Named limitation: a TOCTOU symlink swap by a writer inside the root.
- **A stratified comparison over a CSV refuses an untyped stratum** rather than
  guess `str`. `np.unique` sorts strata, and the guess measured 13% off. A
  CUPED file without its covariate names `covariate_file`.

### M17 APP-5 facts an assistant must know (hosted writes)

- **The write set is hosted-only and switched.**
  - Write tools (`ToolDecl.writes`) are registered only with
    `--enable-writes`, on `doors={"hosted"}`.
  - `for_door(door, writes=...)` is the switch. The naming test runs with
    every switch on.
  - `unlock`/`clean` carry `destructive=True` (the MCP `destructiveHint`).
- **Every write is a real `abk` child through `control.actions`**, with the
  m11 launcher discipline: no in-process lock. The lock spy covers every write.
- **The record lands BEFORE the child:** the `JobManager(on_create=…)` hook,
  on the spawning thread. If it fails, nothing starts. The terminal write is
  the pump's `on_finish` (or `on_abort`), so "running" can never land after
  "done". A pump-thread "running" write is the bug the first build had.
- **`shutdown()` joins the pumps** before the stores close. `PlatformStore`
  owns one connection: a broken connection is dropped and retried once, and a
  closed store refuses rather than reopening.
- **Checks run in the action's `gate`**, inside its audit: the confirm token,
  "used once", the busy guard, "already timed out". A refusal is `refused`, a
  store failure is `error`, a denial (`require`) is `denied`. There is ONE
  audit path, `ProjectHandle.on_action`.
- **Confirm tokens** (`abkc2.expiry.nonce.params.mac`):
  - they carry their params (the abandon list, the preview's job id),
    MAC-bound, and are bound to the action, project, experiment and person;
  - they are single-use through the audit log's `ok` rows;
  - the MAC input is JSON.
- **The busy guard is two-way.** `unlock`/`clean` are refused while ANY job of
  the project runs on any replica, except the token's abandoned jobs and its
  preview's dry run. `run`/`validate` are refused while an `unlock`/`clean`
  runs. A record older than 12 hours no longer blocks.
- **`::abk-result::` is parsed strictly.** A line counts only when its
  `command`/`experiment` are the job's own. `summarize_results` reports:
  - `failed` > `locked` > `completed`/`skipped`;
  - `no_result` for a run/validate that printed nothing;
  - the process status for unlock/clean.
- **Job reads need the analyst role.** The log and result errors go to the
  job's actor, admins, or a door with `errors_exposed`.
- **A write that times out says it MAY have started.** `run()` sets the
  write's `cancelled` event, so an abandoned thread that has not passed its
  gate starts nothing.

### M17 APP-6 facts an assistant must know (local proposals + refresh)

- **A proposal is planned, then submitted to a `ConfigStore`.**
  - `proposals.plan_*` checks the input, requires the digest and fills a
    draft's assignment.
  - `LocalStore.submit` applies the change through the UN-audited bodies
    `actions.apply_save` / `apply_create` / `apply_delete`. The dashboard's
    `save_experiment` etc. are now thin audited wrappers over the same bodies.
  - So a proposal writes ONE audit row under its own action name
    (`propose_experiment_change`, …), never a second `save` row.
- **`local` mode never forces level 2.** A dashboard save may insist; a
  proposal may not, because nobody is looking at the errors before they land.
- **The draft placeholder is filled by the tool, not by the agent.**
  `fill_assignment` refuses both arguments, neither (while the placeholder
  stands), and either one for YAML whose assignment is real. A filled draft is
  RE-EMITTED with multi-line strings as `|` blocks, so draft comments are lost
  (the draft header would be false anyway).
- **The proposal tools need a second switch.** `ToolDecl.proposals` registers
  only with `--enable-writes` AND `--config-writes`; `for_door(...,
  proposals=)` is the switch, and `naming_violations` refuses a proposal tool
  outside the write set. `refresh_project` needs only `--enable-writes`.
- **`--config-writes local` is refused beside `--replicas > 1`** (D15).
  `--replicas` is a DECLARATION: nothing counts replicas.
- **The delete token carries the DIGEST of the file as previewed**, so a file
  edited between the two steps is refused, never deleted unseen. Single use is
  the APP-5 rule: `token_used` over `ok` audit rows with `detail.confirm`.
- **SQL templates render in Jinja's SANDBOX** (`loaders/query_template.py`).
  A proposal is the first REMOTE text abkit renders on the server (the level-2
  smoke), and the plain environment let `{{ cycler.__init__.__globals__.os… }}`
  run code and read the server's secrets. `_SqlSandbox` refuses the crudest
  `*`/`**` one-liners — a FLOOR, not a bound: `ljust`, `format` and big-int
  towers still allocate gigabytes. The bound is `bounded_renders()`: inside it
  every `QueryTemplate.render` runs `abkit/loaders/_render_child.py` BY PATH
  (`python -I`, empty env, `RLIMIT_CPU`/`RLIMIT_AS`/`RLIMIT_NPROC`, a wall
  timeout, an output cap, a 4-child semaphore). `writes._propose` enters it,
  AND `abk serve`'s lifespan holds `bound_every_render()` for the app's life:
  a template can branch on the built-ins (`data_database` is `__data__` only
  in the validation fixture), pass a bounded validation and explode in a
  later report/plan/`get_unit_query` render, so the serving process renders
  nothing in-process. The CLI, the localhost dashboard and `abk run` jobs do
  not bound. Limits are CLAMPED to the host's hard limits (raising one kills
  every render), the child is handed jinja's import paths (`-I` drops
  PYTHONPATH/user site), the reply check leaves 6× room for JSON escaping, and
  a failed child's stderr goes to the server log. The hosted `_edit` takes
  `editor_lock` non-blocking (`pool_wait`): a queued change held a request
  thread each. The child loads `query_template.py` by path,
  because importing `abkit.loaders` pulls in numpy and scipy (0.8 s, ~100 MB per
  render). `RLIMIT_FSIZE` is deliberately absent: at 0 it fails the reply
  write when stdout is a regular file. `jinja2>=3.1.6` is a SECURITY floor:
  older releases have published sandbox escapes.
- **A proposal may not carry** an `assignment.query_file` outside the project
  (the model resolves `root / path`: an absolute path or `..` escapes, and
  validation READS it) or YAML anchors/aliases (billion laughs). A rename needs
  the admin role. Refusals pass `proposals.redact_paths`: no server path, no
  dashboard "save it anyway" hint.
- **The refresh: fetch outside, merge inside** (`checkout.py`). The fetch holds
  only the repository's refresh lock. The busy check, merge and reload hold its
  MERGE lock — which every hosted job spawn takes too
  (`CheckoutRefresher.spawn_guard`, through `writes._steady`) — plus every
  project's `editor_lock`, in name order. A busy check before the fetch was a
  54-second window.
- **Three refusals git does not make**: an uncommitted DELETION of an incoming
  file (git writes it back and resurrects a `local` delete), a leftover
  `index.lock`, and the merge never runs on the fetch's leftover budget (a
  600-second floor; a SIGKILL mid-checkout leaves the lock). A diverged checkout
  or a colliding edit is git's own refusal. Nothing resets or stashes.
- **The reload follows HEAD**, not success: HEAD differing from
  `_served_head` (the HEAD the selection was loaded at) reloads it — after a
  failure, or after a commit made in the checkout. `_served_head` advances only
  on a CLEAN reload (no `kept_selection` warning), so a YAML that will not load
  is retried and logged `RELOAD FAILED` every pass. "Moved" in a reply means
  THIS merge moved HEAD (read right before it). `_siblings` resolves every
  served project, and `prime()` does it at start-up.
- **The deletion check reads `-z --name-status -M`** (no `strip()`, and
  `surrogateescape` decoding, so a leading space or a non-UTF-8 name still
  matches): an upstream DELETE of a locally deleted file passes; a modify, a
  MOVE, or an ADD under the same file name (a move that also rewrote it) refuses.
- **A HEAD moved outside a refresh** (a commit or pull in the checkout) is
  re-read, logged and audited as `checkout_moved` by `system`.
  `GitError.transient` → 503, else 409; `GitError.public` decides whether git's
  text reaches a door that does not expose errors (it always reaches the log).
- **Hardened git**: `core.hooksPath=/dev/null`, `GIT_TERMINAL_PROMPT=0`, batch
  ssh only when the operator configured none, no `ABK_SERVE_*`. "Not a
  checkout" means no `.git` up the tree; a checkout git refuses to read raises.
- **A moved checkout is audited in every project it moved**: `checkout_moved`
  rows (actor `system` for the loop — a new `Via`). The loop runs in the app's
  lifespan, needs no `--enable-writes`, and never raises.

### M17 APP-6 facts an assistant must know (the `pr` half)

- **`GitHubStore` (`control/forge.py`) is the `pr`-mode `ConfigStore`**, over
  GitHub's REST API with stdlib `urllib` — no clone, no `git`, no state, so any
  `--replicas`. Token: `ABK_SERVE_GIT_TOKEN` (an `ABK_SERVE_*` name, so no job
  child sees it). It NEVER follows a redirect (urllib would carry the token to
  any host), and `--git-api-url` must be https outside loopback.
- **Reads come from the default branch; validation from the checkout.**
  `get_experiment_source` and every digest are the default branch's text;
  `config_files.check_experiment_text` validates against the served project
  under `editor_lock` (the lock the refresh holds across merge + reload, and
  the one that refuses a burst instead of queuing it on the render slots). A
  refusal says "call refresh_project first", because a checkout behind the
  default branch refuses falsely.
- **The branch hex is a DIGEST of the change** (`_branch_name`), so an
  identical retry meets its own branch (422) and answers "already proposed:
  <url>" — a random hex made every retry after a 504 a duplicate pull request.
  `ConfigStore.submit` takes the door's `cancelled` event; the store checks it
  before the branch and before the pull request.
- **A create's folder is held to the name charset in `pr` mode**: it reaches the
  pull request's Markdown, where `` ` ``, a newline or `Fixes #1` would speak
  in the bot's name.
- **A project's place in the repository is read off its checkout**
  (`build_github_store`); outside a checkout it is refused at start-up, and an
  `origin` that does not name `--git-repo` is a warning.
- **`list_proposals`** compares the repository name case-blind (GitHub reports
  its canonical case), drops a fork's same-named branch, and pages by PR number
  (`cursor` = the last number returned) over at most ten pages of 100.

### M17 APP-8 facts an assistant must know (the web on the platform)

- **One renderer, two doors.** `web/src/dashboard/cockpit.ts` renders and asks
  a `Backend` for every request and for what the page may offer
  (`Capabilities`, `maintenance: direct | confirmed`, `explore`, `reload`,
  `decorate`). `dashboard.ts` is the localhost door; `platform.ts` is the
  hosted one. A renderer edit changes BOTH bundles. The localhost door must keep
  sending the requests it always sent: `smoke-dashboard.mjs` pins them, and the
  APP-8 differential replay found 38 requests and 13 DOM snapshots identical
  to the pre-split bundle.
- **The hosted page bakes only `{version, api}`** and asks `me`, `projects`
  and `board`. Its buttons follow `me.roles`, but that is a convenience: every
  route checks the role again.
- **`/api/v1` is the HTTP twin of the MCP door**, writes included.
  `test_every_mcp_write_has_a_web_route` derives the required POST routes from
  the declaration table, so a new write tool needs a route.
  - `stop` and `audit` have no MCP tool.
  - The web's actors are `via="web"`, through the API's own copy of the
    `WriteContext` (`WriteContext.via`). The caller never states its door.
- **A POST must look same-site** (`api_v1.forged_reason`):
  - the `X-Abk-Request` header and a JSON content type;
  - `Sec-Fetch-Site: same-origin` when sent;
  - an `Origin` naming `Host`/`X-Forwarded-Host` when sent.

  The check runs BEFORE the body is read or a job exists, and a forged write
  leaves no audit row: it never reached an action.
- **`/` and `/report/<p>/<e>` take the web token and identity header**, like
  `/api/v1` (the gate routes them as the same door). The pages send
  `X-Frame-Options: DENY`.
- **`--enable-writes` with the web token set needs `--web-identity-header`.**
- **Every hosted checkout honours `pool_wait`**, `queries.experiment_row` and
  `report_payload` included. Before APP-8 they waited for a slot.
- **A job's log from another replica is its record's tail**, flagged
  `remote`: all at once, then nothing, with no Stop in the drawer. A record has
  no offsets. The live log drops `::abk-result::` lines like the record does.
  The log goes to whoever ran the job, an admin, or a door exposing errors.
- **A row leaves the hosted door only through `reads.redact_row_error`.** The
  first `/row` skipped it, which sent a raw warehouse message to anonymous web
  callers while MCP withheld the same text. A new door that hands out rows
  calls the helper.
- **A refused confirm does not spend its token** (only an `ok` audit row
  does), so the page keeps the token when the server refuses one.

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

### Methods — a plugin registry (12 registered)

| Family | Registry names |
|---|---|
| Parametric (`from_suffstats` + `from_samples`) | `t-test`, `paired-t-test`, `z-test`, `cuped-t-test`, `paired-cuped-t-test`, `ratio-delta` |
| Bootstrap (vectorised block-streaming engine) | `bootstrap`, `paired-bootstrap`, `poisson-bootstrap`, `paired-poisson-bootstrap`, `post-normed-bootstrap`, `paired-post-normed-bootstrap` |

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

## M5–M10 as built (specs are canonical)

**M5 shipped** (the implementation record is
[m5-implementation-plan.md](../../docs/specs/m5-implementation-plan.md)): the always-valid
sequential engine (`stats/sequential/`, opt-in `ci_kind='always_valid'`), the readout under
sequential + weekly-cycle chip, the sub-day anytime-valid multinomial SRM (Lindon & Malek),
`abk plan` (`planning/`), and the two A/A columns deferred from M4 — the `sequential.enabled`
side-by-side peeking FPR (D8) and the composed FWER/FDR sweep over the multi-metric family
(D9, via the shared `stats.correction.composed_significance`).

**M6 shipped** (the record is
[m6-implementation-plan.md](../../docs/specs/m6-implementation-plan.md)): the DX / docs /
orchestration / release layer — `abk init-claude` + the packaged `.claude` assets
(`abkit/cli/assets/claude/`: the managed `CLAUDE.md` block, 9 operator rules, 7 skills), the
single-source docs site (`website/` Astro, live at abkit.pipelab.dev), Prefect scaffolding in
`abk init` (`runners/`), BI reference (tool-agnostic SQL + one Grafana dashboard), `abk
test-report` + the `abkit/notify/` channel layer, `abk plan` **runtime/ASN** (WP-A, from
the cohort's arrival rate + always-valid ASN; M8 later made the cohort source
conditional — see "M8 cohort facts"), the A/A **sequential × composed** family sweep
(WP-B, `validate/family.py`), and the release engineering (`__version__ = 0.1.0`, classifier
`3 - Alpha`, the wheel-namelist + `pip install` DoD gates, `tests/docs/test_docs_single_source.py`)
behind the WP10 exit gate (`tests/e2e/test_release_readiness.py` + ≥2 adversarial rounds).
**Zero statistical-number changes across M2–M6** (no `ALGORITHM_VERSION` moved, goldens intact,
`abkit.stats` purity held). The sole remaining **named future deferral** (no version promise)
is `alpha_spending`/group-sequential (a `scheme: alpha_spending` config error names it); the
tagged PyPI publish is the maintainer's G1 step.

**M7 shipped** (the record is
[m7-implementation-plan.md](../../docs/specs/m7-implementation-plan.md) — done
table, per-WP as-built notes, exit-gate log; released as `0.2.0` — tagged and
published to PyPI): the validate
vectorization + iteration-policy milestone — the WP0 live multi-arm
Review-mode fix, the WP1 scalar hot path + hardening bucket A1–A8 (~149× on
`normal_test`), the WP2 batch significance kernels
(`supports_vectorized`/`from_suffstats_array`, bit-exact via `_libm_pow`),
the WP3 `vector_resample` block-streamed GEMM engine, the WP4 `score_cell`
dispatcher (~10×/cell), the WP5 parity + executable perf gates, the stretch
WP7 vectorized family sweep (~18×), and the WP6 policy (opt-in
`--family-sweep`, per-cell auto-N, warn-never-cap). **Zero statistical
numbers moved** — no `ALGORITHM_VERSION` bump, both e2e matrix gates
byte-identical; see "M7 vectorization facts" above for the working contracts.

**M8 shipped** (the record is
[m8-implementation-plan.md](../../docs/specs/m8-implementation-plan.md); PRs
#46–#51 + the WP7 docs-sync/release PR; **released as `0.3.0`** — tagged and
published to PyPI): the no-copy
assignment default + the opt-in incremental `assignment.cohort_copy` engine +
`abk run --resync-cohort` + the both-mode e2e legs + the three-way docs sync —
see "M8 cohort facts" above for the working contracts. **Zero statistical
numbers moved** (cross-mode parity gates; no `ALGORITHM_VERSION` bump).

**M9 shipped** (the record is
[m9-implementation-plan.md](../../docs/specs/m9-implementation-plan.md); PRs
#53–#56 + #58 + the WP6 exit-gate PR #59; **released as `0.4.0`** — tagged and
published to PyPI): the additive compute engine + CUPED
Tier-E — see "M9 facts an assistant must know" above for the working
contracts. **Zero statistical numbers moved** (the flag on/off parity gate;
no `ALGORITHM_VERSION` bump). The **library** default of
`compute.incremental_reads` is still off, but since PERF-1 `abk init` writes
`true` and `abk run` will not stay quiet about an undecided project — the flip
criteria in
[cumulative-intervals.md §4.1](../../docs/specs/cumulative-intervals.md) have
been executed, with the numbers in §4.2 (facts below).

**M10 shipped** (the record is
[m10-implementation-plan.md](../../docs/specs/m10-implementation-plan.md) —
done table, per-WP as-built notes, the §3 exit-gate record, the §6 review log;
PRs #61–#64 + the exit-gate PR; **released as `0.5.0`** — tagged and published
to PyPI): timestamps + both track schema breaks +
explore polish — the renamed `start_ts`/`horizon_ts` window with
`interval_anchor` and the one `ExperimentConfig.grid()` factory (WP1–WP2), the
dropped `_ab_results` date columns + the renamed/widened `_ab_experiments`
window (WP2–WP3), the decoupled `heavy_lock` (WP4) and the bootstrap resample
memo (WP5). See "M10 facts an assistant must know" and the M3 explore facts
above for the working contracts. **Zero statistical numbers moved** (no
`ALGORITHM_VERSION` bump; the exit gate's window golden was captured from the
pre-M10 code itself) — with one disclosed derived-number change,
`horizon_seconds()` across a DST transition.

**M11 shipped** (the record is
[m11-implementation-plan.md](../../docs/specs/m11-implementation-plan.md) —
done table, per-WP as-built notes, the exit-gate log; PRs #66, #68, #69,
#71–#75 + the docs-only decisions PR #67; **released as `0.6.0`** — tagged
and published to PyPI): `abk dashboard`, the
project-level cockpit — the job registry `tuning/jobs.py` (DASH-1), the row
shaper `overview.py` (DASH-2), the launcher server `dashboard_server.py`
(DASH-3 page/stats routes + DASH-4 job routes), `abk run --metric` (DASH-4a),
the third committed bundle `dashboard.js` from `web/src/dashboard/` (DASH-5),
the `abk dashboard` command + docs + both wheel-namelist gates (DASH-6), and
the live-HTTP exit gate `tests/e2e/test_dashboard_session.py` (DASH-7). See
"M11 dashboard facts an assistant must know" above for the working contracts.
**Zero statistical numbers moved** (no `ALGORITHM_VERSION` bump; every verdict
the page shows is `readout.evaluate()`'s). CRUD config editing was explicitly
phase 2 — it shipped as the `0.6.x` UI-1 interstitial (facts below).

**M12 shipped as `0.7.0`** — notifications wired to six routable signals behind
`abk run --notify` / `abk validate --notify`, nine channels, dedup in
`_ab_notify_states`, and fail-soft as the binding property (facts above; record:
[m12](../../docs/specs/m12-implementation-plan.md) §7).

**M13 shipped as `0.8.0`** — five opt-in statistical options (`correction:
holm`, `contrasts: vs_control`, `guardrail_correction: none`, `interval: score`
on `z-test`, `interval: fieller` on the five mean methods) plus the A/A sign
column `fpr_negative_share`, with **no default moved** and no
`ALGORITHM_VERSION` bumped (facts above; record:
[m13](../../docs/specs/m13-implementation-plan.md)).

**Next — the polish track continues: M17 → `0.10.x` (`0.10.0` and `0.10.1` released), then M18 → `0.11.0`
(the readout in the warehouse, added 2026-12-07), M15 → `0.12.0`, M16 →
`0.13.0`** (reordered 2026-11-29: the hosted backend + MCP goes first; track
approved 2026-07-18; it absorbs the whole "Post-baseline hardening" backlog —
see the track section in [ROADMAP.md](../../ROADMAP.md);
[m7](../../docs/specs/m7-implementation-plan.md),
[m8](../../docs/specs/m8-implementation-plan.md),
[m9](../../docs/specs/m9-implementation-plan.md),
[m10](../../docs/specs/m10-implementation-plan.md),
[m11](../../docs/specs/m11-implementation-plan.md),
[m12](../../docs/specs/m12-implementation-plan.md) and
[m13](../../docs/specs/m13-implementation-plan.md) are all implementation
records now, and **so is
[m14-implementation-plan.md](../../docs/specs/m14-implementation-plan.md)** —
all six WPs are merged (✅ DEC-1 the declared `control:` → ✅ DEC-2
treatment-pair verdicts + the per-metric rollup → ✅ DEC-3 the report →
✅ DEC-4 dashboard·explore·notify·CLI → ✅ DEC-5 `validate`/`plan`/SRM →
✅ DEC-6 the exit gate), **released as `0.9.0`**, under
the posture that **M14 moves no persisted number, no alpha and no verdict
`0.8.0` already issues — with ONE deliberate exception, DEC-5's `_ab_aa_runs`
power/achieved-MDE for multi-arm experiments, which were measuring a design
nobody runs**: the read-time family is built from ROWS, so verdicting
a treatment pair that is already in it cannot move a threshold, and a two-arm
experiment renders an identical DOM on every surface (the BAKED FILE is not
byte-identical — the payload gains keys and the report's stylesheet grows).
**That posture is now MEASURED, not argued** — `tests/e2e/
test_multi_arm_decisions.py` reproduces two persisted tables and seven read
two-arm surfaces from a real
`v0.8.0` checkout field for field against an enumerated 17-key addition set, and
asserts the two deliberate moves with their direction (DEC-6 facts above).
M17 (next) has its design contract —
[m17-implementation-plan.md](../../docs/specs/m17-implementation-plan.md)
(APP-1…APP-9: `abkit/control/` extracted from the dashboard, planning as an
API, stdio `abk mcp`, hosted `abk serve` behind a gateway, the local
exploratory path, writes + proposals, the web) — **APP-1…APP-8 are merged
** (released as `0.10.0` and `0.10.1`, plus APP-6's `pr` half on `main`; facts
above); APP-9 is not built yet (`0.10.2`);
M18 (the readout in the warehouse, `0.11.0`), M15 and M16 are still contours, each opening with its own design session. The `0.6.x`
**PLAN-1/PLAN-2** interstitial is closed (released as `0.6.1`/`0.6.2`; design
contract: [cli-and-dx.md](../../docs/specs/cli-and-dx.md) "`abk plan` sizing
gaps"); the second `0.6.x` interstitial is closed too, released as `0.6.4` —
**UI-1** (CRUD YAML editing in `abk dashboard`; it restated the launcher
invariant it does not actually violate — facts above), **UI-2** (`abk ui`
alias) and **PERF-1** (the additive read path made discoverable; the scaffold
flipped to `incremental_reads: true`), tagged and published to PyPI.
One WP = one session =
one PR; **M7–M12 moved no statistical number** (parity gates + empty
`ALGORITHM_VERSION` grep) and **M13 moved no DEFAULT** — its numbers are opt-in,
the `ALGORITHM_VERSION` grep is still empty (D4), and the byte-compatibility
gate compares against a real `v0.7.0` checkout; M13/M15 use full change control. Two binding
inter-milestone contracts: the M8→M9 one (honored — STATE/tail-scan SQL builds
ONLY through `build_cohort_backend`) and M10's (the planner is reached ONLY
through `ExperimentConfig.grid()`). **THREE factories are AST-gated now** —
`grid()` (`tests/core/test_grid_factory_is_the_only_entry.py`),
`contrast_pairs()` (`tests/config/test_contrast_pairs_is_the_only_entry.py`) and
`ExperimentConfig.control` (`tests/config/test_control_is_the_only_entry.py`);
the cohort-factory contract is still honor-system, which is exactly the shape
that let a decorative knob reach none of eight call sites — a gate for it is a
named follow-up. A shape gate is necessary and not sufficient: DEC-1's review
reverted five call sites with a wrapper the walk could not see and the gate
stayed green, so each rerouted surface owes a behavioural assertion too.
Read before coding:

- The M5 as-built + the math → [m5-implementation-plan.md](../../docs/specs/m5-implementation-plan.md),
  [statistics-changes.md §4](../../docs/specs/statistics-changes.md),
  [cumulative-intervals.md §6](../../docs/specs/cumulative-intervals.md)
- The A/A matrix contracts (M4 + M5 + M6 + M7 as-built, incl. the §9
  implementation note) → [aa-false-positive-matrix.md](../../docs/specs/aa-false-positive-matrix.md)
- The blocking must-fix checklist → [quorum-review.md](../../docs/specs/quorum-review.md)
- The cockpit & readout as-built contracts → [data-contract-and-reporting.md §5](../../docs/specs/data-contract-and-reporting.md),
  [cli-and-dx.md §2](../../docs/specs/cli-and-dx.md); the **dashboard's** own
  contract (launcher discipline, row shape, job routes) →
  [m11-implementation-plan.md](../../docs/specs/m11-implementation-plan.md)
- The implementation records → [m2](../../docs/specs/m2-implementation-plan.md),
  [m3](../../docs/specs/m3-implementation-plan.md),
  [m4](../../docs/specs/m4-implementation-plan.md),
  [m5](../../docs/specs/m5-implementation-plan.md),
  [m7](../../docs/specs/m7-implementation-plan.md),
  [m8](../../docs/specs/m8-implementation-plan.md),
  [m9](../../docs/specs/m9-implementation-plan.md),
  [m10](../../docs/specs/m10-implementation-plan.md),
  [m11](../../docs/specs/m11-implementation-plan.md),
  [m12](../../docs/specs/m12-implementation-plan.md),
  [m13](../../docs/specs/m13-implementation-plan.md),
  [m14](../../docs/specs/m14-implementation-plan.md)

## Invariants (do not violate)

1. `abkit.stats` stays pure (numpy/scipy/statsmodels only).
2. Never change a number silently (version bump + changes entry + A/A).
3. Methods are plugins; nothing special-cases a method name.
4. The DB manager stays generic (`table_name`-keyed); `_ab_*` semantics live
   in `internal_tables/` only.
5. Greenfield storage — never copy the legacy `marts.*` schema.
6. Renderer stays framework-free (baked payload + self-contained JS).
7. Keep `init-claude` assets, `docs/`, and these rules in sync on release.
