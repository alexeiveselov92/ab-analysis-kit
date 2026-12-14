"""``abk`` — the ab-analysis-kit command-line interface.

dbt-like commands over declarative experiment/metric YAML (cli-and-dx.md §1).
Command bodies import lazily so ``abk --version`` stays instant and no DB
driver is required until a command actually needs one. Failures exit NON-ZERO
— the CLI is the Prefect unit of automation (a deliberate, recorded deviation
from the detectkit donor's swallow-and-return-0 behaviour).

Surface: ``init``, ``run``, ``unlock``, ``clean`` (M2) + ``explore`` (M3) +
``validate`` (M4) + ``plan`` (M5) + ``test-report`` (M6) +
``verify-incremental`` (M9) + ``dashboard`` (M11, aliased ``ui`` since UI-2) +
``mcp`` / ``serve`` / ``export`` (M17) + ``audience`` (0.13.0).
"""

from __future__ import annotations

from datetime import datetime

import click

from abkit import __version__

# `abk init-claude` was removed: agents read the abkit guides live from `abk mcp`.
# The name stays, hidden, so an old script gets this pointer and a usage-error
# exit instead of "No such command".
INIT_CLAUDE_REMOVED = (
    "abk init-claude was removed. Agents now read the abkit guides live from "
    "`abk mcp`, in any MCP client and always for the installed version:\n"
    "  claude mcp add abkit -- abk mcp      (Claude Code)\n"
    "  abk mcp --print-config               (the entry for any other client)\n"
    "Files it wrote earlier are yours and stay where they are. Once `abk mcp` is "
    "connected you can delete .claude/rules/ab-analysis-kit/, the .claude/skills/abk-* "
    "folders and the block between the BEGIN ab-analysis-kit / END ab-analysis-kit "
    "markers in CLAUDE.md.\n"
    "See https://abkit.pipelab.dev/getting-started/ai-agents/"
)


@click.group()
@click.version_option(__version__, prog_name="abk")
def cli() -> None:
    """ab-analysis-kit — declarative A/B experiment analysis.

    Examples:
        abk init my_ab_project
        abk run --select signup_test
        abk run --steps validate
        abk run --select tag:actual

    Docs: https://abkit.pipelab.dev
    """


@cli.command()
@click.argument("project_name")
@click.option(
    "--target-dir",
    "-d",
    default=".",
    help="Directory to create the project in (default: current directory)",
)
@click.option(
    "--db-type",
    type=click.Choice(["clickhouse", "postgres", "mysql"]),
    default="clickhouse",
    show_default=True,
    help="Database backend to scaffold the profiles and example SQL for.",
)
def init(project_name: str, target_dir: str, db_type: str) -> None:
    """Initialize a new abkit project (with a runnable example experiment).

    Creates abkit_project.yml, profiles.yml, experiments/, metrics/, sql/
    and a seed-dataset example so `abk run --select example_signup_test`
    produces real results on a fresh machine.
    """
    from abkit.cli.commands.init import run_init

    run_init(project_name, target_dir, db_type=db_type)


