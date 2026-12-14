"""The audience plan's warehouse reads: aggregates, never per-unit rows.

A plan needs three numbers per metric — how many people, the level, the spread
(plus, for CUPED, one correlation) — and one curve per audience — how many
people a test that started on day 1 would have after each day. Pulling every
unit into Python to compute them is what the population read does today, and
it does not scale to an audience of millions. Here the warehouse returns ONE
row for each question:

* :func:`moments_sql` wraps the metric's own rendered SQL (the packaged macro
  joined to the audience) in ``COUNT``/``AVG``/``VAR_POP``, and, for a CUPED
  comparison, ``LEFT JOIN``\\ s the pre-period render the way a run joins its
  covariate (an absent unit is 0).
* :func:`inflow_sql` counts, for every day boundary, the units whose FIRST entry
  falls before it. The boundaries are timestamp LITERALS compared with ``<``,
  exactly as the macro compares ``event_time`` with ``ab_end_ts`` — so no
  dialect's date arithmetic or session timezone is involved.

Every query reads the same SQL a run would execute; only the projection on top
is new. The one dialect difference is the population-variance spelling.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from abkit.loaders.query_template import as_derived_table

#: ``VAR_POP`` per dialect (ClickHouse function names are case-sensitive).
_VAR_POP = {"clickhouse": "varPop", "postgres": "VAR_POP", "mysql": "VAR_POP"}


class AudienceReadError(ValueError):
    """An audience read that cannot be planned on (empty, malformed, duplicated)."""


def _var_pop(dialect: str) -> str:
    return _VAR_POP.get(dialect, "VAR_POP")


def _num(value: Any) -> float | None:
    """A warehouse number as a float (PostgreSQL ``AVG`` returns ``Decimal``)."""
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def check_macro_join(rendered_metric_sql: str, metric_name: str) -> None:
    """The metric must join the cohort through the packaged macro (the load-time lint)."""
    if "_abk_exposures" not in rendered_metric_sql:
        raise AudienceReadError(
            f"metric '{metric_name}': rendered SQL does not join the cohort — use the "
            "packaged macro ({% import 'abkit_assignment.jinja' as ab %} ... "
            "{{ ab.exposed_units() }}), or the audience cannot be applied to it"
        )


@dataclass(frozen=True)
class AudienceMoments:
    """One metric over one audience, as the warehouse aggregated it."""

    units: int
    #: ``sample``: the values' count/mean/population variance.
    n: float
    mean: float | None
    var_pop: float | None
    #: ``fraction``: successes and trials.
    successes: float | None = None
    trials: float | None = None
    #: The value ↔ covariate correlation, when a covariate was read.
    corr: float | None = None


def moments_sql(
    *,
    rendered_metric_sql: str,
    unit_col: str,
    kind: str,
    columns: dict[str, str],
    dialect: str,
    covariate_sql: str | None = None,
) -> str:
    """One aggregate row over the metric's rendered SQL (``kind``: sample | fraction).

    ``columns`` is the metric's role map. ``covariate_sql`` is the pre-period
    render for a lookback covariate; an explicit ``covariate`` column is read
    from the metric row itself.
    """
    var_pop = _var_pop(dialect)
    m = "_abk_m"
    head = f"COUNT(*) AS n_rows, COUNT(DISTINCT {m}.{unit_col}) AS n_units"
    if kind == "fraction":
        body = (
            f"{head}, SUM({m}.{columns['count']}) AS successes, "
            f"SUM({m}.{columns['nobs']}) AS trials"
        )
        return f"SELECT {body}\nFROM {as_derived_table(rendered_metric_sql, m)}"
    value = f"{m}.{columns['value']}"
    body = f"{head}, COUNT({value}) AS n, AVG({value}) AS mean, {var_pop}({value}) AS var_pop"
    source = as_derived_table(rendered_metric_sql, m)
    covariate = None
    if covariate_sql is not None:
        k = "_abk_k"
        covariate = f"COALESCE({k}.{columns['value']}, 0)"
        source = (
            f"{source}\nLEFT JOIN {as_derived_table(covariate_sql, k)} "
            f"ON {m}.{unit_col} = {k}.{unit_col}"
        )
    elif "covariate" in columns:
        covariate = f"{m}.{columns['covariate']}"
    if covariate is not None:
        body += (
            f", AVG({covariate}) AS cov_mean, {var_pop}({covariate}) AS cov_var, "
            f"AVG({value} * {covariate}) AS cross_mean"
        )
    return f"SELECT {body}\nFROM {source}"


def read_moments(
    manager: Any, sql: str, *, kind: str, metric_name: str, empty: str | None = None
) -> AudienceMoments:
    """Run :func:`moments_sql` and refuse what cannot be planned on."""
    rows = manager.execute_query(sql)
    if not rows:
        raise AudienceReadError(f"metric '{metric_name}': the audience read returned nothing")
    row = rows[0]
    n_rows = int(_num(row.get("n_rows")) or 0)
    units = int(_num(row.get("n_units")) or 0)
    if n_rows == 0 and empty is not None:
        raise AudienceReadError(empty)
    if n_rows == 0:
        raise AudienceReadError(
            f"metric '{metric_name}': no one in the audience has data for this metric in "
            "the window"
        )
    if n_rows > units:
        raise AudienceReadError(
            f"metric '{metric_name}': {n_rows - units} duplicate unit rows — the contract "
            "is ONE ROW PER UNIT (did the metric SQL forget its GROUP BY?)"
        )
    if kind == "fraction":
        return AudienceMoments(
            units=units,
            n=float(units),
            mean=None,
            var_pop=None,
            successes=_num(row.get("successes")),
            trials=_num(row.get("trials")),
        )
    n = _num(row.get("n")) or 0.0
    mean = _num(row.get("mean"))
    var_pop = _num(row.get("var_pop"))
    corr = None
    cov_var = _num(row.get("cov_var"))
    cov_mean = _num(row.get("cov_mean"))
    cross = _num(row.get("cross_mean"))
    if (
        cov_var is not None
        and cov_mean is not None
        and cross is not None
        and mean is not None
        and var_pop is not None
        and cov_var > 0
        and var_pop > 0
    ):
        corr = (cross - mean * cov_mean) / math.sqrt(var_pop * cov_var)
        corr = max(-1.0, min(1.0, corr))
    return AudienceMoments(units=units, n=n, mean=mean, var_pop=var_pop, corr=corr)


#: The built-ins an audience's SQL may use. It IS the cohort, so nothing that
#: names an experiment (its id, variants, cohort source) exists for it.
AUDIENCE_BUILTINS = (
    "data_database",
    "ab_start_ts",
    "ab_end_ts",
    "ab_start_date",
    "ab_end_date",
    "ab_dialect",
)


def render_audience(sql: str, manager: Any, start_ts: Any, end_ts: Any) -> str:
    """The audience's SQL over the naive-UTC window ``[start_ts, end_ts)``."""
    from abkit.compute.recompute_backend import dialect_of
    from abkit.loaders.query_template import _DATE_FORMAT, _TS_FORMAT, QueryTemplate, RenderWindow

    # The metric built-ins' own spellings: ``ab_end_date`` is the last day the
    # half-open window touches (an inclusive date bound), as in a metric.
    window = RenderWindow(start_ts=start_ts, end_ts=end_ts)
    builtins = {
        "data_database": manager.data_location,
        "ab_start_ts": window.start_ts.strftime(_TS_FORMAT),
        "ab_end_ts": window.end_ts.strftime(_TS_FORMAT),
        "ab_start_date": window.start_date.strftime(_DATE_FORMAT),
        "ab_end_date": window.end_date.strftime(_DATE_FORMAT),
        "ab_dialect": dialect_of(manager),
    }
    return QueryTemplate().render(sql, builtins)


