"""APP-7b DoD: the server returns SQL, the caller computes — and gets the row.

Running ``get_unit_query``'s SQL through the test warehouse and feeding the
result to ``compare_file`` must give the numbers APP-7a's parity fixture gives:
the persisted ``_ab_results`` row, at rel 1e-9, per family. And the render-only
cohort path must issue no snapshot query (counted).
"""

from __future__ import annotations

import csv
import json
import threading
from pathlib import Path

import pytest
from synthetic_ab import PROJECT, assert_close, persisted
from test_local_parity import ALL_METRICS, FAMILIES, FIELDS, _setup

from abkit.control import InvalidRequestError, reads
from abkit.control.project import ProjectHandle
from abkit.local import compare_file
from abkit.local.sidecar import sidecar_path
from abkit.tuning.jobs import JobManager

SECRET = b"k" * 40


def _handle(tmp_path, warehouse, tables, experiment, *, expose_sql=True, secret=None):
    handle = ProjectHandle.for_dashboard(
        project=PROJECT,
        project_root=tmp_path,
        tables=tables,
        manager=warehouse,
        db_lock=threading.Lock(),
        jobs=JobManager(),
        profile=None,
        metrics=ALL_METRICS,
    )
    handle.set_experiments([(tmp_path / "exp.yml", experiment)])
    handle.expose_sql = expose_sql
    handle.settings_secret = secret
    return handle


def _save(rows: list[dict], path: Path) -> Path:
    """What a warehouse tool's CSV export does: native column names, text cells."""
    header = list(rows[0]) if rows else []
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for row in rows:
            writer.writerow(
                [repr(v) if isinstance(v, float) else str(v) for v in (row[c] for c in header)]
            )
    return path


def _run_query(tmp_path, warehouse, reply, name):
    data = _save(warehouse.execute_query(reply["metric_sql"]), tmp_path / f"{name}.csv")
    sidecar_path(data).write_text(json.dumps(reply["sidecar"]))
    pre = None
    if reply["preperiod_sql"] is not None:
        pre = _save(warehouse.execute_query(reply["preperiod_sql"]), tmp_path / f"{name}.pre.csv")
    return data, pre


@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_the_sql_reproduces_the_persisted_row(tmp_path, family):
    metric, method = FAMILIES[family]
    warehouse, tables, experiment = _setup(method, metric)
    handle = _handle(tmp_path, warehouse, tables, experiment, secret=SECRET)
    rows = persisted(tables, experiment, metric)
    for cutoff in (experiment.grid().cutoffs[0], experiment.grid().cutoffs[-1]):
        reply = reads.get_unit_query(
            handle, "exp", metric, at=f"{cutoff.end_ts:%Y-%m-%dT%H:%M:%S}Z"
        )
        assert (reply["preperiod_sql"] is not None) == (family == "cuped")
        data, pre = _run_query(tmp_path, warehouse, reply, family)
        stratum_type = "int" if reply["stratum_note"] else None  # the reply says so
        result = compare_file(data, covariate_file=pre, stratum_type=stratum_type)
        assert result.reproduces_row is None  # SQL, not rows: nothing was certified
        assert result.signature == reply["signature"] is not None
        for pair in result.pairs:
            row = rows[(pair.name_1, pair.name_2, cutoff.end_ts)]
            assert (pair.size_1, pair.size_2) == (row["size_1"], row["size_2"])
            for field in FIELDS:
                assert_close(getattr(pair, field), row[field], f"{family} {field}")


def test_the_render_only_path_issues_no_snapshot_query(tmp_path, monkeypatch):
    import abkit.loaders.exposure_source as exposure_source

    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
    handle = _handle(tmp_path, warehouse, tables, experiment)

    def no_snapshot(*_a, **_k):
        raise AssertionError("validate_and_snapshot ran on the render-only path")

    monkeypatch.setattr(exposure_source, "validate_and_snapshot", no_snapshot)
    executed: list[str] = []
    real = warehouse.execute_query

    def counting(query, params=None):
        executed.append(" ".join(query.split()))
        return real(query, params)

    monkeypatch.setattr(warehouse, "execute_query", counting)
    end = experiment.grid().cutoffs[-1].end_ts
    reads.get_unit_query(handle, "exp", "arpu", at=f"{end:%Y-%m-%d %H:%M:%S}")
    assert len(executed) == 1 and "LIMIT 1" in executed[0]  # the has_stratum probe only


def test_copy_mode_renders_without_any_query(tmp_path, monkeypatch):
    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
    copy = experiment.model_copy(
        update={
            "assignment": experiment.assignment.model_copy(
                update={
                    "cohort_copy": experiment.assignment.cohort_copy.model_copy(
                        update={"enabled": True}
                    )
                }
            )
        }
    )
    handle = _handle(tmp_path, warehouse, tables, copy)
    executed: list[str] = []
    real = warehouse.execute_query
    monkeypatch.setattr(
        warehouse, "execute_query", lambda q, p=None: (executed.append(q), real(q, p))[1]
    )
    end = experiment.grid().cutoffs[-1].end_ts
    reply = reads.get_unit_query(handle, "exp", "arpu", at=f"{end:%Y-%m-%d %H:%M:%S}")
    assert executed == [] and "_ab_exposures" in reply["metric_sql"]


