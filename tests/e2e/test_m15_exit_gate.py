"""M15 MTH-5 — the exit gate (m15-implementation-plan.md §MTH-5, D10).

M15 adds methods and params and moves no existing identity. Proven against the
RELEASE, never against HEAD: ``_m15_baseline`` ran unchanged in a ``v0.13.1``
worktree and captured every registered method over fixed inputs, at its
defaults and at each non-default value of every param it declared. At HEAD:

1. every captured case reproduces — the ``TestResult`` field for field
   (discrete exact, floats at rel-1e-9), the ``method_config_id`` exactly, and
   every refusal is still that refusal;
2. the registry grew by exactly ``mann-whitney``;
3. each existing method's schema grew by exactly the declared params, appended
   LAST (``reference`` on the five mean/ratio methods) — so the capture's own
   case list is still every existing knob value, which the last test asserts
   rather than assumes.

The pipeline surfaces are reproduced against older releases by the m14 and
m18 gates, which run at HEAD in the same suite.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from _m15_baseline import _param_cases, capture_case

from abkit.stats import get_method_class
from abkit.stats.registry import available_methods

GOLDEN_PATH = Path(__file__).parent / "fixtures" / "methods_golden_0_13_1.json"
REL = 1e-9

#: The only registry name M15 adds.
ADDED_METHODS = {"mann-whitney"}
#: The only params M15 adds to an EXISTING method, per method.
MEAN_METHODS = ("t-test", "cuped-t-test", "paired-t-test", "paired-cuped-t-test", "ratio-delta")
ADDED_PARAMS = dict.fromkeys(MEAN_METHODS, ("reference",))


@pytest.fixture(scope="module")
def golden() -> dict:
    captured = json.loads(GOLDEN_PATH.read_text())
    assert captured["abkit_version"] == "0.13.1", "the golden must come from the release"
    return captured["methods"]


def _diff(old: Any, new: Any, path: str, failures: list[str]) -> None:
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new)):
            child = f"{path}.{key}"
            if key not in new:
                failures.append(f"GONE {child}")
            elif key not in old:
                failures.append(f"ADDED {child}")
            else:
                _diff(old[key], new[key], child, failures)
    elif isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            failures.append(f"LENGTH {path}: {len(old)} → {len(new)}")
            return
        for index, (a, b) in enumerate(zip(old, new, strict=True)):
            _diff(a, b, f"{path}[{index}]", failures)
    elif isinstance(old, bool) or isinstance(new, bool):
        if old is not new:
            failures.append(f"CHANGED {path}: {old!r} → {new!r}")
    elif isinstance(old, float) and isinstance(new, float):
        same = old == new or (math.isnan(old) and math.isnan(new))
        if not (same or math.isclose(old, new, rel_tol=REL, abs_tol=0.0)):
            failures.append(f"MOVED {path}: {old!r} → {new!r}")
    elif old != new:
        failures.append(f"CHANGED {path}: {old!r} → {new!r}")


def _cases(golden: dict) -> list[tuple[str, int]]:
    return [(name, i) for name, m in sorted(golden.items()) for i in range(len(m["cases"]))]


GOLDEN_CASES = _cases(json.loads(GOLDEN_PATH.read_text())["methods"])


@pytest.mark.parametrize(("name", "index"), GOLDEN_CASES, ids=lambda v: str(v))
def test_every_released_case_reproduces(golden, name, index):
    released = golden[name]["cases"][index]
    head = capture_case(name, released["params"])
    failures: list[str] = []
    _diff(released, head, f"{name}{released['params']}", failures)
    assert not failures, failures[:20]


def test_the_registry_grew_by_exactly_the_new_methods(golden):
    assert set(available_methods()) == set(golden) | ADDED_METHODS
    assert not ADDED_METHODS & set(golden)


@pytest.mark.parametrize("name", sorted(json.loads(GOLDEN_PATH.read_text())["methods"]))
def test_each_schema_grew_by_exactly_its_declared_params_last(golden, name):
    released = golden[name]["param_specs"]
    head = [spec.name for spec in get_method_class(name).param_specs]
    assert head == released + list(ADDED_PARAMS.get(name, ()))


def test_the_capture_still_covers_every_existing_knob_value(golden):
    """The golden's case list must be HEAD's enumeration minus the cases on
    added params — otherwise a knob value M15 touched could sit outside the
    capture and the reproduction above would be silent about it."""
    for name, released in golden.items():
        added = set(ADDED_PARAMS.get(name, ()))
        head_cases = [
            case for case in _param_cases(get_method_class(name)) if not set(case) & added
        ]
        assert head_cases == [case["params"] for case in released["cases"]], name
