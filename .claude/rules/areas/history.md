---
paths:
  - "ROADMAP.md"
  - "CHANGELOG.md"
  - "docs/specs/m*-implementation-plan.md"
  - "docs/specs/quorum-review.md"
  - ".claude/skills/abk-release/**"
---
# abkit architecture — history

> Milestone history: what shipped when, the status narrative, the release record. Part of the contributor rules, split out of [architecture.md](../architecture.md) (the always-loaded core) and loaded only when a session touches a matching path. Same rule as the core: this file must never claim unbuilt code exists.

## Status narrative as of `0.14.14` (moved from the core file)

> The contributor/assistant condensation of the system **as it exists in code**.
> Reflects: **M1–M15, M17 and M18 shipped, plus the `0.12.0` and `0.13.0` interstitials (latest `0.14.14`)** and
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
> [m12-implementation-plan.md](../../../docs/specs/m12-implementation-plan.md) §7.
> **M14 shipped as `0.9.0`** — DEC-1…DEC-6 merged and released, the multi-arm
> decision layer on every surface (the cut also pinned `statsmodels<0.15`:
> `0.15.0` returns `nan` from a non-converged `solve_power`). Its record is
> [m14-implementation-plan.md](../../../docs/specs/m14-implementation-plan.md).
> **M17 shipped in three cuts. APP-1…APP-4, APP-7a and APP-7b were released
> as `0.10.0`** —
> `abkit/control/`, the layer every door calls; planning as an API; `abk mcp`,
> the stdio MCP door; `abk serve`, the hosted read-only door; and the local
> exploratory path (`abkit/local/`, `abk export`, `get_unit_query`, signed
> settings, the local file tools — facts below). APP-5 (hosted writes) is merged
> too, and so are APP-6's `local` half (config proposals + the checkout
> refresh) and APP-8 (the web on the platform), released with the bounded
> render as `0.10.1`; APP-6's `pr` half (only its real-repository run waits
> for the bot account) and APP-9 (the exit gate) shipped as `0.10.2`, which
> closed M17.
> **M18 shipped as `0.11.0`** — RO-1…RO-4 merged and released: the readout
> snapshot (`_ab_readouts`, `_ab_rollups`) and the `readout` step,
> `_ab_cohort_looks`, the readout's inputs in `_ab_experiments`, and the exit
> gate. Its record is
> [m18-implementation-plan.md](../../../docs/specs/m18-implementation-plan.md).
> **`0.12.0` is an interstitial** — the redesigned `abk serve` web (#145, the
> Plan rework #146) and the agent guides over MCP, which replaced
> `abk init-claude` (#147; facts in areas/agent.md).
> **`0.13.0` is the second interstitial** — audiences for planning (#149) and
> the traffic forecast (#150; facts in areas/audiences.md). **`0.13.1`**
> adds its two follow-ups — a metric's `maturity_days` and the traffic check
> after launch (#152) — and the refreshed website (#153).
> **M15 shipped as `0.14.0`** — MTH-1 `reference: student` (#156), MTH-2
> `requires_samples` + `mann-whitney` (#157), MTH-3 BCa measured and
> withdrawn (#159), MTH-4 the clustered-fraction warning + `ratio-delta` = CR0
> (#160), MTH-5 the exit gate against a real `v0.13.1` capture (#161); no
> `ALGORITHM_VERSION` moved (facts in areas/stats.md); **`0.14.1`** adds the
> false-alarm check on the web's Checks tab (#164); **`0.14.2`** the Results tab with
> every metric at once, the groups by name and a forest-plot range bar (#166; facts in
> areas/surfaces.md); **`0.14.3`** nothing on the web drawn by the browser (own
> drop-downs, calendar, tooltips), a searchable metric picker, words in the
> metric's unit and the draft plan in the metric's `unit_key` (#168); **`0.14.4`**
> which way is good on every metric line, and only Higher/Lower where
> `desired_direction` is not declared, plus a level-2 warning for it (#170); **`0.14.5`** the web installs as an app
> behind a sign-in gateway, PNG icons, the chart from the first estimate, and a
> README that says what abkit is for (#172, #173); **`0.14.6`** a plan's history read aggregates
> in the warehouse and steps down to a 10%/1% unit sample when it is too big, a refused read is
> named instead of "no data", and `abk serve --public-url` links every reply to its web page
> (#175, #176); **`0.14.7`** a safety metric is not called safe because its harm was not
> proven, the direction reads as the experiment's aim (#178), and `secondary_correction: none`
> corrects only the main and the safety metrics (#179); **`0.14.8`** the web's Plan page plans
> the whole experiment — every metric with a role and method, the groups, how sure, a bootstrap
> sized ≈ (#181); **`0.14.9`** the downloaded report is the web's experiment page, and the
> web's opened metric carries everything the old report showed (#183); **`0.14.10`** a read-only server names the caller's role (#185); **`0.14.11`** `external_id` (one abkit experiment = one launch) and `owner`/`external_id` in `_ab_experiments` (#187); **`0.14.12`** the web speaks the experiment's cadence instead of "day" (#189); **`0.14.13`** times on the looks of a sub-day cadence, hours of progress on a run under three days, the cadence on the Setup tab (#191); **`0.14.14`** a wrong `project` says what the name is, `web` (the web's group and why) on the MCP replies, only the regressed safety metrics named (#193). Record:
> [m15-implementation-plan.md](../../../docs/specs/m15-implementation-plan.md).
> Design contracts for what is being *built next* (M16)
> live in [docs/specs/](../../../docs/specs/) + [ROADMAP.md](../../../ROADMAP.md);
> this file must never claim unbuilt code exists.
> Keep in sync with `docs/` and the agent guides `abk mcp` serves
> (`abkit/agent/`) on every release.

## M5–M10 as built (specs are canonical)

**M5 shipped** (the implementation record is
[m5-implementation-plan.md](../../../docs/specs/m5-implementation-plan.md)): the always-valid
sequential engine (`stats/sequential/`, opt-in `ci_kind='always_valid'`), the readout under
sequential + weekly-cycle chip, the sub-day anytime-valid multinomial SRM (Lindon & Malek),
`abk plan` (`planning/`), and the two A/A columns deferred from M4 — the `sequential.enabled`
side-by-side peeking FPR (D8) and the composed FWER/FDR sweep over the multi-metric family
(D9, via the shared `stats.correction.composed_significance`).

**M6 shipped** (the record is
[m6-implementation-plan.md](../../../docs/specs/m6-implementation-plan.md)): the DX / docs /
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
[m7-implementation-plan.md](../../../docs/specs/m7-implementation-plan.md) — done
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
[m8-implementation-plan.md](../../../docs/specs/m8-implementation-plan.md); PRs
#46–#51 + the WP7 docs-sync/release PR; **released as `0.3.0`** — tagged and
published to PyPI): the no-copy
assignment default + the opt-in incremental `assignment.cohort_copy` engine +
`abk run --resync-cohort` + the both-mode e2e legs + the three-way docs sync —
see "M8 cohort facts" above for the working contracts. **Zero statistical
numbers moved** (cross-mode parity gates; no `ALGORITHM_VERSION` bump).

**M9 shipped** (the record is
[m9-implementation-plan.md](../../../docs/specs/m9-implementation-plan.md); PRs
#53–#56 + #58 + the WP6 exit-gate PR #59; **released as `0.4.0`** — tagged and
published to PyPI): the additive compute engine + CUPED
Tier-E — see "M9 facts an assistant must know" above for the working
contracts. **Zero statistical numbers moved** (the flag on/off parity gate;
no `ALGORITHM_VERSION` bump). The **library** default of
`compute.incremental_reads` is still off, but since PERF-1 `abk init` writes
`true` and `abk run` will not stay quiet about an undecided project — the flip
criteria in
[cumulative-intervals.md §4.1](../../../docs/specs/cumulative-intervals.md) have
been executed, with the numbers in §4.2 (facts below).

**M10 shipped** (the record is
[m10-implementation-plan.md](../../../docs/specs/m10-implementation-plan.md) —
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
[m11-implementation-plan.md](../../../docs/specs/m11-implementation-plan.md) —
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
[m12](../../../docs/specs/m12-implementation-plan.md) §7).

**M13 shipped as `0.8.0`** — five opt-in statistical options (`correction:
holm`, `contrasts: vs_control`, `guardrail_correction: none`, `interval: score`
on `z-test`, `interval: fieller` on the five mean methods) plus the A/A sign
column `fpr_negative_share`, with **no default moved** and no
`ALGORITHM_VERSION` bumped (facts above; record:
[m13](../../../docs/specs/m13-implementation-plan.md)).

**Next — the polish track continues: M17 is closed (`0.10.0`, `0.10.1`, `0.10.2`) and M18 is
closed (`0.11.0`, the readout in the warehouse), the web + agent-guides
interstitial shipped as `0.12.0`, audiences for planning + the traffic forecast shipped as `0.13.0`, M15 (new methods) shipped as `0.14.0`, then M16 → `0.15.0`** (reordered 2026-11-29: the hosted backend + MCP goes first; track
approved 2026-07-18; it absorbs the whole "Post-baseline hardening" backlog —
see the track section in [ROADMAP.md](../../../ROADMAP.md);
[m7](../../../docs/specs/m7-implementation-plan.md),
[m8](../../../docs/specs/m8-implementation-plan.md),
[m9](../../../docs/specs/m9-implementation-plan.md),
[m10](../../../docs/specs/m10-implementation-plan.md),
[m11](../../../docs/specs/m11-implementation-plan.md),
[m12](../../../docs/specs/m12-implementation-plan.md) and
[m13](../../../docs/specs/m13-implementation-plan.md) are all implementation
records now, and **so is
[m14-implementation-plan.md](../../../docs/specs/m14-implementation-plan.md)** —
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
M17 has its implementation record —
[m17-implementation-plan.md](../../../docs/specs/m17-implementation-plan.md)
(APP-1…APP-9: `abkit/control/` extracted from the dashboard, planning as an
API, stdio `abk mcp`, hosted `abk serve` behind a gateway, the local
exploratory path, writes + proposals, the web) — **APP-1…APP-9 are merged and
released** as `0.10.0`, `0.10.1` and `0.10.2` (facts in areas/serve.md);
M18 (the readout in the warehouse) is **released as `0.11.0`** — record:
[m18-implementation-plan.md](../../../docs/specs/m18-implementation-plan.md) (RO-0 ran
2026-12-10; ✅ RO-1 — the snapshot tables + the `readout` step —, ✅ RO-2 — `_ab_cohort_looks` —, ✅ RO-3 — the readout's inputs in `_ab_experiments` — and ✅ RO-4 — the exit gate) — M15 (new methods) is **released as `0.14.0`** — record: [m15-implementation-plan.md](../../../docs/specs/m15-implementation-plan.md) — and M16 is still a contour, opening with its own design session. The `0.6.x`
**PLAN-1/PLAN-2** interstitial is closed (released as `0.6.1`/`0.6.2`; design
contract: [cli-and-dx.md](../../../docs/specs/cli-and-dx.md) "`abk plan` sizing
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

- The M5 as-built + the math → [m5-implementation-plan.md](../../../docs/specs/m5-implementation-plan.md),
  [statistics-changes.md §4](../../../docs/specs/statistics-changes.md),
  [cumulative-intervals.md §6](../../../docs/specs/cumulative-intervals.md)
- The A/A matrix contracts (M4 + M5 + M6 + M7 as-built, incl. the §9
  implementation note) → [aa-false-positive-matrix.md](../../../docs/specs/aa-false-positive-matrix.md)
- The blocking must-fix checklist → [quorum-review.md](../../../docs/specs/quorum-review.md)
- The cockpit & readout as-built contracts → [data-contract-and-reporting.md §5](../../../docs/specs/data-contract-and-reporting.md),
  [cli-and-dx.md §2](../../../docs/specs/cli-and-dx.md); the **dashboard's** own
  contract (launcher discipline, row shape, job routes) →
  [m11-implementation-plan.md](../../../docs/specs/m11-implementation-plan.md)
- The implementation records → [m2](../../../docs/specs/m2-implementation-plan.md),
  [m3](../../../docs/specs/m3-implementation-plan.md),
  [m4](../../../docs/specs/m4-implementation-plan.md),
  [m5](../../../docs/specs/m5-implementation-plan.md),
  [m7](../../../docs/specs/m7-implementation-plan.md),
  [m8](../../../docs/specs/m8-implementation-plan.md),
  [m9](../../../docs/specs/m9-implementation-plan.md),
  [m10](../../../docs/specs/m10-implementation-plan.md),
  [m11](../../../docs/specs/m11-implementation-plan.md),
  [m12](../../../docs/specs/m12-implementation-plan.md),
  [m13](../../../docs/specs/m13-implementation-plan.md),
  [m14](../../../docs/specs/m14-implementation-plan.md)
