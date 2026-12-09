"""The M17 exit gate's session spy bites (the m11 rule: a gate that forbids
something must be shown to fire). No Docker: the spy is ``tests/_helpers/
session_spy.py``, and ``tests/e2e/test_m17_exit_gate.py`` is where it watches a
real serving session."""

from __future__ import annotations

import pytest

from tests._helpers.session_spy import LOCK_WRITE_API, SessionSpy


@pytest.fixture
def spy():
    spy = SessionSpy()
    spy.install()
    try:
        yield spy
    finally:
        spy.uninstall()


def _owner_of(name: str):
    from abkit.database.clickhouse_manager import ClickHouseDatabaseManager
    from abkit.database.internal_tables._tasks import _TasksMixin

    return ClickHouseDatabaseManager if name == "try_acquire_lock" else _TasksMixin


@pytest.mark.parametrize("name", LOCK_WRITE_API)
def test_every_lock_write_call_fires(spy, name):
    with pytest.raises(AssertionError, match=name):
        getattr(_owner_of(name), name)(object(), "e", "s", "p")
    assert len(spy.lock_calls) == 1


def test_the_sql_managers_lock_fires_too(spy):
    from abkit.database._sql_manager import SQLDatabaseManager

    with pytest.raises(AssertionError, match="try_acquire_lock"):
        SQLDatabaseManager.try_acquire_lock(object(), "t", {})


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("upsert_record", ("abkit_internal._ab_tasks", {"experiment": "e"}, {})),
        ("insert_batch", ("abkit_internal._ab_tasks", {})),
        ("delete_rows", ("abkit_internal._ab_tasks", {"experiment": "e"})),
        ("execute_query", ("ALTER TABLE abkit_internal._ab_tasks DELETE WHERE 1",)),
    ],
)
def test_a_write_to_the_lock_table_fires_whatever_it_is_called(spy, method, args):
    from abkit.database.clickhouse_manager import ClickHouseDatabaseManager

    with pytest.raises(AssertionError, match="_ab_tasks"):
        getattr(ClickHouseDatabaseManager, method)(object(), *args)
    assert spy.lock_calls


def test_a_read_of_the_lock_table_and_a_write_elsewhere_pass_through(spy):
    """`check_lock` (a SELECT) is the row's `locked` chip; `_ab_jobs` is the
    platform's own table. Both reach the real method."""
    calls: list[tuple] = []

    def original(*args, **_kwargs):
        calls.append(args)

    spy._write_guard("execute_query", original)(  # noqa: SLF001
        None, "SELECT locked_by FROM abkit_internal._ab_tasks WHERE 1"
    )
    spy._write_guard("upsert_record", original)(
        None, "abkit_internal._ab_jobs", {}, {}
    )  # noqa: SLF001
    assert len(calls) == 2
    assert spy.lock_calls == []


@pytest.mark.parametrize(
    "hostile",
    [
        "import abkit.stats.power",
        "from abkit.stats import create_method",
        "from abkit import stats",
        "from ..stats import power",
        "__import__('abkit.stats.power')",
        "import importlib\nimportlib.import_module('abkit.stats.power')",
    ],
)
@pytest.mark.parametrize("door", ["abkit.serve.hostile", "abkit.control.hostile", "abkit.mcp.x"])
def test_every_import_spelling_from_a_door_fires(spy, hostile, door):
    package = door.rpartition(".")[0]
    exec(hostile, {"__name__": door, "__package__": package})  # noqa: S102
    assert spy.stats_imports, hostile


def test_an_import_from_elsewhere_or_of_something_else_passes(spy):
    exec("from abkit.stats import power", {"__name__": "abkit.pipeline.readout"})  # noqa: S102
    exec("from abkit.control import reads", {"__name__": "abkit.serve.web"})  # noqa: S102
    assert spy.stats_imports == []


def test_uninstall_restores_everything():
    import builtins

    spy = SessionSpy()
    spy.install()
    patched = list(spy._undo)  # noqa: SLF001 — (owner, name, original) per patch
    originals = {(owner, name): original for owner, name, original in patched}
    assert len(patched) > 10
    assert builtins.__import__ is not originals[(builtins, "__import__")]
    spy.uninstall()
    for owner, name, original in patched:
        assert owner.__dict__[name] is original, f"{owner.__name__}.{name}"


def test_a_writable_cte_on_the_lock_table_fires(spy):
    from abkit.database.clickhouse_manager import ClickHouseDatabaseManager

    with pytest.raises(AssertionError, match="_ab_tasks"):
        ClickHouseDatabaseManager.execute_query(
            object(), "WITH x AS (SELECT 1) DELETE FROM abkit_internal._ab_tasks"
        )
