---
paths:
  - "abkit/agent/**"
  - "abkit/mcp/knowledge.py"
  - "abkit/cli/commands/mcp.py"
  - "tests/agent/**"
  - "docs/getting-started/ai-agents.md"
---

# abkit architecture — agent guides

> The agent guides `abk mcp` serves to any MCP client, which replaced `abk init-claude`. Part of the contributor rules, split out of [architecture.md](../architecture.md) (the always-loaded core) and loaded only when a session touches a matching path. Same rule as the core: this file must never claim unbuilt code exists.

### The agent guides over MCP (`abk init-claude`'s replacement)

- **`abkit/agent/` is the third doc body**: `instructions.md` (the MCP server's
  instructions, via `server.instructions_for`), `guides/*.md` and
  `workflows/*.md`, each with a `summary:` frontmatter (a YAML block scalar — a
  colon in a one-line summary broke the parse). Cross-references are
  `{{guide:x}}` / `{{workflow:x}}` tokens, never a path; the texts name no
  vendor layout (`.claude/`, "skill", `init-claude`), and
  `tests/agent/test_agent_guides.py` holds the topic set, the references and
  that rule. A new workflow also needs its prompt in
  `mcp/knowledge.WORKFLOW_PROMPTS` (a test pins the two sets equal).
- **The tools are rows in THE table like every other** (`list_guides`,
  `get_guide`, `query_guides`, `get_config_check`; `BOTH` doors, reader). The
  search tool is `query_guides`, not detectkit's `search_guides`: the read-verb
  gate refused the donor name. Resources and prompts are added by
  `knowledge.register_knowledge` after the table's tools.
- **`get_config_check` is level 1 only and pure**, on purpose: level 2 reads
  the project (a `query_file` path, the metric library) and renders SQL, which
  on the hosted door is a remote caller choosing a file to read. Its text goes
  through the proposal door's checks (`proposals.MAX_SOURCE_BYTES`,
  `refuse_yaml_aliases` — public now): the hosted door serves it to anonymous
  readers, and a billion-laughs YAML costs gigabytes once validation expands it.
  A refusal of the TEXT is an answer (`valid: false`), a bad argument a tool
  error.
- **A project-less `abk mcp` is an empty registry**
  (`ProjectRegistry(..., allow_empty=True)`; the hosted server still refuses
  zero projects). `get()` raises `NotReadyError(NO_PROJECT)` and
  `list_projects` adds the same text as `note`. The file tools get
  `files_root=False` from `run_mcp` and refuse — the cwd default in
  `build_server` exists for tests, and a desktop client starts the server in
  `/` or the home directory.
- **`abk mcp --print-config` needs no extra** (it imports only
  `abkit.config`), so it works before `pip install '[serve]'` — the order a new
  user meets them in.