@cli.command(
    name="init-claude",
    hidden=True,
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.pass_context
def init_claude(ctx: click.Context) -> None:
    """Removed: connect your agent to ``abk mcp`` instead."""
    click.echo(INIT_CLAUDE_REMOVED, err=True)
    ctx.exit(2)


@cli.command()
@click.option(
    "--select",
    "-s",
    multiple=True,
    help="Experiment selector: name, path glob, tag:<tag>, or * (repeatable; default all)",
)
@click.option("--exclude", multiple=True, help="Selectors to exclude (same forms)")
@click.option("--metric", help="Run only this metric (default: every declared comparison)")
@click.option(
    "--steps",
    default="validate,plan,load,state,compute,readout",
    show_default=True,
    help="Comma-separated pipeline steps. 'validate' alone = config-lint, no DB.",
)
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
@click.option("--from", "from_ts", help="Full-refresh window start (with --full-refresh)")
@click.option("--to", "to_ts", help="Full-refresh window end, exclusive (with --full-refresh)")
@click.option(
    "--full-refresh",
    is_flag=True,
    help="Re-open already-computed cutoffs in [--from, --to) and recompute them",
)
@click.option(
    "--resync-cohort",
    is_flag=True,
    help=(
        "Copy mode only: full cohort resync (delete + reinsert) instead of the "
        "incremental append — recovers a persisted copy the watermark cannot "
        "heal (late-arriving/corrected assignment rows). No effect in the "
        "direct (no-copy) default."
    ),
)
@click.option("--force", is_flag=True, help="Take over a held lock (use with care)")
@click.option(
    "--workers",
    default=1,
    show_default=True,
    help="Worker threads across experiments (each gets its own DB connection)",
)
@click.option(
    "--report",
    "report_path",
    is_flag=False,
    flag_value="",
    default=None,
    help=(
        "After the run, emit a self-contained HTML readout per experiment "
        "(best-effort — never fails the run). Optional value: an output file "
        "or directory; defaults to reports/<experiment>.html."
    ),
)
@click.option(
    "--cost-report",
    is_flag=True,
    help=(
        "Print per-stage warehouse cost (wall-time, queries, rows returned, "
        "and rows scanned where the backend reports them) — the evidence for "
        "turning compute.incremental_reads on. Unrelated to --profile, which "
        "selects the DB connection."
    ),
)
@click.option(
    "--notify/--no-notify",
    default=False,
    help=(
        "After the run, push each completed experiment's readout to the "
        "profiles.yml notification_channels (best-effort — never fails the "
        "run). Route per experiment with a notify: block."
    ),
)
def run(
    select: tuple[str, ...],
    exclude: tuple[str, ...],
    metric: str | None,
    steps: str,
    profile: str | None,
    from_ts: str | None,
    to_ts: str | None,
    full_refresh: bool,
    resync_cohort: bool,
    force: bool,
    workers: int,
    report_path: str | None,
    cost_report: bool,
    notify: bool,
) -> None:
    """Run the pipeline: validate → plan → load → SRM → state → compute → persist."""
    from abkit.cli.commands.run import run_run

    run_run(
        select,
        exclude,
        steps,
        profile,
        from_ts,
        to_ts,
        full_refresh,
        force,
        workers,
        report_path,
        resync_cohort=resync_cohort,
        cost_report=cost_report,
        metric=metric,
        notify=notify,
    )


@cli.command()
@click.option(
    "--select",
    "-s",
    multiple=True,
    help="Experiment selector — must match exactly ONE experiment",
)
@click.option("--metric", help="Open the cockpit on this comparison (default: the main metric)")
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
@click.option(
    "--no-serve",
    is_flag=True,
    help="Write a static snapshot to reports/<experiment>__explore.html instead of serving",
)
@click.option("--no-open", is_flag=True, help="Do not launch a browser (the URL still prints)")
def explore(
    select: tuple[str, ...],
    metric: str | None,
    profile: str | None,
    no_serve: bool,
    no_open: bool,
) -> None:
    """Serve the interactive explore cockpit for one experiment.

    Reads the persisted results (run `abk run` first), lets you tune method
    knobs live against a localhost page, and — only on an explicit Apply —
    writes the tuned config back to the experiment YAML (the previous file is
    archived under experiments/.history/).
    """
    from abkit.cli.commands.explore import run_explore

    run_explore(select, metric, profile, no_serve, no_open)


@cli.command()
@click.option(
    "--select",
    "-s",
    multiple=True,
    help="Experiment selector — name, path glob, tag:<tag>, or * (repeatable; default all)",
)
@click.option("--exclude", multiple=True, help="Selector(s) to remove from --select")
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
@click.option(
    "--window",
    default="30d",
    show_default=True,
    help="Sparkline window per row: 24h, 7d, 30d, 90d or all (verdicts always use the full series)",
)
@click.option("--no-open", is_flag=True, help="Do not launch a browser (the URL still prints)")
def dashboard(
    select: tuple[str, ...],
    exclude: tuple[str, ...],
    profile: str | None,
    window: str,
    no_open: bool,
) -> None:
    """Serve the project-level dashboard for every selected experiment.

    One row per experiment — verdict, effect and a sparkline, each fetched on
    demand from the persisted results. The buttons spawn real `abk` commands
    (run / explore / unlock / clean) as subprocesses and stream their logs, so
    the dashboard itself never computes and never takes the pipeline lock. It
    does edit experiment YAML (validated, with a .history archive) from the
    page. Serves until Ctrl-C.

    Also available as `abk ui`.
    """
    from abkit.cli.commands.dashboard import run_dashboard

    run_dashboard(select, exclude, profile, window, no_open)


# UI-2: `abk ui` is the same command under the donor's name. dtk's
# project-level cockpit is `dtk ui` (`dtk tune` is the per-metric sibling abkit
# ships as `abk explore`), and abkit renamed both — `dashboard`/`explore` say
# WHICH surface you want where `ui` does not, so the canonical name stays and
# this is muscle memory for anyone running both tools. Registered by aliasing
# the SAME callback object rather than by re-decorating a wrapper, so the two
# names can never drift in options or help text; only `name` differs.
cli.add_command(dashboard, name="ui")


@cli.command()
@click.option(
    "--select",
    "-s",
    multiple=True,
    help="Experiment selector — name, path glob, tag:<tag>, or * (repeatable; default all)",
)
@click.option(
    "--method",
    "-m",
    multiple=True,
    help="Extra registered method(s) to score beyond the declared comparison (repeatable)",
)
@click.option("--metric", help="Validate only this metric (default: every declared comparison)")
@click.option(
    "--iterations",
    "-n",
    type=int,
    default=None,
    help=(
        "Placebo A/A splits per cell (default: tied to each cell's effective alpha, "
        "max(2000, ceil(200/alpha)) — e.g. 4000 at the 5% main tier)"
    ),
)
@click.option(
    "--family-sweep/--no-family-sweep",
    default=False,
    help=(
        "Also run the composed multi-metric FWER/FDR sweep (D9) — roughly doubles the "
        "cost; before 0.2.0 it always ran when --metric was omitted"
    ),
)
@click.option(
    "--inject-effect",
    type=float,
    default=None,
    help="Inject this relative effect (e.g. 0.05) to measure power / achieved MDE / coverage",
)
@click.option(
    "--scoring",
    type=click.Choice(["fpr", "power", "mde"]),
    default="fpr",
    show_default=True,
    help="Selection objective for the 'Recommended' row (all columns are always computed)",
)
@click.option(
    "--report",
    "report_path",
    is_flag=False,
    flag_value="",
    default=None,
    help=(
        "Emit a self-contained HTML matrix report (best-effort). Optional value: an "
        "output file or directory; defaults to reports/<experiment>__validate.html."
    ),
)
@click.option("--force", is_flag=True, help="Take over a held validate lock (use with care)")
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
@click.option(
    "--notify/--no-notify",
    default=False,
    help=(
        "Push a calibration_red notice to the profiles.yml notification_channels "
        "when a cell's measured FPR exceeds its budget (best-effort — never fails "
        "the validation). Route per experiment with a notify: block."
    ),
)
def validate(
    select: tuple[str, ...],
    method: tuple[str, ...],
    metric: str | None,
    iterations: int | None,
    family_sweep: bool,
    inject_effect: float | None,
    scoring: str,
    report_path: str | None,
    force: bool,
    profile: str | None,
    notify: bool,
) -> None:
    """Score each method's empirical false-positive rate on placebo A/A splits.

    Out-of-band from `abk run`: measures whether each method is actually calibrated
    on this data (FPR ≈ α?), the honest cumulative-peeking FPR, power, achieved MDE,
    and CI coverage — persisted to `_ab_aa_runs` so the explore calibration chip
    lights. `--report` writes the matrix as a self-contained HTML page.
    """
    from abkit.cli.commands.validate import run_validate

    run_validate(
        select,
        method,
        metric,
        iterations,
        inject_effect,
        scoring,
        report_path,
        force,
        profile,
        family_sweep=family_sweep,
        notify=notify,
    )


@cli.command()
@click.option(
    "--select",
    "-s",
    multiple=True,
    help="Experiment selector: name, path glob, tag:<tag>, or * (repeatable; default all)",
)
@click.option("--metric", help="Plan only this comparison (default: every declared comparison)")
@click.option(
    "--mde",
    type=float,
    default=None,
    help="Target minimum detectable effect (units of the comparison's effect; "
    "default: the comparison's min_effect)",
)
@click.option("--power", type=float, default=None, help="Target power (default: project default)")
@click.option(
    "--alpha",
    type=float,
    default=None,
    help="Experiment-level significance before correction (default: experiment/project alpha)",
)
@click.option(
    "--baseline",
    multiple=True,
    help="Baseline moments override for a metric with no persisted data: "
    "'<metric>:mean=..,std=..,n=..' (sample) or '<metric>:prop=..,n=..' (fraction); repeatable",
)
@click.option(
    "--from-history",
    default=None,
    help="Derive baseline moments for an experiment that has never run, by reading each "
    "metric over the N whole days before its start (e.g. 14d) — POPULATION-wide (the "
    "cohort does not exist yet). Loses to --baseline, wins over persisted rows",
)
@click.option(
    "--audience",
    default=None,
    help="With --from-history: read the history for an audience from audiences/ instead "
    "of everyone the metric sees — each person measured from their first entry, the "
    "traffic their day-by-day inflow (default: the experiment's own `audience:`; "
    "'all' forces the population)",
)
@click.option(
    "--traffic-share",
    type=float,
    default=None,
    help="The share (0, 1] of the traffic the change reaches: of an audience's measured "
    "inflow, of a forecast, or of --arrival-rate",
)
@click.option(
    "--history-until",
    type=click.DateTime(formats=["%Y-%m-%d"]),
    default=None,
    help="With --from-history: end the history window on this day instead of at the "
    "start (the numbers of a past campaign or season), YYYY-MM-DD",
)
@click.option(
    "--forecast-total",
    type=float,
    default=None,
    help="People expected in total when history is not the answer (a campaign, a new "
    "market); with --forecast-days. The plan says whether they are enough",
)
@click.option(
    "--forecast-days",
    type=int,
    default=None,
    help="Over how many days --forecast-total arrives",
)
@click.option(
    "--forecast-note",
    default=None,
    help="Why the forecast (a campaign, a market, a season) — printed beside the runtime",
)
@click.option(
    "--arrival-rate",
    type=float,
    default=None,
    help="Total units/day across all arms for runtime + ASN (default: derived read-only "
    "from the cohort source — the persisted copy or a live re-render of the assignment "
    "SQL; without either, runtime is skipped)",
)
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Print the plan as one JSON document on stdout instead of the tree "
    "(the shape the MCP plan tools return)",
)
def plan(
    select: tuple[str, ...],
    metric: str | None,
    mde: float | None,
    power: float | None,
    alpha: float | None,
    baseline: tuple[str, ...],
    from_history: str | None,
    audience: str | None,
    traffic_share: float | None,
    history_until: datetime | None,
    forecast_total: float | None,
    forecast_days: int | None,
    forecast_note: str | None,
    arrival_rate: float | None,
    profile: str | None,
    as_json: bool,
) -> None:
    """Pre-launch power / sizing planner (read-only — no lock, no writes).

    Reports required sample size, achievable MDE, and achieved power per comparison
    from the latest persisted baseline moments (or a `--baseline` override), plus the
    projected look count and cost shape. Given an arrival rate (derived from
    the cohort source or `--arrival-rate`) it adds days-to-required-N and, for a
    `sequential.enabled` design, the always-valid average sample number (ASN). Refuses
    what it cannot size honestly (ratio / bootstrap methods).
    """
    from abkit.cli.commands.plan import run_plan

    run_plan(
        select,
        metric,
        mde,
        power,
        alpha,
        baseline,
        from_history,
        arrival_rate,
        profile,
        as_json=as_json,
        audience=audience,
        traffic_share=traffic_share,
        history_until=None if history_until is None else history_until.date(),
        forecast_total=forecast_total,
        forecast_days=forecast_days,
        forecast_note=forecast_note,
    )


