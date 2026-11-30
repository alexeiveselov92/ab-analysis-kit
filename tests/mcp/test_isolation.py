"""Nothing but the doors imports the MCP layer or its SDK (m17 §0.2 point 5).

Checked in a FRESH interpreter (the session has imported everything), with a
positive control so a probe that sees nothing cannot pass.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

_PROBE = """
import importlib, sys
for name in sys.argv[1:]:
    importlib.import_module(name)
hits = sorted(m for m in sys.modules if m in ("mcp", "abkit.mcp") or m.startswith(("mcp.", "abkit.mcp.")))
print(",".join(hits))
"""


def _loaded_after(*modules: str) -> list[str]:
    result = subprocess.run(
        [sys.executable, "-c", _PROBE, *modules], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    return [name for name in result.stdout.strip().split(",") if name]


@pytest.mark.parametrize(
    "module",
    [
        "abkit.pipeline.driver",
        "abkit.stats",
        "abkit.cli.main",
        "abkit.control",
        "abkit.control.reads",
        "abkit.planning",
        "abkit.tuning",
    ],
)
def test_the_library_never_imports_the_mcp_layer(module):
    assert _loaded_after(module) == []


def test_the_mcp_package_does_not_import_the_sdk_until_a_server_is_built():
    loaded = _loaded_after("abkit.mcp", "abkit.mcp.declarations")
    assert "abkit.mcp" in loaded
    assert not [name for name in loaded if name == "mcp" or name.startswith("mcp.")]


def test_the_probe_sees_the_sdk_when_it_is_imported():
    pytest.importorskip("mcp")
    assert "mcp" in _loaded_after("abkit.mcp.server", "mcp.server.fastmcp")


def test_a_missing_extra_fails_before_any_project_is_opened(monkeypatch, tmp_path):
    """``abk mcp`` without the SDK: the install hint, and no project or DB touched."""
    import builtins

    from click.testing import CliRunner

    import abkit.control as control
    from abkit.cli.main import cli

    real_import = builtins.__import__

    def no_mcp(name, *args, **kwargs):
        if name == "mcp" or name.startswith("mcp."):
            raise ImportError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    opened: list[object] = []
    monkeypatch.setattr(builtins, "__import__", no_mcp)
    monkeypatch.setattr(control, "load_project", lambda *a, **k: opened.append(a))
    result = CliRunner().invoke(cli, ["mcp", "--project", str(tmp_path)])
    assert result.exit_code != 0
    assert "pip install 'ab-analysis-kit[serve]'" in result.output
    assert opened == []
