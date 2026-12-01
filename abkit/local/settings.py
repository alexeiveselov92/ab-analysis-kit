"""The resolved comparison — "the team's rules" (m17 D8).

``method_settings`` turns one experiment comparison into the plain dict the
local path computes FROM: the method and its params, the identity hash, the
effective alpha the pipeline tests at, and the identity context a confirmatory
row was computed under (experiment, metric, pair orientation,
``min_units_per_arm``). The hosted door will sign this dict (APP-7b); the local
path carries it verbatim, so nothing here may depend on where it is computed.

``params`` are the DECLARED params, not the resolved ones: the pipeline derives
a resampling seed from ``params.get("n_samples", 1000)``, so a resolved default
written back here could move the seed the file is compared under.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from abkit.config import ExperimentConfig, MetricConfig, ProjectConfig
from abkit.config.experiment_config import ComparisonConfig
from abkit.local.errors import LocalError

#: bumped when a key's meaning changes; a reader refuses a newer format
SETTINGS_FORMAT = 1

REQUIRED_KEYS = (
    "format",
    "experiment",
    "metric",
    "metric_type",
    "method",
    "params",
    "method_config_id",
    "effective_alpha",
    "pairs",
    "min_units_per_arm",
    "uses_covariate",
    "has_stratum",
    "ci_kind",
)


def method_settings(
    experiment: ExperimentConfig,
    comparison: ComparisonConfig,
    metric: MetricConfig,
    project: ProjectConfig,
) -> dict[str, Any]:
    """One comparison, resolved the way ``abk run`` resolves it."""
    from abkit.pipeline.analyze import comparison_alpha, effective_alphas  # noqa: PLC0415
    from abkit.stats import get_method_class  # noqa: PLC0415

    method_cls = get_method_class(comparison.method.name)
    bound = comparison.method.bind()
    sequential = experiment.sequential.enabled and method_cls.supports_sequential
    lookback = comparison.method.covariate_lookback
    return {
        "format": SETTINGS_FORMAT,
        "experiment": experiment.name,
        "metric": metric.name,
        "metric_type": metric.type,
        "method": comparison.method.name,
        "params": dict(comparison.method.params),
        "method_config_id": comparison.method.method_config_id,
        "algorithm_version": int(method_cls.ALGORITHM_VERSION),
        "effective_alpha": comparison_alpha(comparison, effective_alphas(experiment, project)),
        "test_type": bound.params.get("test_type"),
        "desired_direction": comparison.desired_direction,
        "covariate_lookback": lookback,
        "uses_covariate": metric.columns.covariate is not None or lookback is not None,
        "has_stratum": metric.columns.stratum is not None,
        "pairs": [list(pair) for pair in experiment.contrast_pairs()],
        "control": experiment.control,
        "min_units_per_arm": project.limits.min_units_per_arm,
        "ci_kind": "always_valid" if sequential else "fixed",
    }


def check_settings(settings: dict[str, Any]) -> None:
    """Refuse a settings dict the local path cannot honour, naming why."""
    if not isinstance(settings, dict):
        raise LocalError("settings must be the dict method_settings / settings_for returns")
    missing = [key for key in REQUIRED_KEYS if key not in settings]
    if missing:
        raise LocalError(f"settings are missing {', '.join(missing)}")
    if settings["format"] != SETTINGS_FORMAT:
        raise LocalError(
            f"settings format {settings['format']!r} is not {SETTINGS_FORMAT} — "
            "they were made by a different abkit version"
        )
    pairs = settings["pairs"]
    if not (
        isinstance(pairs, list)
        and pairs
        and all(isinstance(p, list | tuple) and len(p) == 2 for p in pairs)
    ):
        raise LocalError("settings['pairs'] must be a non-empty list of [name_1, name_2]")
    if not isinstance(settings["params"], dict):
        raise LocalError("settings['params'] must be a dict")
    if isinstance(settings["min_units_per_arm"], bool) or not isinstance(
        settings["min_units_per_arm"], int
    ):
        raise LocalError("settings['min_units_per_arm'] must be an integer")
    alpha = settings["effective_alpha"]
    if isinstance(alpha, bool) or not isinstance(alpha, int | float) or not 0 < alpha < 1:
        raise LocalError("settings['effective_alpha'] must be a number in (0, 1)")
    if settings["ci_kind"] == "always_valid":
        raise LocalError(
            f"{settings['experiment']}/{settings['metric']} runs under the sequential "
            "(always-valid) mode, whose width is anchored at the series' first usable "
            "look — a single-cutoff file cannot reproduce it, so the local path refuses "
            "rather than report a fixed interval as if it were that one"
        )


def settings_for(project_root: str | Path, experiment: str, metric: str) -> dict[str, Any]:
    """The settings of one comparison, read from a project checkout."""
    from abkit.config import validate_project_configs  # noqa: PLC0415

    root = Path(project_root)
    try:
        project = ProjectConfig.from_yaml_file(root / "abkit_project.yml")
        experiments, metrics = validate_project_configs(root, project)
    except (OSError, ValueError) as exc:
        raise LocalError(f"{root}: {exc}") from exc
    by_name = {config.name: config for _, config in experiments}
    if experiment not in by_name:
        raise LocalError(f"no experiment {experiment!r} in {root}")
    exp = by_name[experiment]
    metric_config = {config.name: config for _, config in metrics}.get(metric)
    if metric_config is None:
        raise LocalError(f"no metric {metric!r} in {root}")
    return method_settings(exp, select_comparison(exp, metric), metric_config, project)


def select_comparison(experiment: ExperimentConfig, metric: str) -> ComparisonConfig:
    """The comparison on *metric* — at most one: the config refuses a metric
    referenced twice (``ExperimentConfig.validate_comparisons``)."""
    for comparison in experiment.comparisons:
        if comparison.metric == metric:
            return comparison
    raise LocalError(f"experiment {experiment.name!r} has no comparison on {metric!r}")


__all__ = [
    "REQUIRED_KEYS",
    "SETTINGS_FORMAT",
    "check_settings",
    "method_settings",
    "select_comparison",
    "settings_for",
]
