"""``abkit.local``'s contract beyond parity: refusals, segments, the marker."""

from __future__ import annotations

import copy

import pytest
from test_local_parity import FAMILIES, _export, _setup

from abkit.local import EXPLORATORY_NOTE, LocalError, compare_file, compare_segments, read_sidecar
from abkit.local.files import read_unit_file
from abkit.local.sidecar import Sidecar


@pytest.fixture
def exported(tmp_path):
    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
    return _export(tmp_path, warehouse, tables, experiment)


@pytest.fixture
def exported_boot(tmp_path):
    metric, method = FAMILIES["stratified"]
    warehouse, tables, experiment = _setup(method, metric)
    return _export(tmp_path, warehouse, tables, experiment)


class TestMarker:
    def test_the_marker_is_fields_not_prose(self, exported):
        result = compare_file(exported.path).to_dict()
        assert result["exploratory"] is True and result["decision_valid"] is False
        assert result["note"] == EXPLORATORY_NOTE
        assert result["settings_verified"] is None  # only the server can check it
        assert result["algorithm_version"] == result["settings_algorithm_version"] == 1

    def test_the_marker_cannot_be_constructed_away(self, exported):
        from abkit.local.compare import ExploratoryResult

        with pytest.raises(TypeError):
            ExploratoryResult(
                settings={},
                pairs=(),
                reproduces_row=None,
                reproduces_note=None,
                decision_valid=True,
            )  # type: ignore[call-arg]

    def test_signature_rides_verbatim(self, exported):
        assert compare_file(exported.path, signature="abc").signature == "abc"


class TestSettings:
    def test_without_settings_or_sidecar_it_refuses(self, exported):
        with pytest.raises(LocalError, match="no settings"):
            compare_file(exported.path, sidecar=False)

    def test_explicit_settings_without_a_sidecar_compute_but_claim_nothing(self, exported):
        settings = read_sidecar(exported.path).settings
        result = compare_file(exported.path, settings, sidecar=False)
        assert result.reproduces_row is None and "no sidecar" in result.reproduces_note
        with_sidecar = compare_file(exported.path)
        assert [p.numbers() for p in result.pairs] == [p.numbers() for p in with_sidecar.pairs]

    def test_an_edited_method_config_id_is_refused(self, exported):
        settings = copy.deepcopy(read_sidecar(exported.path).settings)
        settings["method_config_id"] = "0" * 64
        with pytest.raises(LocalError, match="method_config_id does not match"):
            compare_file(exported.path, settings)

    def test_always_valid_settings_are_refused(self, exported):
        settings = copy.deepcopy(read_sidecar(exported.path).settings)
        settings["ci_kind"] = "always_valid"
        with pytest.raises(LocalError, match="always-valid"):
            compare_file(exported.path, settings)

    @pytest.mark.parametrize("key", ["pairs", "effective_alpha", "format"])
    def test_missing_or_foreign_keys_are_refused(self, exported, key):
        settings = copy.deepcopy(read_sidecar(exported.path).settings)
        if key == "format":
            settings["format"] = 99
        else:
            del settings[key]
        with pytest.raises(LocalError):
            compare_file(exported.path, settings)

    def test_other_settings_claim_no_reproduction(self, exported):
        settings = copy.deepcopy(read_sidecar(exported.path).settings)
        settings["effective_alpha"] = 0.01
        result = compare_file(exported.path, settings)
        assert result.reproduces_row is None
        assert "other than the exported row's" in result.reproduces_note

    def test_a_resampling_method_needs_the_sidecar(self, exported_boot):
        settings = read_sidecar(exported_boot.path).settings
        with pytest.raises(LocalError, match="seed"):
            compare_file(exported_boot.path, settings, sidecar=False, stratum_type="int")


