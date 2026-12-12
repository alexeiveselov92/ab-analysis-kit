"""``abk audience list`` / ``abk audience check`` — the audience library from a terminal.

``check`` is the author's loop: write ``audiences/<name>.yml``, run it over
recent history, read how many people a day enter it. Read-only, one aggregate
query (``planning.audience.audience_inflow``), the same read the MCP tool and
the web page make.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import click

from abkit.cli._output import echo_done, echo_tree
from abkit.cli.commands._context import load_project_context


def run_audience_list() -> None:
    context = load_project_context(require_profiles=False)
    audiences, problems = context.load_audiences()
    folder = context.project.paths.audiences
    if not audiences and not problems:
        echo_done(f"No audiences yet — add one under {folder}/ (see `abk audience --help`).")
        return
    for name in sorted(audiences):
        item = audiences[name]
        lines = [item.description or "(no description)"]
        if item.owner:
            lines.append(f"owner: {item.owner}")
        if item.tags:
            lines.append("tags: " + ", ".join(item.tags))
        echo_tree(name, lines)
    for problem in problems:
        click.echo(click.style(f"  ⚠ {problem}", fg="yellow"))
    echo_done(
        f"{len(audiences)} audience(s)" + (f", {len(problems)} not loaded" if problems else "")
    )


def run_audience_check(name: str, days: int, timezone: str, profile: str | None) -> None:
    from abkit.planning.audience import audience_inflow

    if not 1 <= days <= 366:
        raise click.BadParameter("must be between 1 and 366", param_hint="--days")
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise click.BadParameter(f"unknown timezone {timezone!r}", param_hint="--timezone") from exc
    context = load_project_context(require_profiles=True)
    audiences, problems = context.load_audiences()
    if name not in audiences:
        hint = next((p for p in problems if name in p), None)
        raise click.ClickException(
            hint or f"audience '{name}' is not in {context.project.paths.audiences}/"
        )
    today = datetime.now(zone).date()
    manager = context.profiles.create_manager(profile)
    try:
        reply = audience_inflow(
            audiences[name], context.root, manager, end_day=today, days=days, timezone=timezone
        )
    except Exception as exc:  # noqa: BLE001 — the author's SQL: say what failed
        raise click.ClickException(f"audience '{name}' failed: {exc}") from exc
    finally:
        manager.close()
    lines = [
        f"{reply['units']:,} people over the {days} days before {reply['end_day']} ({timezone})",
        f"about {reply['new_per_day']:,.0f} new a day (the last week's mean, day 1 excluded)",
    ]
    lines += [f"{d['day']}  +{d['new']:,}  ({d['cumulative']:,})" for d in reply["days"][-7:]]
    echo_tree(name, lines)
    if reply["units"] == 0:
        click.echo(
            click.style("  ⚠ nobody entered in this window — check the SQL's filters", fg="yellow")
        )
    echo_done("Audience checked.")
