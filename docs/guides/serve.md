# Hosting abkit behind a gateway (abk serve)

`abk serve` runs abkit as a service over one or more projects: the MCP
endpoint (`/mcp`) for agents, a JSON API (`/api/v1`) for scripts, and the web
(`/`), the dashboard as a hosted page (see [The web](#the-web)). By default it
is **read-only**. With `--enable-writes` it can also run,
validate, unlock and clean, as real `abk` processes, for people the gateway names
and the role lists allow (see [Writes](#writes---enable-writes)). With
`--config-writes local` or `--config-writes pr` on top, it can also change
experiment YAML (see [Config changes](#config-changes---config-writes)).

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

To check an image before you deploy it, run the smoke from a checkout of this
repository. It needs only Docker and `python3`:

```bash
IMAGE=ghcr.io/alexeiveselov92/ab-analysis-kit:<version> SKIP_BUILD=1 scripts/image-smoke/run.sh
```

It seeds a PostgreSQL container with the `abk init` example data and runs the
image twice: once as a job (`abk run`) and once as the door (`abk serve`,
read-only mount). Then it checks over HTTP that `/health` names nothing, that
each door refuses a missing bearer and the other door's token, and that `/mcp`
and `/api/v1` return the same readout. Without `IMAGE` it builds the image from
the checkout. It does not go through your gateway: one call through it, to
confirm the gateway passes the `Accept` header and the identity header, is
still yours to make.

## One token per door

| Door | Path | Token (environment only) | Identity header |
|---|---|---|---|
| Agents | `/mcp` | `ABK_SERVE_MCP_TOKEN` | `--mcp-identity-header` |
| Web and scripts | `/`, `/report/…`, `/api/v1` | `ABK_SERVE_WEB_TOKEN` | `--web-identity-header` |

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
  read-only tools as [`abk mcp`](mcp.md), minus its three local-file tools
  (`get_file_info`, `query_file_*`: they read the agent's own disk). Every read tool's name starts with
  `list_`, `get_`, `query_` or `plan_` and carries `readOnlyHint`, and no write
  tool's name does, so a gateway's tool selector can admit "reads only" with
  one rule. The write tools exist only under `--enable-writes`.
- **`/api/v1`** names the project in the path. Its reads are GET:

  ```
  GET /api/v1/me
  GET /api/v1/projects
  GET /api/v1/projects/{p}/board
  GET /api/v1/projects/{p}/experiments[/{e}[/row|/readout|/series|/calibration|/plan|/source]]
  GET /api/v1/projects/{p}/metrics[/{m}[/history]]
  GET /api/v1/projects/{p}/audiences[/{a}[/inflow?days&timezone]]
  GET /api/v1/projects/{p}/plan?metric=…[&name&arms&days&start&mde&power&alpha&traffic&audience&share]
  GET /api/v1/projects/{p}/jobs[/{id}[/log]]
  GET /api/v1/projects/{p}/proposals
  GET /api/v1/projects/{p}/audit
  ```

  `jobs` and `audit` need the platform tables, so they answer only under
  `--enable-writes`; `source` and `proposals` need `--config-writes` too
  (without it, 503 "config proposals are off"). The writes are POST and exist only
  under `--enable-writes` (see [The web](#the-web)).

  Query strings and bodies are strict. An unknown, repeated or malformed
  parameter or body key is a 400 naming what the route accepts.

## Bounds

| Setting | Default | Meaning |
|---|---|---|
| `--tool-timeout` | 60 s | A call that runs longer answers "did not finish" (504 on `/api/v1`). Every connection also gets a server-side statement timeout this long, so the abandoned query ends in the database too. |
| `--db-pool` | 4 | Database connections per project. Calls run in parallel up to this many; one more answers 503 "busy" at once rather than queueing past its own timeout. A connection held past twice the timeout is closed and reopened, not handed on. |
| `--max-inflight` | 32 | Worker threads still running across the server, timed-out ones included (a timed-out call's thread runs until the database or the planner finishes). Over it, a call answers 503 "busy" at once instead of piling up. |
| `--max-body` | 1 000 000 | The largest request body `/mcp` accepts (413 above it). |
| `--plan-budget` / `--anon-plan-budget` | 30 / 5 | Warehouse-cost calls per identity per minute: the `plan_*` tools, `get_unit_query`, and a `/report/…` download (every read of the experiment page at once). The identity is case-folded, like the roles, and every anonymous caller of either door shares ONE budget — a read-only web door without `--web-identity-header` serves its report downloads from it; anonymous callers share the smaller budget. Over it, 429 with `Retry-After`. The count is **per replica**, so behind R replicas the ceiling is R × N. |
| `--max-history-days`, `--max-candidates`, `--max-looks`, `--max-comparisons` | 90, 20, 1000, 20 | A planning request over a limit is refused, never shortened: a shorter window is a different number. |

The service opens its connections **without** `CREATE DATABASE/SCHEMA`, so give
it a warehouse user that can only read. Error text that can carry SQL or a
server path (a failed history read, a connection error, a cohort source that
fails while a report is built) is withheld from replies and pages, which name
only the error's type; the details go to the server log.

## SQL and signed settings

- **`--expose-sql`** (off by default; `ABK_SERVE_EXPOSE_SQL`) puts metric SQL in
  `get_metric` and turns on `get_unit_query`, which returns the SQL behind one
  cutoff's per-unit data, never the rows. Without it `get_unit_query` is
  refused: its reply is nothing but SQL, and a metric's query names tables and
  filters a reader may not have been meant to see. A `/report/…` download
  carries no metric SQL either way. On this door the flag does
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
- A job reads `running` until its finished record is written, with the
  outcome. A `done`, `failed` or `stopped` status always arrives with its
  outcome, so a poller can stop at the first status that is not `running`.

**Logs.** A job's log can quote SQL and warehouse errors. `get_job` shows it
to whoever ran the job and to admins, and withholds it from everyone else.

**A write that times out may already have taken effect.** The reply says so:
check `list_jobs` (a job) or `get_experiment_source` (a config change) before
retrying. A refresh is safe to repeat.

**Every attempt is audited** in `_ab_audit_log`, one row each:
- `ok`, with the `job_id`;
- `refused` (a bad token, a busy project);
- `denied` (no identity, or not the role — a web Stop included);
- `error`.

A failed audit write is logged loudly on the server.

## Config changes (`--config-writes`)

With `--config-writes local` or `--config-writes pr` on top of
`--enable-writes`, `/mcp` also serves tools that change an experiment's YAML.
Metric YAML is not covered.

| Tool | Role | What it does |
|---|---|---|
| `get_experiment_source` | analyst | the experiment's YAML (inline assignment SQL included, whatever `--expose-sql` says: whoever may replace a file may read it) and its `digest` |
| `list_proposals` | analyst | this project's open pull requests, newest first, paged by `limit` and `cursor` (always empty in `local` mode) |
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
the old YAML.

**`pr` mode opens a pull request instead**, and nothing runs until a person
merges it. The served projects must be checkouts of one GitHub repository,
named with `--git-repo OWNER/NAME`; a bot account's token goes in
`ABK_SERVE_GIT_TOKEN` (environment only — no `abk` job ever sees it). The bot
needs write access to the repository's contents and pull requests. For GitHub
Enterprise Server, point `--git-api-url` at its API root
(`https://<host>/api/v3`); it must be https, and the server never follows a
redirect with the token. For every change:
1. the YAML is validated at both levels against the project as the server has
   it, exactly as in `local` mode;
2. the file is read on the repository's **default branch** — that is what
   `get_experiment_source` returns and what the `digest` is of — and a change
   to a file that moved there since it was read is refused;
3. the change is committed on a new branch,
   `abk/<project>/<update|create|delete>-<experiment>-<12 hex>`, with a
   `Requested-by:` trailer naming the person;
4. a pull request is opened saying who asked and through which door. The reply
   carries its `url`.

abkit never merges. When something fails after the branch was created, the
branch is deleted again. The same change proposed twice (a retry after a
timeout) gets the same branch and is answered "already proposed", with the
open pull request's URL, rather than opening a second one. In `pr` mode a new
experiment's `folder` may hold only letters, digits, `_` and `-` per part: it
appears in the pull request's text.

**Validation reads the checkout; the source reads the default branch.** When a
pull request was merged and the server has not pulled it yet, a change that
depends on it (a new metric, a renamed experiment) is refused; the refusal says
to call `refresh_project` first.

**The bot's branches run your repository's workflows.** A branch the bot
pushes is a branch of the repository itself, not a fork, so its pull request's
`pull_request` workflows run with the repository's secrets. Its content is
experiment YAML only, but review what those workflows do with a changed file. A project in a subdirectory of the repository is
found by its place in the checkout (`demo/` in the checkout is `demo/` in the
repository). A project that is not in a git checkout is refused at start-up.
After the merge, `refresh_project` (or `--checkout-refresh`) brings the
server's checkout up to date — see
[Keeping the checkout current](#keeping-the-checkout-current). `pr` mode keeps
no state of its own, so it serves any number of `--replicas`.

**A change is written against what was read.** `propose_experiment_change`
needs the `digest` that `get_experiment_source` returned, as `base_digest`. If
the file changed in between, the change is refused and nothing is written. In
`local` mode it is also refused while a job runs on the experiment (in `pr`
mode nothing served changes until the merge and a refresh). A change that RENAMES the
experiment needs the admin role: the persisted history stays under the old
name, as after a delete.

**What a proposal may not carry.**
- An `assignment.query_file` outside the project (absolute, or with `..`).
- YAML anchors and aliases (`&name` / `*name`).

The SQL templates of a proposal are rendered in Jinja's sandbox (as every
abkit template is, with Jinja 3.1.6 or newer): a template cannot reach Python
objects, the environment or files. And `abk serve` renders NO template in its
own process: every render (a proposal's validation, but also a report, a plan
or `get_unit_query`, since a template can behave differently there) runs in a
separate, limited process with 5 s of CPU, 512 MB of memory, 20 s of wall
clock, 2 MB of rendered SQL and no environment variables, at most four at a
time. A template past any of these is refused ("exceeded its bounds"), never
paid for by the server; the server log says why. A second change to a project
while one is being applied is refused at once ("retry in a moment"), not
queued. The jobs a proposal later runs (`abk run`) are ordinary `abk`
processes: bound them with the container's own limits. Refusals, and the
warnings in a successful reply (a sibling YAML that no longer loads), name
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
for a change that landed, the digest of the new file (`local`) or the pull
request's URL and branch (`pr`).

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

## The web

`GET /` serves the dashboard as a hosted page, and `GET
/report/<project>/<experiment>` serves the saved report — the experiment page
itself, every reply it reads baked into one HTML file, the same file `abk run
--report` writes — as a download, built per request. A read that fails while it
is built becomes that section's error in the file; a busy server answers 503 for
the whole report instead. Both sit behind the web token, like `/api/v1`.

**The sign-in proxy does three things.** It signs the person in, adds
`Authorization: Bearer $ABK_SERVE_WEB_TOKEN` to every request it forwards, and
sets the identity header (`--web-identity-header`), replacing any copy the
browser sent. The browser never sees the token.

**Tell the server its address: `--public-url`** (`ABK_SERVE_PUBLIC_URL`), the
address people open the web at behind the sign-in proxy, such as
`https://abkit.example.com`. Every experiment and metric reply, over MCP and
`/api/v1`, then carries a `url` to its page (`…/#/e/<experiment>`,
`…/#/metrics/<metric>`, the Checks tab for the A/A and traffic checks), and the MCP
server's instructions say the web exists. Without it an agent is never told there is
a web, and answers that there is none. With several projects the links carry
`?project=<name>`.

**The page is one shell for every project.** It asks `/api/v1/me` who you are
and `/api/v1/projects` what exists, then loads one project's board. With
several projects it shows a switcher, and `/?project=<name>` opens one
directly. It has four places, each answering one question:

| Place | Answers | What is on it |
|---|---|---|
| **Experiments** | What is going on, and what needs me? | Status tabs with counts (To decide · Need a fix · Running · Upcoming · Finished), search, tag chips, owner and metric filters, saved views, a table that pages at 25 rows (cards on a phone) |
| **Metrics** | What did our experiments do to this metric? | The metric library; for one metric, every experiment that measured it on one shared scale, the same results over time, and its definition. A **Metrics | Audiences** toggle opens the audience library: for one audience, the people entering it each day, the experiments planned on it, its definition and a "Plan on this audience" button |
| **Plan** | How long would this test take? | Left, the test in five folding sections, each with a one-line summary: **What you measure** (every metric with its role — Main, Also watch, Must not hurt — its method, the change to catch and the aim), **Groups** (how many, the control's share, each-vs-control or every pair), **Who and how many** (an audience or "All users of the metric", history or a forecast, the share who see the change), **How sure** (false-alarm risk, power, the correction for several metrics and whether it covers only the main and safety metrics, look once or every day) and **When** (start, the longest it can run, the name). Right, kept in view: the run time, which metric sets it and why, a days-vs-change curve per metric, a table (today's level, the change, the level it is tested at after the correction, per group, days) and one-click ways to shorten the test. Moving a metric's target reads the curve and asks nothing; a bootstrap method is sized ≈ as a t-test and marked. **Create experiment** opens the draft in the editor; **Copy YAML** copies it |
| **Activity** | What ran, what changed, who did it? | Running jobs with their log, then one timeline of jobs and audited actions (Updates · Config changes · Problems, and the open pull requests in `pr` mode) |

One experiment opens on its own page: the verdict first, in plain words
("Ship one_page", "Safety metric got worse", "Too early"), each version's
result beside it, then tabs — **Results** (every metric in one table, grouped
main / safety / other: the experiment's groups by their config names, the
baseline and new-version values, the change with its likely range in numbers and
as a bar against zero, the result in words, and the method and significance
level each metric is judged at — with the correction for many metrics, "α 0.29%
· ÷17" or the family rule. With several new versions each metric has a line per
version, or the table narrows to one. "Changed" hides what did not move; a click
opens one metric in place: every version, the chart look by look (one point per `cadence` step), the p-value, the
smallest change it can see, why the verdict), **Checks** (traffic split, enough users,
safety metrics, a held lock, and the false-alarm check — see below; the tab's
badge counts what is wrong, a metric over its false-alarm budget included),
**Setup** and **History**. Technical terms sit behind the ⓘ
hints. Every verdict is the readout's, over the same persisted results the
localhost dashboard reads. Filters, tabs and the open experiment live in the
URL, so a filtered list or a tab is a link someone can send.

**"Can these verdicts be trusted?"** is the [A/A check](validate.md) on the
Checks tab: one line saying how many metrics can be trusted (and what to do
about the one that cannot), then a table per metric — how often it "found" a
difference in fake A/A tests against its limit, the same if checked daily
(with the always-valid figure when the check measured one), the smallest
change it sees, and Trustworthy / Too many false alarms. Power ("Catches a
real +x%") and coverage appear only when the check planted an effect
(`abk validate --inject-effect`). A metric over its limit lists the other
methods the same check scored on it, with the recommended one and — when
config proposals are on — a button that opens the config to switch. The
family line underneath is the chance that at least one metric shows a false
winner. An analyst can start the check from the page (it runs
`abk validate` as a job); a reader sees the result only.

`tags:` and `owner:` in an experiment's YAML are what the list filters by.
The page follows the system's light or dark setting (the moon button
switches it) and can be installed as an app: the browser's install button on a
desktop, "Add to Home Screen" on a phone (`/manifest.webmanifest`, PNG icons
under `/icons/`). The page asks for the manifest with its cookies, so a
sign-in gateway in front of it does not break the install — but the gateway
must let a signed-in browser fetch `/manifest.webmanifest` and `/icons/*` like
any other page.

**What you can press follows your role.** A hidden button is only a
convenience: every route checks the role again.

| Action | Needs |
|---|---|
| Download report | the web token |
| Update now (an `abk run`) | `--enable-writes`, analyst |
| Release the update lock | `--enable-writes`, operator |
| Clean up stored results | `--enable-writes`, admin |
| Edit config, New experiment, Create this experiment | `--config-writes`, analyst |
| Delete experiment | `--config-writes`, admin |
| Activity | `--enable-writes`, analyst |

**Differences from `abk dashboard`:**

- **There is no Explore.** The tuning cockpit is not hosted.
- **Release the lock and Clean up take two steps.** Releasing first shows who
  holds the lock. Clean-up first runs `abk clean` without `--execute`, and the
  box shows its log, the list of what would be deleted. Confirming spends that
  preview's token; a refused confirm keeps it. If a running job blocks the
  action and the server that ran it is gone, the box names it and offers to
  preview again, abandoning it.
- **Pull configs** (on Experiments, with a config checkout) fast-forwards it
  and re-reads the project. When the pulled YAML does not load, git still
  succeeded and the previous config stays served; the message says so.
- **An edit is a proposal.** It is never forced past a validation error:
  there is no "Save anyway".
- **Stop is yours, or an operator's.** You may stop a job you started. Stopping
  someone else's needs the operator role. A job running on another replica is
  stopped there.
- **Activity** lists the project's last 200 actions. An error that is not
  yours shows as `(withheld)` unless you are an admin.

**Writes refuse a request another site could forge.** The proxy adds the
bearer to every request, so a malicious page could otherwise post through the
signed-in browser. Every POST must:

- carry `X-Abk-Request` (any value);
- send `Content-Type: application/json`;
- if the browser sent `Sec-Fetch-Site`, have it be `same-origin`;
- if the browser sent `Origin`, have it name this host (`Host` or
  `X-Forwarded-Host`).

A cross-site page cannot add the header without a CORS preflight, which this
server never approves. A script sends the header and no browser metadata, and
passes. The pages also refuse to be framed (`X-Frame-Options: DENY`).

The write routes, under `/api/v1/projects/{p}`:

```
POST experiments/{e}/run | validate          {"metric": …?}
POST experiments/{e}/unlock/preview          {"abandon_jobs": […]?}
POST experiments/{e}/unlock                  {"confirm_token": …}
POST experiments/{e}/clean/preview           {"abandon_jobs": […]?}
POST experiments/{e}/clean                   {"confirm_token": …}
POST experiments/{e}/change                  {"yaml": …, "base_digest": …}
POST experiments/{e}/delete/preview          {}
POST experiments/{e}/delete                  {"confirm_token": …}
POST experiments                             {"yaml": …, "folder": …?, …}
POST jobs/{id}/stop                          {}
POST refresh                                 {}
```

They call the same control-layer functions as the MCP write tools, so the
refusals are the same. A write that times out answers 504 and says it **may**
have started: check the jobs list before retrying.

## A local trial

```bash
abk serve --project . --insecure-no-auth
```

`--insecure-no-auth` opens every door without a token and is refused on
anything but a loopback host.

Open the printed address in a browser for the web. It reads as an anonymous
caller, so it shows no write buttons.
