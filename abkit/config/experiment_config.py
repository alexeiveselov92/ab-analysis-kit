"""Experiment configuration — THE primary entity (declarative-config.md §2).

An experiment declares its READ-ONLY assignment source, variants and expected
split (the SRM gate input), the pinned cumulative window edges, the cadence
(scalar duration or a dense-early coarsening schedule —
cumulative-intervals.md §6), and the list of comparisons binding library
metrics to statistical methods.

Validation split: everything checkable from THIS file alone lives here
(fail-fast at parse); cross-file reference integrity, look-count gates that
need the project config + the planner grid, and SQL render checks live in
``config/validator`` level 2 (WP6).
"""

from __future__ import annotations

import itertools
import zoneinfo
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from abkit.config.method_config import MethodConfig
from abkit.config.signals import SignalKind
from abkit.core.interval import Interval
from abkit.core.period_planner import Grid, as_local_datetime, resolve_instant
from abkit.database.tables import MAX_EXPERIMENT_NAME_LENGTH, MAX_VARIANT_NAME_LENGTH
from abkit.utils.json_utils import json_dumps_sorted

DAY_SECONDS = 86400

ExperimentStatus = Literal["design", "running", "concluded", "archived"]
#: The multiple-testing scheme. ``bonferroni`` resolves to per-comparison levels
#: at COMPUTE time (the two-tier scheme); ``benjamini_hochberg`` and ``holm``
#: (m13 STAT-1) are READ-time family rules — the rows carry the raw alpha and the
#: decision is recomputed over the whole family at every read
#: (``stats.correction.READ_TIME_CORRECTIONS``, which this literal is pinned
#: against by ``tests/pipeline/test_correction_rule.py``).
CorrectionKind = Literal["none", "bonferroni", "benjamini_hochberg", "holm"]

#: How a guardrail comparison's alpha is resolved (m13 STAT-1c, decision D8).
#: ``inherit`` is the pre-0.8.0 behaviour — a guardrail shares the secondary
#: tier's budget like any non-main metric. ``none`` leaves that budget entirely:
#: the guardrail is tested at the RAW experiment alpha, and it stops counting
#: towards the secondary divisor (which loosens alpha for the screening metrics
#: that remain). Correcting a guardrail costs sensitivity to the harm it exists
#: to catch, so the error points the dangerous way — but the flip is opt-in
#: because it moves persisted numbers (m13 D1).
GuardrailCorrectionKind = Literal["inherit", "none"]

#: Which contrasts the experiment CLAIMS (m13 STAT-1b, decision D15).
#: ``all_pairs`` is the pre-0.8.0 family — every ``C(g,2)`` variant pair is
#: computed, and the Bonferroni divisor pays for all of them. ``vs_control``
#: declares the ``g−1`` many-to-one contrasts against the first declared
#: variant: treatment-vs-treatment pairs are neither computed nor corrected
#: for, which multiplies every tier's level by ``g/2`` (≈ +10 points of power
#: at four arms). It is a declaration of the DESIGN, not a project-wide
#: statistical policy, which is why it has no project-level default: the
#: family a surface reads must never depend on whether that surface happened
#: to resolve one.
ContrastSet = Literal["all_pairs", "vs_control"]

#: Why a persisted row can be for a pair the experiment no longer declares.
#: FOUR surfaces print this list (readout, report, dashboard, explore) and each
#: had its own copy of it until m14 DEC-1 added a third cause — a declared
#: control re-orienting ``(name_1, name_2)``. A cause list that is wrong on
#: three surfaces out of four sends the operator hunting for a rename that
#: never happened, so it is written once here, beside the factory whose set the
#: rows fall outside of.
UNDECLARED_PAIR_CAUSES = (
    "renamed arms, a declared `assignment.control` re-orienting a pair, "
    "or `contrasts: vs_control`?"
)

SequentialScheme = Literal["always_valid", "alpha_spending"]

#: ``interval_anchor``'s two symbolic forms (the third is an explicit instant).
AnchorMode = Literal["midnight", "start"]

_ANCHOR_FORMS = (
    "use 'midnight' (local midnight in the experiment's `timezone` — the default), "
    "'start' (count from start_ts), or an explicit timestamp such as 2024-06-28 or "
    "2024-06-28 21:00:00 (read in the experiment's timezone; it MAY precede start_ts)"
)

#: 0.5.0 renamed the window fields; the old spellings are rejected by name.
_RENAMED_WINDOW_FIELDS = {
    "start_date": (
        "start_ts",
        "a bare date still means local midnight of that day, so the value carries over unchanged",
    ),
    "end_date": (
        "horizon_ts",
        "horizon_ts is the EXCLUSIVE right edge, so port `end_date: 2024-07-14` "
        "as `horizon_ts: 2024-07-15` (or `2024-07-14 18:00:00` for a sub-day horizon)",
    ),
}


def parse_window_scalar(value: Any, field: str) -> date | datetime:
    """Parse one window scalar, PRESERVING ``date`` vs ``datetime``.

    A bare ``date`` and an explicit midnight ``datetime`` denote the same
    instant, so nothing here depends on telling them apart — but the union is
    kept type-preserving anyway, because ``str(value)`` reaches the state
    identity hash and the catalog, and a type that flips under a re-parse
    would silently orphan a materialized series.

    Two coercions pydantic would otherwise perform are rejected outright:

    - a bare number (``start_ts: 20240101``, an unquoted YAML scalar) is read
      by pydantic's ``datetime`` member as a UNIX timestamp — 20240101 seconds
      after the epoch, i.e. 1970-08-23. A wildly wrong window that validates.
    - a UTC offset (``2024-07-01T14:30:00+03:00``) would give an experiment
      two sources of truth for its timezone; the experiment's ``timezone``
      field is the only one.
    """
    if isinstance(value, datetime):
        # only the datetime branches reach the offset check below; both `date`
        # branches return early (a calendar day carries no offset)
        parsed: datetime = value
    elif isinstance(value, date):
        return value  # a calendar day; no offset to check
    elif isinstance(value, str):
        text = value.strip()
        try:
            # Sniff on shape, never on pydantic's union ordering: exactly
            # `YYYY-MM-DD` is a calendar day, anything longer is an instant.
            if len(text) == 10 and text.count("-") == 2:
                return date.fromisoformat(text)
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(
                f"{field}: {value!r} is not an ISO date (2024-07-01) or "
                f"timestamp (2024-07-01 14:30:00)"
            ) from exc
    else:
        raise ValueError(
            f"{field}: expected an ISO date or timestamp, got {type(value).__name__} "
            f"({value!r}) — quote it if YAML parsed it as a number"
        )
    if parsed.tzinfo is not None:
        raise ValueError(
            f"{field}: drop the UTC offset ({value!r}) — window timestamps are "
            "local wall-clock times interpreted in the experiment's `timezone`"
        )
    if parsed.microsecond:
        # Nothing downstream can carry sub-second precision: the rendered SQL
        # window formats to whole seconds, and `_ab_results.end_ts` is
        # DateTime64(3) on every backend — so a microsecond cutoff would be
        # stored rounded, never match the planned one, and re-plan forever.
        raise ValueError(
            f"{field}: drop the sub-second part ({value!r}) — window timestamps "
            "are whole seconds (the cadence grammar is too, and cutoffs persist "
            "at millisecond precision)"
        )
    return parsed