class TestFiles:
    @pytest.mark.parametrize(
        ("content", "needle"),
        [
            ("", "empty"),
            ("unit,unit,variant\n", "duplicate column"),
            ("unit,variant,value\nc1,control\n", "has 2 fields"),
            ("unit,variant,value\nc1,control,abc\n", "not a number"),
            ("unit,variant,value\nc1,gamma,1.0\n", "not one of"),
            ("unit,variant,value\nc1,control,1.0\nc1,control,2.0\n", "duplicate units"),
            ("unit,variant\nc1,control\n", "no column 'value'"),
        ],
    )
    def test_a_malformed_file_is_refused(self, exported, tmp_path, content, needle):
        bad = tmp_path / "bad.csv"
        bad.write_text(content)
        settings = read_sidecar(exported.path).settings
        with pytest.raises(LocalError, match=needle):
            compare_file(bad, settings, sidecar=False)

    def test_an_unsupported_suffix_is_refused(self, tmp_path):
        with pytest.raises(LocalError, match="unsupported file type"):
            read_unit_file(tmp_path / "x.xlsx")

    def test_a_sidecar_from_another_format_is_refused(self, exported):
        data = read_sidecar(exported.path).to_dict() | {"format": 2}
        with pytest.raises(LocalError, match="sidecar format"):
            Sidecar.from_dict(data)

    def test_the_csv_round_trips_every_double(self, exported):
        """repr() is the shortest string that parses back to the SAME double."""
        unit_file = read_unit_file(exported.path)
        for cell in unit_file.columns["value"]:
            assert repr(float(cell)) == cell

    def test_a_renamed_column_is_read_through_columns(self, exported):
        original = [p.numbers() for p in compare_file(exported.path).pairs]
        text = exported.path.read_text().replace("unit,variant,value", "user_id,arm,gross", 1)
        exported.path.write_text(text)
        result = compare_file(
            exported.path, columns={"unit": "user_id", "variant": "arm", "value": "gross"}
        )
        assert [p.numbers() for p in result.pairs] == original
        # the file is not the one the export wrote: nothing is claimed about it
        assert result.reproduces_row is None and "digest" in result.reproduces_note

    def test_a_columns_only_sidecar_is_named_as_not_a_sidecar(self, exported):
        with pytest.raises(LocalError, match="not an abkit sidecar"):
            Sidecar.from_dict({"columns": {"unit": "user_id"}})

    def test_a_newer_sidecar_key_is_kept_not_refused(self, exported):
        data = read_sidecar(exported.path).to_dict() | {"signature": "sig", "added_later": 1}
        sidecar = Sidecar.from_dict(data)
        assert sidecar.signature == "sig" and sidecar.extra == {"added_later": 1}
        assert Sidecar.from_dict(sidecar.to_dict()) == sidecar

    def test_a_bom_csv_reads_like_a_plain_one(self, exported):
        raw = exported.path.read_bytes()
        exported.path.write_bytes(b"\xef\xbb\xbf" + raw)
        assert compare_file(exported.path).pairs[0].effect is not None

    def test_a_non_utf8_csv_is_a_local_error(self, exported, tmp_path):
        bad = tmp_path / "latin.csv"
        bad.write_bytes("unit,variant,value\nc\xe9,control,1.0\n".encode("latin-1"))
        with pytest.raises(LocalError, match="not UTF-8"):
            read_unit_file(bad)

    def test_a_paired_method_is_refused(self, exported):
        settings = copy.deepcopy(read_sidecar(exported.path).settings)
        from abkit.stats import create_method

        settings["method"] = "paired-t-test"
        settings["method_config_id"] = create_method("paired-t-test").method_config_id
        with pytest.raises(LocalError, match="paired design"):
            compare_file(exported.path, settings)

    @pytest.mark.parametrize(
        ("key", "value"),
        [("min_units_per_arm", None), ("effective_alpha", 2.0), ("pairs", []), ("params", [])],
    )
    def test_a_mistyped_setting_is_refused(self, exported, key, value):
        settings = copy.deepcopy(read_sidecar(exported.path).settings)
        settings[key] = value
        with pytest.raises(LocalError, match=key):
            compare_file(exported.path, settings)

    def test_a_flipped_role_flag_is_a_local_error(self, exported):
        settings = copy.deepcopy(read_sidecar(exported.path).settings)
        settings["has_stratum"] = True
        with pytest.raises(LocalError):
            compare_file(exported.path, settings)


