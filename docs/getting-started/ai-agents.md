# Connect your AI agent

abkit works with any AI agent that speaks [MCP](https://modelcontextprotocol.io):
Claude Code, Codex, Cursor, VS Code / Copilot, Gemini CLI, Claude Desktop and the
rest. You connect one command, `abk mcp`, and the agent gets:

- **The abkit guides for the version you have installed.** Every experiment and
  metric field, the 12 methods, every `abk` command, plus step-by-step workflows:
  connect the warehouse, write a metric, design an experiment, size it, check a
  method on A/A, tune it, break a result down locally, report a bug. The agent
  reads them when it needs them, so they are never out of date: upgrade abkit and
  the agent reads the new text.
- **Your project, read-only.** Experiments, verdicts for every arm pair, the
  cumulative series behind them, A/A calibration, the metric library and planning.
  "Is the checkout test ready to call?" becomes a question the agent can answer.
- **A config check.** `get_config_check` checks an experiment or metric YAML
  before the agent writes it.

Nothing is written into your repository, and the server never changes your
warehouse or files. The agent edits YAML with its own tools and runs `abk`
commands in its terminal, as the guides tell it to.

## 1. Install the extra

```bash
pip install "ab-analysis-kit[serve]"
```

`abk mcp` without it prints this install hint and exits.

## 2. Add the server to your agent

The fastest way to get the exact entry is to run this in your project folder:

```bash
abk mcp --print-config
```

It prints the server entry with the absolute path to the `abk` you are running
(the one inside your virtualenv, if you use one) and your project folder:

```json
{
  "mcpServers": {
    "abkit": {
      "command": "/home/you/.venv/bin/abk",
      "args": ["mcp", "--project", "/home/you/experiments"]
    }
  }
}
```

Add `--select` to limit which experiments the agent sees. Then add it to your
client.

**Clients with an `mcp add` command:**

```bash
claude mcp add abkit -- abk mcp --project /abs/path/to/project
```

```bash
codex mcp add abkit -- abk mcp --project /abs/path/to/project
```

**Clients configured by a file.** Paste the `mcpServers` entry above into:

| Client | File |
|---|---|
| Claude Code (shared with the team) | `.mcp.json` in the project |
| Cursor | `.cursor/mcp.json` in the project, or `~/.cursor/mcp.json` |
| Gemini CLI | `.gemini/settings.json` in the project, or `~/.gemini/settings.json` |
| Claude Desktop | `claude_desktop_config.json` (Settings → Developer → Edit Config) |

VS Code (`.vscode/mcp.json`) calls the key `servers` and names the transport:

```json
{
  "servers": {
    "abkit": {
      "type": "stdio",
      "command": "abk",
      "args": ["mcp", "--project", "/abs/path/to/project"]
    }
  }
}
```

Codex can also be configured in `~/.codex/config.toml`:

```toml
[mcp_servers.abkit]
command = "abk"
args = ["mcp", "--project", "/abs/path/to/project"]
```

Client config locations move between releases. If one of these doesn't load,
check your client's MCP docs; the command and arguments stay the same.

## 3. Check it works

Restart the agent (or reload its MCP servers) and ask:

> Which abkit project are you connected to?

The agent calls `list_projects` and answers with the abkit version, the project,
its warehouse type and how many experiments and metrics it sees.
`tables_ready: false` means no `abk run` has finished yet: the guides work, and
results appear after the first run.

## 4. Ask it to do the work

| Ask | What the agent does |
|---|---|
| "Set abkit up for our ClickHouse" | Follows the `setup-project` workflow: walks you through `profiles.yml`, then checks the connection with a safe run. |
| "Add a conversion metric from `events`" | Writes the SQL and the YAML from the `new-metric` workflow and checks the YAML with `get_config_check`. |
| "Set up an experiment for the new checkout" | Follows `new-experiment`: arms and split, the window, comparisons, a method; checks it, then `abk run --steps validate`. |
| "How long do we need to run it?" | Follows `plan`: required sample, the smallest change it can catch, the run time. |
| "Can we trust this method on our data?" | Follows `validate`: runs `abk validate` and reads the false-positive and power matrix. |
| "Is the checkout test ready to call?" | Reads the readout: every pair's verdict, the leader, guardrails, the SRM gate. |
| "How did it do on iOS?" | Follows `explore-locally`: an exploratory breakdown on your machine, labelled as never the verdict. |
| "This error looks like an abkit bug" | Follows `feedback`: writes a redacted report and files it with your approval. |

Clients that show MCP prompts (Claude Code, VS Code) also list the workflows as
slash commands: `setup_project`, `new_metric`, `new_experiment`,
`plan_experiment_size`, `validate_method`, `explore_method`, `explore_locally`,
`feedback`.

### Starting with no project yet

The server also starts outside a project. Then it serves the guides and the
config check, and every project tool answers how to create one. So you can add
`abk mcp` without `--project` and ask the agent to set abkit up: it runs
`abk init` for you. Then restart the server with `--project` pointing at the new
folder (or re-run `abk mcp --print-config` inside it) so the agent sees the
project.

## Optional: a pointer in `AGENTS.md`

Agents load the server's instructions on their own. If your repository keeps an
`AGENTS.md` (or `CLAUDE.md`) for the team, three lines keep a new teammate's agent
on track:

```markdown
## abkit
A/B experiments live in `experiments/` (abkit). Use the `abkit` MCP server:
call `list_guides` before changing configs, and check YAML with `get_config_check`.
```

Don't paste guide text into that file. A copy goes stale with the next upgrade.

## Moving off `abk init-claude`

`abk init-claude` copied the same guides into your repository as Claude Code
files. The copy went stale after every upgrade, and only Claude Code read it, so
it was removed (running it now prints a pointer here and exits `2`). The files it
wrote stay where they are. Once `abk mcp` is connected, these are safe to delete:

- `.claude/rules/ab-analysis-kit/`;
- the `.claude/skills/abk-*` folders (`abk-setup-project`, `abk-new-metric`,
  `abk-new-experiment`, `abk-plan`, `abk-validate`, `abk-explore`,
  `abk-explore-locally`, `abk-feedback`);
- the block between the `<!-- BEGIN ab-analysis-kit … -->` and
  `<!-- END ab-analysis-kit -->` markers in `CLAUDE.md` (the rest of the file is
  yours).

## Troubleshooting

- **The agent says `abk` is not found.** The client starts the server with its
  own `PATH`, which often lacks your virtualenv. Use the absolute path
  `abk mcp --print-config` prints.
- **"No abkit project is open on this server."** The server didn't find
  `abkit_project.yml`. Pass `--project` (most clients start the server in a
  folder you don't control).
- **The project tools say the database can't be reached.** The server reads the
  warehouse through the same `profiles.yml` profile as `abk run`. The guides keep
  working meanwhile, so the agent can help fix the profile.
- **An experiment you just added is missing.** The server reads the project when
  it starts. Restart it.

## See also

- [Agents over MCP](../guides/mcp.md): every tool, the read-only guarantees and
  the options.
- [Hosting (abk serve)](../guides/serve.md): the same tools over HTTP for a team,
  behind a company MCP gateway.
- [Quickstart](quickstart.md): the same setup by hand.