@cli.group()
def audience() -> None:
    """The audience library (audiences/): who a change reaches, for planning."""


@audience.command(name="list")
def audience_list() -> None:
    """List the audiences and any file that did not load (no warehouse)."""
    from abkit.cli.commands.audience import run_audience_list

    run_audience_list()


@audience.command(name="check")
@click.argument("name")
@click.option("--days", type=int, default=28, show_default=True, help="Days of history to read")
@click.option(
    "--timezone", default="UTC", show_default=True, help="Whose calendar days to count in"
)
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
def audience_check(name: str, days: int, timezone: str, profile: str | None) -> None:
    """Run an audience over recent history: people a day, and whether its SQL holds.

    Read-only: one aggregate query, no lock, no writes.
    """
    from abkit.cli.commands.audience import run_audience_check

    run_audience_check(name, days, timezone, profile)


@cli.command(name="verify-incremental")
@click.option(
    "--select",
    "-s",
    multiple=True,
    help="Experiment selector — name, path glob, tag:<tag>, or * (repeatable; default all)",
)
@click.option("--metric", help="Verify only this metric (default: every eligible comparison)")
@click.option(
    "--rel-tol",
    type=float,
    default=None,
    help="Relative tolerance for the per-field diff (default: 1e-9, the project's parity gate)",
)
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
def verify_incremental(
    select: tuple[str, ...], metric: str | None, rel_tol: float | None, profile: str | None
) -> None:
    """Reconcile the incremental read path against full recompute.

    The gate for `compute.incremental_reads`: for every already-computed cutoff
    of every eligible comparison it loads the data BOTH ways and diffs the
    numbers, so a state-accumulation drift that only shows up after many days
    cannot hide. Read-only — no lock, no writes — and deliberately NOT part of
    `abk run` (it costs more than the run it checks). Exits non-zero on any
    divergence. Cutoffs where the incremental read fell back to recompute are
    reported as UNVERIFIED, never as passing.
    """
    from abkit.cli.commands.verify_incremental import DEFAULT_REL_TOL, run_verify_incremental

    run_verify_incremental(select, metric, DEFAULT_REL_TOL if rel_tol is None else rel_tol, profile)


