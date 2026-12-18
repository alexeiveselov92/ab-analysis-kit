# Agents over MCP (abk mcp)

`abk mcp` serves your abkit project to an AI agent (Claude Code, a desktop
client, any MCP client) over the Model Context Protocol, on stdio. The agent can
read experiments, verdicts and the series behind them, check A/A calibration,
browse the metric library, and **plan** — size an existing experiment, plan one
that does not exist yet, or rank candidate primary metrics. It also serves the
**abkit guides** for the installed version (every config field, method and
command, plus step-by-step workflows) and a YAML check; those need no project, so
the server starts outside one too. Setting a client up step by step:
[Connect your AI agent](../getting-started/ai-agents.md).

It is **read-only**. Nothing it serves writes to the warehouse or to a file — it
even opens its connection without the `CREATE DATABASE/SCHEMA IF NOT EXISTS`
other commands issue, so it runs under a read-only warehouse user. To run,
validate or edit an experiment, use the `abk` CLI (or `abk dashboard`).

## Install and register

It needs the `serve` extra (the MCP SDK):

```bash
pip install 'ab-analysis-kit[serve]'
```

Register it with your agent as a stdio server. `abk mcp --print-config` prints
the entry with absolute paths; for Claude Code, from the project directory:

```bash
claude mcp add abkit -- abk mcp
```

Or in a project's `.mcp.json`:

```json
{
  "mcpServers": {
    "abkit": {"command": "abk", "args": ["mcp", "--project", "/abs/path/to/project"]}
  }
}
```

Every other client takes the same command; [Connect your AI
agent](../getting-started/ai-agents.md) has the file for each.

| Option | Meaning |
|---|---|
| `--project <path>` | A project root to serve (repeatable). Default: the project the current directory is in. |
| `--select` / `--exclude` | Which experiments to serve, as for every command. |
| `--profile <name>` | The connection profile (default: `profiles.yml` `default_profile`). |
| `--expose-sql` | Include metric SQL in `get_metric` replies and answer `get_unit_query`, and give the full text of a failed history read or experiment row. Off by default: that text can quote SQL and server paths, so without the flag a reply names only the error's type. |
| `--files-root <dir>` | The directory the local file tools may read under. Default: the served project's root; required when several projects are served; `/` and the home directory are refused. A path outside it, or a symlink pointing out of it, is refused. With no project and no `--files-root`, the file tools refuse. |
| `--print-config` | Print the `mcpServers` entry that starts this server (absolute paths, the project it would open from here) and exit. Needs no extra. |

Outside a project (and with no `--project`) the server still starts: the guides
and the config check work, and every project tool answers how to create a
project and restart the server inside it.

Without the extra, `abk mcp` stops before opening anything and prints the
install command.

## The tools

Every tool's name starts with a read verb (`list_`, `get_`, `query_`, `plan_`)
and carries the MCP `readOnlyHint`, so a gateway can admit "reads only" with one
rule. The guides are also served as resources (`abkit://guides/<topic>`) and the
workflows as prompts, for clients that list them.

| Tool | Answers |
|---|---|
| `list_projects` | Which projects are served. A project is the folder; people name its experiments and metrics, and with one project served `project` can be left out. A name passed as `project` that is an experiment or a metric is refused with what it is and how to pass it. |
| `list_guides` | The abkit guides and workflows for the installed version: topic, one-line summary, size, section headings. No project needed. |
| `get_guide` | One guide, or one section of it (`topic`, `section`). No project needed. |
| `query_guides` | The guide sections that mention some words, best first. No project needed. |
| `get_config_check` | Whether an experiment (or metric) YAML passes the file's own schema, before it is written. Level 1 only; `abk run --steps validate` checks it against the project. No project needed. |
| `list_experiments` | One row per experiment: status, headline verdict, effect + CI + p at the effective alpha, SRM, lock, which safety metrics got worse in which arm (`regressed_guardrails`), and `web` — what the web shows for it: the group (`label`: Needs a fix, To decide, Running, Upcoming, Finished), the headline `word`, `why`, and `notes` (a planned end passed while still `running`). |
| `get_experiment` | The declaration: arms, control, declared pairs, window, cadence, comparisons. |
| `get_readout` | Every declared pair's verdict, the per-metric rollup (the leader), guardrails, SRM, and the same `web` state as `list_experiments`. An experiment name in another case is found; a near miss is answered with the close names. |
| `get_results_overview` | Every metric of one experiment at a glance: per comparison and control pair, the latest look (values, users, effect, interval), the family decision at that look, the main metric's verdict or a safety metric's `regressed`, how the level was corrected (scheme, raw and planned alpha, family size or divisor). The web's Results tab. |
| `query_series` | One comparison's cumulative looks for one declared pair (≤500, newest kept). |
| `get_calibration` | Whether each comparison is calibrated by an `abk validate` run at its alpha. |
| `get_traffic_check` | After launch: the enrolled cohort against the experiment's saved `forecast:` ("by day 5, 14 000 came of the 20 000 forecast"); `null` when nothing was forecast. |
| `list_metrics` / `get_metric` | The metric library (SQL only with `--expose-sql`). |
| `query_metric_history` | One metric across every experiment that measures it: each control pair's latest effect + interval, and the verdict where the metric is main. |
| `list_audiences` / `get_audience` | The audience library — who a change reaches, with the experiments that name each one (SQL only with `--expose-sql`). |
| `query_audience_inflow` | People entering one audience for the first time, day by day, over recent history (one aggregate query; counts against the plan budget when hosted). |
| `plan_experiment` | `abk plan --json` for one experiment ([Planning](plan.md)); `audience` / `traffic_share` plan on an audience. |
| `plan_draft` | Plan an experiment that does not exist yet; returns the YAML with the assignment to fill in. Name an `audience` to read the people the change reaches instead of everyone the metric sees. |
| `plan_metric_candidates` | Rank candidate primary metrics by detectable effect. |
| `get_method_settings` | The team's resolved method for one comparison (method, params, effective alpha, pairs, `min_units_per_arm`). Unsigned here: only a server with a key signs. |
| `get_settings_check` | Whether settings + signature are the server's, unaltered (`null` with no key). |
| `get_unit_query` | The SQL behind one cutoff's per-unit data, plus a sidecar to save beside its result. Needs `--expose-sql`. |

**Local file tools** (stdio only, confined to `--files-root`, no warehouse).
They compute with the team's method on this machine, and every result is
**exploratory** (`decision_valid: false`), never the experiment's verdict. See
[Exploring locally](local.md).

| Tool | Answers |
|---|---|
| `get_file_info` | A per-unit file's columns, row count, rows per arm, empty cells, and its sidecar. |
| `query_file_comparison` | Every declared arm pair compared, from the file (the pipeline's own code). |
| `query_file_segments` | The same per distinct value of a column (over `max_segments` is refused). |

How to read what comes back:
- **A verdict is a ship decision only for a `vs_control` pair.** A
  `treatment_pair` verdict is evidence between two treatments.
- **Looks are cumulative.** Every point of `query_series` covers the window from
  the start up to that look; the last one is the current estimate.
- **Planning numbers are per CONTROL arm** unless a field says total
  (`required_n_total`). For a plan, read `fits_horizon`.
- **Timestamps are UTC**, ISO-8601 with `Z`. An unreachable planning target is
  the string `"inf"`.

A refusal (an unknown experiment, an argument out of range, a draft `abk run`
would refuse) comes back as a tool error whose text says what to fix, naming the
tool's own argument. Anything unexpected comes back as `internal error (<type>)`;
the details go to the server's stderr, never to the agent. So does a failed
database connection: a driver's message quotes host and user.