class TestSegments:
    def test_one_exploratory_result_per_value(self, exported_boot):
        results = compare_segments(exported_boot.path, column="stratum")
        assert [r.segment["value"] for r in results] == sorted({str(i) for i in range(11)})
        assert (
            sum(r.segment["rows"] for r in results) == read_unit_file(exported_boot.path).row_count
        )
        for result in results:
            assert result.exploratory and not result.decision_valid
            assert result.reproduces_row is None

    def test_segments_draw_different_seeds(self, exported_boot):
        """Two identical segments must not share a draw: the seed carries the segment."""
        from abkit.local.compare import _seed_for

        settings = read_sidecar(exported_boot.path).settings
        end = read_sidecar(exported_boot.path).end_ts
        a = _seed_for(settings, end, ("segment:stratum=1",))("control", "treatment", 200)
        b = _seed_for(settings, end, ("segment:stratum=2",))("control", "treatment", 200)
        whole = _seed_for(settings, end)("control", "treatment", 200)
        assert len({a, b, whole}) == 3

    def test_too_many_values_is_refused_not_truncated(self, exported_boot):
        with pytest.raises(LocalError, match="over max_segments=5"):
            compare_segments(exported_boot.path, column="stratum", max_segments=5)

    def test_an_unknown_column_is_refused(self, exported_boot):
        with pytest.raises(LocalError, match="no column 'platform'"):
            compare_segments(exported_boot.path, column="platform")


def test_the_local_path_opens_no_warehouse(exported_boot, monkeypatch):
    """compare_file / compare_segments construct no database manager at all.

    (Importing ``abkit.config`` already imports the driver MODULES when they are
    installed — that predates this WP. What the local path promises is that it
    never builds a manager, so a laptop with no warehouse access computes.)
    """
    from abkit.database.manager import BaseDatabaseManager

    def refuse(self, *args, **kwargs):
        raise AssertionError("the local path built a database manager")

    monkeypatch.setattr(BaseDatabaseManager, "__init__", refuse)
    assert compare_file(exported_boot.path).reproduces_row is True
    assert compare_segments(exported_boot.path, column="stratum")


def test_an_unsorted_file_is_compared_in_the_pipelines_order(exported_boot):
    """A caller's file (a warehouse export) need not be sorted: the bootstrap
    draw indexes units in load_metric's str-sorted order, so compare_file must
    re-sort, not trust the file."""
    original = [p.numbers() for p in compare_file(exported_boot.path).pairs]
    lines = exported_boot.path.read_text().splitlines()
    header, body = lines[0], lines[1:]
    exported_boot.path.write_text("\n".join([header, *reversed(body)]) + "\n")
    assert [p.numbers() for p in compare_file(exported_boot.path).pairs] == original


def test_compare_segments_puts_the_segment_into_the_seed(exported_boot, monkeypatch):
    import abkit.stats as stats

    seen: list[tuple] = []
    real = stats.derive_seed

    def spy(*parts):
        seen.append(parts)
        return real(*parts)

    monkeypatch.setattr(stats, "derive_seed", spy)
    # ~22 units per arm per segment: below the default gate every segment is
    # withheld and nothing is drawn, so lower it for this probe
    settings = copy.deepcopy(read_sidecar(exported_boot.path).settings)
    settings["min_units_per_arm"] = 5
    results = compare_segments(exported_boot.path, settings, column="stratum")
    assert not any(p.withheld for r in results for p in r.pairs)
    assert len(seen) == len(results)
    assert all(parts[-1].startswith("segment:stratum=") for parts in seen)


class TestReviewPins:
    def test_an_unchanged_file_read_with_other_columns_claims_nothing(self, tmp_path):
        """Swapping value and covariate gives other numbers; without the check
        that would read as False — 'this install computes differently' — about
        an install that is fine."""
        metric, method = FAMILIES["cuped"]
        warehouse, tables, experiment = _setup(method, metric)
        out = _export(tmp_path, warehouse, tables, experiment)
        swapped = {"value": "covariate", "covariate": "value"}
        result = compare_file(out.path, columns=swapped)
        assert result.reproduces_row is None and "other columns" in result.reproduces_note

    def test_a_tail_p_value_is_compared_relatively(self):
        from abkit.local.compare import numbers_match

        base = {
            "size_1": 1,
            "size_2": 1,
            "withheld": False,
            "reject": True,
            "effect": 0.1,
            "left_bound": 0.0,
            "right_bound": 0.2,
        }
        assert not numbers_match({**base, "pvalue": 1e-30}, {**base, "pvalue": 9e-13})
        assert numbers_match({**base, "pvalue": 0.0}, {**base, "pvalue": 0.0})

    def test_a_method_refusal_is_a_local_error(self, exported_boot):
        settings = copy.deepcopy(read_sidecar(exported_boot.path).settings)
        settings["has_stratum"] = False  # stratify=True with no strata: the method refuses
        with pytest.raises(LocalError, match="the method refused"):
            compare_file(exported_boot.path, settings)

    def test_verified_cannot_be_constructed(self):
        from abkit.local.compare import ExploratoryResult

        with pytest.raises(TypeError):
            ExploratoryResult(
                settings={},
                pairs=(),
                reproduces_row=None,
                reproduces_note=None,
                settings_verified=True,
            )  # type: ignore[call-arg]


