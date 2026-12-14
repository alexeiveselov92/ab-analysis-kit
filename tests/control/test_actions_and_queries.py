"""The control layer called DIRECTLY — the path ``abk mcp`` / ``abk serve`` take.

The dashboard's own suite (``tests/tuning/test_dashboard_server.py``) proves
the layer reproduces every route byte for byte. This file proves the layer
stands on its own, without an HTTP server in front of it. That is how
APP-3/APP-4 will call it: over a handle from :func:`load_project`, with an
:class:`Actor` that is not the dashboard's, and with an ``on_action`` sink
listening.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

import abkit.config.profile as profile_mod
from abkit.control import (
    Actor,
    ConflictError,
    InvalidRequestError,
    NotFoundError,
    UnavailableError,
    actions,
    commands,
    load_project,
    queries,
)
from abkit.control.actions import ActionEvent
from abkit.database.internal_tables import InternalTablesManager
from abkit.database.internal_tables._aa_runs import AA_RUN_COLUMNS
from abkit.tuning.overview import UnknownWindowPreset
from tests._helpers.fake_db import FakeDatabaseManager

EXPERIMENT_YML = """\
# a comment the round-trip must preserve
name: {name}
start_ts: 2026-01-01
horizon_ts: 2026-01-15
unit_key: user_id
assignment:
  query: SELECT user_id, variant, exposure_ts FROM assignments
  variants: [control, treatment]
  expected_split: {{control: 0.5, treatment: 0.5}}
alpha: 0.05
correction: none
comparisons:
  - metric: revenue
    is_main_metric: true
    desired_direction: increase
    method: {{name: t-test}}
"""
METRIC_YML = """\
name: revenue
type: sample
columns:
  variant: variant
  value: value
query: |
  {% import 'abkit_assignment.jinja' as ab %}
  SELECT _abk_exposures._abk_variant AS variant, t.user_id AS user_id, t.amount AS value
  FROM events t
  {{ ab.exposed_units() }}
"""
PROFILES_YML = """\
default_profile: dev
profiles:
  dev:
    type: clickhouse
    port: 9000
    internal_database: abkit_internal
    data_database: analytics
"""

#: A stand-in `abk`: prints the verb line, and for `explore` a cockpit URL.
STUB = """\
import sys, time
args = sys.argv[1:]
print("stub:", " ".join(args), flush=True)
if args and args[0] == "explore":
    print("Explore: http://127.0.0.1:1/?token=t", flush=True)
    time.sleep(30)
