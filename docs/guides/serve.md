# Hosting abkit behind a gateway (abk serve)

`abk serve` runs abkit as a service: the MCP endpoint (`/mcp`) for agents and a
read-only JSON API (`/api/v1`) for the web and scripts, over one or more
projects. By default it is **read-only**. With `--enable-writes` it can also run,
validate, unlock and clean, as real `abk` processes, for people the gateway names
and the role lists allow (see [Writes](#writes---enable-writes)). With
`--config-writes local` on top, it can also change experiment YAML (see
[Config changes](#config-changes---config-writes-local)).

> **Read this first: the service trusts its caller.** It does not log anyone
> in. The gateway in front of it authenticates the person and forwards their
> identity in a header, and the service believes that header. That is safe
> **only if nothing but the gateway can reach the service**. Deploy it behind a
> network policy that admits the gateway alone, and never expose its port
> directly.

## Run it

It needs the `serve` extra:

```bash
pip install 'ab-analysis-kit[serve]'
```

Or use the image, built from every release tag:

```bash
docker run -e ABK_SERVE_MCP_TOKEN=... -e ABK_SERVE_WEB_TOKEN=... \
  -e ABK_SERVE_PROJECTS=/projects/main -v "$PWD":/projects/main:ro \
  -p 8000:8000 ghcr.io/alexeiveselov92/ab-analysis-kit:<version>
```

The image carries no project. Mount one (or several, space-separated in
`ABK_SERVE_PROJECTS`), or build your own image `FROM` it and copy your project
in. `profiles.yml` secrets come from the environment (`${VAR}` interpolation).

## One token per door

| Door | Path | Token (environment only) | Identity header |
|---|---|---|---|
| Agents | `/mcp` | `ABK_SERVE_MCP_TOKEN` | `--mcp-identity-header` |
| Web and scripts | `/api/v1` | `ABK_SERVE_WEB_TOKEN` | `--web-identity-header` |

Each door accepts only its own token (`Authorization: Bearer <token>`; the
scheme is case-insensitive), and the two tokens must differ. A door with no
token configured is closed. Tokens come from the environment only, never a
flag: a flag shows up in process listings.

`/health` needs no token and touches no database. It returns
`{"status", "version"}` and names no project.

## What the gateway must do

- **Replace, never append, the identity header.** A request carrying it twice
  is refused (400): one copy came from the caller, and the server will not
  guess which. A caller who can set it freely can also pick their budget.
- **Send the MCP headers**: `Content-Type: application/json` and an `Accept`
  that names `application/json` (or `application/json, text/event-stream`). A
  request with no `Accept`, or only `*/*`, is refused 406 by the MCP transport.
  Only `POST` reaches `/mcp`: it is stateless, so a `GET` stream is 405.

## What it serves

- **`/mcp`** (Streamable HTTP, stateless, JSON responses) serves the same
  read-only tools as [`abk mcp`](mcp.md). Every read tool's name starts with
  `list_`, `get_`, `query_` or `plan_` and carries `readOnlyHint`, and no write
  tool's name does, so a gateway's tool selector can admit "reads only" with
  one rule. The write tools exist only under `--enable-writes`.
- **`/api/v1`** is GET only, and the project is named in the path:

  ```
  GET /api/v1/projects
  GET /api/v1/projects/{p}/experiments[/{e}[/readout|/series|/calibration|/plan]]
  GET /api/v1/projects/{p}/metrics[/{m}]
  ```

  Query strings are strict. An unknown, repeated or malformed parameter is a
  400 naming what the route accepts.

## Bounds

| Setting | Default | Meaning |
|---|---|---|
| `--tool-timeout` | 60 s | A call that runs longer answers "did not finish" (504 on `/api/v1`). Every connection also gets a server-side statement timeout this long, so the abandoned query ends in the database too. |
| `--db-pool` | 4 | Database connections per project. Calls run in parallel up to this many; one more answers 503 "busy" at once rather than queueing past its own timeout. A connection held past twice the timeout is closed and reopened, not handed on. |
| `--max-inflight` | 32 | Worker threads still running across the server, timed-out ones included (a timed-out call's thread runs until the database or the planner finishes). Over it, a call answers 503 "busy" at once instead of piling up. |
| `--max-body` | 1 000 000 | The largest request body `/mcp` accepts (413 above it). |
| `--plan-budget` / `--anon-plan-budget` | 30 / 5 | Planning calls (they read the warehouse) per identity per minute; anonymous callers share the smaller budget. Over it, 429 with `Retry-After`. The count is **per replica**, so behind R replicas the ceiling is R × N. |
| `--max-history-days`, `--max-candidates`, `--max-looks`, `--max-comparisons` | 90, 20, 1000, 20 | A planning request over a limit is refused, never shortened: a shorter window is a different number. |

The service opens its connections **without** `CREATE DATABASE/SCHEMA`, so give
it a warehouse user that can only read. Error text that can carry SQL or a
server path (a failed history read, a connection error) is withheld from
replies, which name only the error's type; the details go to the server log.

## SQL and signed settings

- **`--expose-sql`** (off by default; `ABK_SERVE_EXPOSE_SQL`) puts metric SQL in
  `get_metric` and turns on `get_unit_query`, which returns the SQL behind one
  cutoff's per-unit data, never the rows. Without it `get_unit_query` is
  refused: its reply is nothing but SQL, and a metric's query names tables and
  filters a reader may not have been meant to see. On this door the flag does
  **not** un-redact error text: a failed read still names only the error's type.
- **`ABK_SERVE_SETTINGS_SECRET`** (environment only, at least 32 characters,
  different from both tokens) is the HMAC key `get_method_settings` signs the
  team's method settings with. The project is signed with the settings, so one
  key can serve several projects. It never leaves the server, so a laptop can
  only report a local result's settings as "unchecked". `get_settings_check` is
  the verification: `verified` (issued here, unaltered) and `current` (still
  what the experiment is configured with). Neither proves a number was computed
  with the settings. Without the key, settings are returned unsigned. See
  [Exploring locally](local.md).

## Writes (`--enable-writes`)

By default the service only reads. With `--enable-writes`, `/mcp` also serves
the write tools. Each job starts a real `abk` process, exactly as if it were
typed; the server itself never runs the pipeline or takes its lock.

| Tool | Role | What it does |
|---|---|---|
| `run_experiment` | analyst | `abk run` on an experiment (or one of its comparisons) |
| `run_validate` | analyst | `abk validate` |
| `preview_unlock` → `unlock` | operator | shows the experiment's locks and the jobs that would block, then force-releases the locks |
| `preview_clean` → `clean` | admin | runs `abk clean` as a dry run, then `abk clean --execute` |
| `get_job` / `list_jobs` | analyst | a job's record, from any replica |
| `refresh_project` | analyst | brings the checkout up to date (no job; see [Keeping the checkout current](#keeping-the-checkout-current)) |

**Writes need:**
- a gateway that sends an identity, on `--mcp-identity-header`. A caller
  without one may only read.
- `ABK_SERVE_CONFIRM_SECRET` (environment only, at least 32 characters,
  shared by every replica, different from every other key). It binds the two
  steps of `unlock` and `clean`.
- the role lists `ABK_SERVE_ANALYSTS`, `ABK_SERVE_OPERATORS`, `ABK_SERVE_ADMINS`.
  They are comma-separated emails, compared case-insensitively, and each role
  includes the ones below it. Anyone else who is identified is a reader. With
  no lists, every write is refused.
- a warehouse user that may create and write the platform's two tables,
  `_ab_jobs` and `_ab_audit_log`. They are created at start-up, and only
  here. `abk clean` never touches them.

**Two steps.**
- A preview returns a `confirm_token`. It is valid for 10 minutes, once, for
  the person who asked, for that experiment and that action.
- `preview_clean` runs the real dry run as a job: its log lists exactly what
  `clean` would prune.

**Not beside running work.**
- `unlock` and `clean` are refused while any job of the project is running on
  any replica.
- `run_experiment` and `run_validate` are refused while an `unlock` or a
  `clean` runs.
- A job whose replica died stays `running`:
  - preview again with its id in `abandon_jobs`, and confirming closes it as
    `abandoned`;
  - a record over 12 hours old no longer blocks.
- An `abk run` typed in a terminal is invisible to this check.

**A job's outcome** is the CLI's own per-experiment status. `abk run` and
`abk validate` print one machine-readable line per experiment when
`ABK_RESULT_LINE=1`, which every job here sets.
- `locked` means the run collided with another and computed nothing, although
  its exit code was 0.
- `no_result` means it said nothing about the experiment.

**Logs.** A job's log can quote SQL and warehouse errors. `get_job` shows it
to whoever ran the job and to admins, and withholds it from everyone else.

**A write that times out may already have taken effect.** The reply says so:
check `list_jobs` (a job) or `get_experiment_source` (a config change) before
retrying. A refresh is safe to repeat.

**Every attempt is audited** in `_ab_audit_log`, one row each:
- `ok`, with the `job_id`;
- `refused` (a bad token, a busy project);
- `denied` (no identity, or not the role);
- `error`.

A failed audit write is logged loudly on the server.

## Config changes (`--config-writes local`)

With `--config-writes local` on top of `--enable-writes`, `/mcp` also serves
tools that change an experiment's YAML. Metric YAML is not covered.

| Tool | Role | What it does |
|---|---|---|
| `get_experiment_source` | analyst | the experiment's YAML (inline assignment SQL included, whatever `--expose-sql` says: whoever may replace a file may read it) and its `digest` |
| `list_proposals` | analyst | open proposals (always empty in `local` mode) |
| `propose_experiment_change` | analyst | replaces the whole YAML |
| `propose_experiment_create` | analyst | adds a new experiment |
| `preview_delete_experiment` → `propose_experiment_delete` | admin | removes an experiment's YAML, in two steps |

**`local` mode applies a change at once**, through the same path as
`abk dashboard`'s editor:
1. the YAML is validated at both levels, the checks `abk run --steps validate`
   runs (no "save anyway");
2. the previous file is archived verbatim in a `.history/` folder beside it;
3. the new file is written and the project is re-read.

So the checkout the server serves IS the source of truth, and the change is
not committed anywhere. That is a single-box setup: `--config-writes local` is
refused with `--replicas` above 1, since the other replicas would keep running
the old YAML. A pull-request mode, where a change waits for a person to merge
it, is planned.

**A change is written against what was read.** `propose_experiment_change`
needs the `digest` that `get_experiment_source` returned, as `base_digest`. If
the file changed in between, the change is refused and nothing is written. It
is also refused while a job runs on the experiment. A change that RENAMES the
experiment needs the admin role: the persisted history stays under the old
name, as after a delete.

**What a proposal may not carry.**
- An `assignment.query_file` outside the project (absolute, or with `..`).
- YAML anchors and aliases (`&name` / `*name`).

The SQL templates of a proposal are rendered in Jinja's sandbox (as every
abkit template is, with Jinja 3.1.6 or newer): a template cannot reach Python
objects, the environment or files. It does NOT bound what a template costs:
loops, string padding or huge numbers can still burn CPU and memory in the
server while a proposal is validated (only the crudest `*` / `**` one-liners are
refused). So a role list should name people trusted to write an experiment's
SQL. Refusals name
files relative to the project, never by their server path.

**A planned draft needs its assignment.** `plan_draft` returns YAML whose
assignment query is a placeholder, and the placeholder is refused. Pass the
assignment to `propose_experiment_create`, either the SQL itself as
`assignment_query` or `assignment_query_file`, an SQL file already in the
project. The filled YAML is re-emitted, so comments in the draft are not kept.

**A delete is two steps.** `preview_delete_experiment` returns a
`confirm_token` bound to the person, the experiment and the file as previewed.
If the file changes after the preview, the delete is refused. Only the YAML
goes: the experiment's rows stay until `abk clean --orphaned-experiments`.

Every attempt is one audit row under the tool's own name, with the mode and,
for a change that landed, the digest of the new file.

## Keeping the checkout current

The server reads its projects from a checkout. When config changes are merged
upstream, the checkout has to follow, or the server keeps running the old
YAML.

- `--checkout-refresh <interval>` (for example `5m`; at least 10 seconds)
  refreshes every project's git checkout on a timer. It needs no
  `--enable-writes`.
- `refresh_project` (analyst, with `--enable-writes`) refreshes one now, for
  example right after a change is merged.

**A refresh is `git fetch` and a fast-forward to the branch's upstream**, then
every project in that repository is re-read. It never creates a commit and
never resets or discards anything. git refuses, and the previous config stays
served, when:
- the checkout has commits its upstream lacks;
- an uncommitted file in the checkout (a `local`-mode change, for example)
  would be overwritten by the incoming one;
- the branch has no upstream.

- an uncommitted DELETION of a file the incoming change modifies or moves
  (git itself would quietly write it back, undoing a `local`-mode delete). A
  change that deletes the same file upstream goes through. A move that also
  renames the file AND rewrites most of it is not recognised;
- an `index.lock` left by an interrupted git command — inspect the checkout
  (`git status`) and remove the lock.

A refresh is also refused while a job of this server runs in the repository,
since the job reads the project's SQL files as it goes; a job cannot start
while a refresh merges. Every project in the repository is re-read, whichever
one was asked for. The config is re-read whenever the checkout's HEAD differs
from the one it was loaded at — after a failed step, or after a commit made in
the checkout itself. If the new YAML does not load, the previous config stays
served and the server log says `RELOAD FAILED` on every refresh until it does.

git never prompts for a credential (ssh runs in batch mode unless you configured
`core.sshCommand`, `GIT_SSH` or `GIT_SSH_COMMAND`) and runs no repository hooks.
Its own output goes to the server log, with any `user:password@` masked; a
caller sees a summary. Every project whose config a refresh moved gets a
`checkout_moved` audit row (by the person who asked, or by `system` for the
timer).

## A local trial

```bash
abk serve --project . --insecure-no-auth
```

`--insecure-no-auth` opens every door without a token and is refused on
anything but a loopback host.
