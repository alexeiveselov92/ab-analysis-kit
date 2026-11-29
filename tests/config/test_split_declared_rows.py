"""``ExperimentConfig.split_declared_rows`` — the shared declared-pair filter (m17 APP-1).

Four readers had a copy (report, dashboard row, notify, explore session).
They now share the rule and keep their own reaction to the dropped half. The
fixtures use THREE arms: at two, ``all_pairs`` and ``vs_control`` declare the
same single pair, and every assertion below would pass against a no-op.
"""

from __future__ import annotations

import inspect

import pytest

from abkit.config.experiment_config import ExperimentConfig
from abkit.notify import dispatch
from abkit.reporting import builder
from abkit.tuning import overview, session

BASE = {
    "name": "e",
    "start_ts": "2026-01-01",
    "horizon_ts": "2026-01-15",
    "unit_key": "user_id",
    "comparisons": [{"metric": "m", "is_main_metric": True, "method": {"name": "t-test"}}],
}


def experiment(*, contrasts: str = "all_pairs", control: str | None = None) -> ExperimentConfig:
    assignment = {
        "query": "SELECT 1",
        "variants": ["a", "b", "c"],
        "expected_split": {"a": 0.34, "b": 0.33, "c": 0.33},
    }
    if control is not None:
        assignment["control"] = control
    return ExperimentConfig.model_validate(
        {**BASE, "contrasts": contrasts, "assignment": assignment}
    )


def row(name_1, name_2, tag: str = "") -> dict:
    return {"name_1": name_1, "name_2": name_2, "tag": tag}


ALL = [row("a", "b"), row("a", "c"), row("b", "c")]


class TestSplit:
    def test_all_pairs_keeps_everything(self):
        kept, dropped = experiment().split_declared_rows(ALL)
        assert (kept, dropped) == (ALL, [])

    def test_vs_control_drops_the_treatment_pair(self):
        kept, dropped = experiment(contrasts="vs_control").split_declared_rows(ALL)
        assert kept == [row("a", "b"), row("a", "c")]
        assert dropped == [row("b", "c")]

    def test_a_declared_control_drops_the_old_orientation(self):
        """`control: c` re-orients (a, c) to (c, a); the stored (a, c) is stale."""
        kept, dropped = experiment(control="c").split_declared_rows(ALL)
        assert kept == [row("a", "b")]
        assert dropped == [row("a", "c"), row("b", "c")]

    def test_order_and_identity_are_preserved(self):
        rows = [row("b", "c", "1"), row("a", "b", "2"), row("b", "c", "3"), row("a", "c", "4")]
        kept, dropped = experiment(contrasts="vs_control").split_declared_rows(rows)
        assert [r["tag"] for r in kept] == ["2", "4"]
        assert [r["tag"] for r in dropped] == ["1", "3"]
        assert kept[0] is rows[1]

    def test_a_non_str_variant_cell_is_compared_as_text(self):
        """A driver can hand back a non-``str`` cell; ``str()`` is the copies' rule."""

        class Cell:
            def __init__(self, value):
                self.value = value

            def __str__(self):
                return self.value

        kept, _dropped = experiment().split_declared_rows([row(Cell("a"), Cell("b"))])
        assert len(kept) == 1

    def test_it_accepts_any_iterable(self):
        kept, dropped = experiment(contrasts="vs_control").split_declared_rows(iter(ALL))
        assert (len(kept), len(dropped)) == (2, 1)


@pytest.mark.parametrize(
    "module",
    [builder, overview, dispatch, session],
    ids=lambda module: module.__name__,
)
def test_every_reader_splits_through_the_one_helper(module):
    """The four copies are gone: each reader calls the helper and spells no
    membership test of its own. A behavioural test per surface would need four
    fixtures; this one reads the source, and the two-line comprehension it
    forbids is the only shape the old copies had."""
    source = inspect.getsource(module)
    assert "split_declared_rows(" in source
    assert "in declared_pairs" not in source
    assert '(str(row["name_1"]), str(row["name_2"])) in' not in source
