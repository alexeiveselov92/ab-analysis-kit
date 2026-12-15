"""The M3 report half of the exit gate: ``abk init && abk run --report``.

Extends the M2 first-run harness (the in-memory seed mirror — no Docker): a
fresh scaffolded project must reach a verdict-bearing, self-contained offline
readout. Asserts the baked document (placeholders consumed, zero network,
bundle global + §4 marker classes) AND the baked payload structurally —
verdict block, SRM block, calibration empty-state, per-point peeking flags
(``hz``/``ins``/``blk``), the ``look`` block — plus regeneration stability:
a re-run's payload is byte-stable modulo ``generated_at`` (m3 plan WP10).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_first_run import SeedMirrorWarehouse

import abkit.config.profile as profile_mod
from abkit.cli.main import cli

runner = CliRunner()

PLACEHOLDERS = ("__CONFIG__", "__PLATFORM_JS__", "__TITLE__", "__FAVICON__")
MARKERS = ("abk-prehorizon", "abk-insufficient", "abk-srm-fail")


@pytest.fixture
def scaffolded(tmp_path, monkeypatch):
    from datetime import datetime

    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    monkeypatch.chdir(tmp_path / "demo")
    warehouse = SeedMirrorWarehouse()
    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", lambda self: warehouse)
    import abkit.pipeline.driver as driver_mod

    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(2024, 8, 1))
    return warehouse


def _baked_config(html: str) -> dict:
    line = next(ln for ln in html.splitlines() if "window.__ABK_PLATFORM_CONFIG__" in ln)
    baked = line.split("window.__ABK_PLATFORM_CONFIG__ = ", 1)[1]
    assert baked.endswith(";</script>")
    return json.loads(baked[: -len(";</script>")])


def _run_report(select: str = "example_signup_test") -> dict:
    result = runner.invoke(cli, ["run", "--select", select, "--report"])
    assert result.exit_code == 0, result.output
    report = Path("reports") / f"{select}.html"
    assert report.is_file(), "the donor path convention: reports/<experiment>.html"
    return _baked_config(report.read_text(encoding="utf-8"))


E = "/projects/demo/experiments/example_signup_test"


class TestFirstReport:
    def test_scaffold_to_verdict_bearing_selfcontained_readout(self, scaffolded):
        result = runner.invoke(cli, ["run", "--select", "example_signup_test", "--report"])
        assert result.exit_code == 0, result.output
        html = (Path("reports") / "example_signup_test.html").read_text(encoding="utf-8")

        # self-containment: placeholders consumed, bundle + mount present,
        # zero network — the fonts ride as data URIs; the one tolerated
        # substring is the SVG-namespace URI
        for placeholder in PLACEHOLDERS:
            assert placeholder not in html
        assert 'id="abk-platform"' in html and "__ABK_PLATFORM__" in html
        stripped = html.replace("http://www.w3.org", "")
        assert "http://" not in stripped
        assert "https://" not in stripped

        # the §4 machine-checkable markers ship inside the inlined bundle
        for marker in MARKERS:
            assert marker in html

        config = _baked_config(html)
        assert config["fonts"], "the brand fonts are inlined"
        replies = config["snapshot"]["replies"]

        # the verdict: the row's own readout, a real word with its rationale
        row = replies[f"{E}/row?window=" + replies["/projects/demo/board"]["initial_window"]]
        assert row["verdicts"], "a main-metric verdict must be present"
        assert row["verdicts"][0]["verdict"] in ("WIN", "LOSE", "FLAT", "INCONCLUSIVE")
        assert row["rationale"]

        # the SRM gate: healthy 50/50 seed
        assert row["srm_flag"] in (False, 0, None)

        # every metric's latest look, and the main metric's whole series
        results = replies[f"{E}/results"]
        signup = next(c for c in results["comparisons"] if c["metric"] == "example_signup_cr")
        assert signup["pairs"][0]["looks"] == 14
        series_key = next(
            k for k in replies if k.startswith(f"{E}/series?") and "example_signup_cr" in k
        )
        points = replies[series_key]["points"]
        assert len(points) == 14
        assert all(not p["insufficient_data"] for p in points), "healthy seed: nothing demoted"
        assert all(not p["srm_flag"] for p in points), "healthy seed: no SRM block"
        assert {"mde", "cov_value_1", "cov_value_2"} <= set(points[-1])

        # a saved report writes nothing and asks nothing
        assert replies["/me"] == {
            "identity": None,
            "roles": [],
            "writes": False,
            "config_writes": None,
            "checkout_refresh": False,
        }

    def test_rerun_regenerates_the_same_replies(self, scaffolded):
        first = _run_report()["snapshot"]
        second = _run_report()["snapshot"]  # plans 0 cutoffs, still re-emits (D8)

        def stable(snap: dict) -> dict:
            replies = json.loads(json.dumps(snap["replies"]))
            replies["/projects/demo/board"].pop("generated_at", None)
            return replies

        assert stable(first) == stable(second)

    def test_report_never_fails_the_run(self, scaffolded, monkeypatch):
        """Best-effort emission: a builder crash yellow-skips; run exits 0."""
        import abkit.reporting as reporting_mod

        def boom(*args, **kwargs):
            raise RuntimeError("builder exploded")

        monkeypatch.setattr(reporting_mod, "build_report_payload", boom)
        result = runner.invoke(cli, ["run", "--select", "example_signup_test", "--report"])
        assert result.exit_code == 0, result.output
        assert re.search(r"report skipped", result.output, re.IGNORECASE), result.output