def test_it_is_refused_unless_the_door_exposes_sql(tmp_path):
    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
    handle = _handle(tmp_path, warehouse, tables, experiment, expose_sql=False)
    with pytest.raises(InvalidRequestError, match="does not expose SQL"):
        reads.get_unit_query(handle, "exp", "arpu")


@pytest.mark.parametrize(
    ("at", "needle"),
    [
        ("yesterday", "not an ISO"),
        ("2024-07-03T00:00:00+03:00", "UTC instant"),
        ("2024-07-03T07:13:00", "not a cutoff"),
    ],
)
def test_a_bad_at_is_a_request_error(tmp_path, at, needle):
    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
    handle = _handle(tmp_path, warehouse, tables, experiment)
    with pytest.raises(InvalidRequestError, match=needle):
        reads.get_unit_query(handle, "exp", "arpu", at=at)


class TestSigning:
    def test_settings_are_signed_and_checked_on_the_server(self, tmp_path):
        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        handle = _handle(tmp_path, warehouse, tables, experiment, secret=SECRET)
        issued = reads.get_method_settings(handle, "exp", "arpu")
        assert issued["signed"] and issued["signature"].startswith("hmac-sha256:v1:")
        check = reads.get_settings_check(handle, issued["settings"], issued["signature"])
        assert check["verified"] is True

    @pytest.mark.parametrize(
        "alter",
        [
            lambda s: s.update(effective_alpha=0.5),
            lambda s: s.update(desired_direction="decrease"),
            lambda s: s["params"].update(test_type="absolute"),
            lambda s: s.update(pairs=[["treatment", "control"]]),
        ],
    )
    def test_any_alteration_fails_the_check(self, tmp_path, alter):
        """Including alpha and direction — the two a bare method_config_id cannot see."""
        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        handle = _handle(tmp_path, warehouse, tables, experiment, secret=SECRET)
        issued = reads.get_method_settings(handle, "exp", "arpu")
        settings = json.loads(json.dumps(issued["settings"]))
        alter(settings)
        assert reads.get_settings_check(handle, settings, issued["signature"])["verified"] is False

    def test_another_servers_key_does_not_verify(self, tmp_path):
        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        ours = _handle(tmp_path, warehouse, tables, experiment, secret=SECRET)
        theirs = _handle(tmp_path, warehouse, tables, experiment, secret=b"z" * 40)
        issued = reads.get_method_settings(theirs, "exp", "arpu")
        assert (
            reads.get_settings_check(ours, issued["settings"], issued["signature"])["verified"]
            is False
        )

    def test_no_key_means_unsigned_and_unanswerable(self, tmp_path):
        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        handle = _handle(tmp_path, warehouse, tables, experiment)
        issued = reads.get_method_settings(handle, "exp", "arpu")
        assert issued["signature"] is None and not issued["signed"]
        assert reads.get_settings_check(handle, issued["settings"], "x")["verified"] is None

    @pytest.mark.parametrize("signature", [None, "", "md5:abc", "hmac-sha256:v1:" + "0" * 64, 7])
    def test_a_malformed_signature_is_simply_not_verified(self, tmp_path, signature):
        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        handle = _handle(tmp_path, warehouse, tables, experiment, secret=SECRET)
        issued = reads.get_method_settings(handle, "exp", "arpu")
        assert reads.get_settings_check(handle, issued["settings"], signature)["verified"] is False

    def test_an_altered_dict_does_not_keep_the_sidecars_signature(self, tmp_path):
        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        handle = _handle(tmp_path, warehouse, tables, experiment, secret=SECRET)
        end = experiment.grid().cutoffs[-1].end_ts
        reply = reads.get_unit_query(handle, "exp", "arpu", at=f"{end:%Y-%m-%dT%H:%M:%S}")
        data, _ = _run_query(tmp_path, warehouse, reply, "sig")
        settings = json.loads(json.dumps(reply["settings"]))
        settings["effective_alpha"] = 0.2
        assert compare_file(data, settings).signature is None
        assert compare_file(data).signature == reply["signature"]


def test_the_signature_note_never_claims_the_numbers():
    assert "not that any number was computed" in reads._SIGNATURE_NOTE  # noqa: SLF001


