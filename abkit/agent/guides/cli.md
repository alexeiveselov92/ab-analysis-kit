---
summary: >-
  Every `abk` command: its flags, what it reads and writes, and common fixes.
---

# ab-analysis-kit — CLI (`abk`)

Run every command from a project directory (the one containing
`abkit_project.yml`). `abk --help` and `abk <command> --help` always work.
**`abk` exits NON-ZERO on failure** — it is the unit of automation (a Prefect
task = one `abk` invocation), so a broken run fails the job instead of exiting 0.

## Commands

| Command | Purpose |
|---|---|
| `abk init <name>` | Scaffold a project directory + a runnable example experiment |
| `abk run --select <exp>` | Run the load → compute → readout pipeline for an experiment |
| `abk explore --select <exp>` | Serve the interactive cockpit — tune the method live, write it back (see {{guide:explore}}) |
| `abk dashboard` | Serve the project-level cockpit: one row per experiment, buttons that spawn `abk` commands, and YAML create/edit/delete |
| `abk ui` | Alias for `abk dashboard` — the same command object, so the options can never drift |
| `abk validate --select <exp>` | The A/A false-positive + power matrix — is a method calibrated on this data? (see {{guide:validate}}) |
| `abk plan --select <exp>` | Read-only pre-launch sizing: required-N / achievable-MDE / power (see {{guide:plan}}) |
| `abk audience list` / `check <name>` | The audience library for planning: list it (no warehouse), or print one audience's people per day (read-only) — see {{guide:plan}} |
| `abk mcp` | Serve this project, and these guides, to any agent over MCP (stdio, read-only; starts without a project too; needs the `serve` extra) |
| `abk serve` | Host projects behind a gateway: `/mcp` + `/api/v1` + the web (`/`, the dashboard as a hosted page), read-only by default (`--enable-writes` adds role-checked, audited run/validate/unlock/clean jobs; `--config-writes local` applies experiment-YAML changes in place, `--config-writes pr` opens them as GitHub pull requests; `--checkout-refresh` keeps the git checkout current; `--public-url` gives every experiment and metric reply a `url` to its web page — hand that link to a person), one token per door (`ABK_SERVE_MCP_TOKEN`, `ABK_SERVE_WEB_TOKEN`) |
| `abk export` | Write one cutoff's per-unit file + `.abk.json` sidecar for local exploration with `abkit.local` (read-only, no lock) |
| `abk unlock --select <exp>` | Clear a stuck pipeline / validate lock |
| `abk clean --select <exp>` | Prune internal rows that no longer match the config |
| `abk verify-incremental --select <exp>` | Reconcile the incremental read path against full recompute across the whole computed series — the gate for `compute.incremental_reads`; read-only, no lock, non-zero exit on any divergence |
| `abk test-report <exp>` | Send a **mock** WIN readout through the configured notification channels — a connectivity smoke test (no lock, no warehouse read); `--channel <name>` (repeatable) / `--profile`; non-zero exit if any channel fails. See {{guide:project}} `notification_channels` |
| `abk --version` | Show the installed abkit version |

## The two-level selector model (read this first)

Single-selector tools assume ONE selector; abkit has **two levels**, because an
experiment references reusable metrics:

- **`--select` / `-s` selects an EXPERIMENT** (`experiments/<name>.yml`). Forms:
  bare **name** (`example_signup_test` — do NOT add `.yml`), **path / glob**
  (`"experiments/checkout/*.yml"`, `"signup_*"`), **tag** (`tag:actual`), and
  `"*"` for all. Repeatable. `run`/`validate`/`plan`/`unlock`/`clean`/`dashboard`
  (= `ui`) default to **all experiments** when `--select` is omitted; `explore`
  requires exactly one.
- **`--metric <name>` selects a LIBRARY metric** within the chosen experiment(s)
  — a single metric name, never a glob. It narrows a command to that metric's
  comparison(s) (`run`, `explore`, `validate`, `plan`, `verify-incremental`).
- **`--method <name>` (validate only) is the method-grid axis** — an extra
  registered method to score *beyond* the declared comparison. It is NOT a
  selector; do not confuse it with `--select`.