class CadenceSegment(BaseModel):
    """One segment of a coarsening cadence schedule: ``{every: 1h, until: 48h}``.

    ``until`` is an elapsed offset from the WINDOW START (``start_ts``) — not
    from ``interval_anchor``, which only decides where the lattice sits; the
    LAST segment may omit it (runs to the horizon).
    """

    every: int | str = Field(..., description="Cutoff step within this segment")
    until: int | str | None = Field(
        default=None,
        description="Segment end as an offset from start_ts (last segment: omit)",
    )

    @field_validator("every", "until")
    @classmethod
    def _parses_as_interval(cls, v: int | str | None) -> int | str | None:
        if v is not None:
            Interval(v)  # raises ValueError on bad grammar / non-positive
        return v

    def every_seconds(self) -> int:
        return Interval(self.every).seconds

    def until_seconds(self) -> int | None:
        return None if self.until is None else Interval(self.until).seconds


class CohortCopyConfig(BaseModel):
    """Opt-in persisted cohort copy (m8-implementation-plan.md WP1; default off).

    When ``enabled``, exposures are persisted into ``_ab_exposures``
    incrementally — watermark on ``update_column``, closed-interval batches
    (the detectkit donor discipline); the knobs here parameterize that copy
    loop (declarative-config.md §2). When disabled (the default), metric SQL
    joins the deduped assignment source directly and nothing is persisted.
    ``batch_intervals_per_round_trip`` is measured in interval-*counts*, not
    row-counts.
    """

    enabled: bool = Field(default=False)
    update_column: str = Field(
        default="exposure_ts",
        description="Watermark column the incremental copy filters on",
    )
    batch_interval: int | str = Field(
        default="1d", description="Closed-interval batch step of the copy loop"
    )
    batch_intervals_per_round_trip: int = Field(
        default=30,
        gt=0,
        description="Batch intervals covered by one load round trip (interval count)",
    )
    maturity_delay: int | str = Field(
        default=0,
        description="Ignore source rows younger than now() - maturity_delay (0 = none)",
    )

    @field_validator("batch_interval")
    @classmethod
    def _batch_interval_parses(cls, v: int | str) -> int | str:
        Interval(v)  # raises ValueError on bad grammar / non-positive
        return v

    @field_validator("maturity_delay")
    @classmethod
    def _maturity_delay_parses(cls, v: int | str) -> int | str:
        # 0 = no delay; Interval rejects non-positive (the data_lag pattern).
        if v == 0:
            return v
        Interval(v)  # raises ValueError on bad grammar / non-positive
        return v

    def batch_interval_seconds(self) -> int:
        return Interval(self.batch_interval).seconds

    def maturity_delay_seconds(self) -> int:
        if self.maturity_delay == 0:
            return 0
        return Interval(self.maturity_delay).seconds


#: The assignment SQL a DRAFT experiment carries (m17 APP-2, D6). A plan made
#: before anyone wrote the assignment has nothing to put there, and a guessed
#: query would be a cohort nobody declared. So the draft's YAML carries this
#: marker, the plan never renders it, and an ordinary load refuses it.
UNFILLED_ASSIGNMENT = (
    "-- abkit draft: replace with the assignment query "
    "(one row per unit: unit_key, variant, exposure_ts)"
)

#: The pydantic validation-context key that admits :data:`UNFILLED_ASSIGNMENT`.
#: Set only by the draft planner, which never renders the assignment.
ALLOW_UNFILLED_ASSIGNMENT = "allow_unfilled_assignment"