@cli.command(name="export")
@click.option("--select", "-s", "select", required=True, help="The experiment (name or YAML path)")
@click.option("--metric", required=True, help="The comparison's metric")
@click.option(
    "--at",
    "at",
    default=None,
    help=(
        "The cutoff to export, as its UTC end instant (e.g. '2024-07-03 00:00:00' — "
        "a full timestamp, not a bare date); default: the latest computed cutoff"
    ),
)
@click.option(
    "--out",
    required=True,
    type=click.Path(dir_okay=False, writable=True),
    help="The per-unit file to write (.csv, or .parquet with the [parquet] extra)",
)
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
def export(select: str, metric: str, at: str | None, out: str, profile: str | None) -> None:
    """Write one cutoff's per-unit data for local exploration.

    The file has one row per unit (arm, metric columns, the CUPED covariate
    already joined, the stratum) plus a `<file>.abk.json` sidecar with the
    comparison's settings and the cutoff. Read-only — no lock, no writes to the
    warehouse. When the persisted row still reproduces from the warehouse the
    sidecar certifies it, so `abkit.local.compare_file` can report
    `reproduces_row`.
    """
    from abkit.cli.commands.export import run_export

    run_export(select, metric, at, out, profile)


@cli.command(name="test-report")
@click.argument("experiment_name", metavar="EXPERIMENT")
@click.option(
    "--channel",
    multiple=True,
    help="Test only these configured channel(s) by name (repeatable; default all)",
)
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
def test_report(experiment_name: str, channel: tuple[str, ...], profile: str | None) -> None:
    """Send a mock readout through the configured notification channels.

    A connectivity / format check for the profiles.yml `notification_channels:`
    block: builds a synthetic WIN readout for EXPERIMENT (no lock, no warehouse
    read) and delivers it to each channel, printing a per-channel ✓/✗. Exits
    non-zero if any channel fails or is misconfigured.
    """
    from abkit.cli.commands.test_report import run_test_report

    run_test_report(experiment_name, channel, profile)


