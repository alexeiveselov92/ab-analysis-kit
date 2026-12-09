# M17 Implementation Plan — app integration: the hosted backend + MCP → `0.10.0`

> **STATUS: APPROVED (2026-11-29); APP-1…APP-4, APP-7a and APP-7b released as `0.10.0`; APP-5, APP-6's `local` half and APP-8 released as `0.10.1`; APP-6's `pr` half (its real-repository run waits for the bot account) and APP-9 (the exit gate) released as `0.10.2` — M17 is closed; this file is an implementation record now.** Written in the M17 design session and
> revised after one adversarial review round. That round produced 26 findings,
> one of them a blocker; all are folded in, and the log is §9.
>
> The owner answered all eight §6 questions the same day; the answers are
> recorded there and in the decisions they settle. One thing is still to come,
> and only APP-6's run against the real repository needs it: the bot account
> for `pr` mode.
>
> M17 was pulled ahead of M15/M16 on 2026-11-29 (maintainer). It keeps its name
> and ships as `0.10.0`.
>
> **Inputs:**
> - the owner's direction in [ROADMAP.md](../../ROADMAP.md) §M17 (#115);
> - detectkit's RFC 0001, the hosted control plane
>   (`../detektkit/docs/rfcs/0001-hosted-control-plane.md`), phases 1–3 as built
>   in detectkit `0.68.0` at `027f44a`. Its `/api/v1` arrived later in `e1e41d7`
>   and is not released yet;
> - two code audits run at the top of the session: abkit at `f9143ee` (the
>   `0.9.0` cut) and detectkit at the same commits.
>
> Every statement here about what the code does today was read, not remembered.
>
> **No blind re-derivation was run.** M17 adds no estimator, interval or
> correction. Every number the platform shows comes from a function that already
> exists.

## 0. Goal, posture, and what exists

### 0.1 The goal (owner, 2026-11-29)

Soon:
- analysts and product managers both work with abkit through MCP;
- analysts have a web app with a backend to manage experiments, behind the
  company's gateway;
- product managers use the library in their own reports.

The direction in ROADMAP §M17 fixes the shape:
- abkit owns its backend and MCP, grown out of the UI server;
- two access levels, operate and read;
- planning is a set of MCP tools, including the choice of the primary and
  guardrail metrics;
- exploratory breakdowns are computed by the library on the caller's machine,
  over a per-unit file, never by the server;
- the team's rules are readable as settings;
- BI embedding stays out, and `_ab_results` stays the contract.

### 0.2 Posture: what M17 must not move

**1. No statistical number moves.** There is no `ALGORITHM_VERSION` bump and no
new method math.
- Read tools serialize what `readout.evaluate()`, `build_report_payload` and
  `build_experiment_row` already return.
