"""Planning on an audience: the baseline and the inflow of the people a change reaches.

The population read (``_HistoryBaselines``) measures everyone a metric sees
before the start — a rough upper bound, and the wrong people's level and
spread. An audience (``abkit.config.audience_config``) says who the test is
about, so this read measures exactly them, over the same window (the planned
duration, in whole days, ending at local midnight of the start day):

* the audience is joined where a running experiment's cohort is joined
  (:func:`~abkit.loaders.exposure_source.build_audience_backend`), so each
  metric counts from each person's first entry, as the experiment will;
* the warehouse returns aggregates (:mod:`abkit.loaders.audience_source`), not
  a row per unit;
* the inflow is measured day by day (:class:`~abkit.planning.sizing.ArrivalCurve`),
  so people who come back do not inflate the traffic;
* a CUPED comparison gets its correlation from the pre-period before the
  window — the run's own covariate rule — instead of being sized on raw
  variance.

It is a drop-in for ``_HistoryBaselines``: the planner calls ``moments``,
reads ``units``/``failures``/``label``, and asks ``notes_for`` what to say.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from abkit.planning.sizing import FRACTION, ArrivalCurve, BaselineMoments


class AudienceBaselines:
    """Per-metric moments and the inflow curve for one audience over one window."""

    def __init__(
        self,
        experiment: Any,
        metrics_by_name: Mapping[str, Any],
        audience: Any,
        project_root: Path,
        manager: Any,
        grid: Any,
        interval: str,
        *,
        expose_errors: bool = True,
    ) -> None:
        self._experiment = experiment
        self._metrics_by_name = metrics_by_name
        self.audience = audience
        self._project_root = project_root
        self._manager = manager
        self._grid = grid
        self.interval = interval
        self._expose_errors = expose_errors
        self._cache: dict[tuple[str, Any], BaselineMoments | None] = {}
        self._backend: Any = None
        self._window: Any = None
        self._inflow: tuple[int, list[int]] | None = None
        self.failures: dict[str, str] = {}
        self.units: dict[str, int] = {}
        #: Where the window ENDS, when it is not the start ("Numbers from" another
        #: period, e.g. a past campaign); set by `plan.history_reader`.
        self.until: Any = None

    @property
    def period(self) -> str:
        """The window in words: before the start, or up to the chosen day."""
        if self.until is None:
            return f"the {self.interval} before the start"
        return f"the {self.interval} before {self.until.isoformat()}"

    @property
    def label(self) -> str:
        suffix = "" if self.until is None else f" to {self.until.isoformat()}"
        return f"audience {self.audience.name}, {self.interval}{suffix}"

    # ── the reads ──────────────────────────────────────────────────────────

    def _prepare(self) -> tuple[Any, Any]:
        """The window and the audience-joined backend, built once."""
        if self._backend is None:
            from abkit.compute.recompute_backend import RecomputeBackend
            from abkit.loaders.audience_source import render_audience
            from abkit.loaders.exposure_source import build_audience_backend

            plain = RecomputeBackend(self._manager, self._experiment)
            window = plain.preperiod_window(self.interval, self._grid)
            sql = self.audience.get_query_text(self._project_root)
            rendered = render_audience(sql, self._manager, window.start_ts, window.end_ts)
            self._rendered_audience = rendered
            self._backend = build_audience_backend(self._manager, self._experiment, rendered)
            self._window = window
        return self._backend, self._window

    def moments(self, comparison: Any, kind: str) -> BaselineMoments | None:
        """The audience's moments for one comparison, or ``None`` with a recorded reason."""
        lookback = comparison.method.covariate_lookback
        key = (comparison.metric, lookback)
        if key in self._cache:
            return self._cache[key]
        try:
            moments = self._load(comparison, kind, lookback)
        except Exception as exc:  # one metric's failure refuses that comparison only
            self.failures[comparison.metric] = (
                str(exc)
                if self._expose_errors
                else f"{type(exc).__name__} (details withheld by this server)"
            )
            moments = None
        self._cache[key] = moments
        return moments

    def _load(self, comparison: Any, kind: str, lookback: Any) -> BaselineMoments | None:
        from abkit.compute.recompute_backend import dialect_of
        from abkit.loaders.audience_source import (
            AudienceReadError,
            check_macro_join,
            moments_sql,
            read_moments,
        )
        from abkit.stats import SufficientStats, get_method_class

        metric = self._metrics_by_name.get(comparison.metric)
        if metric is None:
            raise ValueError(f"metric '{comparison.metric}' is not in the library")
        backend, window = self._prepare()
        metric_sql = metric.get_query_text(self._project_root)
        rendered = backend.render(metric_sql, window)
        check_macro_join(rendered, metric.name)
        covariate_sql = None
        wants_covariate = get_method_class(comparison.method.name).requires_covariate
        if (
            wants_covariate
            and kind != FRACTION
            and lookback is not None
            and metric.columns.covariate is None
        ):
            # The run's rule, moved to the window: the covariate is the metric over
            # the whole-day pre-period BEFORE the left edge, for the same people.
            pre = backend.preperiod_window(lookback, window)
            covariate_sql = backend.render_preperiod(metric_sql, pre)
        roles = metric.columns.role_map()
        if not wants_covariate:
            roles.pop("covariate", None)
        sql = moments_sql(
            rendered_metric_sql=rendered,
            unit_col=metric.unit_key or self._experiment.unit_key,
            kind="fraction" if kind == FRACTION else "sample",
            columns=roles,
            dialect=dialect_of(self._manager),
            covariate_sql=covariate_sql,
        )
        read = read_moments(
            self._manager,
            sql,
            kind="fraction" if kind == FRACTION else "sample",
            metric_name=metric.name,
        )
        self.units[metric.name] = read.units
        source = f"{self.label} @ {self._experiment.name}"
        if kind == FRACTION:
            if not read.trials:
                raise AudienceReadError(f"metric '{metric.name}': no trials in the window")
            prop = (read.successes or 0.0) / read.trials
            return BaselineMoments(FRACTION, prop, read.trials, read.trials, None, source)
        if read.mean is None or read.var_pop is None or read.n < 2 or not read.var_pop > 0:
            raise AudienceReadError(
                f"metric '{metric.name}': the audience window yielded {int(read.n)} unit(s) "
                "with no spread"
            )
        # The pipeline's container convention: m2 = population variance × n, the
        # SufficientStats.from_sample shape — the std then follows its own rule.
        stats = SufficientStats(n=int(read.n), mean=read.mean, m2=read.var_pop * read.n)
        return BaselineMoments(
            "sample",
            stats.mean,
            float(stats.sample_size),
            float(stats.sample_size),
            stats.std,
            source,
            read.corr if wants_covariate else None,
        )

    def inflow(self) -> tuple[int, list[int]]:
        """``(distinct units, cumulative units after each day)`` over the window."""
        if self._inflow is None:
            from abkit.core.period_planner import local_date, tz_midnight_utc
            from abkit.loaders.audience_source import inflow_sql, read_inflow
            from abkit.loaders.query_template import _TS_FORMAT

            _backend, window = self._prepare()
            zone = ZoneInfo(self._experiment.timezone)
            first_day = local_date(window.start_ts, zone)
            days = round((window.end_ts - window.start_ts).total_seconds() / 86400)
            edges = [
                tz_midnight_utc(first_day + timedelta(days=d), zone).strftime(_TS_FORMAT)
                for d in range(1, days + 1)
            ]
            self._inflow = read_inflow(
                self._manager, inflow_sql(self._rendered_audience, edges), len(edges)
            )
        return self._inflow

    def coverage(self, metric: str) -> float | None:
        """The share of the audience's entrants the metric has a row for, or ``None``.

        The inflow counts every person who entered; required-N counts the units
        the metric measures, and the macro's INNER JOIN drops an entrant with no
        rows after entering (a revenue metric over a purchases table sees only
        buyers). Read over the same window, so the ratio scales the inflow to
        the metric's own units — without it a 20%-coverage metric's run time
        came out 5x too short.
        """
        units = self.units.get(metric)
        if units is None or self._inflow is None or self._inflow[0] <= 0:
            return None
        return min(1.0, units / self._inflow[0])

    def arrival_curve(self, control_share: float, share: float = 1.0) -> ArrivalCurve | None:
        """The control arm's measured inflow (× *share* of the audience reached)."""
        total, cumulative = self.inflow()
        if total <= 0:
            return None
        reach = "" if share == 1.0 else f", {share:.0%} of them reached"
        return ArrivalCurve(
            tuple(value * control_share * share for value in cumulative),
            f"audience {self.audience.name}: {total:,} people entered over "
            f"{self.period}, day by day{reach} → {control_share:.0%} control",
            per_person=control_share * share,
        )

    def notes_for(self, experiment: Any) -> list[str]:
        """What an audience baseline is, said on the line that uses it."""
        return [
            f"baseline from the audience '{self.audience.name}' over {self.period} — "
            "each person measured from their first entry, as the experiment will "
            "measure them"
        ]


