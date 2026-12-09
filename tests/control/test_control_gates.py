"""The three structural gates of ``abkit/control/`` (m17 APP-1 DoD).

1. **The import rule.** ``control/`` never imports ``abkit.stats`` or
   ``abkit.cli``. A number reaches a door only through a named library seam,
   and a pipeline action only through an ``abk`` subprocess — so a control
   module reaching for the stats core is computing a statistic itself, and
   one reaching for the CLI is detectkit's ``control/`` → ``cli`` dependency
   (m17 §7 item 11), which made every door import click.
2. **The lock rule.** ``control/`` never names the pipeline-lock write API.
   The m11 gate over ``tuning/dashboard_server.py`` stops at that module, and
   the work now happens one layer down.
3. **Isolation.** The pipeline, the stats core and ``abkit.cli.main`` never
   import ``abkit.control``. Checked in a FRESH interpreter, because the test
   session has long since imported everything.

Every gate is proven to bite on a hostile source (the m11 rule: a gate that
forbids something must be shown to fire).
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

import abkit.control

CONTROL_DIR = Path(abkit.control.__file__).parent
ABKIT_DIR = CONTROL_DIR.parent
#: recursive: a future subpackage (``control/x/y.py``) is gated, not skipped
CONTROL_SOURCES = sorted(CONTROL_DIR.rglob("*.py"))

#: The two doors built on the layer (m17 APP-9 widened the import and lock rules
#: to them): ``abk serve`` and the MCP door. Their own job is transport, so the
#: same two rules hold — a door computing a statistic or taking the pipeline
#: lock would be the APP-1 layer's breach, one directory up.
DOOR_SOURCES = sorted(
    path for package in ("serve", "mcp") for path in (ABKIT_DIR / package).rglob("*.py")
)
GATED_SOURCES = CONTROL_SOURCES + DOOR_SOURCES


def _package_of(path: Path) -> str:
    """The dotted package a relative import in *path* resolves against."""
    return ".".join(("abkit", *path.parent.relative_to(ABKIT_DIR).parts))


#: The packages the control layer may never import (directly). The rule is
#: about direct imports: ``tuning/overview`` → ``pipeline/readout`` →
#: ``abkit.stats`` is exactly the named-seam path the rule permits.
FORBIDDEN_PACKAGES = ("abkit.stats", "abkit.cli")

#: The pipeline-lock WRITE API. ``clear_lock`` is the force-release ``abk
#: unlock`` uses: a row read calling it would free a RUNNING job's lock, so it
#: is as forbidden as acquiring one. ``check_lock`` — the read-only probe behind
#: a row's ``locked`` chip — is deliberately not in it (m11 DASH-3).
LOCK_WRITE_API = {"acquire_lock", "release_lock", "try_acquire_lock", "clear_lock"}


def _imported_modules(source: str, *, package: str = "abkit.control") -> list[str]:
    """Every module name *source* imports, relative imports resolved.

    ``from abkit import stats`` is an import of ``abkit.stats``, so a
    ``from X import name`` contributes both ``X`` and ``X.name``. Only the
    first would let that spelling through.
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and _call_name(node.func) in {"import_module", "__import__"}
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            # `importlib.import_module("abkit.stats")` / `__import__("abkit.cli")`
            found.append(node.args[0].value)
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[: len(parts) - node.level + 1])
                module = f"{base}.{node.module}" if node.module else base
            else:
                module = node.module or ""
            found.append(module)
            found.extend(f"{module}.{alias.name}" for alias in node.names)
    return found


def _call_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _forbidden_imports(source: str, package: str = "abkit.control") -> list[str]:
    return sorted(
        {
            name
            for name in _imported_modules(source, package=package)
            for forbidden in FORBIDDEN_PACKAGES
            if name == forbidden or name.startswith(f"{forbidden}.")
        }
    )


