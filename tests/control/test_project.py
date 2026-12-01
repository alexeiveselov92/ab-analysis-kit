"""``ProjectHandle``, ``DbPool``, ``load_project`` and ``ProjectRegistry`` (m17 APP-1)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

import abkit.config.profile as profile_mod
from abkit.control import (
    ConflictError,
    DbPool,
    DbSlot,
    InvalidRequestError,
    NotFoundError,
    NotReadyError,
    ProjectRegistry,
    load_project,
)
from abkit.database.internal_tables import InternalTablesManager
from tests._helpers.fake_db import FakeDatabaseManager

PROJECT_YML = "name: demo\ndefault_profile: dev\n"
PROFILES_YML = """\
default_profile: dev
profiles:
  dev:
    type: clickhouse
    port: 9000
    internal_database: abkit_internal
    data_database: analytics
"""
EXPERIMENT_YML = """\
name: {name}
start_ts: 2026-01-01
horizon_ts: 2026-01-15
unit_key: user_id
assignment:
  query: SELECT user_id, variant, exposure_ts FROM assignments
  variants: [control, treatment]
  expected_split: {{control: 0.5, treatment: 0.5}}
comparisons:
  - metric: revenue
    is_main_metric: true
    method: {{name: t-test}}
"""


def make_project(
    root: Path,
    *,
    experiments: tuple[str, ...] = ("alpha", "beta"),
    profiles: bool = True,
    name: str = "demo",
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "abkit_project.yml").write_text(PROJECT_YML.replace("demo", name), encoding="utf-8")
    if profiles:
        (root / "profiles.yml").write_text(PROFILES_YML, encoding="utf-8")
    if experiments:
        (root / "experiments").mkdir(exist_ok=True)
        for experiment in experiments:
            (root / "experiments" / f"{experiment}.yml").write_text(
                EXPERIMENT_YML.format(name=experiment), encoding="utf-8"
            )
    return root


@pytest.fixture
def fake_warehouse(monkeypatch):
    """Every manager the profile creates is a fresh in-memory fake; count them."""
    created: list[FakeDatabaseManager] = []

    def create(_self, **_kw):
        manager = FakeDatabaseManager()
        created.append(manager)
        return manager

    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", create)
    return created


class TestLoadProject:
    def test_it_opens_an_explicit_root_and_resolves_the_selection(self, tmp_path, fake_warehouse):
        handle = load_project(make_project(tmp_path / "p"))
        assert handle.name == "demo"
        assert [config.name for _path, config in handle.served_experiments()] == ["alpha", "beta"]
        assert handle.experiment_entry("alpha") is not None
        # No connection at load: the pool opens on first checkout.
        assert fake_warehouse == []

    def test_it_never_searches_up_from_the_cwd(self, tmp_path, monkeypatch):
        """Relaxation 1: a subdirectory of a project is NOT that project."""
        root = make_project(tmp_path / "p")
        monkeypatch.chdir(root)
        with pytest.raises(InvalidRequestError, match="no abkit_project.yml"):
            load_project(root / "experiments")

    def test_a_broken_project_file_is_a_control_error_not_click(self, tmp_path):
        """Relaxation 2."""
        root = make_project(tmp_path / "p")
        (root / "abkit_project.yml").write_text("name: [unclosed\n", encoding="utf-8")
        with pytest.raises(InvalidRequestError, match="abkit_project.yml"):
            load_project(root)

    def test_a_relative_root_is_refused_rather_than_resolved_against_the_cwd(
        self, tmp_path, monkeypatch
    ):
        make_project(tmp_path / "p")
        monkeypatch.chdir(tmp_path)
        with pytest.raises(InvalidRequestError, match="absolute path"):
            load_project("p")

    def test_a_broken_experiment_yaml_does_not_take_the_project_away(self, tmp_path):
        """One bad file must not drop a project off a multi-project server at
        startup: the project opens empty, says why, and a reload recovers."""
        root = make_project(tmp_path / "p")
        (root / "experiments" / "beta.yml").write_text("name: [broken\n", encoding="utf-8")
        handle = load_project(root)
        assert handle.served_experiments() == []
        assert any("could not be read" in w for w in handle.selection_warnings)
        (root / "experiments" / "beta.yml").write_text(
            EXPERIMENT_YML.format(name="beta"), encoding="utf-8"
        )
        assert handle.reload() == []
        assert len(handle.served_experiments()) == 2

    def test_an_empty_project_is_a_project(self, tmp_path):
        """Relaxation 3: no experiments/ directory at all, still listable."""
        handle = load_project(make_project(tmp_path / "p", experiments=()))
        assert handle.served_experiments() == []
        assert handle.selection_warnings  # the unmatched-selector line, not an error

    def test_profiles_are_optional_and_only_db_questions_fail(self, tmp_path):
        """Relaxation 4."""
        handle = load_project(make_project(tmp_path / "p", profiles=False))
        assert handle.pool is None
        assert len(handle.served_experiments()) == 2
        with pytest.raises(NotReadyError, match="without profiles.yml"):
            handle.require_pool()

    def test_a_profile_without_profiles_yml_is_refused(self, tmp_path):
        root = make_project(tmp_path / "p", profiles=False)
        with pytest.raises(InvalidRequestError, match="no profiles.yml"):
            load_project(root, profile="dev")

    def test_an_unknown_profile_is_refused_at_load(self, tmp_path):
        with pytest.raises(InvalidRequestError, match="'nope' not found"):
            load_project(make_project(tmp_path / "p"), profile="nope")

    def test_the_selectors_are_the_clis_own(self, tmp_path):
        root = make_project(tmp_path / "p", experiments=("alpha", "beta", "gamma"))
        handle = load_project(root, selectors=("alpha", "gamma"), excludes=("gamma",))
        assert [config.name for _path, config in handle.served_experiments()] == ["alpha"]
        assert handle.selectors == ("alpha", "gamma")

    def test_the_pool_opens_lazily_and_once_per_slot(self, tmp_path, fake_warehouse):
        handle = load_project(make_project(tmp_path / "p"), pool_size=2)
        pool = handle.require_pool()
        with pool.checkout() as first:
            assert isinstance(first.tables, InternalTablesManager)
        with pool.checkout() as again:
            assert again is first  # same slot reused, not reopened
        assert len(fake_warehouse) == 1
        with pool.checkout(), pool.checkout() as second:
            assert second is not first
        assert len(fake_warehouse) == 2

    def test_an_unreachable_database_costs_the_call_not_the_load(self, tmp_path, monkeypatch):
        def refuse(_self, **_kw):
            raise ConnectionError("connection refused")

        monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", refuse)
        handle = load_project(make_project(tmp_path / "p"))
        with pytest.raises(NotReadyError, match="could not open the database"):
            with handle.require_pool().checkout():
                pass


class TestDoorWording:
    def test_the_dashboard_keeps_its_own_phrases_and_others_get_neutral_ones(self, tmp_path):
        from abkit.control import DASHBOARD_WORDING, GENERIC_WORDING

        assert "Reload configs" in DASHBOARD_WORDING.stale_selection
        for phrase in vars(GENERIC_WORDING).values():
            assert "dashboard" not in phrase and "Reload configs" not in phrase
            assert "page" not in phrase
        assert vars(GENERIC_WORDING).keys() == vars(DASHBOARD_WORDING).keys()


class TestHandleSelection:
    def test_a_duplicate_name_leaves_the_previous_selection_intact(self, tmp_path):
        handle = load_project(make_project(tmp_path / "p", profiles=False))
        before = handle.served_experiments()
        with pytest.raises(InvalidRequestError, match="duplicate experiment name 'alpha'"):
            handle.set_experiments([before[0], before[0]])
        assert handle.served_experiments() == before

    def test_a_body_name_outside_the_selection_is_a_400_not_a_404(self, tmp_path):
        handle = load_project(make_project(tmp_path / "p", profiles=False))
        with pytest.raises(InvalidRequestError, match="not in this project's selection") as caught:
            handle.require_experiment("nope")
        assert caught.value.http_status == 400
        assert isinstance(caught.value, ValueError)

    def test_reload_picks_up_a_new_file_and_runs_the_install_hook(self, tmp_path):
        root = make_project(tmp_path / "p", profiles=False)
        handle = load_project(root)
        installed: list[int] = []
        handle.on_selection_installed = lambda: installed.append(len(handle.served_experiments()))
        (root / "experiments" / "gamma.yml").write_text(
            EXPERIMENT_YML.format(name="gamma"), encoding="utf-8"
        )
        assert handle.reload() == []
        assert handle.experiment_entry("gamma") is not None
        assert installed == [3]

    def test_a_broken_reload_keeps_the_selection_and_says_so(self, tmp_path):
        root = make_project(tmp_path / "p", profiles=False)
        handle = load_project(root)
        (root / "experiments" / "alpha.yml").write_text("name: [broken\n", encoding="utf-8")
        warnings = handle.reload()
        assert len(warnings) == 1 and "previous selection is still served" in warnings[0]
        assert "press Reload configs" not in warnings[0]  # no dashboard button here
        assert handle.experiment_entry("alpha") is not None


def _slot() -> DbSlot:
    manager = FakeDatabaseManager()
    return DbSlot(tables=InternalTablesManager(manager), manager=manager)


class TestDbPool:
    def test_the_dashboard_pool_is_its_own_lock(self):
        """K=1 with the server's db_lock: holding the lock blocks every checkout."""
        lock = threading.Lock()
        slot = _slot()
        pool = DbPool.single(slot.tables, slot.manager, lock)
        with lock:
            with pytest.raises(ConflictError, match="busy"):
                with pool.checkout(wait=False):
                    pass
        with pool.checkout() as got:
            assert got.tables is slot.tables
            assert lock.locked()
        assert not lock.locked()

    def test_a_waiting_checkout_blocks_until_the_slot_frees(self):
        lock = threading.Lock()
        slot = _slot()
        pool = DbPool.single(slot.tables, slot.manager, lock)
        order: list[str] = []
        lock.acquire()

        def waiter():
            with pool.checkout():
                order.append("waiter")

        thread = threading.Thread(target=waiter)
        thread.start()
        time.sleep(0.1)
        order.append("holder")
        lock.release()
        thread.join(5)
        assert order == ["holder", "waiter"]

    def test_a_full_pool_answers_busy_at_once_when_asked_not_to_wait(self):
        pool = DbPool.lazy(_slot, size=2)
        with pool.checkout(), pool.checkout():
            started = time.monotonic()
            with pytest.raises(ConflictError, match="2 in use"):
                with pool.checkout(wait=False):
                    pass
            assert time.monotonic() - started < 1.0

    def test_a_waiter_takes_whichever_slot_frees_first(self):
        """No head-of-line blocking: with slot 0 held long, a waiter must get
        slot 1 as soon as it frees, not queue behind slot 0."""
        pool = DbPool.lazy(_slot, size=2)
        hold_long = threading.Event()
        got_long = threading.Event()

        def long_holder():
            with pool.checkout():
                got_long.set()
                hold_long.wait(10)

        long_thread = threading.Thread(target=long_holder)
        long_thread.start()
        got_long.wait(5)
        served_at: list[float] = []
        with pool.checkout():  # slot 1, released below

            def waiter():
                with pool.checkout():
                    served_at.append(time.monotonic())

            waiting = threading.Thread(target=waiter)
            waiting.start()
            time.sleep(0.1)
            released = time.monotonic()
        waiting.join(5)
        hold_long.set()
        long_thread.join(5)
        assert served_at and served_at[0] - released < 1.0

    def test_close_waits_for_a_slot_in_use_and_refuses_later_checkouts(self):
        closed: list[str] = []

        class Closing(FakeDatabaseManager):
            def close(self):
                closed.append("closed")

        def factory() -> DbSlot:
            manager = Closing()
            return DbSlot(tables=InternalTablesManager(manager), manager=manager)

        pool = DbPool.lazy(factory, size=1)
        with pool.checkout():
            pool.close()
            assert closed == []  # never under the thread using it
        assert closed == ["closed"]  # closed on the way out
        with pytest.raises(NotReadyError, match="closed"):
            with pool.checkout():
                pass

    def test_a_pool_needs_a_slot(self):
        with pytest.raises(ValueError):
            DbPool.lazy(_slot, size=0)

    def test_close_closes_every_opened_manager_and_survives_a_failure(self):
        closed: list[int] = []

        class Closing(FakeDatabaseManager):
            def close(self):
                closed.append(1)
                raise RuntimeError("already gone")

        def factory() -> DbSlot:
            manager = Closing()
            return DbSlot(tables=InternalTablesManager(manager), manager=manager)

        pool = DbPool.lazy(factory, size=3)
        with pool.checkout(), pool.checkout():
            pass
        pool.close()  # two opened, one never opened; both failures swallowed
        assert closed == [1, 1]
        pool.close()  # idempotent: the closed managers are not closed twice
        assert closed == [1, 1]


