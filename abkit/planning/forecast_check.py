"""After launch: did the people the forecast promised come?

An experiment planned on a ``forecast:`` (a campaign, a market launch, a
mailing) saved it with the config, so the enrolled cohort can be held against
it look by look: "by day 5, 14 000 came of the 20 000 forecast". The cohort is
``_ab_cohort_looks`` (m18 RO-2) — every arm's units at each look, the people
who saw the change — so the forecast is compared after its ``share``.

Pure: the caller reads the looks and hands them in. It computes no statistic
and decides nothing about the experiment; it says how the traffic is going
and, when it is short, what that means for the plan.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from abkit.config.experiment_config import TrafficForecast

#: Within ±10% of the forecast counts as on track: a forecast is a guess, and
#: a tighter band would call ordinary noise a problem.
ON_TRACK_BAND = 0.10

Status = Literal["no_looks", "too_early", "on_track", "behind", "ahead"]


@dataclass(frozen=True)
class ForecastPoint:
    """One look: days since the start, the people expected and the people who came."""

    end_ts: datetime
    day: float
    expected: float
    came: int


@dataclass(frozen=True)
class ForecastCheck:
    forecast: TrafficForecast
    share: float
    status: Status
    words: str
    points: tuple[ForecastPoint, ...] = field(default_factory=tuple)

    @property
    def latest(self) -> ForecastPoint | None:
        return self.points[-1] if self.points else None

    def to_dict(self) -> dict[str, Any]:
        latest = self.latest
        return {
            "forecast": self.forecast.model_dump(exclude_none=True),
            "share": self.share,
            "status": self.status,
            "words": self.words,
            "day": None if latest is None else round(latest.day, 3),
            "expected": None if latest is None else round(latest.expected, 1),
            "came": None if latest is None else latest.came,
            "ratio": (
                None
                if latest is None or latest.expected <= 0
                else round(latest.came / latest.expected, 4)
            ),
            "points": [
                {
                    "end_ts": p.end_ts,
                    "day": round(p.day, 3),
                    "expected": round(p.expected, 1),
                    "came": p.came,
                }
                for p in self.points
            ],
        }


def expected_by(forecast: TrafficForecast, share: float, day: float) -> float:
    """People the forecast expects to have SEEN the change by *day* days after the start.

    A steady forecast accrues ``per_day``; a total arrives evenly over its
    ``days`` and then stops — the same shapes the plan sized on
    (``resolve_arrival_rate`` and ``ArrivalCurve.batch``).
    """
    day = max(0.0, day)
    if forecast.per_day is not None:
        return forecast.per_day * share * day
    assert forecast.total is not None and forecast.days is not None
    return forecast.total * share * min(day, float(forecast.days)) / forecast.days


def check_forecast(
    forecast: TrafficForecast,
    start_ts: datetime,
    looks: Sequence[tuple[datetime, int]],
    *,
    share: float | None = None,
) -> ForecastCheck:
    """Hold the enrolled cohort against the saved forecast.

    *looks* are ``(end_ts, units in every arm)``, naive UTC like *start_ts*;
    *share* defaults to the forecast's own.
    """
    share = share if share is not None else (forecast.share or 1.0)
    points = tuple(
        ForecastPoint(end_ts, day, expected_by(forecast, share, day), int(came))
        for end_ts, came in sorted(looks)
        for day in [(end_ts - start_ts).total_seconds() / 86400.0]
        if day > 0
    )
    if not points:
        return ForecastCheck(
            forecast,
            share,
            "no_looks",
            "Nothing to compare yet: no look has been computed since the start.",
        )
    latest = points[-1]
    if latest.day < 1.0 or latest.expected <= 0:
        return ForecastCheck(
            forecast,
            share,
            "too_early",
            f"Too early to compare: {latest.came:,} came in the first " f"{_hours(latest.day)}.",
            points,
        )
    ratio = latest.came / latest.expected
    by = f"By day {_day(latest.day)}: {latest.came:,} came of the {latest.expected:,.0f} forecast"
    if abs(ratio - 1.0) <= ON_TRACK_BAND:
        return ForecastCheck(forecast, share, "on_track", f"{by} — as planned.", points)
    if ratio > 1.0:
        return ForecastCheck(
            forecast,
            share,
            "ahead",
            f"{by} ({ratio:.0%}) — more than planned; the run time can only shrink.",
            points,
        )
    return ForecastCheck(
        forecast,
        share,
        "behind",
        f"{by} ({ratio:.0%}). {_behind(forecast, share, latest)}",
        points,
    )


def _behind(forecast: TrafficForecast, share: float, latest: ForecastPoint) -> str:
    """What a short supply means for the plan, in its own shape."""
    pace = latest.came / latest.day
    if forecast.per_day is not None:
        return (
            f"They come at {pace:,.0f} a day against the {forecast.per_day * share:,.0f} "
            "forecast, so the test needs longer than planned — re-plan with the real pace."
        )
    assert forecast.days is not None and forecast.total is not None
    if latest.day >= forecast.days:
        return (
            f"The forecast's {forecast.days} days are over and "
            f"{forecast.total * share - latest.came:,.0f} people never came: re-plan with "
            "the people who did, or bring more."
        )
    finish = forecast.total * share / pace if pace > 0 else math.inf
    when = "never, at this pace" if not math.isfinite(finish) else f"in about {_day(finish)} days"
    return (
        f"At this pace the {forecast.total * share:,.0f} people forecast arrive {when} instead "
        f"of {forecast.days}."
    )


def _day(days: float) -> str:
    return f"{days:.0f}" if days >= 10 else f"{days:.1f}".rstrip("0").rstrip(".")


def _hours(days: float) -> str:
    hours = days * 24
    return f"{hours:.0f} hour{'s' if round(hours) != 1 else ''}"
