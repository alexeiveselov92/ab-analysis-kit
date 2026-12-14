"""
Project configuration models.

Defines configuration structure for abkit_project.yml.
"""

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ProjectPathsConfig(BaseModel):
    """
    Project directory paths configuration.

    Attributes:
        experiments: Directory containing experiment YAML files
        metrics: Directory containing metric YAML files
        sql: Directory containing SQL query files
        audiences: Directory containing audience YAML files (optional)
    """

    experiments: str = Field(default="experiments", description="Experiments directory")
    metrics: str = Field(default="metrics", description="Metrics directory")
    sql: str = Field(default="sql", description="SQL files directory")
    audiences: str = Field(
        default="audiences", description="Audiences directory (optional; who a change reaches)"
    )


class ProjectTablesConfig(BaseModel):
    """Internal table names (the six ``_ab_*`` tables).

    Overrides are NOT supported yet: the internal-tables mixins are keyed by
    the canonical constants, so a renamed table would split the read and
    write paths. The block exists (and validates) so the config surface is
    stable when renaming lands. Per-experiment source reference does not need
    this — see ``AssignmentConfig.cohort_copy``; unblocking table-name
    overrides generally remains future work (m8-implementation-plan.md §0.4.2).
    """

    experiments: str = Field(default="_ab_experiments")
    exposures: str = Field(default="_ab_exposures")
    unit_state: str = Field(default="_ab_unit_state")
    results: str = Field(default="_ab_results")
    aa_runs: str = Field(default="_ab_aa_runs")
    tasks: str = Field(default="_ab_tasks")

    @model_validator(mode="after")
    def reject_overrides(self) -> "ProjectTablesConfig":
        for name, field in type(self).model_fields.items():
            if getattr(self, name) != field.default:
                raise ValueError(
                    f"tables.{name}: internal table name overrides are not "
                    "supported yet (the _ab_* names are canonical)"
                )
        return self


class ProjectTimeoutsConfig(BaseModel):
    """
    Default timeout values for operations (in seconds).

    Attributes:
        load: Timeout for exposure/metric loading operations
        compute: Timeout for the statistical compute stage (also the run-lock
            staleness threshold)
    """

    load: int = Field(default=3600, description="Load timeout (seconds)")
    compute: int = Field(default=7200, description="Compute timeout (seconds)")

    @field_validator("load", "compute")
    @classmethod
    def validate_timeout(cls, v: int) -> int:
        """Validate timeout value."""
        if v < 1:
            raise ValueError("Timeout must be at least 1 second")
        if v > 86400:  # 24 hours
            raise ValueError("Timeout cannot exceed 24 hours (86400 seconds)")
        return v


#: The method each metric type is planned with when neither an experiment nor
#: ``statistics.method_defaults`` names one (m17 APP-2).
BUILTIN_METHOD_DEFAULTS: dict[str, dict[str, Any]] = {
    "sample": {"name": "t-test"},
    "fraction": {"name": "z-test"},
    "ratio": {"name": "ratio-delta"},
}


