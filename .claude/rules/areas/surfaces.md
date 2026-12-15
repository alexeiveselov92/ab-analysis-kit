---
paths:
  - "abkit/reporting/**"
  - "abkit/tuning/**"
  - "abkit/notify/**"
  - "abkit/cli/**"
  - "web/**"
  - "tests/reporting/**"
  - "tests/tuning/**"
  - "tests/notify/**"
  - "tests/cli/**"
  - "docs/specs/data-contract-and-reporting.md"
  - "docs/specs/cli-and-dx.md"
  - "docs/specs/m11-implementation-plan.md"
  - "docs/specs/m12-implementation-plan.md"
---
# abkit architecture — surfaces

> The local surfaces: the HTML report, the explore cockpit, the dashboard and its editor, notifications. Part of the contributor rules, split out of [architecture.md](../architecture.md) (the always-loaded core) and loaded only when a session touches a matching path. Same rule as the core: this file must never claim unbuilt code exists.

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

### The web redesign facts (the hosted `abk serve` web, `web/src/platform/`)

- **Its own renderer, not the cockpit.** Four places (Experiments, Metrics,
  Plan, Activity) and an experiment page with tabs; hash-routed (`#/e/<name>/
  <tab>`, `#/metrics/<m>`), every filter in the hash query so a view is a
  link. It still computes NOTHING: a verdict is the row's
  (`readout.evaluate()` on the server), and `format.judge` only maps it to a
  status bucket and plain words. Keep the §4 markers on the chip
  (`abk-srm-fail`/`abk-insufficient`/`abk-prehorizon`): `build.mjs` greps
  the bundle for them.
- **Rows load client-side, three at a time** (`api.RowStore`): one `/row` is
  one `evaluate()`, the hosted pool answers 503 rather than queue, so the store
  retries 503/429 with backoff and lets the rows on screen jump the queue. The
  board (metadata) is one call; a hundred experiments are a hundred `/row`s.
- **Colour a change by its OWN verdict, never the experiment's.** A +23% that
  won on the main metric is green even when a safety metric put the experiment
  on hold — the chip says why. The first build coloured it red.
- **An INCONCLUSIVE past the planned end is "No clear difference"**, not "Not
  clear yet" (`pairWord(verdict, ended)`): the time to separate has run out.
- **The day-by-day chart scales to the later 70% of looks** and clips earlier
  bands at the edge: the first looks' intervals (a few users) otherwise
  flattened everything a reader came for. Charts size their viewBox to the
  viewport (`chartWidth`), because a 900-unit box on a phone draws 5px labels. The x-axis starts at the
  first look WITH an estimate (a day-7 metric's first week is null looks; the
  axis began at them and drew an empty stretch), and the page says why.
