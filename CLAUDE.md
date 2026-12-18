# ab-analysis-kit — contributor & AI-assistant guide

**ab-analysis-kit** (CLI `abk`; Python import package `abkit`) is a Python library + CLI for **A/B experiment
analysis**: declarative YAML + SQL run through a `load → compute → readout`
pipeline. It is detectkit's sibling — same DNA (numpy-first, db-agnostic
[ClickHouse-first; PostgreSQL/MySQL], CLI-first, AI-native onboarding, self-contained
reports, a chart-first cockpit), with the `detect` stage replaced by a statistical
`compute` stage and the primary entity flipped from *metric* to *experiment*.

> **Using abkit, not hacking on it?** See the README, and connect your agent to
> `abk mcp`, which serves the abkit guides for the installed version to any MCP client.

## Working context lives in `.claude/rules/`

The as-built condensation for contributors/assistants (detectkit-style):

| If you're… | Read |
|---|---|
| Touching code — the system **as it exists** (layout, stats-core API, invariants; always loaded) | [.claude/rules/architecture.md](.claude/rules/architecture.md) |
| The per-area facts and gotchas (stats, pipeline, decisions, surfaces, serve, history) — load on demand via `paths:` | [.claude/rules/areas/](.claude/rules/areas/) — the routing table is in architecture.md |
| Setting up, testing, adding a method, changing a number, porting from detectkit, releasing | [.claude/rules/contributing.md](.claude/rules/contributing.md) |

Design contracts for what is being *built next* stay in [docs/specs/](docs/specs/)
(canonical for M2+ work — table below). Keep rules ↔ docs in sync per milestone.

## Status