Experiment AND metric names share ONE global namespace and are the DB key —
selection/uniqueness errors name the namespace and the colliding file. `--exclude`
(on `run` and `dashboard`/`ui`) removes matches
(`--select "*" --exclude "experiments/staging/*"`).

## `abk init`

```bash
abk init <name> [-d DIR] [--db-type clickhouse|postgres|mysql]
```

Scaffolds `abkit_project.yml`, `profiles.yml` (env-var secrets via
`{{ env_var('...') }}`), `experiments/`, `metrics/`, `sql/`, a synthetic `seed/`
dataset, a Prefect `runners/` example, and README — a **runnable example**
experiment (`example_signup_test` + two metrics + an assignment SQL) so
`abk run --select example_signup_test` produces real results on a fresh machine.
`--db-type` (default `clickhouse`) picks which `profiles.yml` + seed SQL to emit.
Every scaffolded file round-trips through the real config validator before init
reports success. Refuses to overwrite an existing directory.

## `abk run`

```bash
abk run [--select <exp>] [--exclude <sel>] [--metric <m>] \
        [--steps validate,plan,load,state,compute,readout] \
        [--from TS] [--to TS] [--full-refresh] [--resync-cohort] [--workers N] \
        [--report [PATH]] [--force] [--profile NAME]
```

The pipeline: **validate → plan → load → SRM → state → compute → persist**,
streaming `VALIDATE → PLAN → LOAD → SRM → STATE → COMPUTE → RESULT` (`state`,
M9: materializes per-unit day moments into `_ab_unit_state` for closed-form
metrics; with the opt-in `compute.incremental_reads: true` those moments then
replace the full-window fact rescan on the compute path — any gap falls back
to recompute, and results math is unchanged either way).
It is incremental by
an anti-join — only cutoffs past the `data_lag` watermark and not already computed
are (re)computed, so re-running is idempotent.

**The run says so when the fast path is being left on the table.** A comparison
on the additive contract (`state_additive: true` on the metric, plus a
closed-form unstratified comparison with no explicit covariate) while
`compute.incremental_reads` is unwritten means every run pays the STATE write
and then re-scans the full window anyway;
at six looks or more `abk run` warns and names both ways out (`true` to take it,
`false` to record the refusal). It also discloses the two mirror cases: the flag
on with nothing declared additive, and how many looks fell back to recompute.

- `--metric <m>` (0.6.0) — recompute only that metric's comparison(s); the same
  metric axis `explore`/`validate`/`plan`/`verify-incremental` take. Other
  metrics' **results** are left exactly as they are, and the **alphas do not
  move** (the two-tier scheme comes from the config, not from what one run
  computes). `--full-refresh --metric <m>` is the "reprocess just this metric"
  path. Day state is the one thing a narrowed run may still touch elsewhere,
  because a stale-but-contiguous day is invisible to the reader's gap check: a
  scoped `--full-refresh` TRUNCATES the other eligible metrics' day state from
  the first day the window touches through the end of that series (not
  re-rendered — reads fall back to recompute until a run that includes them
  re-derives it), and in copy mode `--resync-cohort` rebuilds the whole cohort so
  day state is re-materialized for every eligible metric. Both follow the `state`
  step (omit it from `--steps` and no day state is touched), both are decided PER
  EXPERIMENT, and the run prints which applies. Only compute ever narrows them. The cohort load and the SRM gate stay
  experiment-level. An experiment without that comparison is skipped with a
  printed line; a metric matching nowhere is an error.
- `--steps` (default `validate,plan,load,state,compute,readout`) — comma-separated steps.
  **`--steps validate` alone is the config lint** (no DB, no lock): it parses the
  YAML, lints every metric SQL for the one-row-per-unit contract and the cohort
  macro, and instantiates each method. This is the ONLY meaning of "validate" on
  `run` — it is a *config* gate and is NOT `abk validate` (the A/A matrix).
- `--from TS` / `--to TS` — a full-refresh window (`YYYY-MM-DD` or with time, UTC);
  use with `--full-refresh`.
- `--full-refresh` — re-open already-computed cutoffs in `[--from, --to)` and
  recompute them. Use after changing a metric query or a method param.