- **The plan page answers without a button and a target asks nothing.**
  Five folding sections on the left, the answer sticky on the right (Plan v2).
  Every input that changes the solve (a metric, a role, a method, the groups,
  how sure, who, when) re-plans the WHOLE draft, debounced, the newest reply
  wins. Each reply comparison carries `curve` (`planning.plan.tradeoff_curve`
  at `api_v1.PLAN_CURVE`), so a metric's own −/+ target and its direction move
  locally: the run time is the max over metrics of their curve point (the
  "binding" metric, named with why). Targets and the name are sent only by
  Create/Copy YAML (the one plan whose YAML is wanted) — every plan spends the
  warehouse budget. A guardrail's change is its HARM, signed opposite to its
  aim. `days` is both "the longest it can run" and the history window (a draft
  has one `duration_days`), which is why a server's `--max-history-days`
  refusal is worded as a run-time limit. The web asks with `approximate=True`:
  a resampling method is sized as the type's default (`sized_as`, a note, "≈"
  on the page; the YAML keeps the method), a rank method stays refused. The
  method menu is `list_metrics.plan_methods` (`planning.method_choices`, in
  planning because control/serve may not import stats). After a reply the
  sections are repainted except the one holding a focused input, or typing in
  the share field lost focus on every answer.
  The right column is THREE cards (the answer, the curve with a legend, every
  metric): one card with all three hid the chart. The first read shows their
  skeletons; a re-plan keeps the old answer dimmed under a running bar. A 429
  (the server's plans-per-minute budget — 5 for anonymous callers) keeps the
  answer, says so in plain words and re-asks after 20 s: the first build showed
  the raw budget refusal as an error.
- **The plan form always reads the baseline from history** (`from_history`),
  and a typed traffic only replaces the rate — a draft takes both. A metric
  with no data before the start date is the commonest refusal, so the page
  words it instead of printing the CLI's `--baseline` advice. The start date
  is a field because the history window ends there.
- **`tags:` and `owner:` are what the list filters by**; `owner` is a plain
  `ExperimentConfig` field (no hash, no table column) carried on the board
  entry and `get_experiment`. Saved views live in the browser's
  `localStorage`, per project.
- **The web's two reads beyond the dashboard's**: `GET …/metrics/{m}/history`
  (`reads.query_metric_history`, also the MCP tool — each pair's LATEST look
  and its readout verdict, one entry per experiment measuring the metric) and
  `GET …/plan` (`plan_draft` from the form, `warehouse_cost`).
- **The base resets are `:where(.p-app) …`, zero specificity, on purpose.**
  `.p-app button{font:inherit}` (0,1,1) out-ranked every one-class component
  rule (0,1,0), so each button-based chip, tag and small button rendered at
  the body's 15px, and `.p-app a{color:inherit}` turned the Iris logo black.
  A new reset goes inside `:where()` too. Compare a change against the mockup
  screenshots side by side, never from the code alone — this and the fonts were
  both invisible to every test.
- **PWA + fonts**: `/manifest.webmanifest`, `/icon.svg`, `/icons/<png>` and
  `/fonts/<file>` (fixed `web.ICON_FILES`/`web.FONT_FILES` lists; the PNGs,
  woff2 + `OFL.txt` are wheel package data) are web-door paths behind the web
  token (`web.STATIC_PATHS`). The manifest `<link>` carries
  `crossorigin="use-credentials"`: a browser fetches a manifest WITHOUT cookies
  by default, and behind the sign-in gateway that was a login redirect — the
  app was not installable in prod until `0.14.5`. Raster icons because Chrome's
  install wants 192/512 px and iOS ignores an SVG touch icon; the maskable one
  keeps the glyph inside the safe circle. Without
  the bundled fonts `system-ui` falls back to DejaVu on Linux — the first
  build shipped that and it read as a different design; the shell sets `data-theme` from
  `localStorage` or the system before the bundle runs, so dark never flashes.
- **The Results tab reads `get_results_overview` once per page** — one
  `load_experiment_readout` + `evaluate()` + `composed_significance_by_row` for
  every metric — and `query_series` only for the metric opened. `significant` is
  the family decision at the latest look (`null` = not informative); `reject` is
  the row's own interval, and under a read-time scheme the two can differ, so the
  row's word reads `significant`. `correction.corrected` is "alpha below raw" for
  a compute-time scheme and "family > 1" for a read-time one (guardrails leave the
  family under `guardrail_correction: none`). `rangeBar(…, scale=null)` scales a
  bar to itself (its range and zero) — the list and the results table, where the
  metrics differ; a number shares one domain (one metric across experiments). The
  first draft drew a sparkline per metric: at table size it showed nothing, and
  the owner asked to drop it. The board entry carries `control`/`treatments` (the
  config names) so the list can name the groups without a read.
- **The false-alarm panel (Checks tab) reads `get_calibration` once per page**,
  on open rather than on the tab, because the tab's badge counts the metrics
  over budget. `reads.get_calibration` adds, per comparison, the D3-matched
  cell (`reporting.calibration.matrix_row` over the row `find_calibration`
  chose — which need not belong to the latest invocation) and the latest
  invocation's OTHER methods on the metric (`alternatives`, from
  `build_calibration_block`), plus `family`. A column renders only when some row
  measured it: power and coverage exist only after `--inject-effect`, and a
  column of dashes reads as "zero". `.p-list>li` is `display:flex`, which beats
  the UA's `[hidden]` — hence the `[hidden]` rule; an empty hidden row showed as
  a blank band once the calibration line stopped sitting below it.