- **Released (latest on PyPI): `0.14.14`** — M1–M15, M17 and M18 shipped (M15, new methods: `reference: student`, `mann-whitney`, the clustered-fraction warning — `0.14.0`; `0.14.1` adds the false-alarm check on the web's Checks tab, `0.14.2` the Results tab with every metric at once, `0.14.3` the web's own drop-downs/calendar/tooltips, the metric picker and the unit's words, `0.14.4` which way is good on each metric and only higher/lower without a declared direction, `0.14.5` the web installs as an app behind a sign-in gateway and the README says what abkit is for, `0.14.6` the plan reads history in the warehouse (sampled when too big) and replies link to the web, `0.14.7` honest words for safety metrics and `secondary_correction: none`, `0.14.8` the Plan page plans the whole experiment, `0.14.9` the downloaded report is the web's own page, `0.14.10` a read-only server names your role, `0.14.11` which launch an experiment is (`external_id`) and its owner in `_ab_experiments`, `0.14.12` the web speaks the experiment's cadence, not "day", `0.14.13` times and hours on a short or sub-day experiment, `0.14.14` an agent finds an experiment by its name and reads the web's labels), plus two interstitials: `0.12.0` (the redesigned `abk serve` web — tags, owners, metric history, the Plan page — and the agent guides over MCP, which replaced `abk init-claude`) and `0.13.0` (audiences for planning and the traffic forecast: whose numbers, how many people come, how many see the change; `0.13.1` adds a metric's `maturity_days` and the traffic check after launch) (M14, the multi-arm decision layer, is `0.9.0`; M18, the readout in the warehouse — `_ab_readouts`, `_ab_rollups`, `_ab_cohort_looks` and the readout's inputs in `_ab_experiments` — is `0.11.0`). M17 shipped in three cuts: `0.10.0` (read-only doors + the local exploratory path), `0.10.1` (hosted writes, `local` config proposals + checkout refresh, the web, the bounded render) and `0.10.2` (APP-6's `pr` half — `GitHubStore`, `--config-writes pr`, whose real-repository run waits for the bot account — and APP-9, the exit gate).
- **Next:** M16 (owned randomization) → `0.15.0`, opening with its own design session. The map is [ROADMAP.md](ROADMAP.md); the history of every milestone is in [.claude/rules/areas/history.md](.claude/rules/areas/history.md) and the `docs/specs/m*-implementation-plan.md` records.
- **Discipline:** one WP = one session = one PR; M7–M12 moved no statistical number, M13 moved no DEFAULT, any number change goes through full change control.

Design contracts stay in [docs/specs/](docs/specs/) (canonical). Read the relevant
spec before writing code:

| If you're working on… | Read |
|---|---|
| Module map, pipeline, the chosen architecture, key decisions | [docs/specs/architecture.md](docs/specs/architecture.md) |
| The statistical engine (the math to reproduce) | [docs/specs/statistics-baseline.md](docs/specs/statistics-baseline.md) + [../reference/legacy-method-catalogue.md](docs/reference/legacy-method-catalogue.md) |
| Deliberate deviations / new methods / the rederivation process | [docs/specs/statistics-changes.md](docs/specs/statistics-changes.md) |
| Cumulative windows, compute strategy, incremental v2 | [docs/specs/cumulative-intervals.md](docs/specs/cumulative-intervals.md) |
| YAML/SQL config, the assignment macro, `method_config_id`, validation | [docs/specs/declarative-config.md](docs/specs/declarative-config.md) |
| The results contract, decision logic, reporting, explore, BI | [docs/specs/data-contract-and-reporting.md](docs/specs/data-contract-and-reporting.md) |
| The A/A FPR matrix (`abk validate`) | [docs/specs/aa-false-positive-matrix.md](docs/specs/aa-false-positive-matrix.md) |
| CLI, explore cockpit, the agent guides, Prefect, docs | [docs/specs/cli-and-dx.md](docs/specs/cli-and-dx.md) |
| `abk dashboard` — the launcher discipline, the row shape, the job routes | [docs/specs/m11-implementation-plan.md](docs/specs/m11-implementation-plan.md) |
| **The hosted backend + MCP — M17** (✅ shipped as `0.10.0`–`0.10.2`, an implementation record now; `abkit/control/`, `abk serve`, stdio `abk mcp`, planning as an API, the local exploratory path, writes + config proposals, the web; APP-1…APP-9) | [docs/specs/m17-implementation-plan.md](docs/specs/m17-implementation-plan.md) |
| **The readout in the warehouse — M18** (✅ shipped as `0.11.0`, an implementation record now; `_ab_readouts`, `_ab_rollups`, `_ab_cohort_looks`, the `readout` step, the readout's inputs in `_ab_experiments`; RO-1…RO-4) | [docs/specs/m18-implementation-plan.md](docs/specs/m18-implementation-plan.md) |
| **The multi-arm decision layer** (✅ `control:`, ✅ the verdicts + the rollup, ✅ the report, ✅ the other surfaces, ✅ validate·plan·SRM, ✅ the exit gate — an implementation record now) | [docs/specs/m14-implementation-plan.md](docs/specs/m14-implementation-plan.md) |
| **What must be true before/after each milestone** | [docs/specs/quorum-review.md](docs/specs/quorum-review.md) (the must-fix gate) |

The master plan in Russian: [docs/ru/project-initiation-spec.md](docs/ru/project-initiation-spec.md).
Reference material (legacy dashboard JSON, results chart, method catalogue):
[docs/reference/](docs/reference/).

> The contributor condensation lives in `.claude/rules/` (see the routing
> table above); `docs/specs/` stays canonical for design contracts. The
> *user-facing* agent guides (`abkit/agent/`, served by `abk mcp`) + the docs
> site ship — keep all three (`docs/`, `.claude/rules/`, the agent guides)
> telling one story on every release, detectkit-style.

## Invariants (do not violate)

- **`abkit.stats` is pure** — numpy/scipy/statsmodels only; never config/DB/Jinja/click.
  (Sole intra-package dependency: the stdlib-only `abkit.utils.json_utils`
  canonical-hash path; enforced by `tests/stats/test_purity.py`.)
- **Never change a number silently** — every deviation from the baseline is an
  `ALGORITHM_VERSION` bump + a `statistics-changes.md` entry + A/A validation.
- **Methods are plugins** — a new estimator is one `BaseMethod` class + registry
  entry; the pipeline/DB/CLI never special-case a method name.
- **The DB manager stays generic** — `table_name`-keyed; `_ab_*` semantics live in
  `internal_tables/`, never in the base manager.
- **Greenfield storage** — we do **not** copy the legacy `marts.*` schema; the legacy
  dashboard is reference only.
- **Renderer stays framework-free** — baked payload + self-contained JS (so it can
  embed in a future app).
- **Keep the agent guides (`abkit/agent/`) in sync on release** with `docs/` and `__version__`.

## Quick reference (planned)

- **Tests:** `python3 -m pytest tests/ -n 4` (golden / stats / aa / e2e; parallel via pytest-xdist, ~3 min).
- **Lint/format/types:** `pre-commit run --all-files`.
- `__version__` in `abkit/__init__.py`; `CHANGELOG.md` authoritative for behavior.
- The math reproduces a captured baseline first (golden-tested vs the legacy
  *engine* at rel-1e-9), then improves it via the documented process.

Repo (planned): https://github.com/<org>/ab-analysis-kit · Docs: abkit.pipelab.dev