- `--resync-cohort` — copy mode only (`assignment.cohort_copy.enabled: true`):
  delete the persisted `_ab_exposures` copy and rebuild it from the experiment
  start through the same incremental engine — the recovery for late-arriving/
  corrected assignment rows the watermark cannot heal. A documented no-op in
  the direct (no-copy) default. Distinct from `--full-refresh` (results-window
  recompute) — the two never overload each other.
- `--workers N` (default 1) — worker threads across experiments (each gets its own
  DB connection).
- `--report [PATH]` — after the run, emit a self-contained HTML readout per
  experiment (best-effort — never fails the run). Tri-state: bare `--report` →
  `reports/<exp>.html`; a directory → `<dir>/<exp>.html`; a `.html` path → that
  file. Reads persisted rows, so even a load-only run can produce one. At 3+ arms
  the page carries the decision layer: a cross-arm overview per main metric
  (leader · separation · an arm table), a card per declared pair with the
  arm-vs-arm ones labelled *not a ship decision*, and a pair selector. The
  one-line terminal summary beside it names the LEADER per main metric at 3+
  arms (`leader — revenue: b, orders: b`, plus `(metrics disagree)` when they
  split) rather than listing verdict words; two-arm output is unchanged.
- `--cost-report` — print per-stage warehouse cost (wall-time, queries, rows returned,
  rows scanned where the backend reports them), plus `of which day-additive:` — the
  same measured cost attributed to the state-eligible comparisons only, followed by
  what the other read path would have done with it. That slice is PART OF the
  `compute` total, never a sibling; do not add them. The evidence for turning
  `compute.incremental_reads` on; unrelated to `--profile` (the DB connection).
- `--notify` / `--no-notify` (default off, 0.7.0) — after the run, push each
  **completed** experiment's readout to the `notification_channels` configured in
  `profiles.yml`. Same decision the report bakes (`readout.evaluate()` over the
  persisted rows — nothing is recomputed for a message), one message per verdict,
  and **best-effort exactly like `--report`**: a channel that is down or
  misconfigured is a yellow line, never a non-zero exit. A **failed** run sends an
  error notice instead (the reason, no statistics block — nothing was measured);
  `locked`/`skipped` runs and an experiment with no persisted rows of its own send
  nothing. A **failed SRM gate adds no second message**: the readout already built
  answers to the `srm` kind too, so an `on: [srm, error]` channel hears about a
  broken split without receiving routine readouts. Route it per experiment with a
  `notify:` block (`channels` / `mentions` / `on`); with no block, a notified run
  goes to every configured channel. **Only a CHANGE is announced**: `_ab_notify_states`
  remembers what each comparison last said, and an unchanged verdict is not
  re-sent — so a scheduled run every hour is not a message every hour. A newly
  broken SRM gate counts as a change even when the verdict word is identical
  (a pre-horizon pair says INCONCLUSIVE either way) — and so does a moved
  LEADER or separation state at 3+ arms, since the ship decision can change with
  every verdict word unchanged. A 3+ arm message also carries a
  `Leader on <metric>: <arm> — …` line, suppressed under a failed SRM gate and
  at two arms. A message no channel
  accepted is not recorded, so the next run retries it. A completed run also
  sends a **`stale`** notice when a metric's series was more than 3 cadence steps
  behind the looks ALREADY DUE when the run planned it. Read it as "the schedule
  slipped" — the same run computes the missing looks, so it is retrospective, and
  an experiment past its horizon with everything computed is never behind. It
  dedups on WHICH metrics were behind (never how far — that number grows every
  run) and re-announces once they clear and fall behind again.
- `--force` — take over a held lock (prefer `abk unlock`; risky with concurrent runs).
- `--profile` — override `profiles.yml`'s `default_profile` (e.g. run against staging).

**SRM is a blocking gate, not a drop.** Rows are always written with `srm_flag` /
`decision_blocked`; a failed check prints a red `SRM FAILED` line and the readout
withholds a verdict. A significant effect on top of an SRM failure is not
trustworthy — fix the assignment cohort first.

## `abk explore`

```bash
abk explore --select <exp> [--metric <m>] [--no-serve] [--no-open] [--profile NAME]
```