class TestRegistry:
    def test_one_project_needs_no_name(self, tmp_path):
        handle = load_project(make_project(tmp_path / "a", profiles=False))
        registry = ProjectRegistry([handle])
        assert registry.get(None) is handle
        assert registry.get("") is handle
        assert registry.get("demo") is handle

    def test_several_projects_need_a_name(self, tmp_path):
        first = load_project(make_project(tmp_path / "a", profiles=False, name="one"))
        second = load_project(make_project(tmp_path / "b", profiles=False, name="two"))
        registry = ProjectRegistry([first, second])
        assert registry.names == ["one", "two"]
        with pytest.raises(InvalidRequestError, match="one, two"):
            registry.get(None)
        with pytest.raises(NotFoundError, match="unknown project 'three'"):
            registry.get("three")

    def test_names_must_be_unique(self, tmp_path):
        first = load_project(make_project(tmp_path / "a", profiles=False))
        second = load_project(make_project(tmp_path / "b", profiles=False))
        with pytest.raises(InvalidRequestError, match="share the name 'demo'"):
            ProjectRegistry([first, second])

    def test_close_is_best_effort_across_projects(self, tmp_path):
        first = load_project(make_project(tmp_path / "a", profiles=False, name="one"))
        second = load_project(make_project(tmp_path / "b", profiles=False, name="two"))
        stopped: list[str] = []

        def boom():
            raise RuntimeError("stuck")

        first.jobs.shutdown = boom  # type: ignore[method-assign]
        second.jobs.shutdown = lambda: stopped.append("two")  # type: ignore[method-assign]
        ProjectRegistry([first, second]).close()
        assert stopped == ["two"]

    def test_it_refuses_an_empty_server(self):
        with pytest.raises(InvalidRequestError, match="no projects"):
            ProjectRegistry([])


class TestEviction:
    def test_a_pair_held_past_the_limit_is_reopened(self):
        opened: list[int] = []

        def factory() -> DbSlot:
            opened.append(1)
            return _slot()

        pool = DbPool.lazy(factory, size=1, evict_after=0.05)
        with pool.checkout():
            pass
        assert len(opened) == 1
        with pool.checkout():
            time.sleep(0.1)  # outlived the limit: the connection is not handed on
        with pool.checkout():
            pass
        assert len(opened) == 2

    def test_without_a_limit_nothing_is_evicted(self):
        opened: list[int] = []
        pool = DbPool.lazy(lambda: opened.append(1) or _slot(), size=1)
        with pool.checkout():
            time.sleep(0.05)
        with pool.checkout():
            pass
        assert len(opened) == 1