def inflow_sql(rendered_audience_sql: str, boundaries: list[str]) -> str:
    """Units whose FIRST entry falls before each boundary — one column per day.

    ``boundaries`` are naive-UTC timestamp literals (the ``ab_end_ts`` format),
    the end of day 1, day 2, … of the window. The first entry is the earliest
    ``entry_ts`` inside the audience's own window, which is what an experiment
    starting at the window's left edge would record as the exposure.
    """
    firsts = (
        "SELECT unit_id, MIN(entry_ts) AS _abk_first "
        f"FROM {as_derived_table(rendered_audience_sql, '_abk_aud')} GROUP BY unit_id"
    )
    columns = ", ".join(
        f"SUM(CASE WHEN _abk_first < '{edge}' THEN 1 ELSE 0 END) AS d{i}"
        for i, edge in enumerate(boundaries, start=1)
    )
    return (
        f"SELECT COUNT(*) AS n_units, {columns}\n" f"FROM {as_derived_table(firsts, '_abk_firsts')}"
    )


def read_inflow(manager: Any, sql: str, days: int) -> tuple[int, list[int]]:
    """``(distinct units, cumulative units after each day)`` from :func:`inflow_sql`."""
    rows = manager.execute_query(sql)
    if not rows:
        return 0, [0] * days
    row = rows[0]
    total = int(_num(row.get("n_units")) or 0)
    cumulative = [int(_num(row.get(f"d{i}")) or 0) for i in range(1, days + 1)]
    return total, cumulative