- **Nothing that opens is the browser's.** `platform/pickers.ts` holds
  `Dropdown` (every select: options, an action row, an optional search),
  `datePicker` (the calendar), `promptBox` (over `ui.dialog`) and
  `installTooltips` — which moves any `title` (or SVG `<title>`) into
  `data-tip` on hover so the native tooltip never shows. The baked renderers
  have their own copy in `shared/tooltip.ts` (on `--abk-*` tokens). A smoke test
  greps the platform sources for `h('select'`, a native date/time type and
  `window.prompt|confirm|alert`; the owner rejected each native control on
  sight, so a new one is a regression, not a shortcut. `metricpick.ts` is the
  searchable metric picker and the list helpers Metrics shares.
- **A clear change on a metric with no declared good way is only Higher/Lower.**
  `ComparisonConfig.direction_declared` (`desired_direction` in
  `model_fields_set`) rides the board entry and the three reads; `format.ts`'s
  `pairWordFor`/`movedWord`/`directionMark` word it in the results row, the
  headline `judge`, the per-arm list and the Metrics page (outcome `moved`,
  counted apart). The verdict itself still uses the default `increase` —
  nothing moved in `readout.evaluate()`. An ABSENT flag reads as declared, so an
  older server words as before. Level 2 warns once per experiment.
- **Words follow the unit** (`format.unitWords(unit_key)`: `club_id` →
  clubs), and the web's draft plan takes the metric's `unit_key`
  (`api_v1._metric_unit`) — fixed at `user_id` it refused every non-user metric.
- **A safety metric's word is a claim about harm, and it is only as strong as the
  interval.** `Got worse` = the readout's `regressed`; otherwise `safetyWord`:
  `Holds` only when the interval's BAD end stays inside `min_effect` (a margin the
  analyst declared), `Leaning worse` (amber) when the estimate went the wrong way,
  `No harm seen` otherwise. "Holds" on every unproven regression told a product
  manager a −9% revenue estimate (range to −27%) was safe. The direction label is
  `aim ↑/↓` — "↑ good" read as abkit's verdict on the metric.
- **The saved report is the experiment page booted from baked replies.**
  `control.snapshot.build_snapshot(handle, name)` calls the same `reads`/`queries`
  the `/api/v1` routes call and stores each reply under `snapshot_key(path,
  query)` — the API path plus its query SORTED, which the client's `snapshotKey`
  rebuilds with `URLSearchParams` (so `pair=control%2Ctreatment`); a key the two
  spell differently is a section that says "not in this saved report".
  `reporting.saved_report.render_saved_report_html` inlines `platform.js` and the
  fonts as data URIs (read through `files("abkit")/"serve"/…`, never by importing
  `abkit.serve`, which the CLI must not load). `boot()` takes `config.snapshot`:
  `snapshotClient` instead of `fetch`, the route locked to the experiment,
  `session.saved` hides History, every action, the dock and every cross-page link.
  A failed read is baked as `{__abk_error__, status}` and thrown as `ApiError`;
  a 429/503/504 is NOT baked — the whole download fails, because a busy pool is
  not a fact about the experiment. `/report/<p>/<e>` and `abk run --report` write
  it; `abk explore`, `abk validate --report` and the localhost dashboard's Open
  still use the old `report.js` (explore rides its payload) — switching the Open
  button means rewriting `TestReportPage`, a named follow-up.
- **The metric panel carries what only the old report had**, folded: `More over
  time` (`charts.linesChart`: values per version, MDE, p-value on a log axis
  against the level, group sizes) and `Every look`. The CUPED pre-period means
  join the values chart only within 3× of the metric's own scale — a 30-day
  pre-period total beside a daily mean flattened both lines.