@cli.command()
@click.option(
    "--select",
    "-s",
    multiple=True,
    help="Experiment selector (name, glob, tag:<tag>, *; default all)",
)
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
def unlock(select: tuple[str, ...], profile: str | None) -> None:
    """Clear stale pipeline locks left by a run that died."""
    from abkit.cli.commands.unlock import run_unlock

    run_unlock(select, profile)


@cli.command()
@click.option(
    "--select",
    "-s",
    multiple=True,
    help="Experiment selector (name, glob, tag:<tag>, *; default all)",
)
@click.option(
    "--orphaned-experiments",
    is_flag=True,
    help="Purge experiments that have DB rows but no YAML in the project",
)
@click.option("--execute", is_flag=True, help="Apply the changes (default: dry run)")
@click.option("--yes", is_flag=True, help="Skip the per-experiment purge confirmation")
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
def clean(
    select: tuple[str, ...],
    orphaned_experiments: bool,
    execute: bool,
    yes: bool,
    profile: str | None,
) -> None:
    """Prune orphaned result series (method_config_id drift) and removed experiments."""
    from abkit.cli.commands.clean import run_clean

    run_clean(select, orphaned_experiments, execute, yes, profile)


@cli.command()
@click.option(
    "--project",
    "projects",
    multiple=True,
    type=click.Path(file_okay=False, exists=True),
    help="An abkit project root to serve (repeatable; default: the project the cwd is in)",
)
@click.option(
    "--select",
    "-s",
    multiple=True,
    help="Experiment selector, applied to every project (default all)",
)
@click.option("--exclude", multiple=True, help="Experiment selector to leave out (repeatable)")
@click.option("--profile", help="Profile name (default: profiles.yml default_profile)")
@click.option(
    "--expose-sql",
    is_flag=True,
    default=False,
    help=("Include metric SQL in get_metric and answer get_unit_query (off by default)"),
)
@click.option(
    "--files-root",
    type=click.Path(file_okay=False, exists=True),
    default=None,
    help=(
        "The directory the local file tools (get_file_info, query_file_comparison, "
        "query_file_segments) may read under (default: the served project's root; "
        "required with several projects; never / or the home directory)"
    ),
)
@click.option(
    "--print-config",
    is_flag=True,
    default=False,
    help="Print the mcpServers entry that starts this server (absolute paths) and exit",
)
def mcp(
    projects: tuple[str, ...],
    select: tuple[str, ...],
    exclude: tuple[str, ...],
    profile: str | None,
    expose_sql: bool,
    files_root: str | None,
    print_config: bool,
) -> None:
    """Serve abkit projects, and the abkit guides, to any agent over MCP (stdio, read-only).

    Register it with your agent as a stdio server running `abk mcp` (add
    `--project <path>` to serve a project other than the cwd's); `abk mcp
    --print-config` prints the entry. Outside a project it still starts: the
    guides work and the project tools say how to open one. It needs the serve
    extra: pip install 'ab-analysis-kit[serve]'.
    """
    from abkit.cli.commands.mcp import print_mcp_config, run_mcp

    if print_config:
        print_mcp_config(projects, select, exclude, profile, expose_sql, files_root)
        return
    run_mcp(projects, select, exclude, profile, expose_sql, files_root)