Serves the localhost cockpit for ONE experiment (the selector must resolve to
exactly one). Reads the persisted results (run `abk run` first), tunes
`method_params` live via the real Python `from_suffstats` path, keeps the A/A
calibration chip always visible, and — only on an explicit **Apply** — writes the
tuned config back into the experiment YAML (the prior file archived under
`experiments/.history/`). `--metric` opens on a specific comparison (default: the
main metric). `--no-serve` writes a static snapshot to
`reports/<exp>__explore.html` instead of serving; `--no-open` prints the URL
without launching a browser. Takes no pipeline lock (it only edits a config file);
re-run `abk run` afterward to recompute under the new config. Full reference:
{{guide:explore}}.

## `abk dashboard` (alias: `abk ui`)

```bash
abk dashboard [--select <sel>]... [--exclude <sel>]... [--window 24h|7d|30d|90d|all] \
              [--no-open] [--profile NAME]
```

`abk ui` is the same command registered under a second name — identical options
and help. `dashboard` stays canonical: `dashboard`/`explore` say WHICH surface
you want, where `ui` does not.

The project-level cockpit (0.6.0). At 3+ arms the row's headline is the first
declared main metric's ROLLUP LEADER (falling back to the first declared
treatment when no arm beat control), with a `→ arm` chip, a `leaders split` chip
when two main metrics name different arms, an `N lost` chip, and `arm vs arm`
tags on treatment pairs in the expand list. One row per selected experiment — headline
verdict, effect, p-value, last look and a sparkline — served on localhost with a
per-start token that authorizes EVERY request, `GET` included. The page boots on
metadata only and fills each row on demand (3 requests in flight), so a
hundred-experiment project renders instantly.

**A launcher, not a worker: it computes no statistic and takes no pipeline
lock.** Verdicts come from the same `readout.evaluate()` decision `abk run
--report` bakes, and the Run / Explore / Unlock / Clean buttons each spawn a real
`abk` subprocess (inheriting `--profile`), streaming its log into a job drawer.
`run`/`unlock`/`clean` are one-at-a-time project-wide (a second request is
refused — they contend for the pipeline lock); `explore` is exempt and deduped
per experiment. Ctrl-C stops the server and terminates every job it spawned.
Editing a YAML (below) does not break this: a config is your own declaration, not
a computed result — no number on the page comes from it and it cannot block a
pipeline.

- `--window` (default `30d`) bounds the **sparkline only** — every verdict,
  effect and p-value is the FULL cumulative series' (dropping the oldest look
  would truncate a stabilization history, not shorten the experiment). Switchable
  on the page.
- `--exclude` removes matches from a broad `--select`, as on `abk run`.
- A project that has never run serves fine — every row reads `no data — press
  Run`, and nothing here creates internal schema.
