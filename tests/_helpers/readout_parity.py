"""The persisted readout snapshot vs an INDEPENDENT live ``evaluate()`` call.

Shared by the m18 RO-1 tests and the M18 exit gate, so the two compare the
tables the same way. Independent means: the row set is rebuilt here from
``load_results`` + the declared-pair split, never taken from
``readout_snapshot`` (which would compare the code with itself).
"""

from __future__ import annotations

import json
import math

from synthetic_ab import PROJECT

from abkit.pipeline.readout import composed_significance_by_row, evaluate
from abkit.pipeline.readout_snapshot import readout_config_id


def live_rows(experiment, tables) -> list[dict]:
    """The live doors' row set, rebuilt here rather than imported."""
    kept, _ = experiment.split_declared_rows(tables.load_results(experiment.name))
    return kept


def close(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=0.0)


def assert_snapshot_matches_live(experiment, tables, project=PROJECT) -> int:
    """Field-for-field, every look, against ``evaluate(rows ≤ look)``.

    Returns the number of decisive main verdicts seen, so a caller can prove
    the fixture was not all-INCONCLUSIVE (a parity check over one word is a
    weak one).
    """
    rows = live_rows(experiment, tables)
    looks = sorted({row["end_ts"] for row in rows if declared(experiment, row)})
    readouts, rollups = tables.load_readout_snapshot(experiment.name)
    assert looks, "the fixture computed nothing"
    assert sorted({r["end_ts"] for r in rollups}) == looks
    assert sorted({r["end_ts"] for r in readouts}) == looks

    pairs = experiment.contrast_pairs()
    config_id = readout_config_id(experiment, project)
    configured = {c.metric: c.method.method_config_id for c in experiment.comparisons}
    roles = {
        c.metric: "main" if c.is_main_metric else "guardrail" if c.is_guardrail else "secondary"
        for c in experiment.comparisons
    }
    significance = composed_significance_by_row(experiment, rows, project=project)
    decisive = 0
    for look in looks:
        live = evaluate(experiment, [r for r in rows if r["end_ts"] <= look], project=project)
        at_look = {
            (r["metric"], r["name_1"], r["name_2"]): r for r in readouts if r["end_ts"] == look
        }
        # the grain: every comparison × every declared pair, nothing else
        assert set(at_look) == {(c.metric, *pair) for c in experiment.comparisons for pair in pairs}
        # every row, not only the main metric's: which series it describes,
        # its role, its pair's role (read off the live verdict for that pair)
        # and the composed significance of ITS row at this look
        pair_role = {(v.name_1, v.name_2): v.role for v in live.verdicts}
        for (metric, name_1, name_2), row in at_look.items():
            assert row["readout_config_id"] == config_id
            assert row["method_config_id"] == configured[metric], (metric, look)
            assert row["comparison_role"] == roles[metric], (metric, look)
            if (name_1, name_2) in pair_role:
                assert row["pair_role"] == pair_role[(name_1, name_2)], (name_1, name_2)
            assert row["significant"] == significance.get((metric, name_1, name_2, look)), (
                metric,
                name_1,
                name_2,
                look,
            )
        for verdict in live.verdicts:
            row = at_look[(verdict.metric, verdict.name_1, verdict.name_2)]
            assert row["comparison_role"] == "main"
            assert row["pair_role"] == verdict.role
            assert row["verdict"] == verdict.verdict
            assert row["verdict_end_ts"] == verdict.end_ts
            assert bool(row["judged"]) == verdict.judged
            assert bool(row["family_divergence"]) == verdict.family_divergence
            assert json.loads(row["rationale"]) == list(verdict.rationale)
            assert json.loads(row["caveats"]) == list(verdict.caveats)
            assert close(row["pair_mde"], verdict.mde)
            assert close(row["min_effect"], verdict.min_effect)
            if verdict.end_ts == look:
                # an independent check of the per-row significance: the
                # verdict's own `significant` is read off the same family at
                # its latest row, so the two must agree whenever that row IS
                # this look (NULL only when the row was not informative)
                assert row["significant"] in (verdict.significant, None)
                if row["significant"] is None:
                    assert not verdict.significant
            decisive += verdict.verdict != "INCONCLUSIVE"
            for status in verdict.guardrails:
                guard = at_look[(status.metric, verdict.name_1, verdict.name_2)]
                assert guard["comparison_role"] == "guardrail"
                assert bool(guard["guardrail_regressed"]) == status.regressed
        persisted_rollups = {r["metric"]: r for r in rollups if r["end_ts"] == look}
        assert set(persisted_rollups) == {r.metric for r in live.rollups}
        for rollup in live.rollups:
            row = persisted_rollups[rollup.metric]
            assert row["leader"] == rollup.leader
            assert row["separation"] == rollup.separation
            for field in ("indistinguishable", "losers", "guardrail_regressed"):
                assert json.loads(row[field]) == list(getattr(rollup, field)), field
            assert json.loads(row["rationale"]) == list(rollup.rationale)
            assert json.loads(row["caveats"]) == list(rollup.caveats)
            assert bool(row["srm_flag"]) == live.srm_flag
            assert close(row["srm_pvalue"], live.srm_pvalue)
            assert row["leaders_agree"] == live.leaders_agree
            assert json.loads(row["warnings"]) == list(live.warnings)
    return decisive


def declared(experiment, row) -> bool:
    configured = {c.metric: c.method.method_config_id for c in experiment.comparisons}
    return configured.get(row["metric"]) == row["method_config_id"] and (
        row["name_1"],
        row["name_2"],
    ) in set(experiment.contrast_pairs())