@cli.command()
@click.option(
    "--project",
    "projects",
    multiple=True,
    envvar="ABK_SERVE_PROJECTS",
    type=click.Path(file_okay=False),
    help="A project root to serve (repeatable; env ABK_SERVE_PROJECTS, space-separated)",
)
@click.option("--host", default="127.0.0.1", envvar="ABK_SERVE_HOST", show_default=True)
@click.option("--port", default=8000, type=int, envvar="ABK_SERVE_PORT", show_default=True)
@click.option("--profile", envvar="ABK_SERVE_PROFILE", help="Profile name for every project")
@click.option("--select", "-s", multiple=True, help="Experiment selector (default all)")
@click.option("--exclude", multiple=True, help="Experiment selector to leave out")
@click.option(
    "--mcp-identity-header",
    envvar="ABK_SERVE_MCP_IDENTITY_HEADER",
    help="Header the gateway puts the person's identity in, on /mcp",
)
@click.option(
    "--web-identity-header",
    envvar="ABK_SERVE_WEB_IDENTITY_HEADER",
    help="Header the web's proxy puts the person's identity in, on /api/v1",
)
@click.option(
    "--tool-timeout",
    default=60.0,
    type=float,
    envvar="ABK_SERVE_TOOL_TIMEOUT",
    show_default=True,
    help="Seconds before a call answers 'did not finish' (also each connection's statement timeout)",
)
@click.option(
    "--db-pool",
    default=4,
    type=int,
    envvar="ABK_SERVE_DB_POOL",
    show_default=True,
    help="Database connections per project",
)
@click.option(
    "--plan-budget",
    default=30,
    type=int,
    envvar="ABK_SERVE_PLAN_BUDGET",
    show_default=True,
    help="Planning calls per identity per minute (per replica)",
)
@click.option(
    "--anon-plan-budget",
    default=5,
    type=int,
    envvar="ABK_SERVE_ANON_PLAN_BUDGET",
    show_default=True,
    help="Planning calls per minute shared by anonymous callers",
)
@click.option(
    "--max-history-days",
    default=90,
    type=int,
    envvar="ABK_SERVE_MAX_HISTORY_DAYS",
    show_default=True,
    help="Longest planning history window (refused over, never shortened)",
)
@click.option(
    "--max-candidates",
    default=20,
    type=int,
    envvar="ABK_SERVE_MAX_CANDIDATES",
    show_default=True,
    help="Most metrics one candidate ranking may take",
)
@click.option(
    "--max-looks",
    default=1000,
    type=int,
    envvar="ABK_SERVE_MAX_LOOKS",
    show_default=True,
    help="Most planned looks one plan may enumerate",
)
@click.option(
    "--max-comparisons",
    default=20,
    type=int,
    envvar="ABK_SERVE_MAX_COMPARISONS",
    show_default=True,
    help="Most comparisons one plan may size",
)
@click.option(
    "--max-inflight",
    default=32,
    type=int,
    envvar="ABK_SERVE_MAX_INFLIGHT",
    show_default=True,
    help="Worker threads still running (timed-out ones included); over it a call is 'busy'",
)
@click.option(
    "--max-body",
    default=1_000_000,
    type=int,
    envvar="ABK_SERVE_MAX_BODY",
    show_default=True,
    help="Largest request body /mcp accepts, in bytes",
)
@click.option(
    "--enable-writes",
    is_flag=True,
    envvar="ABK_SERVE_ENABLE_WRITES",
    help=(
        "Serve the write tools (run, validate, unlock, clean, jobs) and create the "
        "platform tables; needs ABK_SERVE_CONFIRM_SECRET and --mcp-identity-header"
    ),
)
@click.option(
    "--config-writes",
    type=click.Choice(["local", "pr"]),
    default=None,
    envvar="ABK_SERVE_CONFIG_WRITES",
    help=(
        "Serve the experiment-YAML proposal tools; 'local' applies a change to the "
        "served checkout at once (single replica only), 'pr' opens a pull request on "
        "--git-repo (token: ABK_SERVE_GIT_TOKEN). Needs --enable-writes"
    ),
)
@click.option(
    "--git-repo",
    default=None,
    envvar="ABK_SERVE_GIT_REPO",
    help="For --config-writes pr: the GitHub repository (OWNER/NAME) the projects are cloned from",
)
@click.option(
    "--git-api-url",
    default="https://api.github.com",
    envvar="ABK_SERVE_GIT_API_URL",
    show_default=True,
    help="For --config-writes pr: the GitHub API root (GitHub Enterprise Server differs)",
)
@click.option(
    "--replicas",
    default=1,
    type=int,
    envvar="ABK_SERVE_REPLICAS",
    show_default=True,
    help="How many replicas serve these projects (refuses what is single-box only)",
)
@click.option(
    "--checkout-refresh",
    default=None,
    envvar="ABK_SERVE_CHECKOUT_REFRESH",
    help=(
        "Fast-forward every project's git checkout to its upstream this often "
        "(e.g. 60s, 5m) and reload its configs; default: only on refresh_project"
    ),
)
@click.option(
    "--public-url",
    default=None,
    envvar="ABK_SERVE_PUBLIC_URL",
    help=(
        "The address people open the web at (e.g. https://abkit.example.com). Replies "
        "then carry a `url` to each experiment's and metric's page"
    ),
)
@click.option(
    "--expose-sql",
    is_flag=True,
    envvar="ABK_SERVE_EXPOSE_SQL",
    help=(
        "Include metric SQL in get_metric and answer get_unit_query (off: a metric's "
        "query names tables and filters a reader may not have been meant to see)"
    ),
)
@click.option(
    "--insecure-no-auth",
    is_flag=True,
    help="Open every door without a token — loopback only, for a local trial",
)
def serve(
    projects: tuple[str, ...],
    host: str,
    port: int,
    profile: str | None,
    select: tuple[str, ...],
    exclude: tuple[str, ...],
    mcp_identity_header: str | None,
    web_identity_header: str | None,
    tool_timeout: float,
    db_pool: int,
    plan_budget: int,
    anon_plan_budget: int,
    max_history_days: int,
    max_candidates: int,
    max_looks: int,
    max_comparisons: int,
    max_inflight: int,
    max_body: int,
    enable_writes: bool,
    config_writes: str | None,
    git_repo: str | None,
    git_api_url: str,
    replicas: int,
    checkout_refresh: str | None,
    public_url: str | None,
    expose_sql: bool,
    insecure_no_auth: bool,
) -> None:
    """Serve projects behind a gateway: /mcp and /api/v1, read-only (m17).

    Each door needs its own bearer token from the environment:
    ABK_SERVE_MCP_TOKEN for /mcp, ABK_SERVE_WEB_TOKEN for /api/v1. The
    identity headers are trusted, so the service must be reachable ONLY through
    the gateway. Needs the serve extra: pip install 'ab-analysis-kit[serve]'.
    """
    from abkit.cli.commands.serve import run_serve_command

    run_serve_command(
        projects=projects,
        host=host,
        port=port,
        profile=profile,
        select=select,
        exclude=exclude,
        mcp_identity_header=mcp_identity_header,
        web_identity_header=web_identity_header,
        tool_timeout=tool_timeout,
        db_pool=db_pool,
        plan_budget=plan_budget,
        anon_plan_budget=anon_plan_budget,
        max_history_days=max_history_days,
        max_candidates=max_candidates,
        max_looks=max_looks,
        max_comparisons=max_comparisons,
        max_inflight=max_inflight,
        max_body=max_body,
        enable_writes=enable_writes,
        config_writes=config_writes,
        git_repo=git_repo,
        git_api_url=git_api_url,
        replicas=replicas,
        checkout_refresh=checkout_refresh,
        public_url=public_url,
        expose_sql=expose_sql,
        insecure_no_auth=insecure_no_auth,
    )


if __name__ == "__main__":
    cli()