- **Editing YAML.** A row's `Edit YAML` opens the file in a textarea with
  **Save**, **Revert** and **Delete…**; the header gains **New experiment** (the
  file name comes from the config's own `name:`; an optional subfolder of
  `paths.experiments`) and **Reload configs**. A save is **validate → archive →
  write**: BOTH validation levels (pydantic `ExperimentConfig` *and* the §8
  level-2 matrix that `abk run --steps validate` runs), then the previous file
  archived byte-verbatim under `.history/<name>/` **beside the file** (so a
  nested `experiments/growth/x.yml` archives to `experiments/growth/.history/x/`
  — the same tree explore's Apply writes), then an atomic replace. **Your text round-trips
  verbatim** — comments and layout survive, normalized only to end with a
  newline. That is why this is not built on explore's Apply, which re-emits a
  parsed document and loses comments.
- **A save/delete is refused (400, with the detail) when:** the **digest is
  stale** — the file changed on disk since the editor read it (a second tab, or
  an `abk explore` Apply this very dashboard spawned) — reopen it; a **job is
  running** on that experiment (a job you started from a terminal is invisible to
  this check, but the digest catches the explore half of it after the fact);
  **level 2 reports findings**, which a **Save anyway** button re-sends with
  `force`, downgrading them to loud warnings so the editor is usable on a project
  that does not lint yet — **level 1 is never forceable**; the **name duplicates**
  another config anywhere in the project (experiments and metrics share ONE
  namespace); the file is **larger than 512 kB**, in which case it is shown
  truncated and not editable at all (writing the prefix back would drop the tail).
- **Renaming** (editing `name:`) is allowed and keeps the file path — persisted
  rows keep the OLD name until `abk clean --orphaned-experiments` prunes them.
  **Delete removes the YAML only**: `_ab_results` / `_ab_unit_state` rows survive
  until that same `abk clean`, and the archived copy
  (`<name>-<stamp>-deleted.yml`) makes the delete reversible by hand.
- **Configs are re-read after every successful edit** and on demand via **Reload
  configs** (the manual form): the `--select`/`--exclude` selection is re-resolved
  and the row list refreshed, so an edit needs no restart. `Refresh` re-reads the
  WAREHOUSE for rows; `Reload configs` re-reads the YAML on DISK — different
  buttons on purpose. A create that lands outside this cockpit's selection is
  reported, never silently missing; a reload that fails (a broken sibling YAML, a
  name collision) keeps the previous selection and warns — the write already
  landed.
- **The URL is a credential** — whoever has it can spawn `abk run`/`abk clean`
  in your project and create, edit or delete an experiment YAML. Localhost-bound;
  do not share it or forward the port.

An empty selection warns and exits 0 without serving; an unknown `--window` is a
non-zero startup error, raised before the port is bound. Full reference:
https://abkit.pipelab.dev/guides/dashboard/.

## `abk validate`

```bash
abk validate [--select <exp>] [--method <m>]... [--metric <m>] [--iterations N] \
             [--family-sweep] [--inject-effect PCT] [--scoring fpr|power|mde] \
             [--report [PATH]] [--force] [--profile NAME]
```

The A/A false-positive + power **matrix** — placebo label-permutation splits on
the experiment's OWN pooled cohort (permuting unit→arm labels destroys any true
effect ⇒ an exact null). Streams `LOAD → RESAMPLE → SCORE → PERSIST`. It measures
whether a method is actually calibrated on this data: **single-look FPR ≈ α?**, the
**honest cumulative-peeking FPR** (the optional-stopping hazard, always ≥
single-look), power, achieved MDE, and CI coverage. Persists one row per cell to
`_ab_aa_runs` at the EFFECTIVE (two-tier-resolved) alpha, which lights the explore
calibration chip.

- `--method / -m` (repeatable) — score EXTRA registered methods beyond the declared
  comparison (the method-grid axis; see the selector model above).
- `--metric` — validate only this metric (default: every declared comparison).
- `--iterations / -n` — placebo A/A splits per cell (default: auto,
  `max(2000, ⌈200/α⌉)` at each cell's effective alpha; an explicit N overrides
  every cell).
- `--family-sweep` — also run the composed multi-metric FWER/FDR sweep (D9);
  roughly doubles the cost. Opt-in since 0.2.0 (it used to auto-run whenever
  `--metric` was omitted).
- `--inject-effect PCT` — inject a relative effect (e.g. `0.05`) to measure
  power / achieved MDE / coverage.
- `--scoring fpr|power|mde` (default `fpr`) — the objective for the "Recommended"
  row only; **all columns are always computed** regardless.
- `--report [PATH]` — self-contained HTML matrix report (best-effort; defaults to
  `reports/<exp>__validate.html`).
- `--force` — take over a held validate lock.

This is **NOT a config lint** (that is `abk run --steps validate`) and it has its
OWN out-of-band lock (`process_type='validate'`), separate from the pipeline lock.
Exits non-zero on any cell/harness failure. Full reference: {{guide:validate}}.

## `abk mcp` — give an agent read access

`abk mcp` serves this project to an MCP client over stdio, **read-only**:
experiments, verdicts (`get_readout`), every metric at a glance
(`get_results_overview`), the cumulative series (`query_series`),
A/A calibration, the metric library, and planning (`plan_experiment`,
`plan_draft`, `plan_metric_candidates`). It also serves these guides
(`list_guides`, `get_guide`, `query_guides`) and a YAML check
(`get_config_check`) for the installed version, and those work with no project
open — outside a project the server still starts, and the project tools answer
how to open one. It needs `pip install 'ab-analysis-kit[serve]'`. Register it
once with your client, for example:

```bash
claude mcp add abkit -- abk mcp
```