class TestReviewPins:
    def test_render_cutoff_is_exactly_what_load_cutoff_executes(self, tmp_path, monkeypatch):
        """Builtin drift between the two would be invisible to the parity test on
        metrics that never reference ab_cov_* — so compare the SQL itself."""
        from abkit.loaders.exposure_source import build_cohort_backend

        metric, method = FAMILIES["cuped"]
        warehouse, tables, experiment = _setup(method, metric)
        grid = experiment.grid()
        comparison = experiment.comparisons[0]
        metric_config = ALL_METRICS[metric]
        sql = metric_config.get_query_text(None)
        backend, _ = build_cohort_backend(warehouse, experiment, None, grid)
        executed: list[str] = []
        real = warehouse.execute_query
        monkeypatch.setattr(
            warehouse, "execute_query", lambda q, p=None: (executed.append(q), real(q, p))[1]
        )
        backend.load_cutoff(comparison, metric_config, sql, grid, grid.cutoffs[-1])
        rendered, pre = backend.render_cutoff(
            comparison, metric_config, sql, grid, grid.cutoffs[-1]
        )
        assert executed == [rendered, pre]

    def test_an_empty_cohort_is_refused_not_rendered(self, tmp_path):
        from abkit.control import NotReadyError

        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        handle = _handle(tmp_path, warehouse, tables, experiment)
        warehouse.cohort.clear()
        end = experiment.grid().cutoffs[-1].end_ts
        with pytest.raises(NotReadyError, match="no enrolled units"):
            reads.get_unit_query(handle, "exp", "arpu", at=f"{end:%Y-%m-%dT%H:%M:%S}")

    def test_a_zero_utc_offset_is_accepted(self, tmp_path):
        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        handle = _handle(tmp_path, warehouse, tables, experiment)
        end = experiment.grid().cutoffs[-1].end_ts
        reply = reads.get_unit_query(handle, "exp", "arpu", at=f"{end:%Y-%m-%dT%H:%M:%S}+00:00")
        assert reply["end_ts"].startswith(f"{end:%Y-%m-%dT%H:%M:%S}")

    def test_an_untyped_csv_stratum_is_refused_not_guessed(self, tmp_path):
        from abkit.local import LocalError

        metric, method = FAMILIES["stratified"]
        warehouse, tables, experiment = _setup(method, metric)
        handle = _handle(tmp_path, warehouse, tables, experiment)
        end = experiment.grid().cutoffs[-1].end_ts
        reply = reads.get_unit_query(handle, "exp", metric, at=f"{end:%Y-%m-%dT%H:%M:%S}")
        data, _ = _run_query(tmp_path, warehouse, reply, "strat")
        with pytest.raises(LocalError, match="stratum_type"):
            compare_file(data)

    def test_a_missing_covariate_names_covariate_file(self, tmp_path):
        from abkit.local import LocalError

        metric, method = FAMILIES["cuped"]
        warehouse, tables, experiment = _setup(method, metric)
        handle = _handle(tmp_path, warehouse, tables, experiment)
        end = experiment.grid().cutoffs[-1].end_ts
        reply = reads.get_unit_query(handle, "exp", metric, at=f"{end:%Y-%m-%dT%H:%M:%S}")
        data, _ = _run_query(tmp_path, warehouse, reply, "cuped")
        with pytest.raises(LocalError, match="covariate_file"):
            compare_file(data)

    def test_a_signature_from_another_project_does_not_verify(self, tmp_path):
        """One key serves every project: the project is signed with the settings."""
        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        ours = _handle(tmp_path, warehouse, tables, experiment, secret=SECRET)
        other_project = PROJECT.model_copy(update={"name": "other"})
        theirs = _handle(tmp_path, warehouse, tables, experiment, secret=SECRET)
        theirs.project = other_project
        issued = reads.get_method_settings(theirs, "exp", "arpu")
        assert (
            reads.get_settings_check(ours, issued["settings"], issued["signature"])["verified"]
            is False
        )

    def test_a_signature_outlives_a_config_change_but_says_it_is_stale(self, tmp_path):
        warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
        handle = _handle(tmp_path, warehouse, tables, experiment, secret=SECRET)
        issued = reads.get_method_settings(handle, "exp", "arpu")
        fresh = reads.get_settings_check(handle, issued["settings"], issued["signature"])
        assert fresh["verified"] is True and fresh["current"] is True
        handle.set_experiments(
            [(tmp_path / "exp.yml", experiment.model_copy(update={"alpha": 0.2}))]
        )
        stale = reads.get_settings_check(handle, issued["settings"], issued["signature"])
        assert stale["verified"] is True and stale["current"] is False
        assert "no longer the team's method" in stale["note"]


def test_the_hosted_door_never_unredacts_errors(tmp_path):
    from abkit.control.project import ProjectHandle

    handle = ProjectHandle.for_dashboard(
        project=PROJECT,
        project_root=tmp_path,
        tables=None,
        manager=None,
        db_lock=threading.Lock(),
        jobs=JobManager(),
        profile=None,
    )
    handle.expose_sql = True
    assert handle.errors_exposed is True  # stdio: one switch
    handle.expose_errors = False
    assert handle.errors_exposed is False  # hosted: pinned off