def _lock_api_references(source: str) -> list[str]:
    """Every spelling of a lock-API name: an attribute, a bare name (an
    imported function), or a string constant (``getattr(t, "acquire_lock")``)."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in LOCK_WRITE_API:
            found.append(node.attr)
        elif isinstance(node, ast.Name) and node.id in LOCK_WRITE_API:
            found.append(node.id)
        elif isinstance(node, ast.Constant) and node.value in LOCK_WRITE_API:
            found.append(str(node.value))
    return found


class TestTheGatesSeeTheWholePackage:
    def test_the_package_has_the_modules_the_plan_names(self):
        """A glob over an emptied or moved directory would pass every gate."""
        names = {path.stem for path in CONTROL_SOURCES}
        assert {
            "actor",
            "errors",
            "project",
            "registry",
            "queries",
            "actions",
            "serialize",
            "commands",
        } <= names

    def test_the_doors_are_in_the_gates_too(self):
        names = {f"{path.parent.name}/{path.stem}" for path in DOOR_SOURCES}
        assert {"serve/app", "serve/api_v1", "serve/web", "mcp/server", "mcp/declarations"} <= names

    def test_a_nested_module_resolves_against_its_own_package(self):
        assert _package_of(ABKIT_DIR / "serve" / "routes" / "x.py") == "abkit.serve.routes"
        assert _package_of(ABKIT_DIR / "control" / "project.py") == "abkit.control"


class TestImportRule:
    @pytest.mark.parametrize(
        "path", GATED_SOURCES, ids=lambda path: f"{path.parent.name}/{path.name}"
    )
    def test_no_control_or_door_module_imports_stats_or_cli(self, path):
        source = path.read_text(encoding="utf-8")
        assert _forbidden_imports(source, package=_package_of(path)) == []

    def test_a_relative_import_resolves_against_the_doors_own_package(self):
        """``from ..stats import x`` inside ``abkit/serve/`` is ``abkit.stats``."""
        assert _forbidden_imports("from ..stats import power\n", package="abkit.serve")

    @pytest.mark.parametrize(
        "hostile",
        [
            "import abkit.stats\n",
            "import abkit.stats.correction as c\n",
            "from abkit.stats import create_method\n",
            "from abkit import stats\n",
            "from abkit import cli\n",
            "from abkit.cli.commands.run import select_metrics\n",
            "def f():\n    from abkit.stats.srm import srm_check\n",
            "from ..stats import power\n",
            "from .. import cli\n",
            "import importlib\nimportlib.import_module('abkit.stats.power')\n",
            "__import__('abkit.cli.main')\n",
        ],
    )
    def test_the_gate_bites_on_every_spelling(self, hostile):
        assert _forbidden_imports(hostile), hostile

    def test_the_gate_allows_the_named_seams(self):
        """The rule is about DIRECT imports — the seams themselves are allowed."""
        allowed = (
            "from abkit.tuning.overview import build_experiment_row_safe\n"
            "from abkit.reporting import build_report_payload\n"
            "from abkit.config import select_experiments\n"
            "from . import commands\n"
        )
        assert _forbidden_imports(allowed) == []

    def test_the_cli_bootstrap_string_is_not_an_import(self):
        """``commands.CLI_BOOTSTRAP`` names ``abkit.cli.main`` — in a STRING the
        child executes. That is the subprocess discipline, not a dependency."""
        source = (CONTROL_DIR / "commands.py").read_text(encoding="utf-8")
        assert "from abkit.cli.main import cli" in source
        assert _forbidden_imports(source) == []


class TestLockRule:
    @pytest.mark.parametrize(
        "path", GATED_SOURCES, ids=lambda path: f"{path.parent.name}/{path.name}"
    )
    def test_no_control_or_door_module_names_the_lock_write_api(self, path):
        assert _lock_api_references(path.read_text(encoding="utf-8")) == []

    def test_the_gate_bites(self):
        hostile = (
            "def f(slot):\n"
            "    slot.tables.acquire_lock('e', 's', 'p')\n"
            "    slot.tables.release_lock('e', 's', 'p')\n"
            "    slot.manager.try_acquire_lock('t', {})\n"
        )
        assert sorted(_lock_api_references(hostile)) == [
            "acquire_lock",
            "release_lock",
            "try_acquire_lock",
        ]

    @pytest.mark.parametrize(
        "hostile",
        [
            "def f(t):\n    t.clear_lock('e')\n",
            "def f(t):\n    getattr(t, 'acquire_lock')('e', 's', 'p')\n",
            "from x import release_lock\nrelease_lock()\n",
        ],
    )
    def test_the_gate_bites_on_every_spelling(self, hostile):
        assert _lock_api_references(hostile), hostile

    def test_the_dashboard_door_never_names_the_force_release_either(self):
        """The m11 gate over the dashboard module predates ``clear_lock`` in this
        list; the door is checked here with the full one rather than editing
        the m11 suite the APP-1 DoD requires to pass unchanged."""
        from abkit.tuning import dashboard_server

        source = Path(dashboard_server.__file__).read_text(encoding="utf-8")
        assert _lock_api_references(source) == []

    def test_the_read_only_probe_is_allowed(self):
        assert _lock_api_references("def f(t):\n    t.check_lock('e', 's', 'p')\n") == []


_ISOLATION_PROBE = """
import sys
import importlib
for name in sys.argv[1:]:
    importlib.import_module(name)
print(",".join(sorted(m for m in sys.modules if m == "abkit.control" or m.startswith("abkit.control."))))
"""


def _control_modules_after_importing(*modules: str) -> str:
    result = subprocess.run(
        [sys.executable, "-c", _ISOLATION_PROBE, *modules],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


class TestIsolation:
    @pytest.mark.parametrize(
        "module",
        [
            "abkit.pipeline.driver",
            "abkit.stats",
            "abkit.cli.main",
            "abkit.reporting",
            "abkit.notify.dispatch",
        ],
    )
    def test_the_pipeline_stats_and_cli_never_import_control(self, module):
        assert _control_modules_after_importing(module) == ""

    def test_the_probe_sees_control_when_it_is_imported(self):
        """The positive control: without it, a probe that never sees ANY module
        would pass the test above. The dashboard routes through the layer, so
        importing the tuning package must pull it in."""
        assert "abkit.control" in _control_modules_after_importing("abkit.tuning").split(",")

    def test_control_imports_first_without_a_cycle(self):
        """``abkit.tuning``'s ``__init__`` imports the dashboard server, which
        imports this package — so a module-level tuning import inside control
        would make ``import abkit.control`` circular when it is a process's
        FIRST abkit import (an ``abk serve``)."""
        modules = _control_modules_after_importing(
            "abkit.control", "abkit.control.actions", "abkit.control.queries"
        )
        assert "abkit.control.actions" in modules.split(",")
