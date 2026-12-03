"""Root test fixtures: put the repo root and tests/_helpers on sys.path.

The repo-root insert lets ``from tests.<pkg> import ...`` resolve regardless of how
``pip install -e .`` exposes the tree — a strict (PEP-660) editable install does not
put the root on ``sys.path``, which silently broke CI collection (m4 CI fix). This
conftest is the ancestor of every test module, so it runs before any collection.
"""

import os
import sys
from pathlib import Path

# One BLAS thread per test process, set BEFORE numpy is first imported. The
# suite runs in parallel (pytest-xdist), and OpenBLAS defaults to one thread per
# CORE in EVERY worker: 4 workers x 12 threads oversubscribe the machine, and
# even serially the default threading made the M7 perf gate's small GEMMs 3-5x
# slower (measured 14-16 s vs 3-5 s per reference cell), so it flaked under
# load. One thread is also the fixed BLAS configuration under which float
# aggregates are byte-reproducible (M7 D13). An explicit setting still wins.
for _blas_threads in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_blas_threads, "1")

_ROOT = Path(__file__).parent.parent
_HELPERS = Path(__file__).parent / "_helpers"
for _path in (_HELPERS, _ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))


# ── one scaffolded-and-run `demo` project per test process ──────────────────
#
# `abk init demo` + `abk run --select example_signup_test` over the in-memory
# SeedMirrorWarehouse costs ~0.6 s, and the serve/MCP suites need exactly that
# state before most of their tests. Build it ONCE per process (per xdist
# worker), then give every test a private copy: the project tree copied, the
# warehouse deep-copied. Nothing is shared between tests.

import pytest  # noqa: E402

SEEDED_EXPERIMENT = "example_signup_test"
SEEDED_NOW = (2024, 8, 1)


@pytest.fixture(scope="session")
def _seeded_demo_template(tmp_path_factory):
    from datetime import datetime

    from click.testing import CliRunner

    import abkit.config.profile as profile_mod
    import abkit.pipeline.driver as driver_mod
    from abkit.cli.main import cli
    from tests.e2e.test_first_run import SeedMirrorWarehouse

    base = tmp_path_factory.mktemp("seeded_demo")
    runner = CliRunner()
    warehouse = SeedMirrorWarehouse()
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(base)
        assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
        project = base / "demo"
        patch.chdir(project)
        patch.setattr(profile_mod.ProfileConfig, "create_manager", lambda self, **kw: warehouse)
        patch.setattr(driver_mod, "now_utc_naive", lambda: datetime(*SEEDED_NOW))
        result = runner.invoke(cli, ["run", "--select", SEEDED_EXPERIMENT])
        assert result.exit_code == 0, result.output
    return project, warehouse


@pytest.fixture
def seeded_demo(_seeded_demo_template, tmp_path, monkeypatch):
    """A private copy of the scaffolded `demo` project after one `abk run`.

    The cwd is the project; `ProfileConfig.create_manager` answers with this
    test's own warehouse copy, and the driver's clock is the seeded run's.
    Returns ``(project_root, warehouse)``.
    """
    import copy
    import shutil
    from datetime import datetime

    import abkit.config.profile as profile_mod
    import abkit.pipeline.driver as driver_mod

    template_project, template_warehouse = _seeded_demo_template
    project = tmp_path / "demo"
    shutil.copytree(template_project, project)
    warehouse = copy.deepcopy(template_warehouse)
    monkeypatch.chdir(project)
    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", lambda self, **kw: warehouse)
    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(*SEEDED_NOW))
    return project, warehouse