class TestJoinCovariate:
    """The pipeline's pre-period rule, transcribed: NULL dropped, absent → 0.0,
    a unit under several arms keeps the LAST in arm-name order."""

    def _files(self, tmp_path, pre_rows):
        from abkit.local.files import read_unit_file

        main = tmp_path / "m.csv"
        main.write_text("unit,variant,value\nu1,a,1.0\nu2,a,2.0\nu3,b,3.0\n")
        pre = tmp_path / "p.csv"
        pre.write_text("unit,variant,value\n" + "".join(f"{r}\n" for r in pre_rows))
        return read_unit_file(main), read_unit_file(pre)

    def _join(self, unit_file, pre):
        from abkit.local.files import join_covariate

        joined = join_covariate(
            unit_file,
            pre,
            unit_column="unit",
            covariate_column="covariate",
            pre_unit="unit",
            pre_variant="variant",
            pre_value="value",
        )
        return dict(zip(joined.columns["unit"], joined.columns["covariate"], strict=True))

    def test_null_and_absent_both_become_zero(self, tmp_path):
        main, pre = self._files(tmp_path, ["u1,a,", "u2,a,5.0"])
        assert self._join(main, pre) == {"u1": 0.0, "u2": 5.0, "u3": 0.0}

    def test_a_unit_under_two_arms_keeps_the_last_arm_by_name(self, tmp_path):
        main, pre = self._files(tmp_path, ["u1,b,9.0", "u1,a,4.0"])
        assert self._join(main, pre)["u1"] == 9.0  # 'b' sorts after 'a'

    def test_the_rule_matches_the_pipelines_own_loader(self, tmp_path):
        """Same rows through load_covariate_from_preperiod's dict-building."""
        import math

        from abkit.loaders.metric_loader import MetricLoadResult

        main, pre = self._files(tmp_path, ["u1,b,9.0", "u1,a,4.0", "u2,a,", "u3,b,7.5"])
        ours = self._join(main, pre)
        # the loader's covariate dict: arms in sorted order, NaN dropped, last wins
        expected: dict[str, float] = {}
        for arm in sorted({"a", "b"}):
            for unit, arm_of, value in (
                ("u1", "b", 9.0),
                ("u1", "a", 4.0),
                ("u2", "a", math.nan),
                ("u3", "b", 7.5),
            ):
                if arm_of == arm and not math.isnan(value):
                    expected[unit] = value
        loaded = MetricLoadResult(
            "m",
            {
                "a": __import__("numpy").array(["u1", "u2"], dtype=object),
                "b": __import__("numpy").array(["u3"], dtype=object),
            },
            {"a": {}, "b": {}},
            {"a": None, "b": None},
        )
        loaded.attach_covariate(expected)
        pipeline = {
            "u1": loaded.roles_by_variant["a"]["covariate"][0],
            "u2": loaded.roles_by_variant["a"]["covariate"][1],
            "u3": loaded.roles_by_variant["b"]["covariate"][0],
        }
        assert ours == pipeline

    def test_a_duplicate_within_an_arm_is_refused(self, tmp_path):
        main, pre = self._files(tmp_path, ["u1,a,1.0", "u1,a,2.0"])
        with pytest.raises(LocalError, match="twice"):
            self._join(main, pre)

    def test_a_file_that_already_has_a_covariate_is_refused(self, tmp_path):
        main, pre = self._files(tmp_path, ["u1,a,1.0"])
        main.columns["covariate"] = [0.0, 0.0, 0.0]
        with pytest.raises(LocalError, match="not both"):
            self._join(main, pre)
