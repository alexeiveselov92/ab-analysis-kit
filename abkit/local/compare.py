"""``compare_file`` — the team's method, on the caller's machine (m17 D7/D10).

The computation is the pipeline's own: a file becomes the same
``MetricLoadResult`` ``load_metric`` builds, and the pairs run through
``pipeline.analyze.compare_pairs`` — the one per-pair body ``abk run`` uses.
Nothing here re-implements a test, a seed rule or the small-sample gate.

What comes back is an :class:`ExploratoryResult`, and that it is exploratory is
a FIELD, not a sentence: ``exploratory=True``, ``decision_valid=False``. A
breakdown nobody pre-registered is uncorrected for multiplicity, and the
confirmatory readout is the one ``abk run`` persists (D10).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from abkit.local.errors import LocalError
from abkit.local.files import UnitFile, join_covariate, read_unit_file, to_loaded
from abkit.local.settings import check_settings
from abkit.local.sidecar import Sidecar, file_digest, read_sidecar, sidecar_path

EXPLORATORY_NOTE = (
    "Exploratory: computed on this machine from a per-unit file, not corrected for "
    "multiplicity and not a decision. The confirmatory readout is the one `abk run` "
    "persists."
)

#: the row fields a reproduction must match, exactly or at REL_TOL
_DISCRETE = ("size_1", "size_2", "withheld", "reject")
_CONTINUOUS = ("effect", "pvalue", "left_bound", "right_bound")
REL_TOL = 1e-9
ABS_TOL = 1e-12

#: settings keys that decide the numbers — a reproduction is only claimed
#: when the file is compared under the SAME ones it was exported under
_IDENTITY_KEYS = (
    "experiment",
    "metric",
    "method",
    "params",
    "method_config_id",
    "effective_alpha",
    "pairs",
    "min_units_per_arm",
    "metric_type",
    "uses_covariate",
    "has_stratum",
)

#: the most distinct values ``compare_segments`` will split a file into
DEFAULT_MAX_SEGMENTS = 20


def _clean(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


@dataclass(frozen=True)
class PairResult:
    """One arm pair's numbers, or the pipeline's withheld outcome."""

    name_1: str
    name_2: str
    size_1: int
    size_2: int
    withheld: bool
    effect: float | None = None
    pvalue: float | None = None
    left_bound: float | None = None
    right_bound: float | None = None
    ci_length: float | None = None
    reject: bool | None = None
    value_1: float | None = None
    value_2: float | None = None
    warnings: tuple[str, ...] = ()

    @classmethod
    def from_outcome(cls, outcome: Any) -> PairResult:
        result = outcome.result
        warnings = tuple(outcome.warnings) + tuple(result.warnings if result else ())
        if result is None:
            return cls(
                name_1=outcome.name_1,
                name_2=outcome.name_2,
                size_1=outcome.size_1,
                size_2=outcome.size_2,
                withheld=True,
                warnings=warnings,
            )
        return cls(
            name_1=outcome.name_1,
            name_2=outcome.name_2,
            size_1=outcome.size_1,
            size_2=outcome.size_2,
            withheld=False,
            effect=_clean(result.effect),
            pvalue=_clean(result.pvalue),
            left_bound=_clean(result.left_bound),
            right_bound=_clean(result.right_bound),
            ci_length=_clean(result.ci_length),
            reject=bool(result.reject),
            value_1=_clean(result.value_1),
            value_2=_clean(result.value_2),
            warnings=warnings,
        )

    def numbers(self) -> dict[str, Any]:
        """The fields a reproduction is judged on."""
        return {key: getattr(self, key) for key in (*_DISCRETE, *_CONTINUOUS)}

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["warnings"] = list(self.warnings)
        return data


def persisted_numbers(row: dict[str, Any]) -> dict[str, Any]:
    """An ``_ab_results`` row's numbers in :meth:`PairResult.numbers` form."""
    withheld = bool(row.get("insufficient_data"))
    reject = row.get("reject")
    return {
        "size_1": int(row["size_1"]),
        "size_2": int(row["size_2"]),
        "withheld": withheld,
        "reject": None if withheld or reject is None else bool(reject),
        **{key: _clean(row.get(key)) for key in _CONTINUOUS},
    }


