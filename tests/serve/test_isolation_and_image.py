"""``abk serve`` stays out of the library, and the image is buildable as written.

The image itself is built by CI at a release tag (no Docker here). What can be
checked statically is checked: the build context admits exactly what the
Dockerfile copies, the image runs as a non-root user, and its ignore file sits
beside its Dockerfile (the root ``.dockerignore`` is the website build's).
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

_PROBE = """
import importlib, sys
for name in sys.argv[1:]:
    importlib.import_module(name)
print(",".join(sorted(m for m in sys.modules if m == "abkit.serve" or m.startswith("abkit.serve."))))
"""


def _serve_modules_after(*modules: str) -> str:
    result = subprocess.run(
        [sys.executable, "-c", _PROBE, *modules], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.mark.parametrize(
    "module",
    ["abkit.pipeline.driver", "abkit.stats", "abkit.cli.main", "abkit.control", "abkit.mcp.server"],
)
def test_nothing_imports_the_hosted_door(module):
    assert _serve_modules_after(module) == ""


def test_the_probe_sees_it_when_imported():
    pytest.importorskip("mcp")
    assert "abkit.serve.app" in _serve_modules_after("abkit.serve.app").split(",")


def test_the_build_context_admits_exactly_what_the_dockerfile_copies():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    ignore = (ROOT / "Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
    copied: set[str] = set()
    for line in dockerfile.splitlines():
        if line.startswith("COPY "):
            copied.update(part.rstrip("/") for part in line.split()[1:-1])
    admitted = {line[1:].rstrip("/") for line in ignore if line.startswith("!")}
    assert copied == admitted
    assert ignore[0] == "*"  # everything else is excluded
    for path in copied:
        assert (ROOT / path).exists(), path


def test_the_image_runs_as_a_non_root_user():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    users = re.findall(r"^USER (\S+)$", dockerfile, flags=re.M)
    assert users and users[-1] not in {"root", "0"}


def test_the_image_has_its_own_ignore_file_beside_its_dockerfile():
    """BuildKit reads ``<Dockerfile>.dockerignore`` IN PREFERENCE to the root
    ``.dockerignore``, which belongs to the website's build. The image's context
    rules must not depend on, or change, the website's."""
    assert (ROOT / "Dockerfile.dockerignore").exists()
    root_ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "website" in root_ignore.lower()  # still the website's, untouched


def test_the_image_installs_the_serve_extra_and_starts_serve():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r'ARG EXTRAS="[^"]*\bserve\b', dockerfile)
    assert 'ENTRYPOINT ["abk"]' in dockerfile and 'CMD ["serve"]' in dockerfile
