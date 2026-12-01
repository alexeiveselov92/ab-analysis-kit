"""THE declaration table of abkit's MCP tools (m17 D4, APP-3).

One table, ``(name, description, read, role, doors, warehouse_cost)``, defines
every tool both doors serve:
- the stdio ``abk mcp`` here;
- the hosted ``abk serve`` (APP-4).

detectkit kept two hand-written tool sets, and its naming test missed the
proposal tools. Here a door registers what the table declares for it, and
``tests/mcp/test_declarations.py`` asserts the registered set EQUALS the
declared one.

**Naming is the gateway's read ceiling.**
- Every read tool's name starts with a read verb, ``^(list|get|query|plan)_``.
- Every read tool carries ``readOnlyHint``.
- No write tool may start with a read verb.

So a gateway's regex tool selector is a reliable read-only ceiling. ``plan``
replaces detectkit's ``replay``: planning writes nothing, and its warehouse cost
is bounded by the door's ``PlanLimits``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

Role = Literal["reader", "analyst", "operator", "admin"]
Door = Literal["stdio", "hosted"]

#: A read tool's name starts with one of these verbs, and nothing else may.
READ_VERB_RE = re.compile(r"^(list|get|query|plan)_")

_PROJECT = (
    " `project` names the abkit project (see `list_projects`); it may be omitted "
    "when the server serves only one."
)


@dataclass(frozen=True)
class ToolDecl:
    """One tool: what it is called, what it says, who may call it, where."""

    name: str
    description: str
    read: bool
    role: Role
    doors: frozenset[Door]
    #: Reads the warehouse beyond the persisted rows (a population render, a
    #: cohort snapshot). The hosted door rate-limits these per identity (D4).
    warehouse_cost: bool = False


BOTH: frozenset[Door] = frozenset({"stdio", "hosted"})
#: The local tools read the CALLER's files and compute on the caller's machine
#: (D7) — the hosted server never computes a breakdown.
STDIO: frozenset[Door] = frozenset({"stdio"})

_EXPLORATORY = (
    " Every result is EXPLORATORY: `decision_valid` is false, it is uncorrected for "
    "multiplicity, and it must never be presented as the experiment's verdict "
    "(that is get_readout's)."
)
_FILES = " `path` is relative to the server's files root (or absolute inside it)."

TOOLS: tuple[ToolDecl, ...] = (
    ToolDecl(
        "list_projects",
        "List the abkit projects this server serves: name, experiment and metric "
        "counts, and whether a database profile is configured. Call this first; pass "
        "a project's `name` as `project` to every other tool.",
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "list_experiments",
        "One row per experiment: status, headline verdict (WIN/LOSE/FLAT/"
        "INCONCLUSIVE, or null if never computed), the headline metric's effect + "
        "CI + p-value at its effective alpha, elapsed days, the SRM gate, and "
        "whether a run holds the lock. The verdict is the readout's over the FULL "
        "cumulative series." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_experiment",
        "An experiment's declaration: arms and split, the control, the declared "
        "contrast pairs, the window (UTC instants, [start, horizon)), cadence, "
        "alpha and correction, and every comparison with its role, method and "
        "effective alpha." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_readout",
        "The decision layer for one experiment: a verdict for every declared arm "
        "pair (role `vs_control` is a ship decision; `treatment_pair` is evidence "
        "between two treatments, never one), the per-metric rollup naming the "
        "leader, guardrail regressions and the SRM gate. `readout` is null when "
        "nothing was computed yet." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "query_series",
        "One comparison's persisted looks for one declared arm pair (default: the "
        "control vs the first treatment), oldest first. Each look is CUMULATIVE "
        "from the start — the last one is the current estimate. At most `limit` "
        "(≤500) of the most recent looks; `truncated` says when older ones were "
        "left out." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_calibration",
        "Whether each comparison's method is calibrated by an A/A run (`abk "
        "validate`) at its effective alpha: the measured false-positive rate "
        "against its budget. `uncalibrated` means no matching A/A run exists." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "list_metrics",
        "The project's metric library: name, type (sample / fraction / ratio), "
        "columns, description, and the method a metric of that type is planned "
        "with." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_metric",
        "One metric's definition. Its SQL is included only when the server exposes "
        "SQL." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "plan_experiment",
        "Pre-launch sizing of an EXISTING experiment, as data: per comparison the "
        "required units per control arm and across all arms, the achievable MDE, "
        "days to the required N at the arrival rate, and `fits_horizon`. Baselines "
        "come from persisted rows, `baselines` overrides "
        "({metric: {mean, std, n} | {prop, n}}), or `from_history` (e.g. '14d'). "
        "Nothing is written." + _PROJECT,
        True,
        "reader",
        BOTH,
        warehouse_cost=True,
    ),
    ToolDecl(
        "plan_draft",
        "Plan an experiment that does NOT exist yet, from a draft: variants (+ "
        "split, control), timezone, start_ts, duration_days, comparisons ([{metric, "
        "is_main_metric, method?}] — a missing method comes from the project's "
        "method_defaults), and EITHER traffic_per_day OR from_history: true. "
        "Returns the plan and the experiment YAML with the assignment query left "
        "as a placeholder to fill in. Nothing is written." + _PROJECT,
        True,
        "reader",
        BOTH,
        warehouse_cost=True,
    ),
    ToolDecl(
        "get_method_settings",
        "The team's resolved method for one comparison (experiment `name` + `metric`): "
        "method, params, method_config_id, the effective alpha, the arm pairs in "
        "their orientation and min_units_per_arm — the settings a local computation "
        "must use. Signed when the server holds a key; `signature` is null otherwise." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_settings_check",
        "Whether a settings dict + signature are this server's, unaltered. "
        "`verified` is null when the server holds no key. A valid signature proves "
        "the settings, never that a number was computed with them." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_unit_query",
        "The SQL that yields one cutoff's per-unit data for local exploration, "
        "never the rows: `metric_sql` (and `preperiod_sql` for a CUPED pre-period, "
        "joined by `join_rule`), plus a `sidecar` to save next to the result as "
        "`<file>.abk.json`. Run the SQL with your own warehouse access, then call "
        "query_file_comparison. `name` is the experiment; `at` a cutoff's UTC instant "
        "(default: the latest computed). Refused unless the server exposes SQL." + _PROJECT,
        True,
        "reader",
        BOTH,
        warehouse_cost=True,
    ),
    ToolDecl(
        "get_file_info",
        "Describe a per-unit file (from `abk export` or get_unit_query's SQL): "
        "columns, row count, rows per arm, empty cells, and its sidecar." + _FILES,
        True,
        "reader",
        STDIO,
    ),
    ToolDecl(
        "query_file_comparison",
        "Compare every declared arm pair in a per-unit file with the TEAM'S method "
        "(the pipeline's own code), on this machine. `settings` default to the "
        "file's sidecar (or pass get_method_settings' dict and `signature`); "
        "`columns` maps canonical names (unit, variant, value, …) to the file's; "
        "`covariate_file` is get_unit_query's pre-period result; `sidecar` names "
        "another file's sidecar (e.g. the export's, for a copy with a column joined "
        "on). `reproduces_row` "
        "is true/false only for an unchanged `abk export` file." + _EXPLORATORY + _FILES,
        True,
        "reader",
        STDIO,
    ),
    ToolDecl(
        "query_file_segments",
        "query_file_comparison once per distinct value of `column` (a column of the "
        "file — join your own attribute onto it by unit first, and pass the "
        "original's `sidecar`). More than "
        "`max_segments` (default 20) values is refused, never truncated." + _EXPLORATORY + _FILES,
        True,
        "reader",
        STDIO,
    ),
    ToolDecl(
        "plan_metric_candidates",
        "Rank candidate PRIMARY metrics by the smallest relative effect the "
        "draft's duration could detect on each (read from the metric history over "
        "that window). CUPED is ranked as a plain t-test; ratio and resampling "
        "methods are listed as not rankable. Guardrails are chosen for harm, not "
        "sensitivity — do not rank them here." + _PROJECT,
        True,
        "reader",
        BOTH,
        warehouse_cost=True,
    ),
)

BY_NAME: dict[str, ToolDecl] = {tool.name: tool for tool in TOOLS}


def for_door(door: Door) -> tuple[ToolDecl, ...]:
    """The tools *door* serves, in table order."""
    return tuple(tool for tool in TOOLS if door in tool.doors)


def naming_violations(tools: tuple[ToolDecl, ...]) -> list[str]:
    """Every breach of the read-verb rule in *tools* (empty means none).

    A pure function over declarations so a hostile table can prove the rule
    bites (``tests/mcp/test_declarations.py``).
    """
    problems: list[str] = []
    seen: set[str] = set()
    for tool in tools:
        if tool.name in seen:
            problems.append(f"{tool.name}: declared twice")
        seen.add(tool.name)
        starts_with_read_verb = READ_VERB_RE.match(tool.name) is not None
        if tool.read and not starts_with_read_verb:
            problems.append(f"{tool.name}: a read tool must start with list_/get_/query_/plan_")
        if not tool.read and starts_with_read_verb:
            problems.append(f"{tool.name}: a write tool must not start with a read verb")
        if not tool.read and tool.role == "reader":
            problems.append(f"{tool.name}: a write tool needs a role above reader")
        if not tool.doors:
            problems.append(f"{tool.name}: served by no door")
    return problems
