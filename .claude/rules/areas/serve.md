---
paths:
  - "abkit/control/**"
  - "abkit/serve/**"
  - "abkit/mcp/**"
  - "abkit/local/**"
  - "abkit/planning/**"
  - "abkit/tuning/dashboard_server.py"
  - "abkit/tuning/config_files.py"
  - "abkit/loaders/query_template.py"
  - "abkit/loaders/_render_child.py"
  - "abkit/cli/commands/serve.py"
  - "abkit/cli/commands/mcp.py"
  - "abkit/cli/commands/export.py"
  - "web/src/dashboard/**"
  - "web/src/platform/**"
  - "tests/control/**"
  - "tests/serve/**"
  - "tests/mcp/**"
  - "tests/local/**"
  - "docs/guides/serve.md"
  - "docs/guides/mcp.md"
  - "docs/specs/m17-implementation-plan.md"
  - "Dockerfile"
---
# abkit architecture — serve

> The app layer (M17): abkit/control, abk mcp, abk serve, the local path, hosted writes, proposals, the web. Part of the contributor rules, split out of [architecture.md](../architecture.md) (the always-loaded core) and loaded only when a session touches a matching path. Same rule as the core: this file must never claim unbuilt code exists.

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
- **A mutation probe needs a green baseline** (asserted before mutating).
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
- **`/health` names nothing**: `{status, version}`.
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
- **A job read's status is the RECORD's, never the live job's.** The pump
  marks the live job "done" and only then runs `on_finish`, so a live overlay
  answered "done" with a null outcome until the write landed (the M17 exit
  gate's CI flake). `get_job` and `get_job_log` take only the live LOG
  (`tests/control/test_job_record_race.py` holds the write open).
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

- **Two renderers since the web redesign** (APP-8 shipped one renderer behind
  both doors). The hosted page is `web/src/platform/` (its own renderer, four
  places + an experiment page — facts in [surfaces.md](surfaces.md));
  `web/src/dashboard/cockpit.ts` now serves only the localhost door, so its
  `Backend`'s hosted-only knobs (`maintenance: confirmed`, `decorate`) have no
  caller left — a named cleanup. `smoke-dashboard.mjs` still pins the localhost
  requests.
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

### M17 APP-9 facts an assistant must know (the exit gate)

- **`tests/e2e/test_m17_exit_gate.py` is the only test where a hosted job's
  rows come back to the server.** The server and its `abk run` child are two
  processes, and every in-memory fake lives in one. So the gate runs on a
  real ClickHouse and only in CI's E2E job (`ABK_REQUIRE_DOCKER=1`; the Test
  jobs lack the integration extra and skip it). Locally it needs Docker:
  `pytest tests/e2e/test_m17_exit_gate.py -p no:xdist` (~20 s plus the
  container).
- **It starts `abk serve` through `cli.main([...], standalone_mode=False)`**
  in a thread, replacing only `abkit.serve.server._uvicorn_run` with a
  stoppable `uvicorn.Server`. A new serve flag or env variable is exercised
  there for free; a new start-up step that only runs under `uvicorn.run` is
  not.
- **The session spy is asserted at the end of EVERY test** (`assert_clean`),
  because xdist may split the module and a once-at-the-end check would then
  see a fresh fixture. A new test in the module calls it too. The fixture's
  shutdown is CHECKED as well (the thread exits, no `cli.main` error, the
  spy clean after the lifespan's teardown), and every piece `_build` installs
  is registered on an `ExitStack` BEFORE it is installed: a half-built
  platform once would have left a patched lock API for every later e2e module.
- **The spy is `tests/_helpers/session_spy.py`, proven in
  `tests/control/test_session_spy.py`** (no Docker). It catches the lock by
  NAME (the four calls, on `_TasksMixin` and every backend) and by EFFECT (a
  write naming `_ab_tasks` through `upsert_record`/`insert_batch`/`delete_rows`
  or a non-read `execute_query`; a `SELECT` and `CREATE … IF NOT EXISTS` pass).
  Imports: absolute, relative (`from ..stats`), bare `__import__` and
  `importlib.import_module`. A MODULE-level import ran before the spy existed
  and is the static gate's — the first spy saw only the one spelling the AST
  gate already covers.
- **A refusal assertion names the refusal.** `"error" in reply` passed for a
  reader's proposal that never reached the role check (no `project` with two
  served). Assert the role's own words ("needs the analyst role").