class ProjectStatisticsConfig(BaseModel):
    """Project-wide statistical defaults (experiment fields override).

    ``alpha``/``correction`` feed the inspectable two-tier scheme
    (declarative-config.md §6); ``aa_fpr_budget`` colours the A/A matrix
    (M4); nothing here enters ``method_config_id``.
    """

    alpha: float = Field(default=0.05, description="Default significance level")
    test_type: Literal["relative", "absolute"] = Field(default="relative")
    correction: Literal["none", "bonferroni", "benjamini_hochberg", "holm"] = Field(
        default="bonferroni",
        description=(
            "Default multiple-testing correction. 'bonferroni' is the compute-time "
            "two-tier scheme; 'benjamini_hochberg' (FDR) and 'holm' (FWER) are "
            "read-time family rules that leave the compute-time alpha raw"
        ),
    )
    guardrail_correction: Literal["inherit", "none"] = Field(
        default="inherit",
        description=(
            "m13 D8: how a guardrail's alpha is resolved. 'inherit' (default, "
            "pre-0.8.0 behaviour) shares the secondary tier's budget; 'none' "
            "tests guardrails at the RAW alpha and drops them from the secondary "
            "divisor. Opt-in because it moves persisted numbers"
        ),
    )
    secondary_correction: Literal["inherit", "none"] = Field(
        default="inherit",
        description=(
            "How the OTHER metrics' alpha (neither main nor guardrail) is resolved. "
            "'inherit' (default) shares the corrected tier; 'none' tests them at the "
            "RAW alpha and drops them from the divisor, so tracking many exploratory "
            "metrics no longer costs the safety metrics their power. Opt-in: an "
            "uncorrected metric's 'clear change' is a 1-in-20 false alarm each"
        ),
    )
    power: float = Field(default=0.8, description="Default target power for MDE")
    method_defaults: dict[Literal["fraction", "sample", "ratio"], dict[str, Any]] = Field(
        default_factory=dict,
        description=(
            "m17 APP-2: the method a metric of each type is planned with when no "
            "experiment names one (`{name, params}` per type). Read by the draft "
            "planner and candidate ranking only — it touches no hash and no run"
        ),
    )
    aa_fpr_budget: float | None = Field(
        default=None,
        description="A/A false-positive budget the validate matrix colours against",
    )

    @field_validator("method_defaults")
    @classmethod
    def validate_method_defaults(cls, v: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Each default must be a method the registry can build, as written.

        Imported here, not at module scope: this module is loaded by every
        command, and the stats core is not.
        """
        from abkit.config.method_config import MethodConfig

        for metric_type, spec in v.items():
            try:
                # `bind` is the registry build — instantiation IS validation
                # (method_config.py), so an unknown name or a bad param is
                # refused here, at load, not at the first plan.
                method = MethodConfig.model_validate(spec).bind()
            except Exception as exc:
                raise ValueError(f"statistics.method_defaults.{metric_type}: {exc}") from exc
            # The level-2 rule a comparison gets (validator.py), applied to the
            # default: a `fraction` default that takes `sample` input would
            # load here and fail every draft that inherits it.
            if method.input_kind != metric_type:
                raise ValueError(
                    f"statistics.method_defaults.{metric_type}: '{method.name}' takes "
                    f"{method.input_kind} input, not {metric_type}"
                )
        return v

    def method_for(self, metric_type: str) -> dict[str, Any]:
        """The ``{name, params}`` a metric of *metric_type* is planned with.

        The project's ``method_defaults`` entry, else the built-in default for
        the type (the method ``abk init``'s examples use for it).
        """
        spec = self.method_defaults.get(metric_type)  # type: ignore[call-overload]
        if spec is not None:
            return dict(spec)
        return dict(BUILTIN_METHOD_DEFAULTS[metric_type])

    @model_validator(mode="before")
    @classmethod
    def reject_experiment_level_keys(cls, data: Any) -> Any:
        """`contrasts` is an EXPERIMENT declaration and has no project default.

        Every neighbour in this block (`alpha`, `correction`,
        `guardrail_correction`) does have one, so writing `contrasts:` here is
        the natural mistake — and pydantic's default `extra="ignore"` would
        accept it and change nothing at all. m13 D16 deliberately keeps the
        contrast set out of this block: the family a surface reads must never
        depend on whether that surface resolved a project default. A silent
        no-op would make that decision look like a bug in the engine.
        """
        if isinstance(data, dict) and "contrasts" in data:
            raise ValueError(
                "contrasts is declared per EXPERIMENT, not project-wide (m13 D16) "
                "— move `contrasts: …` into the experiment YAML"
            )
        return data

    @field_validator("alpha", "power")
    @classmethod
    def validate_fraction(cls, v: float) -> float:
        if not 0.0 < v < 1.0:
            raise ValueError(f"must be a fraction in (0, 1), got {v}")
        return v

    @field_validator("aa_fpr_budget")
    @classmethod
    def validate_budget(cls, v: float | None) -> float | None:
        if v is not None and not 0.0 < v <= 1.0:
            raise ValueError(f"aa_fpr_budget must be a fraction in (0, 1], got {v}")
        return v


class ProjectLimitsConfig(BaseModel):
    """Look-count and small-sample gates (cumulative-intervals.md §6.1).

    ``max_looks`` is the ONE hard cadence gate (there is deliberately no time
    floor); ``warn_looks`` triggers the peeking warning without
    ``sequential.enabled``; ``min_units_per_arm`` drives the
    ``insufficient_data`` demotion (row written, inference withheld).
    """

    max_looks: int = Field(default=5000, description="Planned looks above this = config error")
    warn_looks: int = Field(
        default=100, description="Looks above this without sequential = peeking warning"
    )
    min_units_per_arm: int = Field(
        default=100, description="Below this the row is demoted to insufficient_data"
    )

    @field_validator("max_looks", "warn_looks", "min_units_per_arm")
    @classmethod
    def validate_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError(f"must be at least 1, got {v}")
        return v


class ProjectComputeConfig(BaseModel):
    """Compute backend selection. v1 ships recompute only; ``incremental`` is
    the v2 path gated behind ``abk verify-incremental`` (cumulative-intervals §4)."""

    mode: Literal["recompute"] = Field(
        default="recompute",
        description="v1: full-window recompute (the golden reference). "
        "'incremental' arrives in v2 behind verify-incremental.",
    )
    incremental_reads: bool = Field(
        default=False,
        description="m9 WP4 opt-in: closed-form, non-stratified comparisons "
        "read per-unit cumulative moments from _ab_unit_state instead of "
        "re-scanning the fact table (any state gap falls back to recompute). "
        "Documented limitation: an event backfilled into an already-"
        "materialized day LATER than data_lag is frozen in day state (the "
        "recompute default would still pick it up at future cutoffs) — set "
        "data_lag to your real ingestion SLA; `abk run --full-refresh` "
        "re-materializes and recomputes a backfilled window. Distinct from "
        "`mode` (the reserved v2 backend selector): this flag changes HOW a "
        "number is computed, never the number. Experiments override via "
        "their own `incremental_reads`. Default false — not because the path "
        "is unproven (`abk verify-incremental` reconciles it at rel-1e-9 and "
        "any state gap falls back to recompute on its own), but because the "
        "one thing it cannot defend against is a backfill later than your "
        "data_lag, which is a property of YOUR ingestion SLA. `abk run` says "
        "so when the flag is unset and the fast path would pay off; writing "
        "it explicitly either way records the decision and silences that.",
    )


class ProjectConfig(BaseModel):
    """
    Project configuration loaded from abkit_project.yml.

    Example YAML:
        ```yaml
        name: "my_ab_project"
        version: "1.0"

        paths:
          experiments: "experiments"
          metrics: "metrics"
          sql: "sql"

        statistics:
          alpha: 0.05
          test_type: relative
          correction: bonferroni
          power: 0.8

        limits:
          max_looks: 5000
          warn_looks: 100
          min_units_per_arm: 100

        timeouts:
          load: 3600
          compute: 7200

        default_profile: "clickhouse_prod"
        ```
    """

    name: str = Field(..., description="Project name")
    version: str = Field(default="1.0", description="Project version")
    paths: ProjectPathsConfig = Field(
        default_factory=ProjectPathsConfig, description="Directory paths"
    )
    tables: ProjectTablesConfig = Field(
        default_factory=ProjectTablesConfig, description="Default table names"
    )
    timeouts: ProjectTimeoutsConfig = Field(
        default_factory=ProjectTimeoutsConfig, description="Operation timeouts"
    )
    statistics: ProjectStatisticsConfig = Field(
        default_factory=ProjectStatisticsConfig, description="Statistical defaults"
    )
    limits: ProjectLimitsConfig = Field(
        default_factory=ProjectLimitsConfig, description="Look-count / small-n gates"
    )
    compute: ProjectComputeConfig = Field(
        default_factory=ProjectComputeConfig, description="Compute backend"
    )
    default_profile: str = Field(..., description="Default database profile")

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        """Validate project name."""
        if not v:
            raise ValueError("Project name cannot be empty")
        # Allow alphanumeric, underscore, dash, space
        if not all(c.isalnum() or c in ("_", "-", " ") for c in v):
            raise ValueError(
                "Project name can only contain alphanumeric characters, "
                "underscores, dashes, and spaces"
            )
        return v

    @classmethod
    def from_yaml_file(cls, path: Path) -> "ProjectConfig":
        """
        Load project configuration from YAML file.

        Args:
            path: Path to abkit_project.yml

        Returns:
            ProjectConfig instance

        Raises:
            FileNotFoundError: If file doesn't exist
            ValueError: If YAML is invalid
        """
        import yaml

        if not path.exists():
            raise FileNotFoundError(f"Project config file not found: {path}")

        with open(path) as f:
            data = yaml.safe_load(f)

        if not data:
            raise ValueError(f"Empty project config file: {path}")

        return cls.model_validate(data)