"""

ANALYST = Actor(identity="analyst@example.com", via="mcp")


@pytest.fixture
def project(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "proj"
    (root / "experiments").mkdir(parents=True)
    (root / "metrics").mkdir()
    (root / "abkit_project.yml").write_text("name: demo\ndefault_profile: dev\n", encoding="utf-8")
    (root / "profiles.yml").write_text(PROFILES_YML, encoding="utf-8")
    (root / "metrics" / "revenue.yml").write_text(METRIC_YML, encoding="utf-8")
    (root / "experiments" / "alpha.yml").write_text(
        EXPERIMENT_YML.format(name="alpha"), encoding="utf-8"
    )

    def create(_self, **_kw):
        manager = FakeDatabaseManager()
        InternalTablesManager(manager).ensure_tables()
        return manager

    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", create)
    return root


@pytest.fixture
def handle(project):
    opened = load_project(project)
    events: list[ActionEvent] = []
    opened.on_action = events.append
    opened.events = events  # type: ignore[attr-defined]
    yield opened
    opened.jobs.shutdown()
    opened.close()


@pytest.fixture
def prefix(tmp_path) -> tuple[str, ...]:
    script = tmp_path / "abk_stub.py"
    script.write_text(STUB, encoding="utf-8")
    return (sys.executable, "-u", str(script))


def wait_done(handle, job_id: str) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        snapshot = queries.job_snapshot(handle, job_id, "0")
        if snapshot["status"] != "running":
            return snapshot
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} never finished")


class TestQueries:
    def test_a_row_for_a_never_run_experiment_is_no_data(self, handle):
        row = queries.experiment_row(handle, "alpha", "all")
        assert row["name"] == "alpha"
        assert row["verdict"] is None and row["error"] is None

    def test_a_bad_window_is_refused_before_any_connection(self, handle):
        """With the only slot held, a query that checked out FIRST would block —
        so the call runs in a bounded thread and a regression fails instead of
        hanging the suite."""
        outcome: list[BaseException] = []

        def attempt():
            try:
                queries.experiment_row(handle, "alpha", "7days")
            except BaseException as exc:  # noqa: BLE001 — recorded for the assert
                outcome.append(exc)

        with handle.require_pool().checkout(wait=False):
            thread = threading.Thread(target=attempt, daemon=True)
            thread.start()
            thread.join(5)
            assert not thread.is_alive(), "the window was validated after the checkout"
        [error] = outcome
        assert isinstance(error, InvalidRequestError)
        assert isinstance(error.__cause__, UnknownWindowPreset)
        assert "7days" in str(error)

    def test_an_unknown_experiment_in_a_path_is_a_404(self, handle):
        for call in (
            lambda: queries.experiment_row(handle, "nope", "all"),
            lambda: queries.experiment_source(handle, "nope", max_bytes=1000),
            lambda: queries.report_payload(handle, "nope"),
        ):
            with pytest.raises(NotFoundError, match="unknown experiment: nope") as caught:
                call()
            assert caught.value.http_status == 404

    def test_the_source_carries_a_digest_and_refuses_one_when_truncated(self, handle, project):
        full = queries.experiment_source(handle, "alpha", max_bytes=100_000)
        assert full["path"] == "experiments/alpha.yml"
        assert full["yaml_text"].startswith("# a comment")
        assert full["editable"] and full["digest"]
        cut = queries.experiment_source(handle, "alpha", max_bytes=20)
        assert cut["truncated"] and cut["digest"] is None and not cut["editable"]

    def test_a_malformed_job_offset_is_a_400_and_an_unknown_job_a_404(self, handle):
        with pytest.raises(InvalidRequestError, match="≤15 digits"):
            queries.job_snapshot(handle, "x", "9" * 16)
        with pytest.raises(NotFoundError, match="unknown job: x"):
            queries.job_snapshot(handle, "x", "0")

    def test_the_report_payload_is_the_report_builders(self, handle):
        payload = queries.report_payload(handle, "alpha")
        assert payload["experiment"] == "alpha"
        assert "verdicts" in payload


class TestJobActions:
    def test_run_spawns_the_cli_and_records_the_actor(self, handle, prefix):
        reply = actions.spawn_run(handle, ANALYST, "alpha", None, prefix=prefix)
        snapshot = wait_done(handle, reply["job_id"])
        assert snapshot["status"] == "done"
        assert "stub: run --select experiments/alpha.yml" in "\n".join(snapshot["lines"])
        [event] = handle.events
        assert (event.actor, event.action, event.project, event.target) == (
            ANALYST,
            "run",
            "demo",
            "alpha",
        )
        assert event.detail == {"metric": None, "job_id": reply["job_id"]}

    def test_the_profile_rides_into_the_argv(self, project, prefix):
        opened = load_project(project, profile="dev")
        try:
            reply = actions.spawn_run(opened, ANALYST, "alpha", "revenue", prefix=prefix)
            lines = "\n".join(wait_done(opened, reply["job_id"])["lines"])
            assert "--metric revenue --profile dev" in lines
        finally:
            opened.jobs.shutdown()

    def test_an_undeclared_metric_is_refused_and_nothing_spawns(self, handle, prefix):
        with pytest.raises(InvalidRequestError, match="not a configured comparison"):
            actions.spawn_run(handle, ANALYST, "alpha", "orders", prefix=prefix)
        assert handle.jobs.list_snapshots() == []
        [event] = handle.events
        assert (event.outcome, event.action, event.target) == ("refused", "run", "alpha")
        assert "not a configured comparison" in event.error

    def test_a_second_pipeline_job_is_a_conflict(self, handle, prefix, tmp_path):
        slow = tmp_path / "slow.py"
        slow.write_text("import time; time.sleep(30)\n", encoding="utf-8")
        actions.spawn_run(handle, ANALYST, "alpha", None, prefix=(sys.executable, str(slow)))
        with pytest.raises(ConflictError, match="already running"):
            actions.spawn_clean(handle, ANALYST, "alpha", prefix=prefix)
        assert [(event.action, event.outcome) for event in handle.events] == [
            ("run", "ok"),
            ("clean", "refused"),
        ]

    def test_explore_hands_back_the_url_and_stop_stops_it(self, handle, prefix):
        reply = actions.spawn_explore(
            handle, ANALYST, "alpha", prefix=prefix, url_timeout=20, dedup_wait=5
        )
        assert reply["url"] == "http://127.0.0.1:1/?token=t"
        again = actions.spawn_explore(
            handle, ANALYST, "alpha", prefix=prefix, url_timeout=20, dedup_wait=5
        )
        assert again == reply  # deduped onto the same job
        assert actions.stop_job(handle, ANALYST, reply["job_id"]) == {"ok": True}
        with pytest.raises(NotFoundError):
            actions.stop_job(handle, ANALYST, "nope")
        assert [
            (event.action, event.outcome, event.detail.get("created")) for event in handle.events
        ] == [
            ("explore", "ok", True),
            ("explore", "ok", False),
            ("stop", "ok", None),
            ("stop", "refused", None),
        ]
        assert handle.events[2].target == "alpha"  # the stopped job's experiment

    def test_a_selector_that_no_longer_resolves_is_refused(self, handle, project, prefix):
        (project / "experiments" / "alpha.yml").rename(project / "experiments" / "moved.yml")
        with pytest.raises(InvalidRequestError, match="no longer resolves to alpha"):
            actions.spawn_unlock(handle, ANALYST, "alpha", prefix=prefix)


class TestEditActions:
    def test_save_create_delete_round_trip_with_events(self, handle, project):
        source = queries.experiment_source(handle, "alpha", max_bytes=100_000)
        edited = source["yaml_text"].replace("alpha: 0.05", "alpha: 0.01")
        saved = actions.save_experiment(
            handle,
            ANALYST,
            "alpha",
            edited,
            digest=source["digest"],
            force=False,
            max_bytes=100_000,
        )
        assert saved["archived"] and saved["warnings"] == []
        assert handle.events[-1].detail == {}  # no rename, so no `renamed_to`
        assert "# a comment" in (project / "experiments" / "alpha.yml").read_text()

        created = actions.create_experiment(
            handle, ANALYST, EXPERIMENT_YML.format(name="beta"), folder="", force=False
        )
        assert created["in_selection"] and handle.experiment_entry("beta") is not None

        deleted = actions.delete_experiment(handle, ANALYST, "beta", digest=None)
        assert handle.experiment_entry("beta") is None
        assert "persisted rows are not" in deleted["warnings"][-1]
        assert [event.action for event in handle.events] == ["save", "create", "delete"]

    def test_a_stale_digest_is_refused_and_writes_nothing(self, handle, project):
        before = (project / "experiments" / "alpha.yml").read_bytes()
        with pytest.raises(InvalidRequestError, match="changed on disk"):
            actions.save_experiment(
                handle,
                ANALYST,
                "alpha",
                EXPERIMENT_YML.format(name="alpha"),
                digest="0" * 64,
                force=False,
                max_bytes=100_000,
            )
        assert (project / "experiments" / "alpha.yml").read_bytes() == before
        [event] = handle.events
        assert event.outcome == "refused" and "changed on disk" in event.error

    def test_an_invalid_config_is_a_control_error_not_a_bare_value_error(self, handle):
        """config_files refuses with a plain ValueError; a door mapping only
        ControlError to "your fault" would otherwise report it as a server bug."""
        with pytest.raises(InvalidRequestError) as caught:
            actions.save_experiment(
                handle,
                ANALYST,
                "alpha",
                "name: [x\n",
                digest=None,
                force=False,
                max_bytes=100_000,
            )
        assert type(caught.value.__cause__) is ValueError

    def test_a_failing_audit_sink_does_not_hide_the_job(self, handle, prefix):
        def sink(_event):
            raise RuntimeError("audit store down")

        handle.on_action = sink
        reply = actions.spawn_run(handle, ANALYST, "alpha", None, prefix=prefix)
        assert wait_done(handle, reply["job_id"])["status"] == "done"

    def test_an_unexpected_failure_is_audited_as_an_error(self, handle, monkeypatch):
        from abkit.tuning import config_files

        def boom(*_a, **_k):
            raise OSError("disk full")

        monkeypatch.setattr(config_files, "update_experiment_file", boom)
        with pytest.raises(RuntimeError, match="disk full"):
            actions.save_experiment(
                handle, ANALYST, "alpha", "x", digest=None, force=False, max_bytes=100_000
            )
        [event] = handle.events
        assert event.outcome == "error" and "disk full" in event.error

    def test_a_closed_job_registry_is_unavailable_not_busy(self, handle, prefix):
        handle.jobs.shutdown()
        with pytest.raises(UnavailableError) as caught:
            actions.spawn_run(handle, ANALYST, "alpha", None, prefix=prefix)
        assert caught.value.http_status == 503

    def test_a_file_over_the_editing_cap_is_refused(self, handle):
        with pytest.raises(InvalidRequestError, match="editing cap"):
            actions.save_experiment(
                handle,
                ANALYST,
                "alpha",
                EXPERIMENT_YML.format(name="alpha"),
                digest=None,
                force=False,
                max_bytes=10,
            )

    def test_an_edit_is_refused_while_the_experiment_has_a_live_job(self, handle, tmp_path):
        slow = tmp_path / "slow.py"
        slow.write_text("import time; time.sleep(30)\n", encoding="utf-8")
        actions.spawn_run(handle, ANALYST, "alpha", None, prefix=(sys.executable, str(slow)))
        with pytest.raises(ConflictError, match="running 'run' job"):
            actions.delete_experiment(handle, ANALYST, "alpha", digest=None)

    def test_reload_is_not_an_action(self, handle, project):
        (project / "experiments" / "gamma.yml").write_text(
            EXPERIMENT_YML.format(name="gamma"), encoding="utf-8"
        )
        reply = actions.reload_selection(handle, ANALYST)
        assert [entry["name"] for entry in reply["experiments"]] == ["alpha", "gamma"]
        assert handle.events == []


class TestNoPipelineLock:
    """§0.2 point 2 through the layer itself: nothing here takes the lock.

    The AST gate (``test_control_gates.py``) cannot see a lock taken through a
    helper, so every query and action runs under the spy.
    """

    def test_no_query_or_action_acquires_the_pipeline_lock(self, handle, prefix, monkeypatch):
        taken: list[tuple] = []
        for name in ("acquire_lock", "release_lock", "clear_lock"):
            monkeypatch.setattr(
                InternalTablesManager,
                name,
                lambda self, *a, _n=name, **k: taken.append((_n, a)) or True,
            )
        # Liveness: the spies are only evidence if the queries reached the DB.
        reached: list[int] = []
        original = InternalTablesManager.results_table_exists
        monkeypatch.setattr(
            InternalTablesManager,
            "results_table_exists",
            lambda self, *a, **k: reached.append(1) or original(self, *a, **k),
        )
        queries.experiment_row(handle, "alpha", "all")
        queries.report_payload(handle, "alpha")
        queries.experiment_source(handle, "alpha", max_bytes=100_000)
        queries.selection(handle)
        for spawn in (actions.spawn_unlock, actions.spawn_clean):
            wait_done(handle, spawn(handle, ANALYST, "alpha", prefix=prefix)["job_id"])
        wait_done(
            handle, actions.spawn_run(handle, ANALYST, "alpha", None, prefix=prefix)["job_id"]
        )
        source = queries.experiment_source(handle, "alpha", max_bytes=100_000)
        actions.save_experiment(
            handle,
            ANALYST,
            "alpha",
            source["yaml_text"],
            digest=source["digest"],
            force=False,
            max_bytes=100_000,
        )
        assert taken == []
        assert reached


class TestActor:
    def test_an_empty_identity_is_not_the_local_operator(self):
        with pytest.raises(ValueError, match="non-empty"):
            Actor(identity="  ", via="mcp")
        assert Actor.local("web").display == "local via web"


class TestCommands:
    def test_the_child_never_inherits_the_servers_secrets(self, monkeypatch):
        monkeypatch.setenv("ABK_SERVE_MCP_TOKEN", "secret")
        monkeypatch.setenv("ABK_PROFILE_PASSWORD", "kept")
        env = commands.subprocess_env()
        assert "ABK_SERVE_MCP_TOKEN" not in env
        assert env["ABK_PROFILE_PASSWORD"] == "kept"
        assert env["PYTHONUNBUFFERED"] == "1"

    def test_every_builder_uses_the_prefix_it_is_given(self):
        prefix = ("py", "-c", "boot")
        assert commands.run_argv(select="s", metric="m", profile="p", prefix=prefix) == [
            "py", "-c", "boot", "run", "--select", "s", "--metric", "m", "--profile", "p",
        ]  # fmt: skip
        assert commands.clean_argv(select="s", profile=None, prefix=prefix)[3:] == [
            "clean", "--select", "s", "--execute",
        ]  # fmt: skip
        argv = commands.explore_argv(select="s", profile=None, prefix=prefix)
        assert commands.label_for(argv, prefix) == "abk explore --select s --no-open"

    def test_the_default_prefix_drops_the_cwd_before_importing_abkit(self):
        assert commands.CLI_PREFIX[0] == sys.executable
        assert "sys.path[:] = [p for p in sys.path if p not in ('', os.getcwd())]" in (
            commands.CLI_BOOTSTRAP
        )


def _aa(handle, run_id: str, mcid: str, method: str, fpr: float, **extra) -> dict:
    record = dict.fromkeys(AA_RUN_COLUMNS)
    record.update(
        experiment="alpha",
        run_id=run_id,
        metric="revenue",
        method_name=method,
        method_params="{}",
        method_config_id=mcid,
        mode="fpr",
        iterations=2000,
        alpha=0.05,
        fpr=fpr,
        peeking_fpr=fpr * 2,
        achieved_mde=0.04,
        verdict="ok",
        details="{}",
        status="success",
        error_message="",
    )
    record.update(extra)
    return record


class TestCalibrationRead:
    """The web's calibration panel: the cell the chip matched, the other methods
    the latest check scored, and the family block — all persisted numbers."""

    def test_the_matched_cell_and_the_alternatives(self, handle):
        from abkit.control import reads

        mcid = handle.experiment_entry("alpha")[1].comparisons[0].method.method_config_id
        with handle.require_pool().checkout() as slot:
            # an older check of the config's own method, then a newer matrix whose
            # recommended row is another method
            slot.tables.save_aa_run(_aa(handle, "old:a", mcid, "t-test", 0.052))
            slot.tables.save_aa_run(
                _aa(handle, "new:a", mcid, "t-test", 0.11, peeking_fpr_sequential=0.049)
            )
            slot.tables.save_aa_run(
                _aa(
                    handle,
                    "new:b",
                    "other-id",
                    "bootstrap",
                    0.05,
                    details='{"recommended": true, "recommended_rationale": "in budget"}',
                )
            )
        reply = reads.get_calibration(handle, "alpha")
        [comparison] = reply["comparisons"]
        # the chip reads the NEWEST row for the key; the cell is that same row
        assert comparison["state"] == "calibrated" and comparison["fpr"] == 0.11
        assert comparison["over_budget"] is True
        assert comparison["method"] == "t-test" and comparison["method_config_id"] == mcid
        assert comparison["cell"]["fpr"] == 0.11
        assert comparison["cell"]["peeking_fpr_sequential"] == 0.049
        assert comparison["checked_at"] is not None
        # the alternatives are the latest invocation's OTHER methods on the metric
        [alt] = comparison["alternatives"]
        assert alt["method"] == "bootstrap" and alt["recommended"] is True
        assert alt["rationale"] == "in budget"

    def test_nothing_checked_reads_empty(self, handle):
        from abkit.control import reads

        reply = reads.get_calibration(handle, "alpha")
        [comparison] = reply["comparisons"]
        assert comparison["state"] == "uncalibrated"
        assert comparison["cell"] is None and comparison["alternatives"] == []
        assert reply["family"] is None
