"""m18 RO-4 — the reproduction capture, runnable at ``0.10.2`` AND at HEAD.

M18's posture (m18-implementation-plan.md §0.3) is that **nothing already
persisted moves**: no `_ab_results` row, no alpha, no verdict, and existing
tables change only additively. Proving that needs the surfaces captured from
the RELEASED code — comparing HEAD with HEAD proves nothing (the M10
window-golden lesson, restated by STAT-6 and DEC-6).

This module is that capture. It builds on ``_m14_baseline`` rather than
re-implementing it, which is only sound because that file — and
``tests/_helpers/`` — are byte-identical between ``v0.10.2`` and HEAD
(``git diff v0.10.2 HEAD -- tests/e2e/_m14_baseline.py tests/_helpers/``
touches only files this capture never imports), so the same seeded warehouse,
the same payloads and the same surface producers run in both trees. Every
entry point used here exists with the same signature at ``0.10.2``: the m14
ones plus ``notify.dispatch.load_experiment_readout`` — the function MCP
``get_readout`` and notifications call (checked against ``git show
v0.10.2:abkit/notify/dispatch.py``, not assumed).

Three captures, because M18's claim spans configurations, not just surfaces:

* ``two_arm`` — m14's two-arm experiment (daily, direct cohort, the default
  ``bonferroni``), every surface plus the readout DOOR.
* ``four_arm_bh`` — four arms under ``benjamini_hochberg``, every surface. A
  read-time family is where the readout's row set matters (RO-1(e)), so this is
  the capture the door's row-set change would show up in.
* ``declared`` — two arms with every readout input DECLARED off its default
  (``stabilization_days``, ``guardrail_policy: warn``, ``guardrail_correction:
  none``, a ``decrease`` metric, a ``min_effect``), a SUB-DAY cadence, the
  COPY cohort mode and ``holm``. The other two declare none of these, so on
  them RO-3's catalog additions are defaults a constant-writing emitter would
  reproduce; here each has a value only the config can supply.

Regenerating the golden (only ever from a released checkout — never HEAD)::

    git worktree add /tmp/abk-0102 v0.10.2
    cp tests/e2e/_m18_baseline.py /tmp/abk-0102/tests/e2e/
    .venv/bin/python /tmp/abk-0102/tests/e2e/_m18_baseline.py \\
        tests/e2e/fixtures/readout_golden_0_10_2.json

The payloads below are part of the golden's identity: editing one makes the
committed surface unreproducible, and the failure reads as a moved number.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent

#: The sub-day cadence of the ``declared`` capture: two looks a day over the
#: fourteen-day two-arm window. Coarse enough to keep the golden small, fine
#: enough that the SRM gate takes its anytime-valid (e-process) branch.
DECLARED_CADENCE = "12h"

#: Overrides that move every readout input off its default. ``ctr`` (the
#: guardrail) keeps ``increase``; ``conversion`` is declared ``decrease`` while
#: the treatment LIFTS it, so the readout must turn a significant rise into a
#: LOSE — a verdict the default direction cannot produce on this data.
DECLARED_READOUT = {"stabilization_days": 3.0, "guardrail_policy": "warn"}
DECLARED_MIN_EFFECT = 0.05


def _m14():
    if str(_HERE) not in sys.path:
        sys.path.insert(0, str(_HERE))
    import _m14_baseline

    return _m14_baseline


def declared_overrides() -> dict[str, Any]:
    m14 = _m14()
    comparisons = [json.loads(json.dumps(c)) for c in m14.COMPARISONS]
    comparisons[0]["min_effect"] = DECLARED_MIN_EFFECT
    comparisons[1]["desired_direction"] = "decrease"
    return {
        "name": "m18_declared",
        "cadence": DECLARED_CADENCE,
        "data_lag": "1h",
        "correction": "holm",
        "guardrail_correction": "none",
        "readout": dict(DECLARED_READOUT),
        "comparisons": comparisons,
        "assignment": {
            # the copy engine requires the bounds hook to be LIVE in the SQL
            "query": "SELECT user_id, variant, exposure_ts FROM assignments "
            "WHERE 1 = 1 {{ ab_added_filters }}",
            "variants": list(m14.TWO_ARMS),
            "expected_split": {arm: 0.5 for arm in m14.TWO_ARMS},
            "cohort_copy": {"enabled": True, "maturity_delay": "1d"},
        },
    }


#: Tables M18 did not add and a pipeline run writes, captured beside the m14
#: surface as SUMMARIES (verbatim they are 3.5 MB a capture). `_ab_tasks` is
#: left out: it holds the run's lock rows — wall-clock stamps and a status.
#:
#: The summary keeps the two properties a reproduction needs: WHICH rows exist
#: (a digest of their discrete key columns — exact strings, so a hash is safe)
#: and WHAT they hold (per group, the row count and the sum of every numeric
#: column, compared at rel-1e-9 like any float). A digest over the floats
#: themselves would demand a byte reproducibility IEEE-754 sums do not promise
#: across machines (M7 D13).
SUMMARIZED_TABLES = {
    "_ab_exposures": {"group": ("variant",), "keys": ("unit_id", "variant", "exposure_ts")},
    "_ab_unit_state": {
        "group": ("source_table", "day"),
        "keys": ("source_table", "column_set_id", "unit_id", "day"),
    },
}


def summarize(rows: list[dict], group: tuple[str, ...], keys: tuple[str, ...]) -> dict[str, Any]:
    import hashlib

    m14 = _m14()
    rows = [
        m14.jsonable({k: v for k, v in dict(r).items() if k not in m14.VOLATILE_COLUMNS})
        for r in rows
    ]
    present = [k for k in keys if rows and k in rows[0]]
    key_lines = sorted("|".join(str(r.get(k)) for k in present) for r in rows)
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        label = "|".join(str(row.get(g)) for g in group)
        bucket = groups.setdefault(label, {"rows": 0, "sums": {}})
        bucket["rows"] += 1
        for column, value in row.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                bucket["sums"][column] = bucket["sums"].get(column, 0.0) + float(value)
    return {
        "rows": len(rows),
        "columns": sorted(rows[0]) if rows else [],
        "key_digest": hashlib.sha256("\n".join(key_lines).encode("utf-8")).hexdigest(),
        "groups": groups,
    }


def capture_surface(arms: tuple[str, ...], **overrides: Any) -> dict[str, Any]:
    """m14's pipeline surface for one experiment, plus the readout door and the
    other tables that existed at ``0.10.2``."""
    from synthetic_ab import PROJECT

    from abkit.config import ExperimentConfig
    from abkit.notify.dispatch import load_experiment_readout

    m14 = _m14()
    seen: dict[str, Any] = {}
    original = m14.build_context

    def remembering(arm_tuple):  # noqa: ANN001 — cross-tree helper
        warehouse, tables = original(arm_tuple)
        seen["warehouse"], seen["tables"] = warehouse, tables
        return warehouse, tables

    m14.build_context = remembering
    try:
        surface = m14.capture_pipeline_surface(arms, **overrides)
    finally:
        m14.build_context = original
    # explore is M3/M14 territory, M18 does not touch it, and the m14 gate
    # already reproduces it — a second copy would only grow the golden
    surface.pop("explore")

    experiment = ExperimentConfig.model_validate(m14.experiment_payload(arms, **overrides))
    loaded = load_experiment_readout(experiment, seen["tables"], project=PROJECT)
    assert loaded is not None, "the door found nothing to read"
    door, door_rows = loaded
    surface["door"] = {"readout": m14.jsonable(door.to_dict()), "rows_read": len(door_rows)}
    rows = seen["warehouse"]._rows
    for table, shape in SUMMARIZED_TABLES.items():
        surface[table] = summarize(rows.get(table, []), shape["group"], shape["keys"])
    return surface


def capture_all() -> dict:
    import abkit

    m14 = _m14()
    return {
        "abkit_version": abkit.__version__,
        "two_arm": capture_surface(m14.TWO_ARMS),
        "four_arm_bh": capture_surface(m14.FOUR_ARMS, correction="benjamini_hochberg"),
        "declared": capture_surface(m14.TWO_ARMS, **declared_overrides()),
    }


if __name__ == "__main__":
    # pin `abkit` to THIS checkout (the m14 helper asserts where it resolved)
    sys.path.insert(0, str(_HERE))
    import _m14_baseline

    _m14_baseline._pin_abkit_to_this_checkout()
    destination = Path(sys.argv[1]).resolve()
    captured = capture_all()
    destination.write_text(json.dumps(captured, indent=1, sort_keys=True) + "\n")
    print(
        f"captured abkit {captured['abkit_version']} → {destination}: "
        + ", ".join(
            f"{name} {len(surface['_ab_results'])} rows"
            for name, surface in captured.items()
            if isinstance(surface, dict)
        )
    )
