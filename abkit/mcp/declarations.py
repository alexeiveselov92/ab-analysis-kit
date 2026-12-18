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

_NO_PROJECT = " Needs no project or warehouse."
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
    #: Registered only when the server runs with ``--enable-writes`` (APP-5):
    #: every write, and the job reads that only make sense beside them.
    writes: bool = False
    #: Removes data or force-releases a lock — the MCP ``destructiveHint``.
    destructive: bool = False
    #: Registered only when the server also runs with ``--config-writes``
    #: (APP-6): the experiment-YAML proposals and their reads.
    proposals: bool = False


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
#: The writes run on the hosted door only: a write needs a person (an identity)
#: and a role, and the stdio door has neither (D5).
HOSTED: frozenset[Door] = frozenset({"hosted"})
_JOB = (
    " Starts a real `abk` process and returns its `job_id` at once; poll get_job. "
    "Needs an identity and the {role} role; audited." + _PROJECT
)

TOOLS: tuple[ToolDecl, ...] = (
    ToolDecl(
        "list_projects",
        "List the abkit projects this server serves: name, experiment and metric "
        "counts, and whether a database profile is configured. A project is the "
        "folder holding many experiments; people name EXPERIMENTS (and metrics), "
        "almost never projects. Pass a project's `name` as `project` to every other "
        "tool, or leave it out when `default_project` is set.",
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "list_guides",
        "List the abkit guides for the installed version — start here before "
        "answering anything detailed. Reference guides (overview, cli, project, "
        "experiments, metrics, methods, plan, validate, explore) and step-by-step "
        "workflows (workflow/setup-project, workflow/new-metric, "
        "workflow/new-experiment, workflow/plan, workflow/validate, workflow/explore, "
        "workflow/explore-locally, workflow/feedback), each with a one-line summary, "
        "its size and its section headings." + _NO_PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_guide",
        "Read one abkit guide, or one section of it. `topic` is a name from "
        "list_guides (`methods`, `workflow/new-experiment`; a workflow may drop the "
        "`workflow/` prefix); `section` picks one heading (case and punctuation "
        "ignored, a unique prefix is enough), so a long guide can be read a part at a "
        "time. The text is the installed version's, so it matches the `abk` the user "
        "runs; read it instead of guessing a field, default or flag." + _NO_PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "query_guides",
        "Find the guide sections that mention something, best match first. `query` is "
        "a few words or a field name (`guardrail_correction`, `cuped covariate`); every "
        "word must appear in the section. Returns the topic, the heading and a snippet; "
        "read the section with get_guide(topic, section). `limit` default 8, at most "
        "30." + _NO_PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_config_check",
        "Check one experiment or metric YAML before writing it (`kind`: experiment, "
        "the default, or metric). Level 1: the file's own schema, so a wrong field or "
        "value fails here rather than at the next `abk run`. Returns `valid` with the "
        "name and what it declares, or `valid: false` with the reason. Writes nothing; "
        "the metrics an experiment references and its SQL are checked by "
        "`abk run --steps validate`, not here. YAML anchors are refused." + _NO_PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "list_experiments",
        "One row per experiment: status, headline verdict (WIN/LOSE/FLAT/"
        "INCONCLUSIVE, or null if never computed), the headline metric's effect + "
        "CI + p-value at its effective alpha, elapsed days, the SRM gate, which "
        "safety metrics got worse (`regressed_guardrails`), and `web`: what the web "
        "page shows for it — its group (`label`: Needs a fix, To decide, Running, "
        "Upcoming, Finished), the headline word and `why`. When a person quotes the "
        "web ('it says Needs a fix'), `web.why` is the reason. The verdict is the "
        "readout's over the FULL cumulative series." + _PROJECT,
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
        "leader, guardrail regressions and the SRM gate, plus `web` (the web page's "
        "group, word and why — see list_experiments). `name` is the experiment. "
        "`readout` is null when nothing was computed yet." + _PROJECT,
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
        "against its budget, the matched A/A cell, the other methods the latest check "
        "scored on that metric (`alternatives`, one `recommended`), and the family "
        "rate. `uncalibrated` means no matching A/A run exists." + _PROJECT,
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
        "get_traffic_check",
        "After launch: did the people the plan's forecast promised come? The "
        "enrolled cohort (every arm, look by look) against the experiment's saved "
        "`forecast:` times its share — 'by day 5, 14 000 came of the 20 000 "
        "forecast' — with what a shortfall means for the plan. `check` is null when "
        "the experiment saved no forecast." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_results_overview",
        "Every metric of one experiment at a glance: per comparison and per control "
        "pair, the latest cumulative look (values, users, effect, interval), the "
        "family decision at that look (`significant`), the verdict of a main metric "
        "or `regressed` for a safety one, how the level was corrected (scheme, raw "
        "and planned alpha, family size or divisor). Read this before `query_series`, "
        "which is one comparison's full history." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "query_metric_history",
        "One metric across every experiment that measures it: per experiment and "
        "per control pair, the latest cumulative look's effect and interval, and "
        "the verdict for a main comparison. Answers 'which experiments moved this "
        "metric, and by how much'. Compare effects only on the same `test_type` "
        "(relative = a fraction of the control)." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "list_audiences",
        "The project's audience library — who a change can reach (audiences/: one "
        "row per person with the time they entered): name, description, owner, tags "
        "and which experiments are planned on each. An audience is what makes a plan "
        "about the right people; without one a plan reads everyone the metric "
        "sees." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "get_audience",
        "One audience's definition. Its SQL is included only when the server exposes "
        "SQL." + _PROJECT,
        True,
        "reader",
        BOTH,
    ),
    ToolDecl(
        "query_audience_inflow",
        "How many people entered an audience, day by day, over the `days` (default "
        "28) before today in `timezone`: distinct people, new per day (each person "
        "counted once, on their first day — so day 1 is the stock of regulars) and "
        "the steady daily inflow. One aggregate query; nothing is written." + _PROJECT,
        True,
        "reader",
        BOTH,
        warehouse_cost=True,
    ),
    ToolDecl(
        "plan_experiment",
        "Pre-launch sizing of an EXISTING experiment, as data: per comparison the "
        "required units per control arm and across all arms, the achievable MDE, "
        "days to the required N at the arrival rate, and `fits_horizon`. Baselines "
        "come from persisted rows, `baselines` overrides "
        "({metric: {mean, std, n} | {prop, n}}), or `from_history` (e.g. '14d'); "
        "with `from_history`, `audience` reads it for that audience (default: the "
        "experiment's own) and `history_until` (YYYY-MM-DD) ends the window on another "
        "day than the start — e.g. a past campaign. `forecast` states the traffic when "
        "history is not the answer: {per_day} or {total, days} (+ an optional note); "
        "a total answers `people_needed`/`people_short` — enough people or how many "
        "more. `traffic_share` (0-1] is the part of the traffic the change reaches. "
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
        "method_defaults), and traffic_per_day, a forecast or from_history: true. Give "
        "`audience` (from list_audiences) to plan on the people the change reaches: "
        "the baseline is theirs, measured from each one's entry, and the run time "
        "follows their measured daily inflow; `traffic_share` (0-1] is the part of "
        "the traffic the change reaches. Without an audience the plan reads everyone "
        "the metric sees — a rough upper bound. When history is not the answer (a "
        "campaign, a new market, a season) the draft takes `forecast`: {per_day} or "
        "{total, days} with an optional note — a total answers "
        "`people_needed`/`people_short`, and the forecast is saved in the YAML; "
        "`history_until` (YYYY-MM-DD) reads the numbers from the days before another "
        "day, e.g. a past campaign. "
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
    ToolDecl(
        "run_experiment",
        "`abk run` on one experiment (`name`), or on one of its comparisons (`metric`)."
        + _JOB.format(role="analyst"),
        False,
        "analyst",
        HOSTED,
        writes=True,
    ),
    ToolDecl(
        "run_validate",
        "`abk validate` — the A/A calibration matrix — on one experiment (`name`), or "
        "one comparison (`metric`)." + _JOB.format(role="analyst"),
        False,
        "analyst",
        HOSTED,
        writes=True,
    ),
    ToolDecl(
        "preview_unlock",
        "Step one of unlock: the experiment's run and validate locks as they stand, "
        "the jobs that would block it, and a `confirm_token` (valid 10 minutes, once, "
        "for you, this experiment and this action only). A blocking job whose replica "
        "is gone can be named in `abandon_jobs`: confirming then closes it as abandoned. "
        "Needs the operator role; audited." + _PROJECT,
        False,
        "operator",
        HOSTED,
        writes=True,
    ),
    ToolDecl(
        "unlock",
        "Step two: force-release the experiment's locks, with the `confirm_token` "
        "preview_unlock issued. Refused while any job of the project runs."
        + _JOB.format(role="operator"),
        False,
        "operator",
        HOSTED,
        writes=True,
        destructive=True,
    ),
    ToolDecl(
        "preview_clean",
        "Step one of clean: runs `abk clean` WITHOUT --execute as a job (its log lists "
        "exactly what clean would prune) and returns a `confirm_token` (valid 10 "
        "minutes, once). `abandon_jobs` as for preview_unlock. Needs the admin role; "
        "audited." + _PROJECT,
        False,
        "admin",
        HOSTED,
        writes=True,
    ),
    ToolDecl(
        "clean",
        "Step two: `abk clean --execute` on the experiment, with the `confirm_token` "
        "preview_clean issued. Refused while any job of the project runs."
        + _JOB.format(role="admin"),
        False,
        "admin",
        HOSTED,
        writes=True,
        destructive=True,
    ),
    ToolDecl(
        "refresh_project",
        "Bring the server's checkout of the project up to date with its upstream branch "
        "(git fetch + fast-forward only, never a merge commit) and reload its configs — "
        "the step between a merged config proposal and running it. Refused while a job "
        "runs on this server; a diverged checkout is reported, never reset. Needs the "
        "analyst role; audited." + _PROJECT,
        False,
        "analyst",
        HOSTED,
        writes=True,
    ),
    ToolDecl(
        "get_experiment_source",
        "An experiment's YAML as the server's config source holds it, and the `digest` "
        "a change must echo as `base_digest`. Needs the analyst role (the file can "
        "carry the assignment SQL)." + _PROJECT,
        True,
        "analyst",
        HOSTED,
        writes=True,
        proposals=True,
    ),
    ToolDecl(
        "list_proposals",
        "The project's open config proposals, newest first (≤ `limit`, default 20; "
        "pass `next_cursor` back as `cursor` for more). In local mode a change applies "
        "at once, so nothing is ever pending. Needs the analyst role." + _PROJECT,
        True,
        "analyst",
        HOSTED,
        writes=True,
        proposals=True,
    ),
    ToolDecl(
        "propose_experiment_change",
        "Replace an experiment's YAML with `yaml` (the WHOLE file). `base_digest` is "
        "the digest get_experiment_source returned: a file changed since is refused. "
        "Validated like `abk run --steps validate`, then applied (local mode: archived "
        "and written at once) or opened as a pull request. In local mode, refused while "
        "a job runs on the experiment. Needs the analyst role; audited." + _PROJECT,
        False,
        "analyst",
        HOSTED,
        writes=True,
        proposals=True,
    ),
    ToolDecl(
        "propose_experiment_create",
        "Add a new experiment from `yaml` (its file name comes from its `name:`; "
        "`folder` is an optional sub-folder of experiments/). A plan_draft's YAML "
        "carries a placeholder assignment: fill it with `assignment_query` (the SQL — "
        "one row per unit: unit_key, variant, exposure_ts) or `assignment_query_file` "
        "(an SQL file already in the project). Validated like `abk run --steps "
        "validate`. Needs the analyst role; audited." + _PROJECT,
        False,
        "analyst",
        HOSTED,
        writes=True,
        proposals=True,
    ),
    ToolDecl(
        "preview_delete_experiment",
        "Step one of deleting an experiment's YAML: what goes, what stays (its "
        "persisted rows), and a `confirm_token` (valid 10 minutes, once, for you and "
        "this experiment, and only while the file is unchanged). Needs the admin role; "
        "audited." + _PROJECT,
        False,
        "admin",
        HOSTED,
        writes=True,
        proposals=True,
    ),
    ToolDecl(
        "propose_experiment_delete",
        "Step two: delete the experiment's YAML with the `confirm_token` "
        "preview_delete_experiment issued (local mode: archived, then removed at "
        "once; refused while a job runs on the experiment). Needs the admin role; "
        "audited." + _PROJECT,
        False,
        "admin",
        HOSTED,
        writes=True,
        destructive=True,
        proposals=True,
    ),
    ToolDecl(
        "get_job",
        "One job's record, from any replica: kind, who ran it, status, `outcome` (the "
        "CLI's own per-experiment status — `locked` means it computed nothing), exit "
        "code and the tail of its log (shown to whoever ran it and to admins; withheld "
        "from others, since it can quote SQL). Needs the analyst role." + _PROJECT,
        True,
        "analyst",
        HOSTED,
        writes=True,
    ),
    ToolDecl(
        "list_jobs",
        "The project's most recent jobs (≤ `limit`, default 20), newest first, "
        "without logs. Needs the analyst role." + _PROJECT,
        True,
        "analyst",
        HOSTED,
        writes=True,
    ),
)

BY_NAME: dict[str, ToolDecl] = {tool.name: tool for tool in TOOLS}


def for_door(door: Door, *, writes: bool = False, proposals: bool = False) -> tuple[ToolDecl, ...]:
    """The tools *door* serves, in table order.

    The write set only with *writes*; the proposal tools only with *writes* AND
    *proposals* (``--config-writes`` needs ``--enable-writes``).
    """
    return tuple(
        tool
        for tool in TOOLS
        if door in tool.doors
        and (writes or not tool.writes)
        and ((writes and proposals) or not tool.proposals)
    )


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
        if tool.proposals and not tool.writes:
            problems.append(f"{tool.name}: a proposal tool is part of the write set")
    return problems