class AssignmentConfig(BaseModel):
    """The READ-ONLY exposure source — abkit does not randomize."""

    query: str | None = Field(default=None, description="Inline assignment SQL")
    query_file: Path | None = Field(default=None, description="Path to assignment SQL file")
    added_filters: str = Field(
        default="", description="Optional extra SQL fragment (must start with AND)"
    )
    # Named cohort_copy (not `copy`) — a field named `copy` shadows the
    # deprecated-but-present BaseModel.copy and pydantic warns at import time
    # (m8-implementation-plan.md §4 Q1, settled at WP1).
    cohort_copy: CohortCopyConfig = Field(
        default_factory=CohortCopyConfig,
        description="Opt-in persisted cohort copy + its incremental-load knobs",
    )
    variants: list[str] = Field(
        ..., description="Variant names; the FIRST is the control unless `control` says otherwise"
    )
    # m14 DEC-1. Optional because the positional convention it replaces is
    # right for almost every experiment and an unset field must keep meaning
    # exactly what it meant in 0.8.0. There is deliberately NO project-level
    # default (m13 STAT-1b D16's reason, and it binds harder here): the
    # baseline a surface measures against must not depend on whether that
    # surface happened to resolve a ProjectConfig.
    control: str | None = Field(
        default=None,
        description="Which variant is the baseline (default: the first declared variant)",
    )
    expected_split: dict[str, float] = Field(
        ..., description="Expected assignment shares; drives the SRM chi-square gate"
    )

    @field_validator("variants")
    @classmethod
    def validate_variants(cls, v: list[str]) -> list[str]:
        if len(v) < 2:
            raise ValueError("assignment.variants needs at least two variants")
        if len(v) != len(set(v)):
            raise ValueError("assignment.variants must be unique")
        for name in v:
            if not name:
                raise ValueError("variant names cannot be empty")
            if len(name) > MAX_VARIANT_NAME_LENGTH:
                raise ValueError(
                    f"variant name '{name}' is longer than {MAX_VARIANT_NAME_LENGTH} "
                    "characters (the storage key budget)"
                )
        return v

    @field_validator("added_filters")
    @classmethod
    def validate_added_filters(cls, v: str) -> str:
        v = v.strip()
        if v and not v.upper().startswith("AND"):
            raise ValueError(
                "assignment.added_filters must start with 'AND' (it is appended "
                "to the packaged cohort WHERE clause)"
            )
        return v

    @model_validator(mode="after")
    def validate_query_source(self, info: ValidationInfo) -> AssignmentConfig:
        if self.query is None and self.query_file is None:
            raise ValueError("assignment needs either 'query' or 'query_file'")
        if self.query is not None and self.query_file is not None:
            raise ValueError("assignment: only one of 'query' or 'query_file', not both")
        if self.query is not None and self.query.strip() == UNFILLED_ASSIGNMENT:
            context = info.context if isinstance(info.context, dict) else {}
            if not context.get(ALLOW_UNFILLED_ASSIGNMENT):
                raise ValueError(
                    "assignment.query is still the draft placeholder — write the "
                    "assignment query (one row per unit: unit_key, variant, exposure_ts) "
                    "before this experiment can be loaded"
                )
        return self

    @property
    def is_unfilled(self) -> bool:
        """Whether this is a draft's placeholder, which nothing may render."""
        return self.query is not None and self.query.strip() == UNFILLED_ASSIGNMENT

    @model_validator(mode="after")
    def validate_expected_split(self) -> AssignmentConfig:
        unknown = set(self.expected_split) - set(self.variants)
        if unknown:
            raise ValueError(
                f"expected_split names unknown variants {sorted(unknown)} "
                f"(assignment.variants: {self.variants})"
            )
        missing = set(self.variants) - set(self.expected_split)
        if missing:
            raise ValueError(f"expected_split is missing variants {sorted(missing)}")
        for name, share in self.expected_split.items():
            if not 0.0 < share < 1.0:
                raise ValueError(
                    f"expected_split['{name}'] must be a fraction in (0, 1), got {share}"
                )
        total = sum(self.expected_split.values())
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"expected_split must sum to 1.0, got {total}")
        return self

    @model_validator(mode="after")
    def validate_control(self) -> AssignmentConfig:
        # Names BOTH sides: a control that is not in `variants` is usually a
        # typo or an arm renamed on one line and not the other, and a message
        # that only echoes the rejected value makes the operator go looking
        # for the list themselves.
        if self.control is not None and self.control not in self.variants:
            raise ValueError(
                f"assignment.control '{self.control}' is not one of "
                f"assignment.variants {self.variants}"
            )
        return self

    @model_validator(mode="after")
    def validate_cohort_copy_update_column(self) -> AssignmentConfig:
        # Cheap identifier-shaped sanity gate only — the real existence check
        # is the run-time column probe (m8-implementation-plan.md WP1 step 4).
        if self.cohort_copy.enabled and not self.cohort_copy.update_column.isidentifier():
            raise ValueError(
                "assignment.cohort_copy.update_column must be a plain column "
                f"identifier, got {self.cohort_copy.update_column!r}"
            )
        return self

    def get_query_text(self, project_root: Path | None = None) -> str:
        """Get the assignment SQL text (inline or from file)."""
        if self.query is not None:
            return self.query
        query_path = project_root / self.query_file if project_root is not None else self.query_file
        if not query_path.exists():
            raise FileNotFoundError(f"Assignment query file not found: {query_path}")
        with open(query_path) as f:
            return f.read()


class SequentialConfig(BaseModel):
    """Opt-in peeking-correct CIs (default off = legacy behaviour, decision Q2)."""

    enabled: bool = Field(default=False)
    scheme: SequentialScheme = Field(default="always_valid")

    @model_validator(mode="after")
    def validate_scheme(self) -> SequentialConfig:
        # M5 ships always_valid (mSPRT/asymptotic-CS) only; group-sequential is deferred
        # (m5-implementation-plan.md D6). The Literal keeps forward-compat; the message
        # is friendlier than a bare enum error.
        if self.scheme == "alpha_spending":
            raise ValueError(
                "scheme: alpha_spending (group-sequential) is not implemented — "
                "a future item, no version promise; use scheme: always_valid "
                "(the mSPRT/asymptotic always-valid mode)"
            )
        return self


class ComparisonConfig(BaseModel):
    """One (metric × method) binding within an experiment.

    ``min_effect``/``desired_direction`` are READ-TIME verdict inputs
    (m3-implementation-plan.md D5; data-contract-and-reporting.md §1) — they
    are not method params and never enter ``method_config_id``.
    """

    metric: str = Field(..., description="References metrics/<name>.yml by name")
    is_main_metric: bool = Field(default=False, description="Primary winner criterion")
    is_guardrail: bool = Field(default=False, description="Checked for regression only")
    method: MethodConfig = Field(..., description="The statistical method to run")
    min_effect: float | None = Field(
        default=None,
        gt=0,
        # `.inf` parses from YAML and passes `gt=0`, then fails every run where
        # it is serialized (the catalog, the readout identity) — refuse it here
        allow_inf_nan=False,
        description=(
            "The business-meaningful effect in the units of this comparison's "
            "persisted effect (test_type-dependent). Enables the FLAT verdict: "
            "without it, flat cannot be distinguished from underpowered (D5(b))"
        ),
    )
    desired_direction: Literal["increase", "decrease"] = Field(
        default="increase",
        description=(
            "Which effect sign is good for this metric — orients WIN vs LOSE "
            "for main metrics and the regression check for guardrails (D5(c))"
        ),
    )

    @property
    def direction_declared(self) -> bool:
        """Whether ``desired_direction`` was written in the config, not defaulted.

        The default ``increase`` calls a rise better, which is wrong for a cost
        metric. The verdicts still use it; the surfaces say "higher"/"lower"
        instead of "better"/"worse" when nobody said which way is good, and
        level 2 warns.
        """
        return "desired_direction" in self.model_fields_set

    @model_validator(mode="after")
    def validate_roles(self) -> ComparisonConfig:
        if self.is_main_metric and self.is_guardrail:
            raise ValueError(
                f"comparison '{self.metric}': is_main_metric and is_guardrail "
                "cannot both be true"
            )
        return self