- **Two projects must DIFFER to prove isolation**: same fact tables, so only
  `alpha` (growth 0.01) tells them apart, and it is in every compared tuple,
  with `reports["demo"] != reports["growth"]` asserted first.
- **Shared ClickHouse helpers live in `tests/_helpers/clickhouse.py`**: the
  Docker probe (`UNAVAILABLE`, `SKIP_WITHOUT_DOCKER` — a helper's own
  `pytestmark` does not reach the importing module, so each module applies
  it), `iter_seed_statements` and `CLICKHOUSE_IMAGE`.
- **The import and lock AST gates cover the doors too**
  (`tests/control/test_control_gates.py`, `GATED_SOURCES` = `control/` +
  `serve/` + `mcp/`, globbed RECURSIVELY). A relative import resolves against
  the file's own package (`_package_of`, nested packages included);
  `_forbidden_imports(source, package=…)` takes it.
- **The hosted report page is a door like `/row`** (the APP-9 review's two
  MAJORs): `metrics[].query` is the metric's raw SQL — no renderer shows it,
  the page source holds it — so `reads.redact_report_payload` nulls it unless
  `--expose-sql`; and `queries.report_payload(error_detail=False)` names a
  failed cohort source by its TYPE. The localhost dashboard and `abk run
  --report` keep both (their reader is the operator). A no-copy report spends
  the warehouse budget (`admit("report", who)`): it counts the live cohort.
- **Smaller review fixes, each pinned:** a denied Stop is audited; success
  warnings lose server paths (`proposals.strip_reply_paths`); the instructions
  follow the door (`instructions_for(writes)`); the budget key is case-folded.
- **`scripts/image-smoke/run.sh` is the image's live smoke** (PostgreSQL, a
  job run and a door run of one image, HTTP checks). It is a script, not a
  test, because it builds an image. `pg_isready` answers during initdb's
  temporary server, which then shuts down: the script waits for the
  entrypoint's "init process complete" line first.
- **`plan_metric_candidates` ranks against a draft that already has a main
  metric.** The gate passes a placeholder and swaps in the winner; changing
  that contract is a separate decision.

### Links to the web (`--public-url`)

- **`ProjectHandle.web_url` is the project's page** (`abk serve --public-url`, plus
  `?project=` when several projects are served; `None` on stdio). `reads.web_link`
  builds `…#/e/<x>`, `…#/metrics/<m>`; the replies spread `**_url(handle, route)`
  so a door without a web carries no `url` key at all (not `null`). The A/A and
  traffic checks link the Checks tab.
- **The MCP instructions name the web only when there is one**
  (`instructions_for(writes, web_urls)`). Before this an agent on the company MCP
  told a person "abkit has no UI" — nothing it read said otherwise.

### How an agent finds what a person names

- **A wrong `project` says what the name IS** (`ProjectRegistry._unknown_project`:
  an experiment or metric, and how to pass it) — an agent passed "winter_sale" as
  `project` and gave up. `reads._experiment` matches case-blind and lists close names.
- **`reads.web_state` is `format.ts` `judge` for agents** (same order, same words;
  `WEB_GROUPS`), as `web` on `list_experiments` and `get_readout` (built by
  `overview.verdict_cells`, same connection). Change both together.
- **`row.regressed_guardrails` = `[{metric, arm}]`** (ship decisions). "Got worse"
  names these, never the whole guardrail list.
