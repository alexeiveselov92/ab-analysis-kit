# Hosting abkit behind a gateway (abk serve)

`abk serve` runs abkit as a service: the MCP endpoint (`/mcp`) for agents and a
read-only JSON API (`/api/v1`) for the web and scripts, over one or more
projects. It is **read-only**. Running, validating and editing experiments stay
with the scheduler and the CLI.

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
  read-only tools as [`abk mcp`](mcp.md). Every name starts with `list_`,
  `get_`, `query_` or `plan_` and carries `readOnlyHint`, so a gateway's tool
  selector can admit "reads only" with one rule.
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

## A local trial

```bash
abk serve --project . --insecure-no-auth
```

`--insecure-no-auth` opens every door without a token and is refused on
anything but a loopback host.