def audience_inflow(
    audience: Any,
    project_root: Path,
    manager: Any,
    *,
    end_day: Any,
    days: int = 28,
    timezone: str = "UTC",
) -> dict[str, Any]:
    """Who entered the audience, day by day, over the *days* before *end_day*.

    The read behind ``abk audience check``, the MCP ``query_audience_inflow``
    and the web's audience page. Local days in *timezone*; one aggregate row.
    """
    from abkit.core.period_planner import tz_midnight_utc
    from abkit.loaders.audience_source import inflow_sql, read_inflow, render_audience
    from abkit.loaders.query_template import _TS_FORMAT

    zone = ZoneInfo(timezone)
    first = end_day - timedelta(days=days)
    start_ts = tz_midnight_utc(first, zone)
    end_ts = tz_midnight_utc(end_day, zone)
    sql = audience.get_query_text(project_root)
    rendered = render_audience(sql, manager, start_ts, end_ts)
    edges = [
        tz_midnight_utc(first + timedelta(days=d), zone).strftime(_TS_FORMAT)
        for d in range(1, days + 1)
    ]
    total, cumulative = read_inflow(manager, inflow_sql(rendered, edges), days)
    curve = ArrivalCurve(tuple(float(v) for v in cumulative), audience.name)
    previous = 0
    out_days = []
    for offset, reached in enumerate(cumulative):
        out_days.append(
            {
                "day": (first + timedelta(days=offset)).isoformat(),
                "new": reached - previous,
                "cumulative": reached,
            }
        )
        previous = reached
    return {
        "audience": audience.name,
        "timezone": timezone,
        "start_day": first.isoformat(),
        "end_day": end_day.isoformat(),
        "units": total,
        "days": out_days,
        "new_per_day": curve.tail_rate if cumulative else 0.0,
        "note": (
            "`units` is distinct people over the whole window; `new` counts each "
            "person once, on the day they first entered — so it falls after day 1, "
            "which enrols everyone already active. `new_per_day` is the steady "
            "inflow (the last week's mean, day 1 excluded)."
        ),
    }