or print the entry any other client takes (absolute paths, the project it would
open from here): `abk mcp --print-config`. Add `--project <abs path>` when the
client does not start in the project.
A verdict is a ship decision only for a `vs_control` pair; planning numbers are
per CONTROL arm unless a field says total. Nothing it serves writes — runs,
validation and edits stay with the CLI.

## `abk export` + `abkit.local` — explore a breakdown locally

```bash
abk export --select <exp> --metric <m> [--at '<UTC cutoff>'] --out units.csv
```

writes one row per unit (arm, metric columns, the CUPED covariate joined, the
stratum) and a `units.csv.abk.json` sidecar (settings + cutoff). Then, in
Python, `abkit.local.compare_file("units.csv")` runs the pipeline's own
comparison over it, and `compare_segments("units.csv", column=...)` runs it per
value of a column. **Every result is exploratory**: `decision_valid` is
`False`, it is uncorrected for multiplicity, and it must never be reported as
the experiment's verdict (that is `abk run`'s persisted readout).
`reproduces_row` checks the file against its own (unsigned) sidecar: `True`/`False`
only for a certified, unchanged export under its own settings, `None` otherwise —
it is evidence about this install, not about the warehouse. Paired methods are
refused.
The sequential (always-valid) mode is refused. Without warehouse access, the
server's `get_unit_query` (it needs `--expose-sql`) returns the SQL and a sidecar
instead; `compare_file(..., covariate_file=<pre-period result>)` joins a CUPED
pre-period. Through `abk mcp` the same computation is `get_file_info`,
`query_file_comparison` and `query_file_segments`, confined to `--files-root`. A
local result reports `settings_verified: None`; only the server's
`get_settings_check` can verify a signature. Follow {{workflow:explore-locally}}.
Full guide: the docs' "Exploring locally".

## `abk plan`

```bash
abk plan [--select <exp>] [--metric <m>] [--mde PCT] [--power 0.8] [--alpha 0.05] \
         [--baseline '<metric>:mean=..,std=..,n=..']... [--from-history <N d>] \
         [--audience NAME|all] [--traffic-share X] [--profile NAME] [--json]
```

`abk audience list` lists the audience library (`audiences/`, no warehouse);
`abk audience check NAME [--days 28]` prints the people entering it per day (one
aggregate query, read-only). Plan on one with `--from-history … --audience NAME`.

`--json` prints one JSON document instead of the tree. Read `fits_horizon` (does
the arrival rate collect the needed units before the horizon) and
`required_n_total` (all arms) from it; `powered_at_baseline_n` is the tree's ✓/✗
and answers a different question (is the measured sample already enough).

**Read-only** pre-launch sizing — no lock, no `_ab_*` writes. Reports required
sample size, achievable MDE, and achieved power **at the effective two-tier alpha**,
plus the projected look count, per comparison. Baseline per-arm moments come from
the latest persisted `_ab_results` row; a `--baseline` override sizes a greenfield
experiment (`<metric>:mean=..,std=..,n=..` for sample, `<metric>:prop=..,n=..` for
fraction; repeatable). `--mde` defaults to the comparison's `min_effect`; `--power`
/ `--alpha` default to the project/experiment values.

Only closed-form power families are sized. **Ratio metrics and bootstrap methods
are refused** (`SKIPPED` — no versioned power formula, never invented math); CUPED
is sized on the RAW persisted variance as a flagged conservative upper bound. A
by-design refusal exits zero; a genuine harness failure exits non-zero. Runtime /
ASN (days-to-N from an arrival rate) is the pre-launch timing companion to this
sizing core. Full reference: {{guide:plan}}.

## `abk unlock`

```bash
abk unlock [--select <exp>] [--profile NAME]
```

Every run records a lock in `_ab_tasks` and clears it on exit. A run killed
mid-flight (commonly the DB restarting mid-run) leaves the lock behind, and later
runs fail with `Failed to acquire lock … Use --force`. `abk unlock` clears it
immediately without running anything. It clears **both** the pipeline lock and a
stuck `abk validate` lock for the selected experiment(s).

## `abk clean`

```bash
abk clean [--select <exp>] [--orphaned-experiments] [--execute] [--yes] [--profile NAME]
```

Editing configs over time strands rows in the internal tables. **Dry-run by
default** — pass `--execute` to actually delete.

