"""Implementation of ``abk export`` — one cutoff's per-unit file (m17 APP-7a).

Read-only and lock-free (``abk verify-incremental``'s posture): the engine is
``abkit/compute/unit_export.py``; this module resolves the project, the one
experiment and comparison, opens a connection and prints what was written.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import click

from abkit.cli._output import echo_tree
from abkit.cli.commands._context import load_project_context
from abkit.config import select_experiments


def _parse_at(at: str | None) -> datetime | None:
    if at is None:
        return None
    text = at.strip()
    try:
        date.fromisoformat(text)
        is_date = True
    except ValueError:
        is_date = False
    if is_date:
        # A bare date is LOCAL midnight everywhere in the config (m10 D6), and a
        # cutoff here is a UTC instant — reading it either way would be a guess.
        raise click.BadParameter(
            f"{at!r} is a date; give the cutoff's full UTC instant " "(e.g. '2024-07-03 00:00:00')",
            param_hint="--at",
        )
    try:
        value = datetime.fromisoformat(text)
    except ValueError as exc:
        raise click.BadParameter(
            f"{at!r} is not an ISO timestamp (e.g. '2024-07-03 00:00:00')", param_hint="--at"
        ) from exc
    if value.tzinfo is not None:
        raise click.BadParameter(
            "give the cutoff as a naive UTC instant — the form `abk run` and "
            "_ab_results.end_ts use",
            param_hint="--at",
        )
    return value


def run_export(
    select: str,
    metric: str,
    at: str | None,
    out: str,
    profile: str | None,
) -> None:
    from abkit.compute.unit_export import export_cutoff  # noqa: PLC0415
    from abkit.database.internal_tables import InternalTablesManager  # noqa: PLC0415
    from abkit.local import LocalError  # noqa: PLC0415
    from abkit.local.settings import select_comparison  # noqa: PLC0415

    at_ts = _parse_at(at)
    out_path = Path(out)
    if out_path.suffix.lower() not in (".csv", ".parquet"):
        raise click.BadParameter("write a .csv or a .parquet file", param_hint="--out")
    if not out_path.absolute().parent.is_dir():
        raise click.BadParameter(f"{out_path.parent}: no such directory", param_hint="--out")

    context = load_project_context(require_profiles=True)
    selected, warnings = select_experiments(context.root, (select,))
    for warning in warnings:
        click.echo(click.style(f"  ⚠ {warning}", fg="yellow"))
    if len(selected) != 1:
        names = ", ".join(e.name for _, e in selected) or "nothing"
        raise click.ClickException(
            f"--select must match exactly one experiment; {select!r} matched {names}"
        )
    _, experiment = selected[0]
    metric_config = context.metrics_by_name.get(metric)
    if metric_config is None:
        raise click.BadParameter(f"no metric {metric!r} in this project", param_hint="--metric")
    try:
        comparison = select_comparison(experiment, metric)
    except LocalError as exc:
        raise click.BadParameter(str(exc), param_hint="--metric") from exc

    # Read-only connection (the m17 APP-3 rule): no CREATE DATABASE/SCHEMA IF NOT
    # EXISTS, which a read-only warehouse user is refused before IF NOT EXISTS
    # is even consulted.
    manager = context.profiles.create_manager(profile, ensure_locations=False)
    try:
        outcome = export_cutoff(
            manager,
            InternalTablesManager(manager),
            experiment,
            comparison,
            metric_config,
            context.project,
            out_path,
            project_root=context.root,
            at=at_ts,
        )
    except LocalError as exc:
        raise click.ClickException(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - a warehouse or load failure, named
        raise click.ClickException(
            f"export failed ({type(exc).__name__}): {exc} — no file was written"
        ) from exc
    finally:
        manager.close()

    certified = (
        "certified — the file reproduces the persisted row"
        if outcome.certified
        else click.style(f"not certified: {outcome.note}", fg="yellow")
    )
    echo_tree(
        f"{experiment.name}/{metric}",
        [
            f"cutoff: {outcome.end_ts:%Y-%m-%d %H:%M:%S} UTC",
            f"file: {outcome.path} ({outcome.rows} units)",
            f"sidecar: {outcome.sidecar}",
            certified,
        ],
    )


__all__ = ["run_export"]
