"""m15 MTH-5 — the method-level capture, runnable at ``0.13.1`` AND at HEAD.

M15's posture (m15-implementation-plan.md D10) is that every addition is a new
identity — a new param value or a new registry name — so every identity that
existed at ``0.13.1`` computes exactly what it computed there. The pipeline
surfaces are already reproduced against a release by the m14 and m18 gates
(each green at HEAD, each from a release older than ``0.13.1``); what they do
not exercise is the methods themselves across their PARAMS — the place every
M15 WP changed code (the four kernels gained ``df``, the seed proxies became
``requires_samples``, the warning order in ``normal_test`` moved).

So this capture is every registered method at the capturing version, over
fixed synthetic inputs, at its defaults AND at every non-default value of each
param it declares (one at a time): the ``TestResult`` dict and the
``method_config_id``. A refusal (a quarantined branch, an inert combination) is
captured as its exception type, because a refusal that stops being one is a
moved number too. It imports only entry points whose signatures are identical
at ``0.13.1`` and HEAD (``available_methods``, ``get_method_class``,
``create_method``, the three containers).

Regenerating the golden (only ever from a released checkout — never HEAD)::

    git worktree add /tmp/abk-0131 v0.13.1
    cp tests/e2e/_m15_baseline.py /tmp/abk-0131/tests/e2e/
    .venv/bin/python /tmp/abk-0131/tests/e2e/_m15_baseline.py \\
        tests/e2e/fixtures/methods_golden_0_13_1.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent

ALPHA = 0.05
SEED = 20261213
#: Bootstrap draws come from this identity-EXCLUDED seed, so the capture is
#: deterministic without moving any `method_config_id`.
BOOT_PARAMS = {"seed": 7, "n_samples": 300}


def _inputs(kind: str, paired: bool):
    import numpy as np

    from abkit.stats.samples import Fraction, RatioSample, Sample

    rng = np.random.default_rng(SEED)
    n_1, n_2 = (60, 60) if paired else (60, 75)
    if kind == "fraction":
        return Fraction(count=130.0, nobs=1000.0, name="c"), Fraction(
            count=151.0, nobs=1040.0, name="t"
        )
    if kind == "ratio":
        den_1, den_2 = rng.integers(1, 9, n_1).astype(float), rng.integers(1, 9, n_2).astype(float)
        return (
            RatioSample(den_1 * rng.gamma(2.0, 1.0, n_1), den_1, name="c"),
            RatioSample(den_2 * rng.gamma(2.2, 1.0, n_2), den_2, name="t"),
        )
    strata = np.array(["a", "b", "c"])
    cov_1, cov_2 = rng.lognormal(0.0, 0.6, n_1), rng.lognormal(0.0, 0.6, n_2)
    if paired:
        cov_2 = cov_1.copy()
    value_1 = cov_1 * 0.8 + rng.lognormal(0.0, 0.7, n_1)
    value_2 = cov_2 * 0.8 + rng.lognormal(0.1, 0.7, n_2)
    cats_1 = strata[np.arange(n_1) % 3]
    cats_2 = cats_1.copy() if paired else strata[np.arange(n_2) % 3]
    return (
        Sample(value_1, cov_array=cov_1, categories_array=cats_1, name="c"),
        Sample(value_2, cov_array=cov_2, categories_array=cats_2, name="t"),
    )


def _param_cases(cls) -> list[dict[str, Any]]:
    """Defaults, then every non-default value of each declared param alone."""
    cases: list[dict[str, Any]] = [{}]
    for spec in cls.param_specs:
        if spec.name in {"seed", "max_block_bytes", "n_samples"}:
            continue
        if spec.choices:
            values = [v for v in spec.choices if v != spec.default]
        elif bool in spec.types and isinstance(spec.default, bool):
            values = [not spec.default]
        else:
            continue
        cases.extend({spec.name: value} for value in values)
    return cases


def capture_case(name: str, params: dict[str, Any]) -> dict[str, Any]:
    from abkit.stats import create_method, get_method_class

    cls = get_method_class(name)
    is_bootstrap = any(spec.name == "seed" for spec in cls.param_specs)
    full = {**(BOOT_PARAMS if is_bootstrap else {}), **params}
    try:
        method = create_method(name, alpha=ALPHA, params=full)
        sample_1, sample_2 = _inputs(cls.input_kind, cls.is_paired)
        result = method.from_samples(sample_1, sample_2)
    except Exception as exc:  # noqa: BLE001 — a refusal is part of the surface
        return {"params": params, "refused": type(exc).__name__}
    return {
        "params": params,
        "method_config_id": method.method_config_id,
        "result": json.loads(json.dumps(result.to_dict(), sort_keys=True, default=str)),
    }


def capture_all() -> dict[str, Any]:
    import abkit
    from abkit.stats import get_method_class
    from abkit.stats.registry import available_methods

    methods: dict[str, Any] = {}
    for name in sorted(available_methods()):
        cls = get_method_class(name)
        methods[name] = {
            "param_specs": [spec.name for spec in cls.param_specs],
            "cases": [capture_case(name, params) for params in _param_cases(cls)],
        }
    return {"abkit_version": abkit.__version__, "methods": methods}


if __name__ == "__main__":
    sys.path.insert(0, str(_HERE))
    import _m14_baseline

    _m14_baseline._pin_abkit_to_this_checkout()
    destination = Path(sys.argv[1]).resolve()
    captured = capture_all()
    destination.write_text(json.dumps(captured, indent=1, sort_keys=True) + "\n")
    cases = sum(len(m["cases"]) for m in captured["methods"].values())
    print(
        f"captured abkit {captured['abkit_version']} → {destination}: "
        f"{len(captured['methods'])} methods, {cases} cases"
    )