class ReadoutConfig(BaseModel):
    """Read-time verdict knobs (m3-implementation-plan.md D5 — never identity)."""

    stabilization_days: float = Field(
        default=7.0,
        gt=0,
        allow_inf_nan=False,  # the min_effect reason; MySQL refuses inf too
        description=(
            "The trailing elapsed-days window over which significance must be "
            "persistent (judged over elapsed time, never look count — "
            "data-contract-and-reporting.md §4); default 7 covers one weekly cycle"
        ),
    )
    guardrail_policy: Literal["block", "warn"] = Field(
        default="block",
        description=(
            "What a regressed guardrail does to a WIN: 'block' caps it at "
            "INCONCLUSIVE (default); 'warn' keeps WIN with a mandatory loud "
            "caveat (owner-ratified D5(c))"
        ),
    )


class NotifyConfig(BaseModel):
    """Per-experiment notification routing (m12 NTF-1).

    Routing only — never a switch: sending at all is the ``abk run --notify``
    opt-in. ``channels`` NARROWS the profile's ``notification_channels`` roster
    (empty = every configured channel, the D1 default); ``on`` narrows the
    signal kinds this experiment ever sends, and a channel's own ``on`` narrows
    what it accepts — a kind must pass BOTH (intersection).
    """

    model_config = ConfigDict(extra="forbid")

    channels: list[str] = Field(
        default_factory=list,
        description="Channel names from profiles.yml (empty -> every configured channel)",
    )
    mentions: list[str] = Field(
        default_factory=list, description="Handles to @-mention, rendered in the channel's syntax"
    )
    on: list[SignalKind] | None = Field(
        default=None, description="Signal kinds this experiment sends (None -> all kinds)"
    )
    cooldown_seconds: float | None = Field(
        default=None,
        ge=0.0,
        description=(
            "Re-announce an UNCHANGED recurring condition (stale, calibration_red) "
            "after this many seconds; None (the default) announces each distinct "
            "condition once. Never consulted for a verdict — a verdict change "
            "always sends (D2)"
        ),
    )


class TrafficForecast(BaseModel):
    """How many people a plan expects, when history is not the answer.

    A campaign, a launch in a new market, a mailing, a season: anything that
    brings a different number of people than the period the baseline is read
    from. Either a steady ``per_day`` or a batch — ``total`` people over
    ``days`` — counted as people ENTERING (the audience, when the plan has
    one). ``share`` is the part of them the change reaches — a draft saves the
    one its plan used, and the traffic check after launch reads it. Planning
    metadata only: it reaches no hash and no catalog column.
    """

    model_config = ConfigDict(extra="forbid")

    per_day: float | None = Field(default=None, gt=0, description="People a day, steady")
    total: float | None = Field(default=None, gt=0, description="People in total (a batch)")
    days: int | None = Field(
        default=None, ge=1, le=366, description="Over how many days `total` arrives"
    )
    note: str | None = Field(
        default=None, max_length=200, description="Why: a campaign, a market, a season…"
    )
    share: float | None = Field(
        default=None,
        gt=0,
        le=1,
        description="Of them, the share the change reaches (the plan's traffic share) — "
        "saved so the check after launch compares like with like",
    )

    @model_validator(mode="after")
    def _one_shape(self) -> TrafficForecast:
        if (self.per_day is None) == (self.total is None):
            raise ValueError("a forecast is either per_day or total (with days), not both")
        if self.total is not None and self.days is None:
            raise ValueError("a total forecast needs days: over how many days they come")
        if self.per_day is not None and self.days is not None:
            raise ValueError("days belongs to a total forecast; per_day lasts the whole test")
        return self

    def describe(self) -> str:
        """The forecast in words, for a plan line."""
        shape = (
            f"{self.per_day:,.0f} a day"
            if self.per_day is not None
            else f"{self.total:,.0f} over {self.days} day{'s' if self.days != 1 else ''}"
        )
        return f"forecast: {shape}" + (f" ({self.note})" if self.note else "")