def numbers_match(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Discrete fields exactly, continuous ones at rel 1e-9 (the M9 parity rule)."""
    for key in _DISCRETE:
        if left.get(key) != right.get(key):
            return False
    for key in _CONTINUOUS:
        a, b = left.get(key), right.get(key)
        if a is None or b is None:
            if a is not b:
                return False
        # a p-value is compared RELATIVELY all the way down: an absolute floor
        # would call p=1e-30 and p=9e-13 the same, which is exactly the tail a
        # version skew moves. (Effects and bounds keep the floor: a near-zero
        # effect differs by a ULP in absolute terms between the two paths.)
        elif not math.isclose(a, b, rel_tol=REL_TOL, abs_tol=0.0 if key == "pvalue" else ABS_TOL):
            return False
    return True


def pair_key(name_1: str, name_2: str) -> str:
    return f"{name_1}|{name_2}"


@dataclass(frozen=True)
class ExploratoryResult:
    """A local comparison. Exploratory and not decision-valid, structurally."""

    settings: dict[str, Any]
    pairs: tuple[PairResult, ...]
    #: True/False only when the sidecar carries a CERTIFIED confirmatory row
    #: and the file was compared under the settings it was exported under
    reproduces_row: bool | None
    reproduces_note: str | None
    signature: str | None = None
    segment: dict[str, Any] | None = None
    #: None = not checked here; the key that can check it never leaves the
    #: server (D8), so a local result can only ever say "unchecked". Not an
    #: init field: a caller cannot construct a "verified" result.
    settings_verified: bool | None = field(default=None, init=False)
    exploratory: bool = field(default=True, init=False)
    decision_valid: bool = field(default=False, init=False)
    note: str = field(default=EXPLORATORY_NOTE, init=False)

    @property
    def method_config_id(self) -> str:
        return str(self.settings["method_config_id"])

    @property
    def algorithm_version(self) -> int:
        """This install's ``ALGORITHM_VERSION`` for the method."""
        from abkit.stats import get_method_class  # noqa: PLC0415

        return int(get_method_class(self.settings["method"]).ALGORITHM_VERSION)

    def to_dict(self) -> dict[str, Any]:
        return {
            "exploratory": self.exploratory,
            "decision_valid": self.decision_valid,
            "note": self.note,
            "method_config_id": self.method_config_id,
            "algorithm_version": self.algorithm_version,
            "settings_algorithm_version": self.settings.get("algorithm_version"),
            "settings": self.settings,
            "signature": self.signature,
            "settings_verified": self.settings_verified,
            "reproduces_row": self.reproduces_row,
            "reproduces_note": self.reproduces_note,
            "segment": self.segment,
            "pairs": [pair.to_dict() for pair in self.pairs],
        }


def _resolve_sidecar(
    path: Path, sidecar: Sidecar | dict | str | Path | bool | None
) -> Sidecar | None:
    if sidecar is False:
        return None
    if sidecar is None:
        return read_sidecar(path) if sidecar_path(path).is_file() else None
    if isinstance(sidecar, Sidecar):
        return sidecar
    if isinstance(sidecar, dict):
        return Sidecar.from_dict(sidecar)
    if sidecar is True:
        return read_sidecar(path)
    return read_sidecar(sidecar)


def _resolve_settings(settings: dict | None, sidecar: Sidecar | None) -> dict[str, Any]:
    if settings is None:
        if sidecar is None:
            raise LocalError(
                "no settings: pass the comparison's settings (settings_for, or the "
                "hosted get_method_settings) or a file with its sidecar"
            )
        settings = sidecar.settings
    check_settings(settings)
    from abkit.stats import create_method  # noqa: PLC0415

    try:
        bound = create_method(
            settings["method"],
            alpha=float(settings["effective_alpha"]),
            params=dict(settings["params"]),
        )
    except Exception as exc:  # noqa: BLE001 - the stats factory's own refusals
        raise LocalError(f"the settings' method does not build here: {exc}") from exc
    if bound.method_config_id != settings["method_config_id"]:
        # An integrity and version-skew check — never an anti-substitution
        # guarantee: the id is a pure function of (name, params), so it cannot
        # see a changed alpha or direction (D8, review #8).
        raise LocalError(
            "the settings' method_config_id does not match the method they name on this "
            "install — the dict was edited, or this abkit computes that method "
            "differently from the one that issued it (check the version)"
        )
    if bound.input_kind != settings["metric_type"]:
        raise LocalError(
            f"method {settings['method']!r} takes a {bound.input_kind!r} metric, the "
            f"settings say {settings['metric_type']!r}"
        )
    return settings


def _seed_for(
    settings: dict[str, Any], end_ts: datetime | None, extra: tuple[Any, ...] = ()
) -> Callable[[str, str, Any], int] | None:
    if end_ts is None:
        return None
    from abkit.stats import derive_seed  # noqa: PLC0415

    def seed_for(name_1: str, name_2: str, n_samples: Any) -> int:
        return derive_seed(
            settings["experiment"], settings["metric"], name_1, name_2, end_ts, n_samples, *extra
        )

    return seed_for


def pairs_from_file(
    unit_file: UnitFile,
    settings: dict[str, Any],
    sidecar: Sidecar | None,
    seed_extra: tuple[Any, ...] = (),
    *,
    columns: dict[str, str] | None = None,
    stratum_type: str | None = None,
    covariate_file: str | Path | None = None,
) -> tuple[PairResult, ...]:
    from abkit.pipeline.analyze import AnalyzeError, compare_pairs  # noqa: PLC0415

    pairs = [tuple(pair) for pair in settings["pairs"]]
    variants = list(dict.fromkeys(name for pair in pairs for name in pair))
    names = columns if columns is not None else (sidecar.columns if sidecar else None)
    if covariate_file is not None:
        if not settings["uses_covariate"]:
            raise LocalError("covariate_file given, but this comparison uses no covariate")
        spec = (sidecar.covariate_from if sidecar else None) or {}
        names = dict(names or {})
        unit_file = join_covariate(
            unit_file,
            read_unit_file(covariate_file),
            unit_column=names.get("unit", "unit"),
            covariate_column=names.setdefault("covariate", "covariate"),
            pre_unit=spec.get("unit", names.get("unit", "unit")),
            pre_variant=spec.get("variant", names.get("variant", "variant")),
            pre_value=spec.get("value", names.get("value", "value")),
        )
    resolved_type = stratum_type or (sidecar.stratum_type if sidecar else None)
    if settings["has_stratum"] and resolved_type is None and unit_file.path.suffix == ".csv":
        # A CSV holds the stratum as text, and np.unique SORTS strata — "10" < "2"
        # — so guessing "str" silently re-draws a stratified resample.
        raise LocalError(
            "this comparison is stratified and a CSV stores the stratum as text — pass "
            "stratum_type ('int', 'float', 'str' or 'bool'; the stratum column's type "
            "in the warehouse), or save the data as Parquet"
        )
    if (
        settings["uses_covariate"]
        and covariate_file is None
        and (names or {}).get("covariate", "covariate") not in unit_file.columns
    ):
        raise LocalError(
            "this comparison uses a CUPED covariate and the file has no covariate "
            "column — pass covariate_file= (the pre-period query's result)"
        )
    loaded = to_loaded(
        unit_file,
        metric=settings["metric"],
        metric_type=settings["metric_type"],
        variants=variants,
        columns=names,
        with_covariate=bool(settings["uses_covariate"]),
        with_stratum=bool(settings["has_stratum"]),
        stratum_type=resolved_type or "str",
    )
    from abkit.stats import StatsError  # noqa: PLC0415

    try:
        outcomes = compare_pairs(
            method_name=settings["method"],
            params=settings["params"],
            alpha=float(settings["effective_alpha"]),
            pairs=pairs,
            min_units=int(settings["min_units_per_arm"]),
            loaded=loaded,
            seed_for=_seed_for(settings, sidecar.end_ts if sidecar else None, seed_extra),
        )
    except StatsError as exc:
        raise LocalError(f"the method refused this file: {exc}") from exc
    except AnalyzeError as exc:
        hint = (
            " — a resampling method draws its seed from the cutoff, which only the "
            "sidecar records"
            if "seed" in str(exc)
            else ""
        )
        raise LocalError(f"{exc}{hint}") from exc
    return tuple(PairResult.from_outcome(outcome) for outcome in outcomes)


def _reproduction(
    path: Path,
    pairs: Sequence[PairResult],
    settings: dict[str, Any],
    sidecar: Sidecar | None,
    columns: dict[str, str] | None,
) -> tuple[bool | None, str | None]:
    """Does this file, under its own sidecar, give the numbers the export recorded?

    A SELF-CONSISTENCY check of a file + sidecar pair, both of which live on the
    caller's machine and neither of which is signed: True means "this install,
    on this unchanged file, computes what ``abk export`` recorded from the
    persisted row", False means it computes something else (an install or
    version difference). It is not evidence about the warehouse, and anything
    that could make it vacuous — a changed file, other settings, remapped
    columns — answers None instead.
    """
    if sidecar is None:
        return None, "no sidecar — nothing to reproduce"
    if sidecar.rows is None:
        return None, sidecar.rows_note or "the export certified no confirmatory row"
    if sidecar.file_sha256 is None or file_digest(path) != sidecar.file_sha256:
        return None, "the file is not the one the export wrote (its digest differs)"
    if columns is not None and columns != sidecar.columns:
        return None, "the file was read with other columns than the export wrote"
    if any(settings.get(k) != sidecar.settings.get(k) for k in _IDENTITY_KEYS):
        return None, "compared under settings other than the exported row's"
    for pair in pairs:
        expected = sidecar.rows.get(pair_key(pair.name_1, pair.name_2))
        if expected is None or not numbers_match(pair.numbers(), expected):
            return False, (
                f"{pair.name_1} vs {pair.name_2}: the unchanged file, under the settings it "
                "was exported with, gives other numbers than the export recorded — this "
                "install computes the method differently (check the abkit version), or "
                "the sidecar's recorded rows were edited"
            )
    return True, None


def _signature(given: str | None, settings: dict[str, Any], sidecar: Sidecar | None) -> str | None:
    """The signature to carry: the caller's, else the sidecar's — but only when
    the sidecar's signature is OVER these settings (an altered dict must not
    keep a signature it was never issued with)."""
    if given is not None:
        return given
    if sidecar is not None and sidecar.signature and sidecar.settings == settings:
        return sidecar.signature
    return None


def compare_file(
    path: str | Path,
    settings: dict[str, Any] | None = None,
    *,
    sidecar: Sidecar | dict | str | Path | bool | None = None,
    signature: str | None = None,
    columns: dict[str, str] | None = None,
    stratum_type: str | None = None,
    covariate_file: str | Path | None = None,
) -> ExploratoryResult:
    """Compare every declared arm pair in a per-unit file.

    *settings* default to the sidecar's; *sidecar* defaults to
    ``<path>.abk.json`` when it exists (``False`` ignores it). A resampling
    method needs the sidecar: its seed is derived from the cutoff exactly as
    ``abk run`` derives it. *signature* is carried verbatim (D8). *columns*
    maps a canonical name (``unit``, ``variant``, a role, ``covariate``,
    ``stratum``) to a file column of another name; *stratum_type* (``int``,
    ``float``, ``str``, ``bool``) says how to read a CSV's strata — both
    default to the sidecar's. *covariate_file* is a pre-period render's result
    (``get_unit_query``'s ``preperiod_sql``), joined on as the CUPED covariate
    by the pipeline's rule. *signature* defaults to the sidecar's.
    """
    path = Path(path)
    resolved_sidecar = _resolve_sidecar(path, sidecar)
    resolved = _resolve_settings(settings, resolved_sidecar)
    pairs = pairs_from_file(
        read_unit_file(path),
        resolved,
        resolved_sidecar,
        columns=columns,
        stratum_type=stratum_type,
        covariate_file=covariate_file,
    )
    reproduces, note = _reproduction(path, pairs, resolved, resolved_sidecar, columns)
    return ExploratoryResult(
        settings=resolved,
        pairs=pairs,
        reproduces_row=reproduces,
        reproduces_note=note,
        signature=_signature(signature, resolved, resolved_sidecar),
    )


def compare_segments(
    path: str | Path,
    settings: dict[str, Any] | None = None,
    *,
    column: str,
    sidecar: Sidecar | dict | str | Path | bool | None = None,
    signature: str | None = None,
    max_segments: int = DEFAULT_MAX_SEGMENTS,
    columns: dict[str, str] | None = None,
    stratum_type: str | None = None,
    covariate_file: str | Path | None = None,
) -> list[ExploratoryResult]:
    """:func:`compare_file` once per distinct value of *column*.

    More distinct values than *max_segments* is refused, never truncated: a
    subset of segments reads as the whole breakdown. Each segment's resampling
    seed adds the segment to the row identity, so two segments never share a
    draw; no segment claims to reproduce a confirmatory row.
    """
    path = Path(path)
    resolved_sidecar = _resolve_sidecar(path, sidecar)
    resolved = _resolve_settings(settings, resolved_sidecar)
    unit_file = read_unit_file(path)
    values = unit_file.column(column)
    distinct = sorted(set(map(str, values)))
    if len(distinct) > max_segments:
        raise LocalError(
            f"{column!r} has {len(distinct)} distinct values, over max_segments="
            f"{max_segments} — group it first, or raise the limit knowingly"
        )
    results = []
    for segment in distinct:
        subset = unit_file.subset([str(v) == segment for v in values])
        pairs = pairs_from_file(
            subset,
            resolved,
            resolved_sidecar,
            seed_extra=(f"segment:{column}={segment}",),
            columns=columns,
            stratum_type=stratum_type,
            covariate_file=covariate_file,
        )
        results.append(
            ExploratoryResult(
                settings=resolved,
                pairs=pairs,
                reproduces_row=None,
                reproduces_note="a segment is not a confirmatory row",
                signature=_signature(signature, resolved, resolved_sidecar),
                segment={"column": column, "value": segment, "rows": subset.row_count},
            )
        )
    return results


__all__ = [
    "DEFAULT_MAX_SEGMENTS",
    "EXPLORATORY_NOTE",
    "ExploratoryResult",
    "PairResult",
    "compare_file",
    "compare_segments",
    "numbers_match",
    "pair_key",
    "pairs_from_file",
    "persisted_numbers",
]