- Planning tools call the same `planning/sizing.py` functions, with the same
  constants. No trajectory count or history window is ever clamped silently. An
  over-limit request is **refused**, not shrunk, because shrinking would change
  the number (review #18).
- The local path calls `abkit.stats` with the same `MethodConfig` the
  confirmatory run binds.

**2. The launcher discipline of M11 extends to the platform.**
- The server never runs the pipeline in-process. Every `run`, `validate`,
  `unlock` and `clean` is a real `abk` subprocess.
- The server never takes the pipeline lock. The read-only `check_lock` probe is
  allowed, as in M11.
- Computation happens only through named library seams: `pipeline/readout`,
  `reporting/builder`, and `planning`. That is not a new exception. The report
  route already runs `srm_culprit` and `srm_summary` through
  `reporting/builder`, and the planner builds moments today.
- The gate is an import rule. `abkit/control/` and `abkit/serve/` never import
  `abkit.stats` directly. That rule is a new AST gate with a hostile fixture.
  There is no existing "no statistic except via evaluate" gate to extend; the M11
  gate covers lock names, plus one `evaluate` spy on the editor routes
  (review #13).

**3. The server holds no dataset beyond one call's working set.** Some read
calls do materialize warehouse rows in server memory:
- a direct-mode cohort snapshot;
- a population window for planning.

Every such call is bounded (D12). Nothing is cached across calls, and nothing
exploratory is ever persisted (review #11).

**4. Existing commands keep their behaviour.**
- `abk plan` text output is byte-identical (APP-2 golden).
- `abk dashboard` / `abk ui` DOM and route JSON are byte-identical.
- The report is byte-identical.
- Every `_ab_*` table the pipeline creates is unchanged.

There are two deliberate, flagged CLI changes. Both are invisible unless an
environment switch is set, or they are a new flag:
- **`ABK_RESULT_LINE=1`** makes `abk run` / `abk validate` print one
  machine-readable `::abk-result::{json}` line, carrying the per-experiment
  status including `locked` (APP-5). That is needed because a locked
  `abk run` exits **0**: `run.py` prints a no-op line and raises only on
  `failed`. A job that collided with another replica would otherwise read as a
  green success that computed nothing — the M11 lesson about a CLI that exits 0
  on an empty selection, again (review #6).
- **`abk plan --json`** (APP-2).

**5. Optional and isolated.**
- `abkit/serve/` and the MCP SDK sit behind a `[serve]` extra.
- `abkit/control/` does NOT (amended by APP-1): `abk dashboard` is a core
  command and routes through it, so the layer needs only core dependencies.
  The extra gates the doors that need the SDK, never the layer.
- The pipeline, `cli.main` and `abkit.stats` never import them. This is enforced
  by the detectkit subprocess isolation test: a fresh interpreter, and
  `sys.modules` inspected after the import.
- The platform's own tables are created only by `abk serve --enable-writes`.

### 0.3 What exists today (audit at `f9143ee`)

**No MCP layer exists yet.**
- There is no MCP, no ASGI/HTTP-framework dependency, and no `actor`, `role` or
  `audit` concept (`pyproject.toml`, grep).
- So everything below is new surface.

**The dashboard calls the library directly.**
- It is a stdlib `ThreadingHTTPServer` on 127.0.0.1, authenticated with a
  one-shot `?token=`.
- Its routes call `overview`, `jobs`, `config_files` and `reporting` directly
  (`tuning/dashboard_server.py:930`, `:973`).
- APP-1 extracts those calls into `abkit/control/`.

**The read seams are already library functions that do not print.**
- `readout.evaluate(experiment, rows, *, project)` is pure, and
  `ExperimentReadout.to_dict()` serializes it (`pipeline/readout.py:617`, `:236`).
- `load_experiment_readout` (`notify/dispatch.py:89`).
- `build_experiment_row(_safe)` (`tuning/overview.py:696`, `:734`).
- `build_report_payload` (`reporting/builder.py:380`).
- `find_calibration` (`tuning/recompute.py:274`).
- `get_aa_runs`.
- The read tools wrap these.

**The declared-pair predicate is the same in four copies, but each surface warns
differently.**
- The copies: `overview.py:463`, `dispatch.py:70`, `builder.py:424-447`,
  `session.py:511-518`.
- `dispatch` is silent and returns `None` when only undeclared rows exist.
- `overview` warns once.
- `builder` counts the dropped rows per metric.
- `session` uses `UNDECLARED_PAIR_CAUSES`.
- `control/` therefore shares a `(kept, dropped)` helper, and every surface keeps
  its own wording. This follows the architecture rule "each owes its own loud
  line" (review #1).

**`ProjectContext` / `load_project_context` is the nearest thing to a project
handle (`cli/commands/_context.py:27`, `:48`).**
- It finds the root from the cwd.
- It raises `click.ClickException`.
- It requires `profiles.yml`.
- `validate_project_configs` also refuses missing or empty `experiments/` and
  `metrics/` directories (`config/validator.py:109-150`).
- `control.load_project(root=…)` relaxes each of those four deliberately
  (review #2).

**One `BaseDatabaseManager` holds one connection.**
- The connection lives at `_sql_manager.py:86` / `clickhouse_manager.py:65`.
- `InternalTablesManager` also carries per-instance state:
  - the `next_version_ts` monotonic source (`_base.py:51-74`);
  - lock ownership;
  - the per-manager PK/version registration used by the insert path
    (`_sql_manager.py:84`, `:185-193`).
- That shapes the D12 pool and the D13 single-writer rule (review #9).

**The planner is reachable only through the CLI and only prints**
(`cli/commands/plan.py:70`, `:134`, `:313`, `:948`).
- It needs an experiment YAML.
- Its helpers raise click exceptions, and the command ends with `SystemExit(1)`.
- Internally the result is already structured: `ComparisonPlan`,
  `SizingResult`, `RuntimePlan` and `AsnResult` (`planning/sizing.py:193`).
- APP-2 lifts the planner into an API.

**`--from-history` already exists, but it measures distinct units, not a daily
rate** (`loaders/exposure_source.py:287`, `compute/recompute_backend.py:186-221`).
- It renders a metric over whole days before an experiment's start, without a
  cohort, and returns per-unit aggregates over the whole window.
- That count is distinct units over W days, not a per-day rate (review #17).
- It yields no covariate correlation.
- APP-2 reuses it, and the plan names exactly what it estimates.

**`RecomputeBackend.render` renders the metric window only**
(`recompute_backend.py:131-133`).
- It takes no pre-period window, while `load_cutoff` passes `cov_window`.
- The CUPED covariate is joined in Python, with absent units set to 0.0
  (`metric_loader.py:88-91`).
- APP-7b adds a `render_cutoff` that returns both renders plus the join rule
  (review #12).

**A direct-mode cohort read always runs `validate_and_snapshot`.** That pulls the
whole cohort into memory (`exposure_source.py:343-354`; `plan.py:274-299`).
APP-7b adds a render-only path with no snapshot (review #11).

**Jobs live in memory only (`tuning/jobs.py:212`).**
- Limits: 20 jobs, 5000 lines, one pipeline job at a time per process, no actor.
- They spawn through `_CLI_PREFIX`, the M11 bootstrap that drops the cwd from
  `sys.path` (`dashboard_server.py:234-260`).
- Gates already in place: the `JOB_KINDS` whitelist, `spawn_deduped`, and
  `JobManagerClosed`.
- **This is the registry the platform keeps.** detectkit's spawns
  `python -m detectkit.cli.main`, the cwd-injection shape M11 fixed (review #5).

**No CLI command has `--json`** (grep). The server never parses CLI text (§0.2
point 4).

**`abk clean` takes no lock, and `abk unlock` clears locks**
(`cli/commands/clean.py`, `unlock.py:44-49`).
- Only the in-process `spawn_pipeline` gate keeps them from overlapping a run
  today.
- With several replicas, nothing does.
- D13 has to answer this (review #15).

**`abk explore` cannot be hosted as it is** (`tuning/server.py:381`, `:495`,
`:929`).
- It writes `_ab_aa_runs` in-process under the validate lock.
- It shuts itself down on Apply.
- It bakes its token into the HTML.
- It assumes one experiment per process.
- So explore is not hosted in M17 (D11).

**There is no winsorization or cap anywhere in the stats core.**
- D14 was arbitrated but not implemented
  ([m4-implementation-plan.md](m4-implementation-plan.md) D14, :591).
- A cap can be written in a metric's SQL today.
- A cap as a method param is an M15 change-control item (D9, review #3).

**What "the team's rules" resolve to.**
- The CUPED lookback is a param of the comparison's `MethodConfig`.
- Alpha and `desired_direction` are experiment-level and are not in
  `method_config_id`, which is a pure function of `(name, params)`
  (`config/method_config.py:24-66`).
- D8 builds on this.

## 1. Shape

```
 product / analyst agent ─► company MCP gateway (OAuth, groups, tool selectors) ─► /mcp      (bearer A) ┐
                                                                                                         ├ abk serve ─┬─► project A: git checkout (refreshed, D15), _ab_* state
 analyst browser ─► sign-in proxy (identity header) ──────────────────────────► /, /api/v1 (bearer B) ┘  (control   └─► project B …
                                                                                                            layer)      + abk subprocesses (jobs)
 analyst laptop ─► abk dashboard / abk ui / abk explore   (localhost — unchanged)
 any laptop     ─► abk mcp (stdio): read tools over a local checkout + local-file analysis
                ─► python: abkit.local.compare_file(...) ◄── per-unit file + sidecar ◄── abk export | get_unit_query
```

**`abkit/control/`** is the one layer both doors call.
- **Queries** are reads.
- **Actions** are mutations. Each takes an `Actor`, checks a role, and writes the
  audit log.

**`abk serve`** is one process.
- It serves MCP over Streamable HTTP (stateless, JSON responses) at `/mcp`, the
  versioned API at `/api/v1`, and `/health`.
- From APP-8 it also serves the web app.
- It serves several projects and is stateless across replicas.

**`abk mcp`** (stdio) is the local door.
- Its read tools run over a local checkout, read-only by enforced design.
- It also carries the local-file analysis tools.

## 2. Decisions

The **Source** column records where each decision comes from:
- **owner** — the 2026-11-29 direction;
- **session** — proposed here and open to owner override (§6);
- **port** — detectkit's as-built choice;
- **review** — changed by the review round (§9).

| # | Decision | Source |
|---|---|---|
| D1 | **Port RFC 0001's shape, not its code wholesale.** | owner, port, review |
| D2 | **The command is `abk serve`.** | owner (§6 Q1) |
| D3 | **Auth v1 trusts the gateway, with one token per door.** | port, review |
| D4 | **Read and operate run on one server, enforced twice.** | owner, port |
| D5 | **Roles are three cumulative email lists.** | owner (§6 Q6) |
| D6 | **Config changes are proposals.** | owner, port, review |
| D7 | **Exploratory breakdowns run on the caller's machine.** | owner (§6 Q2, Q3) |
| D8 | **"The team's rules" are the resolved comparison, delivered signed.** | owner (§6 Q8), review |
| D9 | **M17 has no cap or winsorization.** | session |
| D10 | **The exploratory marker is structural.** | session |
| D11 | **`abk explore` is not hosted in M17.** | session |
| D12 | **Concurrency and bounds.** | session, review |
| D13 | **Jobs and audit persist, with one writer per job.** | port, review |
| D14 | **Release cadence.** | owner (§6 Q5) |
| D15 | **The served checkout is refreshed, and `local` mode is single-replica.** | review |

### D1 — Port RFC 0001's shape, not its code wholesale

Near-verbatim ports, with renames:
- `actor`, `errors`, `roles`, `confirm`;
- `registry`, minus its row shape;
- `subprocess_env`;
- the `proposals` Protocol, `ConfigChange` and the `LocalStore` skeleton;
- `GitHubStore`;
- the settings-validation pattern and the auth gate;
- the `call`/`act` timeout wrappers;
- the audit/track/flush loop and authorize→run→audit;
- the isolation tests, the Dockerfile and the image workflow.

**Kept from abkit, not ported:** the job registry, `tuning/jobs.py` with
`_CLI_PREFIX`. Only persistence and the actor fields come from detectkit.

**Rewritten:** queries, overview, experiment files, the planners and the role
meanings.

**`/api/v1` follows detectkit's `e1e41d7` design**, not a released one: GET-only,
a strict query parser, ISO timestamps.

### D2 — The command is `abk serve`

- This keeps parity with `dtk serve`, so one gateway setup describes both tools.
- Environment variables use the prefix `ABK_SERVE_*`.

### D3 — Auth v1 trusts the gateway, with one token per door

**One bearer per door.**
- `ABK_SERVE_MCP_TOKEN` guards `/mcp` and nothing else.
- `ABK_SERVE_WEB_TOKEN` guards `/` and `/api/v1` and nothing else.
- `via` is derived from which token matched, never self-reported. A leak on one
  door cannot forge identities on the other.
- The `Bearer` scheme is matched case-insensitively.

**Identity.**
- The person is read from a configured identity header. It may differ per door:
  `--mcp-identity-header`, `--web-identity-header`.
- With no identity, a caller can only read.

**Starting with writes enabled requires:**
- an identity header on every enabled door;
- a dedicated `ABK_SERVE_CONFIRM_SECRET`. A per-replica random secret would break
  "preview on A, confirm on B".

**Confirm tokens** bind `(action, project, target, actor, sha256(params))`.
Without the params digest, a `preview_clean` could confirm a broader clean.

**Gate details.**
- `/health` needs no auth, touches no DB, and returns `{status, version}` only.
  It never returns project names or the writes flag.
- Only the `lifespan` ASGI scope bypasses the gate; websocket and every other
  scope are refused.

**Web writes get CSRF defence.** Required from APP-8:
- the `Origin` / `Sec-Fetch-Site` must be same-origin;
- a custom request header must be present.

A full OAuth resource server stays "later".

### D4 — Read and operate run on one server, enforced twice

**What counts as a read.** A read writes nothing and has a bounded warehouse
cost.

**Naming is the gateway's read ceiling.**
- Every read tool's name starts with a read verb: `^(list|get|query|plan)_`.
- Every read tool carries `readOnlyHint`.
- No write tool may start with a read verb, so a gateway's regex selector is a
  reliable read-only ceiling.
- abkit's read verbs differ from detectkit's by `plan`, which replaces `replay`.

**One declaration table.**
- One table, `(name, description, annotations, role, doors)`, defines both the
  stdio and the hosted tools.
- The naming test runs over the union of every tool with every switch on.
  detectkit's naming test misses its proposal tools.

**Warehouse-cost reads are rate-limited per identity.** These are the `plan_*`
tools and `get_unit_query`. Anonymous callers get the lowest budget
(`--anon-plan-budget`).

### D5 — Roles are three cumulative email lists

- `ABK_SERVE_ANALYSTS` may run and validate, and propose an experiment create or
  change.
- `ABK_SERVE_OPERATORS` may also unlock.
- `ABK_SERVE_ADMINS` may also clean, and propose a delete.
- Anyone identified is a reader. A reader may read and plan, within the budget.

### D6 — Config changes are proposals

**Modes and branches.**
- `--config-writes pr|local`, with detectkit's semantics.
- A manual run uses the default branch only.
- A proposal covers experiment YAML only. Metrics stay deferred (UI-3).
- Branches are named `abk/<project>/<kind>-<experiment>-<hex12>`.
- `list_proposals` filters by project and paginates.

**A proposal created from `plan_draft` is incomplete by construction** (review
#16):
- the draft YAML carries an explicitly unfilled assignment;
- level 1 refuses an unfilled assignment;
- so `propose_experiment_create` requires the caller to supply the assignment
  SQL, or a `query_file` that exists in the repository.

### D7 — Exploratory breakdowns run on the caller's machine

**The local entry.** `abkit.local.compare_file(...)` takes a per-unit file plus
its sidecar (D8) and returns an `ExploratoryResult`.

**One install, two ways to call it** (§6 Q3). The caller installs the library
(`pip install "ab-analysis-kit[serve]"`, the version pinned). Then either:
- the caller's agent writes Python against `abkit.local` directly; or
- the caller registers the same install's stdio `abk mcp` with the agent, and
  the agent calls the local tools of §3.

Both compute on the caller's machine with the same code. The local MCP exists
to hold an agent to the library's methods: an agent with only a file and a
Python prompt tends to write its own test. The local MCP is not a separate
artifact, and it is not the hosted server.

**Where the file comes from:**
- `abk export`, for an analyst with a warehouse profile;
- the caller running the SQL that `get_unit_query` returns, through a warehouse
  tool of their own (for example, a warehouse MCP's export to a file). The
  server returns SQL, never rows.

**What stays off the server:** nothing exploratory is written to `_ab_*`, and
the server-side variants stay rejected.

**Path scope.** The stdio tools read only under `--files-root`, which defaults to
the cwd. An agent cannot read arbitrary local files through them (review #26).

### D8 — "The team's rules" are the resolved comparison, delivered signed

**What the server returns.** `get_method_settings` returns the comparison's
settings:
- `method`, `params`, `method_config_id`;
- `effective_alpha`, `test_type`, `desired_direction`;
- `covariate_lookback`;
- plus the identity context the confirmatory row was computed under: experiment,
  metric, pair orientation, `min_units_per_arm`.

**Signing** (§6 Q8: signed, owner 2026-11-29 — adding a signature later costs
more than relaxing one).
- The server **HMAC-signs** the dict with `ABK_SERVE_SETTINGS_SECRET`.
- **The key never leaves the server.** An HMAC key on a laptop is a key the
  agent on that laptop can sign with, which would make the signature decorative.
- The local path computes *from* the signed dict, never from loose params:
  `compare_file` and the local MCP take the dict as given and carry it, with its
  signature, verbatim into the `ExploratoryResult`.
- Locally, `settings_verified` is `None`, meaning "not checked here". It becomes
  `True`/`False` when the result is checked where the key lives: the read tool
  `get_settings_check(settings, signature)` on the server. A report that
  publishes the snapshot calls it.
- `ExploratoryResult` also reports the local `ALGORITHM_VERSION` beside the
  server's.
- Named alternative, not taken: an asymmetric signature (the laptop verifies
  with a public key). It needs a cryptography dependency, since the stdlib has
  no Ed25519. The HMAC form is the one to relax or replace later.

**What a valid signature proves.** The settings are the team's, unaltered. It
does not prove the numbers were computed with them. An agent that writes its own
code can attach a genuine dict to any number. Nothing on the caller's machine
can prevent that, and the D10 marker is why it is tolerable.

**What the check does not do.** A bare `method_config_id` comparison cannot stop
a substitution: the id is a pure function of `(name, params)`, and alpha and
direction are not in it. So the unsigned check is stated as an **integrity and
version-skew check**, never as an anti-substitution guarantee (review #8).

**Defaults for a metric with no experiment.** An optional, additive project-level
`statistics.method_defaults` block (by metric type) supplies them. It touches no
existing hash, and it is built in APP-2 (review #23).

### D9 — M17 has no cap or winsorization

- No cap exists today.
- A cap as a method param belongs to M15, under change control.
- A cap can already be written in a metric's SQL.

### D10 — The exploratory marker is structural

`ExploratoryResult` carries:
- `exploratory: true`, `decision_valid: false`;
- a fixed note: uncorrected for multiplicity, and not a decision;
- the `method_config_id`, the signed settings dict with its signature, and
  `settings_verified: bool | None` (`None` until the server checks it, D8);
- `reproduces_row: bool | None` (APP-7a).

These are fields, not prose (STAT-1's `family_divergence` lesson).

### D11 — `abk explore` is not hosted in M17

- Its four assumptions in §0.3 do not survive a shared server.
- Analysts keep running it locally.
- A follow-up could host it, with Apply turned into a proposal and validate into
  a job.

### D12 — Concurrency and bounds

**The pool.**
- Each project gets a pool of K `(manager, InternalTablesManager)` pairs:
  `--db-pool`, default 4.
- For the dashboard, `ProjectHandle` uses K=1 and exposes the existing
  `db_lock`, so `TestDbLock` and the render-holds-lock tests keep their meaning
  (review #14).
- Each pool member registers the platform tables at checkout. Otherwise the
  insert path degrades to a plain INSERT, which duplicate-keys.

**Timeouts.**
- Each call runs under `anyio.fail_after(--tool-timeout)`, around
  `to_thread.run_sync(..., abandon_on_cancel=True)`. Without
  `abandon_on_cancel`, the timeout does not fire until the thread returns.
- Every pooled connection gets a server-side statement timeout ≤
  `--tool-timeout`:
  - PostgreSQL: `statement_timeout`;
  - MySQL: `max_execution_time`;
  - ClickHouse: `max_execution_time`.
  So an abandoned thread ends.
- A pair whose thread outlives 2× the timeout, or whose connection is in an
  aborted transaction, is evicted and closed.
- A full pool answers "busy" at once.

**What a timeout means.** A timed-out write may already have spawned its job, so
audit `error` is not the same as "nothing happened". The reply says so
(review #10).

**Bounds on warehouse reads.**
- A cap on units materialized per call (`--max-units-per-call`).
- A cap on how many metrics one candidate-ranking call may take.
- A maximum history window.
- Over a limit, the call is refused with a message (review #18).

### D13 — Jobs and audit persist, with one writer per job

**Tables.**
- `_ab_jobs` and `_ab_audit_log` sit in a separate `PLATFORM_TABLES` registry.
- They are created by `abk serve --enable-writes` only.
- The dialect-safety and table-contract gates extend to that registry, because
  they iterate `INTERNAL_TABLES` today (review #21).
- They stay outside `EXPERIMENT_KEYED_TABLES`, so `abk clean` never touches them
  (verified: `_maintenance.py:32-80`).

**Job ids** are `token_hex(16)`.

**One writer per job.** Every write of a job's record comes from the replica
that spawned it: its pump thread, with one per-project version source.

**Transitions are monotone.** A record never moves from `done`/`failed` back to
`running`. Last-write-wins (LWW) on equal timestamps can otherwise resurrect a
stale state: PostgreSQL overwrites on `<=`, and ClickHouse keeps an arbitrary row
(review #9).

**Serialization across replicas.** "One pipeline job at a time" holds across
replicas only for `run` and `validate`, through the CLI's own `_ab_tasks` lock.
For `clean` and `unlock`, the platform refuses while any `_ab_jobs` row for the
project is `running` on any replica. The residual race is documented: a terminal
`abk run` started outside the platform is invisible to it. Making `abk clean`
take locks is a CLI change, recorded as a follow-up (review #15).

### D14 — Release cadence

- **`0.10.0`:** the first deployable read platform. That is APP-1, APP-2, APP-3,
  APP-4 and APP-7a/7b.
- **`0.10.1`:** writes and proposals, APP-5 and APP-6.
- **`0.10.2`:** the web and the exit gate, APP-8 and APP-9.

This follows the `0.6.x` precedent, so no milestone is renumbered.

**Amended 2026-12-03 (maintainer).** APP-6's `pr` half waits for the
deployment's bot account, and APP-8 did not need it. So `0.10.1` shipped
APP-5, APP-6's `local` half, APP-8 and the bounded render; `0.10.2` carries
APP-6's `pr` half and APP-9.

### D15 — The served checkout is refreshed, and `local` mode is single-replica

**Refresh.**
- `--checkout-refresh <interval>` runs a fast-forward-only `git fetch` + merge
  per project root.
- Then it re-resolves through the UI-1 `reload_selection` discipline. A failure
  keeps the previous selection and warns.
- It also runs on demand after a proposal merges, triggered by an
  analyst-callable `refresh_project` action.
- Without the refresh, APP-9's "propose → merge → run" would run the old YAML.

**`local` mode.** `--config-writes local` is refused when the server is declared
multi-replica (`--replicas > 1`). It is otherwise documented as single-box only
(review #20).

## 3. The MCP tool surface

### Read set

The name prefix is `list_|get_|query_|plan_`, and every tool carries
`readOnlyHint`. This is the set the gateway gives stakeholders.

| Tool | Returns | Seam | WP |
|---|---|---|---|
| `list_projects` | name, experiment/metric counts, `tables_ready`, backend | registry | 3 |
| `list_experiments` | one row per experiment: status, headline, leader, effect + CI, p/α, elapsed, SRM, locked | `build_experiment_row_safe` | 3 |
| `get_experiment` | the config summary: arms, control, contrasts, window, cadence, comparisons + roles | `ExperimentConfig` | 3 |
| `get_readout` | `ExperimentReadout.to_dict()` | `load_experiment_readout` | 3 |
| `query_series` | one pair's cumulative looks, clamped point count, ISO timestamps | `load_results` + the shared pair helper | 3 |
| `get_calibration` | the D3 chip state + the latest A/A cells, **with the DEC-6 caveat**: the lookup does not know the pair, so a multi-arm row written before `0.9.0` is flagged (review #25) | `find_calibration`, `get_aa_runs` | 3 |
| `list_metrics` / `get_metric` | type, columns, description, tags. SQL only under `--expose-sql`, which applies equally to `get_unit_query` (review #12) | project | 3 |
| `get_method_settings` | the signed D8 dict | `MethodConfig`, `effective_alphas` | 7b |
| `get_settings_check` | whether a settings dict + signature is the server's, unaltered (D8) | `hmac.compare_digest` | 7b |
| `get_unit_query` | `render_cutoff`'s `{metric_sql, preperiod_sql, join_rule, unit_sort, sidecar}`, built on the render-only cohort path (no snapshot) | `exposure_source` / `recompute_backend` | 7b |
| `plan_experiment` | the structured plan of an existing experiment | `planning.plan_experiment` | 3 (on APP-2) |
| `plan_draft` | the plan of a draft + the draft YAML with an unfilled assignment | APP-2 | 3 |
| `plan_metric_candidates` | per candidate: the history moments + the achievable MDE, sorted by sensitivity, with the caveats of APP-2 | APP-2 | 3 |
| `get_report_link` | the hosted report URL | — | 8 |
| `get_job` / `list_jobs` | state, log tail, the `::abk-result::` outcome | platform | 5 |
| `get_experiment_source` / `list_proposals` | YAML + digest; open proposals for this project | config store | 6 |

### Write set

No write tool starts with a read verb. All of them sit behind `--enable-writes`,
are role-checked, and are audited.

| Tool | Role | WP |
|---|---|---|
| `run_experiment` | analyst | 5 |
| `run_validate` | analyst | 5 |
| `refresh_project` | analyst | 6 |
| `preview_unlock` → `unlock` | operator | 5 |
| `preview_clean` → `clean` | admin | 5 |
| `propose_experiment_create` / `propose_experiment_change` | analyst | 6 |
| `preview_delete_experiment` → `propose_experiment_delete` | admin | 6 |

### Local set

These run on stdio `abk mcp` only, confined to `--files-root`, with no
warehouse.

| Tool | Returns |
|---|---|
| `get_file_info` | columns, row count, arms, nulls, and the sidecar if present |
| `query_file_comparison` | an `ExploratoryResult` |
| `query_file_segments` | the same over a column's distinct values (a bounded count), each result exploratory |

*(Renamed in APP-7b from `describe_file` / `compare_file` /
`compare_file_segments`: the declaration table's read-verb gate requires every
read tool to start with `list_`/`get_`/`query_`/`plan_`, and these are reads.)*

## 4. Work packages

One WP = one session = one PR.

### APP-1 — `abkit/control/`: extract the layer

There is no visible change.

**Scope**
- `control/{actor,errors,project,registry,queries,actions,serialize}.py`.
- `load_project(root, selector, profile)`: an explicit root and `ControlError`s,
  with the four relaxations of §0.3.
- The D12 pool. The dashboard runs at K=1 with its `db_lock`.
- `queries` over the read seams.
- `actions` for the dashboard's jobs (through `tuning/jobs.py` + `_CLI_PREFIX`)
  and the editor's save/create/delete, each taking an `Actor`.
- The shared `(kept, dropped)` declared-pair helper, with each surface keeping
  its own wording.
- The dashboard rerouted through `control/`.

**DoD**
- Every M11/UI-1 dashboard test passes unchanged, `TestDbLock` included.
- A **new** import gate: `control/` never imports `abkit.stats` or `abkit.cli`.
  It has a hostile fixture that proves the gate bites.
- The lock-name AST gate and the lock spy extend to `control/`.
- Subprocess isolation: the pipeline, `abkit.stats` and `cli.main` never import
  `control`.

**As built (APP-1).** Deltas from the scope above, each deliberate:
- **The pool's statement timeout and eviction are APP-4's**, because both need
  `--tool-timeout`. The platform-table registration at checkout is APP-5's,
  with the tables. The pool itself is built: K pairs, a waiter takes whichever
  slot frees first, `checkout(wait=False)` answers busy at once, and `close()`
  never closes a connection a call still holds.
- **`queries` covers the dashboard's reads only.** The other read seams
  (`load_experiment_readout`, `find_calibration`, `get_aa_runs`) arrive with
  the tools that need them, which §3 assigns to APP-3.
- **Door wording is a handle field** (`DoorWording`). The refusal messages
  are shared, but "press Reload configs" is a dashboard button. The dashboard
  keeps its phrases byte for byte, and every other door gets neutral ones.
- **Every expected failure is a `ControlError`**, including the ones the seams
  underneath raise: `config_files`' `ValueError`, an unknown window preset, a
  closed job registry (503). The 400-class errors also subclass `ValueError`,
  so the dashboard's replies kept their bytes.
- **An `ActionEvent` is emitted for every attempt**, with `outcome` set to
  `ok`, `refused` or `error`, so APP-5's audit has one path. A sink that
  raises is swallowed, because the action has already happened.
- **`load_project` takes an absolute root only.** A broken experiment YAML
  opens the project empty, with a warning, rather than refusing it. The
  first checkout's manager runs the managers' existing
  `CREATE … IF NOT EXISTS`; a read-only manager mode is APP-4's.
- **`commands.subprocess_env` scrubs `ABK_SERVE_*`** now, before APP-4 adds a
  secret to it (the detectkit port).
- **The declared-pair helper is `ExperimentConfig.split_declared_rows`**, in
  `config`, not in `control/`. Its readers are the report, notify and explore,
  and none of them may import the control layer. `readout._filter_rows` keeps
  the same membership test inline, because it is one pass with three
  exclusive causes.
- **The lock gate covers `clear_lock`**, the force-release `abk unlock` uses.
  The m11 gate predates it, and the APP-1 suite checks the dashboard module
  against the full list.

### APP-2 — planning as an API (+ `method_defaults`)

**Scope**
- `abkit/planning/plan.py`, `plan_experiment(handle, experiment, *, …) ->
  ExperimentPlan`, a frozen dataclass with `to_dict()` that wraps the
  `ComparisonPlan` list.
- `abk plan` becomes a printer over it, with byte-identical text against a
  captured golden.
- `abk plan --json`.
- `plan_draft(handle, draft)`. The draft schema covers:
  - metrics, plus methods or `method_defaults`;
  - arms and split, timezone, intended start, duration;
  - `traffic_per_day` **or** history.

  It builds an in-memory `ExperimentConfig` whose assignment is a marked
  placeholder. Planning never renders the assignment, and the emitted YAML
  carries it unfilled (D6).
- `plan_metric_candidates`.
- The `statistics.method_defaults` project block.

**Estimators, stated exactly** (review #17)
- **History traffic** is the distinct units in the metric's population over a
  window **equal to the planned duration**, divided by that duration. It is an
  upper bound on exposure only under that condition, and the plan prints it.
- **No covariate correlation comes from history.** A CUPED candidate is ranked
  as a plain t-test, and the plan says so.
- **Ratio and bootstrap comparisons are refused by sizing.** They are listed as
  "not rankable", not dropped.
- **Guardrails are chosen for harm, not sensitivity.** The ranking says so.

**DoD**
- The text output is unchanged.
- No `click.*` remains in `planning/`.
- `plan_draft` over a draft equal to an existing experiment, **given the same
  `--baseline` and `--arrival-rate` overrides**, returns that experiment's plan
  field for field (review #16).
- An over-limit history or candidate request is refused.

**As built (APP-2).** Deltas from the scope above, each deliberate:
- **`plan_experiment` takes plain inputs, not a handle**: `(experiment,
  project, project_root, metrics_by_name, manager, options, limits)`.
  `planning/` is library code and must not import the control layer (whose
  readers include the CLI). APP-3's control query wraps it with a pool
  checkout.
- **`preflight(...)` holds every refusal that needs no warehouse.** That covers
  option ranges, the metric filter, `max_looks`, and the door's `PlanLimits`.
  `abk plan` runs it before opening a connection, as it did before the move.
- **`PlanLimits`**: `max_history_days`, `max_candidates`, `max_looks` (which
  also bounds the ASN's `20 000 × looks` arrays) and `max_comparisons`, plus
  `expose_errors`. A hosted door sets `expose_errors=False`, so a driver's SQL
  excerpt or a server path never reaches a reply; the reply names the error's
  type. **Deferred to APP-4:** `--max-units-per-call`. The cohort snapshot and
  the population render load whole result sets, and a cap needs a hook in the
  loaders, next to the pool's statement timeout.
- **The JSON names its two "powered" questions apart.**
  `powered_at_baseline_n` is the tree's ✓/✗, which a draft reports as `null`.
  `fits_horizon` answers "does the rate collect the binding required-N before
  the horizon". `required_n_total` covers every arm at the declared split.
- **A draft is level-2 validated** (`validate_experiment_level2(...,
  render_smoke=False)`), so it cannot plan what `abk run` would refuse.
  `data_lag` and `interval_anchor` are draft fields, so a sub-day draft plans.
- **History traffic counts DISTINCT units** (`_HistoryBaselines.units`), never
  a fraction metric's trials, which the moments' `n` is.
- **Candidates rank by MAGNITUDE.** A negative baseline gives a negative
  relative MDE.
- **`method_defaults` must take its key's input kind.** A `fraction` default of
  `t-test` fails at load.
- **The golden was widened to every printer branch** (41 scenarios), and the
  widening was captured on the pre-change commit, not on HEAD.

### APP-3 — `abk mcp` (stdio) + the declaration table

**Scope**
- The `[serve]` extra (`mcp>=1.27,<2`, `uvicorn`), with a lazy import and a
  friendly missing-extra error raised before any DB opens.
- The one declaration table.
- The read set marked WP 3 in §3, over a local checkout, and the planning tools.
- The `init-claude` MCP registration snippet.

**DoD**
- The naming/annotation test over the declared union, every switch on.
- Subprocess isolation.
- An in-process MCP client e2e over the scaffolded project.

**As built (APP-3).** Deltas from the scope above, each deliberate:
- **The agent-facing reads live in `control/reads.py`**, beside the
  dashboard-shaped `control/queries.py`. A door that answers an agent wants ISO
  timestamps and self-describing replies; the dashboard's tests pin its ms
  shapes, and one module serving both would have to fork every reply.
- **`list_projects` is declared in the table too**, as is every read tool. The
  hosted door reuses the same `build_server(registry, door=...)`, so APP-4
  adds a door, not a second tool set.
- **`ProjectHandle` carries the door's policy**: `plan_limits` (a planning call
  is bounded by them) and `expose_sql`. The stdio door sets no limits; a
  local agent works over the operator's own warehouse.
- **The MCP registration snippet ships in the packaged `rules/cli.md`**, which
  the routing table now points to. It does not go in a new rule file, and
  `init-claude` does not write the user's `.mcp.json`: that file is the user's
  to compose.
- **No per-identity budget yet.** `warehouse_cost` is declared on the three
  `plan_*` tools, and the hosted door's rate limit (D4) reads it in APP-4.
  Over stdio there is one identity, the operator.
- **The review round fixed the door's safety, and each fix is pinned in
  `tests/mcp/test_review_pins.py`:**
  - **A read-only connection.** Managers take `ensure_locations=False`: the
    door issued `CREATE DATABASE/SCHEMA IF NOT EXISTS` on its first call.
  - **A stdout guard.** A large stray print mid-call hung the client.
  - **`expose_sql` governs every SQL-bearing text**, including errors and a
    connection failure.
  - **Tools run off the event loop.**
  - **One time frame**, UTC with `Z`, in every reply.
  - **Argument names in refusals**, not CLI flags.
  - **`list_projects` carries `backend` and `tables_ready`**, the last from a
    non-blocking probe.
  - **Fixtures moved to three arms with a declared non-first control**, where
    the default pair, the effective alpha and the raw alpha all differ.
- **Two e2e layers.** One is an in-process client session calling every tool
  over the scaffold after a run. The other is a real `abk mcp` subprocess over
  a stdio pipe, which is the only one that can catch a stray `print` to stdout
  corrupting the protocol.

### APP-4 — `abk serve` (hosted, read-only) + the image

**Scope**
- `abkit/serve/{settings,app,mcp_app,api_v1,projects}.py`.
- Streamable HTTP (`stateless_http`, `json_response`), with DNS-rebind
  protection off behind the gateway.
- Multiple projects.
- The D3 gate with per-door tokens.
- `/health`, as in D3.
- `/api/v1`, GET-only.
- The D12 timeouts and budgets.
- `Dockerfile` + `Dockerfile.dockerignore`, never a root `.dockerignore`.
- The image workflow.
- A deployment guide, which states plainly that the trusted header is safe only
  behind the gateway.

**DoD**
- `TestClient` e2e:
  - bearer refusal in any case;
  - door separation: the MCP token is refused on `/api/v1` and vice versa;
  - a websocket scope is refused;
  - a timeout yields 504 with the slot released after the statement timeout.
- A **live smoke** of the built image on PostgreSQL in Docker, plus one call
  through the company gateway to verify its `Accept` header.

**As built (APP-4).** Deltas from the scope above, each deliberate:
- **The live smoke is NOT run here** (it ran at APP-9 — see there). A built image on PostgreSQL in Docker,
  plus one call through the company gateway to check its `Accept` header, needs
  Docker and the gateway. It is the deployment's first step, recorded in
  `abkit-private` and owned by APP-9's exit gate. Everything that can be
  checked without Docker is checked:
  - the build context admits exactly what the Dockerfile copies;
  - the image runs as a non-root user;
  - the image installs the `serve` extra.
- **A root `.dockerignore` already exists: it is the website's.** The image's
  rules live in `Dockerfile.dockerignore`, which BuildKit prefers for that
  Dockerfile, so neither build governs the other.
- **The hosted door reuses `abk mcp`'s `build_server`** through a
  `CallPolicy`: timeout + `abandon_on_cancel`, identity from the request's
  headers, the planning budget, a log line. There is still one tool table and
  one error path.
- **Eviction is by hold time** (> 2× the statement timeout). An aborted
  transaction needs no separate rule: the SQL managers already roll back on
  any error.
- **The budget is in memory and per replica**, so with R replicas the ceiling
  is R × N, and the guide says so. A shared counter needs the platform tables,
  which arrive in APP-5.
- **`/api/v1` has no draft or candidate routes**: they take a structured body,
  and the API is GET-only until APP-8's web needs them. They are MCP-only
  meanwhile.
- **`/` (the web) answers 404 until APP-8.**
- **The review round added the bounds a waiting pool hid.** The first build
  let a request WAIT for a pool slot. Under load every request then parked a
  thread until its own timeout and ran its query for a client that already
  had a 504. Now:
  - the hosted handle's pool does not wait (`pool_wait=False` → 503 at once);
  - `--max-inflight` caps the threads a timed-out call abandons. The permit
    is released by the worker thread, so an abandoned call still counts until
    it really ends;
  - `--max-body` bounds an MCP body (413, chunked included);
  - `GET /mcp` is 405, because a stateless door has no stream to hold open;
  - a doubled identity header is 400, because the gateway must REPLACE the
    header, never append to it;
  - the budget answers 429 with `Retry-After`;
  - `nan`/`inf` are refused at the query parser and in the planner;
  - a 504 is only the door's own deadline (`cancel_called`), never a
    `TimeoutError` from inside the work;
  - a backend that rejects the statement-timeout variable is served with one
    warning per project.

### APP-7a — the local library path (parallel with APP-2…APP-4)

**Scope**
- `abkit/local/`:
  - `read_unit_file`: CSV via stdlib, Parquet via an optional `[parquet]` extra.
    CSV writes floats with `repr` and unit keys as `str()`.
  - `compare_file(path, settings, *, sidecar)`.
  - `compare_segments`.
  - `settings_for(project_root, experiment, metric)`.
- `abk export --select <exp> --metric <m> --at <cutoff> --out <file>`. It is
  read-only and takes no lock, through `build_cohort_backend`. It writes:
  - the file in canonical `str(unit)` order, with the covariate already joined
    (absent → 0.0) and the stratum column;
  - a **sidecar**: experiment, metric, pair orientation, `end_ts`, `n_samples`,
    `min_units_per_arm`, the covariate-joined flag, the stratum column and the
    method settings.

  `compare_file` derives the bootstrap seed from the sidecar exactly as
  `analyze` does.

**DoD: parity, stated per family** (the review blocker, #7)
- Over a frozen `SyntheticWarehouse` fixture, `compare_file` on `abk export`'s
  file reproduces the persisted row at rel-1e-9 for:
  - t-test, z-test (fraction), ratio-delta;
  - CUPED;
  - a stratified metric;
  - each bootstrap family (with the derived seed).
- Rows with `ci_kind='always_valid'` are **refused**. τ² is anchored at the
  series' first usable look, which a single-cutoff file cannot reproduce.
- A below-`min_units_per_arm` cutoff returns the same "withheld" outcome as the
  pipeline.
- Rows computed through the incremental read path compare at rel-1e-9, never
  byte.
- On live data, parity is **not** claimed: late data and a live cohort move.
  `reproduces_row` is `None` there.
- `abkit.stats` purity holds.

**As built (APP-7a).** Deltas from the scope above, each deliberate:
- **One per-pair implementation.** `analyze_cutoff`'s loop was extracted
  unchanged into `pipeline.analyze.compare_pairs`, which both the pipeline and
  `abkit.local` call. Parity holds by construction rather than by a second
  transcription, and the paired-design refusal now lives in it too. A local
  settings dict never passed level 2, and a paired method over two independent
  arms pairs units by position.
- **`settings_for(root, experiment, metric)` takes no `method`.** The config
  refuses a metric referenced twice, so one metric has one comparison.
- **The export certifies the FILE, read back.** It uses the same path
  `compare_file` runs, not the in-memory load. The first build certified the
  load and was blind to round-trip defects: at an empty cutoff the header
  dropped the covariate column, yet the export was certified, and
  `compare_file` then refused the file. The header now follows the settings
  (`uses_covariate`/`has_stratum`), never the data.
- **The file and the sidecar land atomically, as a pair.**
  - Both are written under temporary names and renamed into place.
  - A previous sidecar is removed before the new data appears, so a crash
    leaves new data with no sidecar, never with an old one. An old one would
    carry the wrong cutoff, the wrong rows and the wrong seed.
  - The sidecar records the file's sha256.
- **`reproduces_row` is a self-consistency check, and is worded as one.**
  - The sidecar is caller-side and unsigned.
  - `True`/`False` only for an unchanged file (the digest matches) under its
    own settings and columns; anything that could make the check vacuous
    answers `None`.
  - `False` therefore means "this install computes the method differently",
    or that the recorded rows were edited.
  - APP-7b, when it signs settings, should sign `{end_ts, rows, file_sha256}`
    as well, or the published claim stays install-level.
- **The sidecar is additive-only within format 1.** Unknown keys are kept in
  `extra`, and `signature` is reserved for APP-7b, so a newer writer does not
  break a `0.10.0` reader.
- **Warehouse stratum types are carried in order.**
  - Each type is mapped order-preserving and injective, which is all
    `np.unique` reads:
    - NUMERIC becomes int or float;
    - a date or naive datetime becomes its ISO text;
    - a UUID becomes its canonical text;
    - a numpy scalar is unwrapped.
  - A merge (two Decimals mapping to one float) is refused.
- **A p-value is compared relatively all the way down** (`abs_tol=0`). The
  M9 `1e-12` floor would call `1e-30` and `9e-13` the same, which is exactly
  the tail a version skew moves.
- **`settings_verified` is not an init field.** A caller cannot construct a
  "verified" result.

### APP-7b — the server-side half (after APP-3)

**Scope**
- `RecomputeBackend.render_cutoff`: both renders plus the join and sort rules.
- The render-only cohort path in `exposure_source`: no `validate_and_snapshot`;
  `has_stratum` comes from a `LIMIT 1` probe.
- `get_unit_query`, `get_method_settings` (signed) and `get_settings_check`.
- The local MCP tools.
- The *abk-explore-locally* `init-claude` skill. It never presents an
  `ExploratoryResult` as a verdict.

**DoD**
- Running `get_unit_query`'s SQL through the test warehouse and feeding the
  result to `compare_file` gives the same numbers as the APP-7a parity fixture.
- The render-only path issues no snapshot query (counted).

**As built (APP-7b).** Deltas from the scope above, each deliberate:
- **The local tools are renamed** to pass the read-verb gate (see §3).
- **`get_unit_query` returns two SQLs and a rule, never one joined query.** It
  returns:
  - `metric_sql`, exactly what `load_cutoff` executes (a test captures the
    executed SQL and compares);
  - `preperiod_sql` for a CUPED pre-period;
  - a structured `join_rule`;
  - a sidecar with `covariate_from`.
  
  `compare_file(covariate_file=...)` applies the join with the pipeline's rule:
  NULL is dropped, an absent unit gets 0.0, and the last arm by name wins. A
  test checks this against `attach_covariate`. A single joined SQL would need
  per-dialect join semantics (ClickHouse's `join_use_nulls`) that nothing here
  could test.
- **An empty cohort is refused** on the render-only path
  (`EmptyCohortError` → `NotReadyError`), as `abk run` refuses. Otherwise
  `NULL AS stratum` would be baked into SQL that later differs from the
  pipeline's.
- **A stratified comparison over a CSV refuses an untyped stratum.**
  `np.unique` sorts strata, and guessing "str" for integers re-draws the
  resample (measured 13% relative off). A CUPED file without its covariate
  names `covariate_file`.
- **The signature binds the PROJECT** (one key serves every project), and
  `get_settings_check` reports `current` beside `verified`. A signature
  outlives a later alpha or method change, and `current` re-resolves the
  settings against the config.
- **The hosted door's `--expose-sql` never un-redacts error text.**
  `ProjectHandle.expose_errors` is pinned `False` there. On stdio the one
  switch still governs both.
- **`--files-root` defaults to the served project's root, not the cwd.**
  - A desktop client may start the server in `/` or the home directory, and
    `/` and the home directory are refused outright.
  - Several projects require the flag.
  - The tools bound a file at 512 MB and a Parquet file at 20 M rows before
    reading.
  - `get_file_info` lists at most 50 arms.
- **`query_file_*` take a `sidecar` path.** A copy with a joined attribute
  column has no sidecar by name, and the split-by-attribute flow needs the
  original's.
- **Named limitation: confinement is against the agent's arguments, not a
  concurrent writer inside the root.** A symlink swapped between the check and
  the open (TOCTOU) needs write access inside the root, and a stdio agent with
  that access usually has a shell anyway. An fd-based open is the named
  follow-up.
- **`settings_for` and the D8 dict carry no project field.** The signature adds
  the project instead, so the dict stays identical to what the export's sidecar
  records.

### APP-5 — writes: jobs, audit, roles, two-step

**Scope**
- `--enable-writes`, `PLATFORM_TABLES`, the single-writer job records (D13).
- `RoleBook`, `Confirmer` (params-bound, its own secret).
- `ABK_RESULT_LINE` in `abk run` / `abk validate` (§0.2 point 4).
- The jobs and their tools:
  - `run_experiment`, `run_validate`;
  - `get_job` / `list_jobs`;
  - `preview_unlock` → `unlock`, `preview_clean` → `clean`.

  `clean` and `unlock` are refused while a run is active on any replica (D13).
- `subprocess_env()` strips `ABK_SERVE_*`.

**DoD**
- Each write refuses a caller without an identity and a caller without the role.
- Each write is audited as ok, denied or error.
- `get_job` answers across replicas.
- A collided `run` reports `locked`, not success.
- The lock spy holds over every write.

**As built (APP-5).** Deltas from the scope above, each deliberate:
- **The write set is hosted-only**, registered only under `--enable-writes`.
  A write needs a person and a role, and the stdio door has neither.
  `/api/v1` stays GET-only until APP-8's web brings CSRF.
- **A job's "running" record is written BEFORE the child exists**, on the
  spawning thread (the registry's `on_create` hook). The first build wrote it
  from the pump thread. Two lenses found the consequences:
  - a window in which `get_job` answered "no job" and the cross-replica guard
    saw nothing;
  - a failed write that left a live job invisible.
  
  Now an unrecordable job is never started. The terminal write comes from the
  pump (`on_finish`), or from `on_abort` when the spawn fails, so the order
  cannot invert.
- **Shutdown joins the pump threads** (bounded) before the stores close, so a
  stopped job ends `stopped`, not `running`. A closed store refuses rather
  than reopening, and a broken connection is dropped and retried once. A stuck
  "running" record would otherwise block clean/unlock everywhere for 12 hours.
- **A dead replica's job is closed explicitly.** Preview with its id in
  `abandon_jobs`; the token binds that choice, and confirming writes the
  record `abandoned`.
- **The confirm token carries its params** (the abandon list, the preview's dry
  run), readable but MAC-bound, so the confirming call cannot restate them
  differently.
  - A nonce makes each preview distinct.
  - The token confirms once: its digest is checked against the audit log's
    `ok` rows. Two replicas confirming the same token in the same instant is
    the residual race.
  - The MAC input is JSON, not a separator join.
- **Every check runs inside the action's audit.** The token, the busy guard and
  "the call already timed out" are a pre-spawn `gate` in `actions`: a refusal
  is `refused`, a failing store is `error`. A write the door timed out answers
  "it MAY already have started — check `list_jobs`". Its abandoned thread
  starts nothing if it has not passed the gate yet.
- **`run`/`validate` are refused while an `unlock` or a `clean` runs** on any
  replica. D13 guarded only the other direction.
- **The outcome is the CLI's, parsed strictly.** A result line counts only
  when its `command` is the job's kind and its `experiment` the job's.
  `no_result` is what a run/validate that printed none reports.
- **Job reads need the analyst role** (a record names who ran it). The log and
  any result error go only to the job's own actor and admins: they can quote
  SQL.
- **`preview_clean` runs the real dry run as a job**, rather than the server
  re-deriving what clean would prune.
- **Named limitation:** a confirmed `clean` is refused on the SAME replica
  while its preview's dry run is still running (that replica runs one pipeline
  job at a time). The preview's note says to wait.

### APP-6 — config proposals + checkout refresh

**Scope**
- `ConfigStore` (`local` / `pr`) and `GitHubStore`, per D6.
- `propose_experiment_*`, validated at both levels through `config_files` and
  digest-checked.
- The `plan_draft` → `propose_experiment_create` path, with the assignment
  required.
- D15's refresh and `refresh_project`.

**DoD**
- A fake-GitHub e2e.
- **One run against a real repository with the bot token.** detectkit never did
  this.

**As built (APP-6, the `local` half).** The `pr` half shipped separately
(below); only its real-repository run waits for the bot account (§6 Q4). Deltas from the scope above, each deliberate:
- **One audit row per proposal.** The editor actions were split into audited
  wrappers (`save_experiment`, …, the dashboard's, unchanged) over un-audited
  bodies (`apply_save`, `apply_create`, `apply_delete`). `LocalStore` calls
  the bodies, so a proposal is audited once, under its own name, with the mode
  and the digest of what landed.
- **A proposal never forces level 2.** The dashboard's "save anyway" exists for
  an operator looking at the errors; nobody is, between an agent's call and the
  file.
- **The draft's assignment is filled by the tool.** `assignment_query` or
  `assignment_query_file` replace the placeholder, and the YAML is re-emitted
  (multi-line SQL as a `|` block). Giving one for YAML whose assignment is real
  is refused, not merged. The file must already be in the project, and the
  path must stay inside it.
- **A second switch.** `ToolDecl.proposals` registers the six proposal tools
  only with `--enable-writes` AND `--config-writes`; `refresh_project` needs
  only `--enable-writes`, and `--checkout-refresh` needs neither (a read-only
  server must follow merges too).
- **`--replicas` is new**: the declaration D15 needed to refuse `local` mode on
  more than one replica. Nothing counts replicas.
- **The delete's token carries the file's digest**, so the confirm deletes only
  the text the preview showed.
- **The refresh groups projects by repository** (`git rev-parse
  --show-toplevel`). The fetch runs under the repository's refresh lock only;
  the busy check, the merge and the reload run under its MERGE lock, which the
  hosted door's job spawns take too (`spawn_guard`), plus every project's
  editor lock. The first build checked "is a job running" before a 54-second
  fetch, so a run started meanwhile had the merge land under it.
- **Three refusals git does not make itself.** An uncommitted DELETION of a
  file the incoming change touches (git counts a missing file as clean and
  writes it back, which undid a confirmed `local` delete); an `index.lock` left
  by an interrupted command; and the merge is never killed by the fetch's
  leftover budget (a 600-second floor), because a SIGKILL mid-checkout is what
  leaves that lock and a half-written tree.
- **The reload follows HEAD, not the step that succeeded.** The selection is
  reloaded whenever HEAD differs from the HEAD it was loaded at, failures
  included; the first build skipped the reload when a step after the merge
  failed, and the loop never repaired it.
- **Hardened git.** No hooks (`core.hooksPath=/dev/null`), no prompts, batch
  ssh only when the operator configured no ssh of their own, no `ABK_SERVE_*`
  secret. git's output goes to the log; a caller sees a summary unless the
  door exposes errors. "Not a checkout" is decided by looking for `.git`, so a
  checkout git refuses to read (dubious ownership) is reported as that.
- **Audited where the config moved.** Every other project of the repository —
  and every project, for the loop (actor `system`, a new `Via`) — gets a
  `checkout_moved` row.
- **SQL templates render in Jinja's SANDBOX**, everywhere. A proposal is the
  first remote text abkit renders on the server (the level-2 smoke), and the
  plain environment let it reach the interpreter and the server's secrets — the
  review's blocker. The sandbox bounds reach, not CPU; the role lists are the
  trust boundary for cost.
- **What a proposal may not carry:** an `assignment.query_file` outside the
  project (the model resolves `root / path`, so an absolute path or `..`
  escaped — a file-existence oracle), and YAML anchors/aliases (a 3 kB
  "billion laughs" document cost minutes of CPU in validation).
- **A rename needs the admin role**: it orphans the history exactly as a delete
  does, and a delete is admin-only. Refused mid-action, it is audited `denied`
  (`_audited` maps a `ForbiddenError` there).
- **Round 2 of the review** found the round-1 fixes' own holes: siblings were
  found only from a lazy cache (a project never asked about was not reloaded —
  every project is resolved at start-up now, `prime()`); a reload that failed
  after a move was silent and never retried (the served HEAD now advances only
  on a clean reload, and the log says `RELOAD FAILED` each pass); the deletion
  check refused an upstream that deleted the same file, forever, and missed an
  upstream MOVE (now NUL-separated `--name-status -M`: deletions pass, renames
  of a locally deleted file refuse); and the `jinja2>=3.0` floor admitted
  releases with published sandbox escapes (now `>=3.1.6`).
- **Round 3** fixed the deletion check's own edges (a leading space eaten by
  `strip()`, a non-UTF-8 path raising outside `GitError`, a move that also
  rewrites the file — caught by its file name) and made a reload after a HEAD
  moved OUTSIDE a refresh audited and worded as such.
- **~~Named limitation: the render smoke is not resource-bounded.~~ Closed
  after APP-8.** The sandbox bounds REACH. Round 2 capped `*`/`**`; round 3
  showed `ljust`, `format`, `center` and big-int towers allocate gigabytes
  anyway, so the caps are a floor against one-liners, not a bound. The fix:
  inside `query_template.bounded_renders()`, which `writes._propose` enters,
  every render runs in a child process (`python -I`, empty environment, 5 s
  CPU, 512 MB address space, 20 s wall, 2 MB of output). The jobs a proposal
  later runs are ordinary `abk` processes, bounded by the container.
  Its review found the first cut bounded only the VALIDATION: a template can
  branch on the fixture built-ins and explode in a later report or plan
  render, so `abk serve` now bounds every render for its lifetime
  (`bound_every_render`). It also added a 4-child semaphore, a non-waiting
  hosted `editor_lock` (a burst of proposals queued one thread each and
  starved every door), clamping to the host's hard limits, jinja's import
  paths for the `-I` child, and room for JSON escaping in the size check (a
  1.4 MB Cyrillic SQL had been refused).
- **Named limitation:** a move upstream that also RENAMES the file and rewrites
  most of it is not recognised as resurrecting a locally deleted experiment.
- **Refusals name files relative to the project** and drop the dashboard's
  "save it anyway" hint, which offers an action this door does not have.
- **`get_experiment_source` and `list_proposals` are analyst-only and
  registered with the proposal set**, not in the stakeholder read set of §3;
  `get_experiment_source` returns inline assignment SQL whatever `--expose-sql`
  says — whoever may replace a file may read it.


**As built (APP-6, the `pr` half).** `abkit/control/forge.py`'s `GitHubStore`,
`--config-writes pr --git-repo OWNER/NAME [--git-api-url]` with the bot's token in
`ABK_SERVE_GIT_TOKEN`, and the fake-GitHub e2e (`tests/serve/test_pr_proposals.py`,
a real HTTP server over an in-memory repository, the project in a SUBDIRECTORY of
it, through to merge → `refresh_project` → served). The real-repository run is the
one DoD item still open: it waits for the bot account (§6 Q4). Deltas:
- **REST only, stdlib `urllib`.** No clone and no `git` on the write path, so the
  store keeps no state and serves any `--replicas`. Redirects are NOT followed:
  urllib copies `Authorization` onto a redirect, to any host and to plain http.
  `--git-api-url` must be https (loopback excepted, for tests).
- **The project's place in the repository is read off its checkout** (its root
  relative to `rev-parse --show-toplevel`), and a project outside a checkout is
  refused at start-up. A checkout whose `origin` does not name `--git-repo` is
  warned about, not refused (a mirror can serve the same repository).
- **Validation is local mode's, against the served checkout, under the editor
  lock** (`config_files.check_experiment_text`: both levels, name uniqueness over
  the project, never forced). The lock is the refresh's: it holds every project's
  `editor_lock` across merge + reload, so nothing validates against a half-merged
  tree, and a burst of proposals is refused at once rather than queued on the
  bounded-render slots. Reads and the digest come from the DEFAULT BRANCH, so a
  checkout behind it can refuse falsely; every validation refusal says to call
  `refresh_project` first.
- **The branch hex is a digest of the change, not a random draw.** The same
  change proposed twice — the retry after a 504, a double click — meets its own
  branch (422) and answers "already proposed: <url>" instead of a second pull
  request. A store call checks the door's `cancelled` event before the branch and
  before the pull request, so a timed-out call stops at the next step
  (`ConfigStore.submit` gained the argument; `LocalStore` ignores it).
- **A create's folder is held to the experiment-name charset** in `pr` mode. It
  lands in the pull request's text, where a backtick, a newline or `Fixes #1`
  would be Markdown the requester writes in the bot's name.
- **Failures:** anything after the branch exists deletes it; a 409/422 on the
  commit (the default branch moved between read and commit) is a conflict telling
  the caller to re-read; any other GitHub failure is `ForgeError`, a 503, audited
  `refused`. `list_proposals` matches the repository name case-blind (GitHub
  reports its canonical case) and drops a fork's branch of the same name.
- **Named limitations.** The proposal tools have no per-identity budget (the
  analyst role and the audit log are the bound; an identical retry is already
  deduplicated). A branch the bot pushes runs the repository's `pull_request`
  workflows with its secrets, unlike a fork's: the content is experiment YAML
  only, but the deployment guide says so. A client-side timeout on the
  branch-creating call can leave that branch behind.

### APP-8 — the web on the platform

**Scope**
- A **fourth committed bundle**, `assets/platform.js`, built from
  `web/src/dashboard/` with a platform client mode: `/api/v1`, multi-project,
  identity from the proxy.
- The localhost `dashboard.js` stays byte-identical (review #23).
- `/api/v1` write routes:
  - save → proposal;
  - job start/stop;
  - the audit view.
- CSRF per D3.
- `/report/<project>/<experiment>`.
- Under `abk-web-bundle`, added to **both** wheel namelists.

**DoD**
- Localhost dashboard unchanged.
- A headless render of the hosted page.
- CSRF refusal tests.

**As built (APP-8).** Deltas from the scope above, each deliberate:
- **"Byte-identical" became "the same requests and the same DOM".** The
  renderer moved to `web/src/dashboard/cockpit.ts` and takes a `Backend`
  (every request, plus what the page may offer). `dashboard.ts` is now the
  localhost door's thin entry, and `platform.ts` the hosted one. The committed
  `dashboard.js` therefore changed bytes. A differential replay of the
  pre-change bundle against the new one found every request (method, URL,
  body, headers) and every DOM snapshot identical: 38 requests and 13
  snapshots across boot, fill, expand, run, unlock, clean, explore, edit,
  forced save, delete, create, reload, window, refresh and the drawer. The
  same replay reports a difference for a one-character change. The standing
  gate stays `smoke-dashboard.mjs`, unchanged and green (52 tests). This is
  the m14 DEC-3 rule: for a rendering surface, the checkable claim is the DOM.
- **`platform.js` lives in `abkit/serve/assets/`**, the package that serves
  it. It is named in both wheel namelists and in `package-data`/`MANIFEST.in`,
  and `abkit/serve/web.py` joins the CI hex gate's shell list.
- **The page bakes nothing but `{version, api}`.** It asks `me`, `projects`
  and a project's `board`. A baked project list would be a second copy of a
  selection that a refresh or a proposal moves.
- **Every MCP write tool has a POST route**, derived and gated
  (`test_every_mcp_write_has_a_web_route`). Two routes have no MCP tool:
  - `stop` — its starter, or an operator. A job on another replica is refused
    with that replica's name: the process is not here.
  - `audit` — analysts; another person's `error` is withheld unless you are an
    admin or the door exposes errors.
- **The audit says `via web`.** `WriteContext.via` is new, and the API holds
  its own copy (`dataclasses.replace(ctx, via="web")`). The caller never
  states its door.
- **CSRF, as built:**
  - the `X-Abk-Request` header and `Content-Type: application/json`;
  - `Sec-Fetch-Site: same-origin` when the browser sends it;
  - an `Origin` naming `Host` or `X-Forwarded-Host` when sent.

  A script with the header and no browser metadata passes. The pages send
  `X-Frame-Options: DENY` and `frame-ancestors 'none'`, because a page with
  write buttons must not be framable.
- **`--enable-writes` with the web token set needs `--web-identity-header`**:
  D3's "an identity header on every enabled door", now that the web writes.
- **Found on the way:** `queries.experiment_row` and `report_payload` waited
  for a pool slot even on the hosted handle (`pool_wait` was honoured by
  `reads` only). Both honour it now, so a full pool answers 503 at once.
- **Statuses are the control layer's.** A conflict (a stale digest, a job on
  another replica) is a 400, the dashboard's heritage, not a 409.
- **"A headless render" is jsdom over the COMMITTED `platform.js`**
  (`web/test/smoke-platform.mjs`, 20 tests). It covers the boot sequence,
  role gating, the CSRF header on every write, both two-step flows spending
  the preview's token, the proposal's base digest, the delete refused on a
  moved file, the project switcher and hostile text staying text. The served
  shell is pinned in Python to inline exactly that bundle. No real browser
  runs in CI.
- **The review round** (two lenses — the HTTP surface, the client and its
  contract — each finding refuted before it counted) fixed eleven:
  - **major:** the web's `/row` sent a row's raw error — a warehouse message
    that can quote SQL, a host or a user — to ANY web caller, while the MCP
    read cut it to the type. Both doors now call one
    `reads.redact_row_error`.
  - A POST body nested past the parser's stack was a 500 with a traceback per
    call; it is a 400.
  - `stop` left no audit row for an unknown id or a timed-out call. It is now
    one audited block, like every other write.
  - The live job log carried the CLI's `::abk-result::` lines, which the
    record tail and `get_job` strip; it strips them too.
  - Another replica's job read "0 earlier line(s) discarded" and offered a
    Stop the server always refuses. The log is flagged `remote`, and the
    drawer says so and hides Stop.
  - Pull configs dropped a failed reload: a pull whose YAML does not load is
    a 200 from git's point of view, and the board still shows the old
    selection. The refresh reply's `reload_failed` and warnings now reach the
    banner.
  - Unlock and Clean had no way past a job whose replica died. A preview's
    `blocking_jobs` are now listed in the confirm box, with an explicit
    second button that previews again abandoning them.
  - A confirm refused while the dry run still ran threw the token away; a
    refused confirm keeps it (only an `ok` spends a token).
  - A delete from an editor whose load had failed skipped the digest check
    (the file was never shown); it is refused.
  - An unknown `?project=` fell back silently; it now says so.
  - Two tests could not fail: the Unlock confirm's ROUTE was not asserted, and
    the role matrix never checked Delete or Pull configs.

### APP-9 — exit gate + release

**Scope**
- A real `uvicorn` server with a scripted gateway client, several projects.
- The read tools agree with `abk run --report` on every verdict.
- The product-manager path end to end:
  `plan_metric_candidates` → `plan_draft` → `propose_experiment_create` → merge
  → `refresh_project` → `run_experiment` → `get_readout`.
- A whole-session spy: no in-process pipeline lock, no `abkit.stats` import from
  `control/`/`serve/`.
- At least two adversarial rounds.
- The three doc bodies synced.
- The release.

**As built (APP-9).** The gate is `tests/e2e/test_m17_exit_gate.py`; the
release is its own PR, as for every cut.
- **A real warehouse, because nothing else closes the loop.** The serving
  process and the `abk run` it spawns are two processes, and the in-memory
  fakes live in one: a child cannot write rows the server then reads (the
  m11 DASH-7 boundary). The gate runs on a real ClickHouse
  (testcontainers) that both reach, so it runs in CI's E2E job, where a
  missing Docker is a failure (`ABK_REQUIRE_DOCKER=1`). The Docker probe
  and the seed loader moved to `tests/_helpers/clickhouse.py`, shared with
  the M2/M9/M10 ClickHouse legs.
- **The server is started through the CLI.** `abk serve` is invoked as
  `cli.main([...])` in a thread, with flags and `ABK_SERVE_*` environment
  as a deployment passes them; only `_uvicorn_run` is replaced, by a
  stoppable `uvicorn.Server` on a real socket. The flag parsing, the
  start-up path and the lifespan are the shipped ones, and the spy sees the
  serving process.
- **Two projects, one checkout, the same experiment names.** The second
  keeps its `_ab_*` tables in its own database and declares `alpha: 0.01`,
  so a door that reads the wrong project shows it.
- **"Agree" is compared, not assumed.** For each project, the `(metric,
  pair, verdict, p, effect, alpha)` tuples of `get_readout` over `/mcp`, of
  `/api/v1/…/readout`, and of the hosted `/report/<p>/<e>` page equal those
  baked by a typed `abk run --report`; the list row's headline (with its p
  and alpha) is one of them. The two projects' reports are asserted to
  DIFFER first: same fact tables, so only alpha separates them, and a door
  serving the wrong project would otherwise pass both. The product manager's experiment is compared the same way after
  its job ran.
- **The product manager's path is the `pr` mode**, the one a deployment
  runs: the proposal is a pull request on a fake GitHub, the test merges it
  and pushes the merge to the checkout's origin, `refresh_project`
  fast-forwards, and `run_experiment` spawns a real `abk run` whose
  `::abk-result::` line must read `completed` for exactly that
  experiment. A reader is refused both the proposal and the run, by the
  role check's own words (a reply that merely errored passed the first
  draft for a missing `project`).
- **The spy is asserted at the end of every test**, not once at the end of
  the module, so the claim holds however xdist splits it, and once more
  after the server's shutdown (the lifespan's teardown runs under it). It
  is `tests/_helpers/session_spy.py`: the four lock-write calls on every
  backend, any write that names `_ab_tasks` (the lock taken without saying
  "lock"), and an `abkit.stats` import from `abkit.control`, `abkit.serve`
  or `abkit.mcp` in every spelling a function can use (absolute, relative,
  `__import__`, `importlib.import_module`). `tests/control/test_session_spy.py`
  proves each fires, without Docker. Everything the fixture installs is on an
  `ExitStack` before it is installed, so a half-built platform leaks nothing.
  The static half was widened in the same WP: the import and lock rules of
  `tests/control/test_control_gates.py` now cover `abkit/serve/` and
  `abkit/mcp/` too (recursively), with relative imports resolved against
  each file's own package.
- **The review fixed the hosted report page and four smaller things.** Two
  rounds of adversarial review (cross-door consistency, test honesty) found
  that `/report/<p>/<e>` baked each metric's SQL regardless of
  `--expose-sql` and quoted a failed cohort source's driver message; both now
  follow the MCP reads' switches (`reads.redact_report_payload`,
  `report_payload(error_detail=…)`). A no-copy report now spends the
  warehouse budget, a denied Stop is audited, a successful reply's warnings
  lose server paths, the MCP instructions follow the door's tool set, and
  the budget key is case-folded. CHANGELOG `### Fixed` lists them.
- **The live image smoke, deferred by APP-4, ran here** on PostgreSQL:
  `scripts/image-smoke/run.sh` builds the image, seeds a PostgreSQL
  container with the `abk init` dataset translated to PostgreSQL
  (`seed_postgres.sql`), runs the image as a job (`abk run`: 28 rows) and
  as the door (`abk serve`, a read-only mount, healthy, uid 10001), then
  checks over HTTP: `/health` names nothing, each door refuses a missing
  bearer and the other door's token, and `get_readout` over `/mcp` equals
  `/api/v1`. It is a script rather than a test because it builds an image
  (minutes). The one call through the real gateway, to check its `Accept`
  and identity headers, stays the deployment's first step (`abkit-private`).
- **`plan_metric_candidates` needs a draft with a main metric.** The
  candidates are ranked against the draft's design, so a product manager
  who has not chosen one yet must name a placeholder. Recorded, not
  changed: the exit gate moves no contract.

## 5. Order and sizing

```
APP-1 ─► APP-2 ─► APP-3 ─► APP-4 ─────────┐
   └──► APP-7a (parallel) ──► APP-7b ─────┴═► 0.10.0  (read + plan + local)
APP-4 ─► APP-5 ─► APP-6 ═► 0.10.1                   (writes + proposals + refresh)
APP-6 ─► APP-8 ─► APP-9 ═► 0.10.2                   (web + exit gate)
```

- **Size:** about 10 sessions.
- **First usable surface:** APP-3, the stdio server on a checkout.
- **First deployable piece:** APP-4, behind the gateway.

## 6. Questions for the owner — answered 2026-11-29

All eight were answered by the owner on 2026-11-29.

1. **Command name.** ✅ `abk serve` (D2).
2. **Per-unit file format.** ✅ CSV always, Parquet through an optional
   `[parquet]` extra (APP-7a).
3. **A local stdio MCP for exploratory work.** ✅ Yes, as a mode of the same
   installed library, not a separate artifact (D7). The question that prompted
   the clarification: "does the product manager download the library, or does
   the MCP carry the tools?" Both, and they are one install. `abk mcp` is the
   library's own local MCP; the hosted server never computes a breakdown.
4. **The repository and bot account for `pr` mode.** ✅ Repository identified.
   It is named in the private deployment repo, not here (Q7). The bot account
   is still open and blocks only APP-6's run against the real repository.
5. **Release cadence.** ✅ D14's three cuts.
6. **Roles.** ✅ D5's three lists. Membership is a deployment setting.
7. **Nothing company-specific in this repository.** ✅ A private repo beside the
   public checkout, in the detectkit pattern. It holds the gateway, header, host,
   repository and bot names, plus a denylist the public repo is leak-checked
   against before a commit.
8. **Settings signing (D8).** ✅ Signed. The owner's reason is that relaxing a
   signature later is cheap and adding one later is not. Answering it surfaced
   D8's key-placement rule: the key stays on the server, and verification is
   the `get_settings_check` read tool.

## 7. Do not copy blindly (from the detectkit audit)

Each item is folded into the decision named in brackets.

1. The non-http ASGI scope passthrough [D3].
2. The byte-exact `Bearer` match [D3].
3. The confirm key derived from the bearer, and tokens that do not bind params
   [D3].
4. `list_proposals` ignoring the project, with no pagination [D6].
5. 8-hex-character job ids [D13].
6. The per-replica "one pipeline job" claim [D13].
7. Timed-out calls with no DB-side timeout, and no `abandon_on_cancel` [D12].
8. One connection per project [D12].
9. Two hand-written tool sets, and unannotated stdio tools [D4].
10. Two error-wrapping paths for reads and writes. One path is used [APP-3].
11. `control/` importing the CLI [APP-1].
12. The job spawn through `python -m …`. abkit keeps `_CLI_PREFIX` [D1].
13. The `Accept` header a real gateway sends, which detectkit never verified
    [APP-4].

## 8. Doc bodies

Each WP keeps three doc bodies in sync:
- `docs/` gains a hosted-platform guide (APP-4), a local-exploration guide
  (APP-7), and the MCP tool reference (APP-3).
- `.claude/rules/architecture.md` gains a `control/` + `serve/` facts section
  per WP.
- `abkit/cli/assets/claude/` gains the MCP registration (APP-3) and the
  *abk-explore-locally* skill (APP-7b).

## 9. Review log (round 1, 2026-11-29)

One independent reviewer worked over the draft plus both codebases.

**Totals:** 26 findings — 1 blocker, 16 major, 9 minor. All are folded in, and
none was rejected. Each finding was checked against the code before folding.
The five that decided the most were re-verified by hand:
- a locked `abk run` exits 0;
- `abk clean` takes no lock;
- the bootstrap seed derives from experiment, pair and cutoff;
- `render` has no pre-period window;
- detectkit's `api_v1` is unreleased.

### Blocker

- **#7.** APP-7's single rel-1e-9 parity claim would have failed for six
  families, or needed inputs the plan never produced. It is now stated per
  family, with a sidecar, and `always_valid` is refused.

### Major

- **#5.** Do not port detectkit's job spawn. Kept abkit's `_CLI_PREFIX`
  registry.
- **#6.** A locked run exits 0, so the platform needs a machine-readable
  outcome. Added an env-gated result line.
- **#8.** The `method_config_id` check could be satisfied trivially. Fixed with
  signed settings, stated honestly.
- **#9.** The pool broke the LWW and insert-registration invariants for
  platform writes. Fixed with single-writer jobs and monotone transitions.
- **#10.** Timeouts did not bound the DB call. Added a statement timeout,
  `abandon_on_cancel` and eviction.
- **#11.** "No dataset on the server" was overstated. Added a render-only path,
  bounds, and a restated posture.
- **#12.** `get_unit_query`'s seam was wrong. Added `render_cutoff`.
- **#13.** No "statistic only via evaluate" gate exists to extend. Replaced with
  a new import gate.
- **#14.** The pool contradicted "dashboard tests unchanged". Fixed with K=1 and
  the same lock.
- **#15.** `clean`/`unlock` are not serialized by any lock. Added a cross-replica
  refusal; a CLI fix is a follow-up.
- **#16.** A draft cannot be a valid `ExperimentConfig` without an assignment.
  Fixed with a placeholder plus required completion. The DoD now holds under
  equal overrides.
- **#17.** History traffic was misnamed. Defined the estimator and its condition,
  plus the CUPED, ratio and bootstrap caveats.
- **#18.** Clamping trajectories or history would move numbers. Replaced
  clamping with refusal.
- **#19.** Browser-path security was missing. Added per-door tokens, CSRF, a
  minimal `/health`, a required confirm secret and params-bound tokens.
- **#20.** No checkout refresh after a merge. Added D15.
- **#23.** Unassigned scope. `method_defaults` moved to APP-2, web writes to
  APP-8, and the fourth bundle is named.

### Minor

- **#1.** Pair-filter wording.
- **#2.** The four load refusals.
- **#3.** The D14 citation.
- **#4.** `api_v1` provenance.
- **#21.** `PLATFORM_TABLES` gates.
- **#22.** The definition of "read".
- **#24.** The APP-7 split.
- **#25.** The calibration caveat.
- **#26.** `--files-root`.

A second round runs at the APP-9 exit gate, per the track discipline.