class ExperimentConfig(BaseModel):
    """The experiment — see the module docstring and declarative-config.md §2."""

    name: str = Field(..., description="Globally unique experiment name (DB key)")
    description: str | None = Field(
        default=None, description="The question the experiment answers, in plain words"
    )
    owner: str | None = Field(
        default=None,
        max_length=128,
        description="Who runs it (a name or a handle) — the web filters by it",
    )
    external_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description=(
            "This launch's id in the system that assigns the groups (an A/B tool's "
            "experiment id). One abkit experiment is one launch: a relaunch under the "
            "same name is a new experiment with a new id. Written to _ab_experiments "
            "so BI and other tools can join a result to its launch"
        ),
    )
    audience: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "Who the change reaches — an audience from audiences/. Planning reads the "
            "baseline and the daily inflow for exactly these people"
        ),
    )
    forecast: TrafficForecast | None = Field(
        default=None,
        description=(
            "How many people the plan expects when history is not the answer "
            "(a campaign, a new market, a season) — per_day, or total over days"
        ),
    )
    status: ExperimentStatus = Field(default="running")
    is_actual: bool = Field(default=True, description="Scheduled runs pick it up")
    tags: list[str] | None = Field(default=None)

    start_ts: date | datetime = Field(
        ...,
        description=(
            "PINNED left edge of every cumulative window. A bare date is local "
            "midnight of that day in `timezone`; a timestamp is that exact instant"
        ),
    )
    horizon_ts: date | datetime = Field(
        ...,
        description=(
            "Planner horizon — the EXCLUSIVE right edge of the last window "
            "(drives the power plan). A bare date is local midnight of that day, "
            "so `2024-07-15` means 'through the end of July 14'"
        ),
    )
    unit_key: str = Field(..., description="Randomization + default analysis unit")

    cadence: int | str | list[CadenceSegment] = Field(
        default="1d",
        description="Cumulative cutoff step: duration scalar or coarsening schedule",
    )
    interval_anchor: AnchorMode | date | datetime = Field(
        default="midnight",
        description=(
            "WHERE the cutoff lattice sits (cadence decides how far apart the "
            "points are): 'midnight' (default — local midnight in `timezone`, "
            "i.e. whole calendar days) | 'start' (count from start_ts) | an "
            "explicit timestamp to align to an external cycle. Cutoffs are "
            "anchor + k*cadence, kept strictly after start_ts"
        ),
    )
    data_lag: int | str | None = Field(
        default=None,
        description=(
            "Completeness watermark: data assumed complete through now() - "
            "data_lag. REQUIRED when cadence < 1d; default 0 reproduces "
            "*_wo_curr_day at daily cadence"
        ),
    )
    timezone: str = Field(
        default="UTC",
        description="Interprets bare-date window edges, an explicit "
        "interval_anchor, and the DST-safe day lattice; storage is UTC",
    )

    assignment: AssignmentConfig = Field(...)
    alpha: float | None = Field(
        default=None, description="Experiment-level significance (None -> project default)"
    )
    correction: CorrectionKind | None = Field(default=None, description="None -> project default")
    guardrail_correction: GuardrailCorrectionKind | None = Field(
        default=None, description="m13 D8: None -> project default"
    )
    secondary_correction: GuardrailCorrectionKind | None = Field(
        default=None,
        description="None -> project default. 'none' tests the OTHER (non-main, "
        "non-guardrail) metrics at the raw alpha and drops them from the corrected "
        "family, so only the main and safety metrics share the correction",
    )
    contrasts: ContrastSet = Field(
        default="all_pairs",
        description="m13 STAT-1b: which variant pairs this experiment claims. "
        "'all_pairs' (default, pre-0.8.0) computes and corrects for every "
        "C(g,2) pair; 'vs_control' computes only the g-1 contrasts against the "
        "first declared variant and divides alpha by g-1. Experiment-level "
        "only — it declares the design, not a project policy",
    )
    incremental_reads: bool | None = Field(
        default=None,
        description="m9 WP4: override project.compute.incremental_reads for "
        "this experiment (None -> project default). Never changes a persisted "
        "number — only whether eligible comparisons read _ab_unit_state.",
    )
    sequential: SequentialConfig = Field(default_factory=SequentialConfig)
    readout: ReadoutConfig = Field(default_factory=ReadoutConfig)
    #: m12 NTF-1. ABSENT means "no per-experiment routing" — under `--notify`
    #: every configured channel receives every kind (D1), so an operator who
    #: wired channels up in profiles.yml never has to touch experiment YAML.
    notify: NotifyConfig | None = Field(default=None)
    comparisons: list[ComparisonConfig] = Field(...)

    # ── field validators ─────────────────────────────────────────────────────

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v:
            raise ValueError("Experiment name cannot be empty")
        if not all(c.isalnum() or c in ("_", "-") for c in v):
            raise ValueError(
                "Experiment name can only contain alphanumeric characters, "
                "underscores, and dashes"
            )
        if len(v) > MAX_EXPERIMENT_NAME_LENGTH:
            raise ValueError(
                f"Experiment name is longer than {MAX_EXPERIMENT_NAME_LENGTH} "
                "characters (the storage key budget)"
            )
        return v

    @field_validator("alpha")
    @classmethod
    def validate_alpha(cls, v: float | None) -> float | None:
        if v is not None and not 0.0 < v < 1.0:
            raise ValueError(f"alpha must be in (0, 1), got {v}")
        return v

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        try:
            zoneinfo.ZoneInfo(v)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {v!r}") from exc
        return v

    @field_validator("data_lag")
    @classmethod
    def validate_data_lag(cls, v: int | str | None) -> int | str | None:
        if v is None or v == 0:
            return v
        Interval(v)  # raises on bad grammar / negative
        return v

    @field_validator("cadence")
    @classmethod
    def validate_cadence_scalar(cls, v):
        if not isinstance(v, list):
            Interval(v)  # whole seconds >= 1s (the §6.1 grammar)
        return v

    @field_validator("start_ts", "horizon_ts", mode="before")
    @classmethod
    def _parse_window_edge(cls, v: Any, info: Any) -> Any:
        return parse_window_scalar(v, info.field_name)

    @field_validator("interval_anchor", mode="before")
    @classmethod
    def _parse_interval_anchor(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip() in ("midnight", "start"):
            return v.strip()
        try:
            return parse_window_scalar(v, "interval_anchor")
        except ValueError as exc:
            # Every rejection path names all three forms — a bare
            # `interval_anchor: noon` otherwise reads as "not a timestamp",
            # never mentioning that two keywords exist.
            raise ValueError(
                f"interval_anchor: {v!r} is not a valid anchor — {_ANCHOR_FORMS}"
            ) from exc

    # ── model validators ─────────────────────────────────────────────────────

    @model_validator(mode="before")
    @classmethod
    def _reject_renamed_window_fields(cls, data: Any) -> Any:
        """0.5.0 renamed start_date/end_date — fail by name, never by silence.

        ``extra="ignore"`` (pydantic's default) would otherwise drop the old
        key and report a bare "Field required: start_ts", leaving the reader
        to guess that the VALUE also moves (horizon_ts is exclusive).

        **Every** renamed key present is reported in ONE error. Raising on the
        first one hid the message that matters: an 0.4.0 config carries both
        keys, ``start_date`` sorts first, and its note says the value carries
        over unchanged — so the operator never saw the ``end_date`` →
        ``horizon_ts`` ``+1 day`` instruction, renamed both keys mechanically,
        and got a window one day short that validates silently. The one
        genuinely silent-wrong-number path this rename can produce.
        """
        if not isinstance(data, dict):
            return data
        present = [
            (old, *_RENAMED_WINDOW_FIELDS[old]) for old in _RENAMED_WINDOW_FIELDS if old in data
        ]
        if present:
            renames = "; ".join(f"`{old}` → `{new}`: {note}" for old, new, note in present)
            raise ValueError(
                "renamed window field(s) (abkit 0.5.0 — experiment windows are "
                f"timestamps, not dates) — {renames}"
            )
        return data

    @model_validator(mode="after")
    def validate_window(self) -> ExperimentConfig:
        """The window must be non-empty, compared as resolved instants.

        Never compare the raw fields: a ``date`` start against a ``datetime``
        horizon raises ``TypeError`` in Python, and a mixed pair is legal
        config.
        """
        try:
            start, horizon = self.start_instant(), self.horizon_instant()
        except (OverflowError, OSError) as exc:
            # `astimezone` off the end of the representable calendar. pydantic
            # only wraps ValueError/AssertionError, so without this the raw
            # OverflowError escapes model_validate naming neither field.
            raise ValueError(
                f"start_ts ({self.start_ts}) / horizon_ts ({self.horizon_ts}) fall "
                f"outside the representable calendar in timezone {self.timezone!r}"
            ) from exc
        if horizon <= start:
            raise ValueError(
                f"horizon_ts ({self.horizon_ts}) is not after start_ts "
                f"({self.start_ts}) — the horizon is the EXCLUSIVE right edge, "
                "so a one-day experiment starting 2024-07-01 has "
                "horizon_ts: 2024-07-02"
            )
        return self

    @model_validator(mode="after")
    def validate_cadence_schedule(self) -> ExperimentConfig:
        """Schedule segments: non-overlapping, strictly coarsening, increasing until."""
        if not isinstance(self.cadence, list):
            if not self.cadence_fits_horizon():
                raise ValueError(
                    f"cadence ({self.cadence}) is longer than the experiment horizon "
                    f"({self.horizon_seconds()}s) — no cutoff would ever be produced"
                )
            return self

        segments = self.cadence
        if not segments:
            raise ValueError("cadence schedule cannot be empty")
        previous_every = 0
        previous_until = 0
        for i, seg in enumerate(segments):
            is_last = i == len(segments) - 1
            every = seg.every_seconds()
            until = seg.until_seconds()
            if every <= previous_every:
                raise ValueError(
                    "cadence schedule must be strictly coarsening: segment "
                    f"{i} 'every' ({seg.every}) must be longer than the previous"
                )
            if until is None and not is_last:
                raise ValueError(
                    f"cadence schedule segment {i} needs 'until' (only the last "
                    "segment may run to the horizon)"
                )
            if until is not None:
                if until <= previous_until:
                    raise ValueError(
                        "cadence schedule 'until' bounds must be strictly increasing: "
                        f"segment {i} ({seg.until})"
                    )
                if until <= every:
                    raise ValueError(
                        f"cadence schedule segment {i}: 'until' ({seg.until}) must "
                        f"exceed 'every' ({seg.every})"
                    )
                previous_until = until
            previous_every = every
        if not self.cadence_fits_horizon():
            raise ValueError("cadence schedule's densest segment is longer than the horizon")
        return self

    @model_validator(mode="after")
    def validate_sub_day_gates(self) -> ExperimentConfig:
        """cumulative-intervals §6: sub-day cadence gates that need no project config."""
        if not self.is_sub_day():
            return self
        if self.data_lag is None:
            raise ValueError(
                "cadence < 1d requires 'data_lag' (declare your ingestion SLA — "
                "cumulative-intervals.md §6.2). Use data_lag: 0 only if data is "
                "truly complete in real time."
            )
        # (scheme: alpha_spending is rejected globally in SequentialConfig — a future item.)
        return self

    @model_validator(mode="after")
    def validate_comparisons(self) -> ExperimentConfig:
        if not self.comparisons:
            raise ValueError("an experiment needs at least one comparison")
        metrics = [c.metric for c in self.comparisons]
        duplicates = sorted({m for m in metrics if metrics.count(m) > 1})
        if duplicates:
            raise ValueError(
                f"duplicate metric references in comparisons: {duplicates} "
                "(bind each metric at most once per experiment)"
            )
        if not any(c.is_main_metric for c in self.comparisons):
            raise ValueError(
                "at least one comparison must set is_main_metric: true "
                "(it drives the verdict and the two-tier Bonferroni)"
            )
        return self

    # ── derived accessors ────────────────────────────────────────────────────

    def cadence_segments(self) -> list[tuple[int, int | None]]:
        """Normalised ``[(every_seconds, until_seconds|None), ...]``.

        A scalar cadence is one segment running to the horizon — a property
        the planner tests pin: grids for ``1d`` and ``[{every: 1d}]`` must be
        identical (plan R1).
        """
        if isinstance(self.cadence, list):
            return [(seg.every_seconds(), seg.until_seconds()) for seg in self.cadence]
        return [(Interval(self.cadence).seconds, None)]

    def cadence_seconds_min(self) -> int:
        """The densest step (drives the sub-day gates)."""
        return min(every for every, _ in self.cadence_segments())

    def is_sub_day(self) -> bool:
        return self.cadence_seconds_min() < DAY_SECONDS

    def data_lag_seconds(self) -> int:
        """The declared ingestion SLA in seconds (0 when unset — daily default)."""
        if self.data_lag is None or self.data_lag == 0:
            return 0
        return Interval(self.data_lag).seconds

    def zone(self) -> zoneinfo.ZoneInfo:
        """The experiment timezone (validated at parse)."""
        return zoneinfo.ZoneInfo(self.timezone)

    def start_instant(self) -> datetime:
        """``start_ts`` as naive UTC — the same instant ``Grid.start_ts`` holds.

        The config field is a LOCAL wall-clock value; everything stored or
        compared downstream is naive UTC. Resolving through the planner's
        primitive keeps the two definitions from drifting.
        """
        return resolve_instant(self.start_ts, self.zone())

    def horizon_instant(self) -> datetime:
        """``horizon_ts`` as naive UTC — equals ``Grid.horizon_ts`` exactly."""
        return resolve_instant(self.horizon_ts, self.zone())

    def grid(self, *, limit: int | None = None) -> Grid:
        """THE experiment → grid factory: window + cadence + anchor, composed once.

        Every production consumer goes through this, mirroring m8's
        ``build_cohort_backend`` contract: ``generate_grid`` keeps its
        primitive signature (tests and purity want it), but nothing under
        ``abkit/`` outside this method may call it. A hand-copied argument
        list is exactly how a new planner knob gets silently dropped at eight
        call sites — and one of those sites passed ``timezone`` positionally,
        so inserting a parameter before ``tz`` would have re-bound it in
        silence. Pinned by ``tests/core/test_grid_factory_is_the_only_entry.py``.
        """
        from abkit.core.period_planner import generate_grid

        return generate_grid(
            self.start_ts,
            self.horizon_ts,
            self.cadence_segments(),
            tz=self.timezone,
            limit=limit,
            interval_anchor=self.interval_anchor,
        )

    @property
    def control(self) -> str:
        """THE baseline arm (m14 DEC-1): the declared ``assignment.control``,
        else the first declared variant.

        This property is the ONE place the positional convention is resolved.
        Seven sites used to spell ``variants[0]`` to mean "the control" and
        they do not fail the same way when the convention is wrong: the family
        factory below picks the wrong pairs (so the alphas are divided by a set
        nothing computed), ``readout.evaluate`` verdicts against the wrong
        baseline — and ``readout._srm_from_series`` fails **silently**, because
        every ``(metric, control, treatment)`` series lookup misses and the
        experiment reads ``srm_flag=False, srm_pvalue=None``: a broken
        assignment looks healthy. A knob that reaches none of its call sites is
        the m10 ``interval_anchor`` failure; a knob whose missed call site turns
        a safety gate quiet is worse, which is why this follows the
        ``grid()`` / ``contrast_pairs()`` precedent and is AST-gated
        (``tests/config/test_control_is_the_only_entry.py``).
        """
        return self.assignment.control or self.assignment.variants[0]

    @property
    def treatments(self) -> tuple[str, ...]:
        """The non-control arms in DECLARATION order.

        Declaration order, not "everything after the control": with a declared
        control in the middle of the list the arms before it are treatments
        too, and a slice would drop them from every verdict.
        """
        control = self.control
        return tuple(v for v in self.assignment.variants if v != control)

    @property
    def control_reorients_pairs(self) -> bool:
        """Does the DECLARED control differ from the positional convention?

        Lives here rather than at its one call site (the level-2 validator)
        for the same reason the resolver does: it is the other question about
        the positional convention, and answering it means reading
        ``variants[0]`` — the exact shape
        ``tests/config/test_control_is_the_only_entry.py`` forbids everywhere
        else. ``control:`` naming the first variant is the default written out
        and re-orients nothing, so it is deliberately False.
        """
        declared = self.assignment.control
        return declared is not None and declared != self.assignment.variants[0]

    def contrast_pairs(self) -> tuple[tuple[str, str], ...]:
        """THE experiment → variant-pair factory (m13 STAT-1b): the declared family.

        ``all_pairs`` reproduces ``combinations(variants, 2)`` exactly — same
        pairs, same order, so nothing about a pre-0.8.0 experiment moves.
        ``vs_control`` keeps only the pairs whose first element is the control,
        which is a prefix-ordered SUBSET of the same sequence: the shared rows
        keep their identity and their order.

        A DECLARED control (m14 DEC-1) re-*orients* the pairs that contain it
        so the baseline is always ``name_1``; it never adds or removes one, so
        the family size — and therefore the alpha divisor — is untouched. Under
        the default the re-orientation is a no-op **by construction**:
        ``combinations`` already emits ``variants[0]`` first in every pair that
        contains it. The sequence order is preserved even when it does bite, so
        a treatment pair keeps the position it had.

        Five call sites read this set — the analyze stage that PRODUCES the
        rows, and the four surfaces that filter persisted rows down to what is
        currently declared (report, dashboard, notify, and the alpha divisor).
        They must never disagree about family membership: a surface computing
        a wider family than the one the alphas paid for silently breaks the
        FWER claim, and one computing a narrower one drops rows nobody warned
        about. ``notify/dispatch.py`` predicted the extraction ("a fourth copy
        should force it"); STAT-1b is that fourth reason, and it arrives with a
        knob the copies could have resolved differently.

        Pinned by ``tests/config/test_contrast_pairs_is_the_only_entry.py``.
        """
        control = self.control
        if self.contrasts == "vs_control":
            return tuple((control, treatment) for treatment in self.treatments)
        return tuple(
            (control, a) if b == control else (a, b)
            for a, b in itertools.combinations(self.assignment.variants, 2)
        )

    def split_declared_rows(self, rows: Iterable[dict]) -> tuple[list[dict], list[dict]]:
        """Persisted rows split into ``(kept, dropped)`` by the declared family.

        The surfaces' row filter over :meth:`contrast_pairs` (m17 APP-1). Four
        readers (the report builder, the dashboard row, notifications, the
        explore session) each spelled it as a list comprehension.
        ``readout._filter_rows`` applies the same membership test inside its
        own single pass, where the declared-pair cause must stay exclusive of
        the other two. The rule is shared,
        but the reaction to ``dropped`` is not. Each surface owes its own loud
        line: the report counts per metric, the dashboard warns once, explore
        names :data:`UNDECLARED_PAIR_CAUSES`, notify is silent. So this
        returns both halves and words nothing.

        It is load-bearing on all four. ``readout._filter_rows`` drops rows by
        metric and ``method_config_id`` only, while the read-time BH/Holm
        family is built from EVERY informative row at a cutoff. A row left
        behind by a renamed arm, a re-oriented pair or a narrowed family would
        therefore tighten every member's threshold. ``str()`` because a
        warehouse driver can hand back a non-``str`` variant cell.
        """
        declared = set(self.contrast_pairs())
        kept: list[dict] = []
        dropped: list[dict] = []
        for row in rows:
            pair = (str(row["name_1"]), str(row["name_2"]))
            (kept if pair in declared else dropped).append(row)
        return kept, dropped

    def cadence_fits_horizon(self) -> bool:
        """Can the densest cadence step produce a cutoff inside the window?

        Two cheap accepts, then the planner as the authority — because with
        `interval_anchor` the answer is no longer a property of the step
        length alone.

        1. A whole-day step is measured in CALENDAR days, the space the
           planner steps in. Across a spring-forward a local day is 23h, and a
           seconds comparison would reject an ordinary one-day daily
           experiment ("cadence 1d is longer than the 82800s horizon") whose
           grid is byte-identical to what it always was.
        2. Any other step compares in seconds.
        3. If neither accepts, ENUMERATE. A step longer than the window can
           still land a cutoff inside it when the lattice is anchored
           elsewhere (`36h` steps off local midnight, a window opening at
           04:00 — the point at midnight+36h falls inside). Arithmetic cannot
           see that; the grid can. Only reached when the cheap checks say
           "too long", so the grid enumerated here is always tiny.
        """
        step = self.cadence_seconds_min()
        if step % DAY_SECONDS == 0:
            span_days = (
                as_local_datetime(self.horizon_ts).date() - as_local_datetime(self.start_ts).date()
            ).days
            if step // DAY_SECONDS <= span_days:
                return True
        elif step <= self.horizon_seconds():
            return True
        return any(not cutoff.is_horizon for cutoff in self.grid().cutoffs)

    def horizon_seconds(self) -> int:
        """Length of the full experiment window: ``[start_ts, horizon_ts)``.

        Measured between resolved instants, so a DST transition inside the
        window makes it legitimately 23h or 25h longer than a day count.
        """
        return int(round((self.horizon_instant() - self.start_instant()).total_seconds()))

    def cadence_canonical_json(self) -> str:
        """Canonical JSON for the ``_ab_experiments`` catalog (always a segment list)."""
        return json_dumps_sorted(
            [{"every": every, "until": until} for every, until in self.cadence_segments()]
        )

    def main_metrics(self) -> list[str]:
        return [c.metric for c in self.comparisons if c.is_main_metric]

    def declares_metric(self, metric: str) -> bool:
        """Does a comparison of this experiment bind ``metric``? (m11 DASH-4a)

        THE predicate behind ``abk run --metric``'s selection narrowing — and
        the one DASH-4's ``POST /api/run`` validates its optional ``metric``
        body field with, so the CLI and the dashboard cannot drift on what a
        valid per-metric target is. A metric binds at most once per experiment
        (:meth:`validate_comparisons`), so a true answer means exactly one
        comparison.
        """
        return any(comparison.metric == metric for comparison in self.comparisons)

    def get_comparison(self, metric: str) -> ComparisonConfig:
        for comparison in self.comparisons:
            if comparison.metric == metric:
                return comparison
        raise KeyError(f"no comparison for metric {metric!r} in experiment {self.name!r}")

    def catalog_record(
        self,
        path: str = "",
        effective_alpha: float | None = None,
        effective_correction: str | None = None,
        effective_guardrail_correction: str | None = None,
        readout_config_id: str | None = None,
        effective_secondary_correction: str | None = None,
    ) -> dict[str, Any]:
        """The flat ``_ab_experiments`` row (JSON fields canonical).

        ``effective_alpha``/``effective_correction``/
        ``effective_guardrail_correction`` are the project-resolved values the
        pipeline actually runs with (an unset experiment field falls back to
        the project default — the caller resolves). ``readout_config_id`` is
        the readout identity of THIS config, composed by the pipeline (m18 RO-3;
        the config layer must not import it).
        """
        return {
            "experiment": self.name,
            "description": self.description,
            "status": self.status,
            "is_actual": self.is_actual,
            # Resolved instants, not the raw local fields: every other
            # timestamp column in the warehouse is naive UTC, and a BI join
            # onto _ab_results.start_ts must line up rather than differ by the
            # timezone offset. `timezone` is right there to convert back.
            "start_ts": self.start_instant(),
            "horizon_ts": self.horizon_instant(),
            "unit_key": self.unit_key,
            "cadence": self.cadence_canonical_json(),
            # ISO, not str(): a `date` and a midnight `datetime` anchor
            # resolve to the same instant but stringify differently. The
            # column is INFORMATIONAL — hash `grid.anchor_ts`, never this
            # string, if something needs "did the lattice change?".
            "interval_anchor": (
                self.interval_anchor
                if isinstance(self.interval_anchor, str)
                else self.interval_anchor.isoformat()
            ),
            "data_lag_seconds": self.data_lag_seconds(),
            "timezone": self.timezone,
            "variants": json_dumps_sorted(self.assignment.variants),
            # m14 DEC-1: the RESOLVED baseline, not the declared field. The
            # column answers "which arm are these effects measured against",
            # and that question has an answer for every experiment — writing
            # NULL whenever the operator relied on the positional default would
            # make BI re-derive the convention from the `variants` JSON, which
            # is exactly the re-derivation `contrasts` was added to stop. NULL
            # therefore means one thing only: a row written before 0.9.0.
            "control": self.control,
            "expected_split": json_dumps_sorted(self.assignment.expected_split),
            "alpha": effective_alpha if effective_alpha is not None else self.alpha,
            "correction": (
                effective_correction if effective_correction is not None else self.correction
            ),
            "contrasts": self.contrasts,
            "sequential_enabled": self.sequential.enabled,
            "sequential_scheme": self.sequential.scheme,
            # m18 RO-3: the readout's inputs, so a BI reader of `_ab_readouts`
            # can see the rules a verdict was decided under.
            "stabilization_days": self.readout.stabilization_days,
            "guardrail_policy": self.readout.guardrail_policy,
            "guardrail_correction": (
                effective_guardrail_correction
                if effective_guardrail_correction is not None
                else self.guardrail_correction
            ),
            "secondary_correction": (
                effective_secondary_correction
                if effective_secondary_correction is not None
                else self.secondary_correction
            ),
            "readout_config_id": readout_config_id,
            "comparisons": json_dumps_sorted(
                [
                    {
                        "metric": c.metric,
                        "is_main_metric": c.is_main_metric,
                        "is_guardrail": c.is_guardrail,
                        "method": c.method.name,
                        "method_config_id": c.method.method_config_id,
                        # m18 RO-3: per comparison, hence here rather than a
                        # column. `min_effect` is null when undeclared (no
                        # FLAT verdict is possible then).
                        "desired_direction": c.desired_direction,
                        "min_effect": c.min_effect,
                    }
                    for c in self.comparisons
                ]
            ),
            "path": path,
            "tags": json_dumps_sorted(self.tags or []),
            "owner": self.owner,
            "external_id": self.external_id,
        }

    @classmethod
    def from_yaml_file(cls, path: Path) -> ExperimentConfig:
        """Load experiment configuration from a YAML file.

        Supports both flat and nested (``experiment: {...}``) structures.
        """
        import yaml

        if not path.exists():
            raise FileNotFoundError(f"Experiment config file not found: {path}")

        with open(path) as f:
            data = yaml.safe_load(f)

        if not data:
            raise ValueError(f"Empty experiment config file: {path}")

        if "experiment" in data and isinstance(data["experiment"], dict):
            data = data["experiment"]

        return cls.model_validate(data)