- **Drift mode** — `abk clean --select <exp>`: for each still-existing experiment,
  deletes `_ab_results` rows whose `method_config_id` the YAML no longer produces.
  Method identity is a hash of the method + its non-default identity params, so
  **editing `method_params` orphans the prior results series** (the BI chart would
  show duplicate stabilization lines). After retuning + recompute, run this to prune
  the old series. (`seed` is identity-EXCLUDED — a re-run is byte-stable, not an orphan.)
- **GC mode** — `abk clean --orphaned-experiments`: purges all internal rows for
  experiment names present in the DB but no longer defined by any YAML (renamed or
  deleted experiments). Asks for confirmation on `--execute` unless `--yes`.
- **State sweep** — runs alongside drift mode, no flag: drops `_ab_unit_state`
  series no live `(experiment, metric)` pair claims (a removed comparison, a renamed
  metric, a deleted experiment, or a comparison that stopped being state-eligible).
  A normal run only drops series superseded by an edit to a metric it still
  materializes. Deliberately NOT narrowed by `--select` — state rows are keyed by
  `(source_table, column_set_id)`, not by experiment.

## `abk verify-incremental`

```bash
abk verify-incremental [--select <exp>] [--metric <m>] [--rel-tol 1e-9] [--profile NAME]
```

The gate before turning `compute.incremental_reads` on (and the drift detector
after). For EVERY already-computed cutoff of every state-eligible comparison it
loads the data both ways — `_ab_unit_state` day moments vs a full-window fact
rescan — and diffs the numbers field by field. Whole-series by design: a drift
that accumulates over many days cannot hide behind a green latest cutoff.

Read-only and lock-free; never part of `abk run` (it costs more than the run it
checks). Outcomes: **matched** (agree within `--rel-tol`), **DIVERGED** (prints
the offending fields, exits non-zero — usually an event backfilled into an
already-materialized day later than `data_lag`; heal with `abk run --full-refresh
--from/--to`), and **unverified** (the incremental read fell back to recompute for
that cutoff, so both sides ran the same code — reported separately, never counted
as a pass).

## Common workflows

```bash
# Lint configs (no DB), then run the example
abk run --steps validate
abk run --select example_signup_test

# Emit an HTML readout alongside the run
abk run --select example_signup_test --report

# Reprocess after changing a metric query or a method param
abk run --select example_signup_test --full-refresh --from 2024-07-01 --to 2024-07-15
# ...or only the metric that changed (the other series keep their rows)
abk run --select example_signup_test --metric example_arpu \
        --full-refresh --from 2024-07-01 --to 2024-07-15
abk clean --select example_signup_test              # dry-run: preview orphaned rows
abk clean --select example_signup_test --execute    # then prune them

# Size before launch, check calibration, tune live
abk plan   --select example_signup_test --mde 0.05
abk validate --select example_signup_test
abk explore  --select example_signup_test

# Watch the whole portfolio, drive it and edit its YAML from one page
abk dashboard --select tag:actual        # `abk ui` is the same command

# Scheduled recompute of every experiment whose `tags:` list contains "actual" (cron / Prefect)
abk run --select tag:actual

# Recover a stuck lock
abk unlock --select example_signup_test
```

## Troubleshooting

- **"Failed to acquire lock"** — a crashed run left a lock; `abk unlock --select <exp>`.
- **`SRM FAILED` (red)** — the observed arm split ≠ the expected split; the
  randomization or the cohort query is broken. Fix the assignment before trusting
  any effect. At 3+ arms the line also names WHICH arm contributes most to the
  mismatch and whether it has too few or too many units — chi-square gate only,
  since the sub-day anytime-valid gate's flag is a running max over earlier looks
  and the current counts may have rebalanced.
- **No verdict before the horizon** — expected: fixed-horizon CIs are not
  peeking-valid, so the readout withholds WIN/LOSE early. Enable
  `sequential: {enabled: true}` on a sequential-eligible method for always-valid CIs.
- **`SKIPPED` in `abk plan`** — the comparison uses a ratio or bootstrap method
  (no versioned power formula) — expected, not an error.
- **Connection errors** — check `profiles.yml` and warehouse connectivity;
  `--profile` selects a non-default connection.
