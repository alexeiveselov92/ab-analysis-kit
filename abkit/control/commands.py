"""The ``abk`` argv every control-layer job runs (m17 APP-1; m11 DASH-4).

Every pipeline mutation a door offers is one of these argv lists in a
subprocess — never the pipeline in-process (m17 §0.2 point 2). Moved here from
``tuning/dashboard_server.py`` so the dashboard and ``abk serve`` spawn the
SAME command. That is the reason the job registry stayed abkit's own
(``tuning/jobs.py``) instead of detectkit's ``python -m`` spawn (m17 D1,
review #5).

Every builder takes the interpreter ``prefix`` as an argument rather than
reading :data:`CLI_PREFIX` itself. A door may need a different one (a test
points it at a stub ``abk``), and a default bound at definition time would be
invisible to that.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from abkit.config.experiment_config import ExperimentConfig

#: Three things the spawn form has to get right, and why it is neither a bare
#: ``abk`` nor a plain ``-m``:
#:
#: 1. **This interpreter's abkit, not a ``PATH`` lookup.** A bare ``abk`` is a
#:    different install whenever the server runs from a venv that was never
#:    activated (``python -m abkit …``, an editor's interpreter, a Prefect
#:    worker, a container entrypoint), so a job would run a DIFFERENT abkit
#:    version than the one serving the request. Pinning ``sys.executable`` pins
#:    the install with it.
#: 2. **The project directory must not be importable.** Both ``-m`` and ``-c``
#:    put the child's CWD on ``sys.path[0]`` — and a job spawns with
#:    ``cwd=<project root>``, the operator's directory, not ours. A file there
#:    named after anything abkit imports (``click.py``, ``yaml.py``,
#:    ``statistics.py``, …) would break every job with a traceback nobody can
#:    connect to the click, and an ``abkit/`` directory there would run a
#:    different abkit than the one (1) just pinned. Typing ``abk run`` in a
#:    terminal does no such thing — a console script puts its own bin directory
#:    on the path, never the CWD — so the bootstrap drops the CWD before
#:    importing anything. That is what makes "exactly as if typed" true, and it
#:    is the cwd-injection shape detectkit's ``python -m`` spawn still has.
#: 3. **The child should name itself ``abk``.** ``sys.argv[0]`` is what click
#:    prints in a usage error: under ``-m`` it is ``main.py``, under ``-c`` it is
#:    ``-c``. Neither is a command an operator could retype.
#:
#: What this pins is the interpreter, hence that interpreter's INSTALLED abkit:
#: with the CWD dropped, a bare source checkout that was never ``pip install
#: -e .``'d cannot import abkit at all, and every job fails with a
#: ``ModuleNotFoundError`` in its own output. Warning about that once at startup
#: belongs to the command that starts the door (``abk dashboard``), not here.
#:
#: The ``abkit.cli.main`` below is a STRING the child executes. The control
#: layer itself never imports the CLI (m17 §7 item 11, AST-gated).
CLI_BOOTSTRAP = (
    "import sys, os; "
    "sys.path[:] = [p for p in sys.path if p not in ('', os.getcwd())]; "
    "sys.argv[0] = 'abk'; "
    "from abkit.cli.main import cli; cli()"
)
CLI_PREFIX: tuple[str, ...] = (sys.executable, "-c", CLI_BOOTSTRAP)

#: The URL line ``serve_explore`` echoes (``"  Explore: http://127.0.0.1:…"``).
#: The scheme is part of the pattern on purpose: ``abk explore`` ALSO prints a
#: ``"Explore: <experiment name>"`` header first (``cli/commands/explore.py``),
#: so a bare ``"Explore:" in line`` predicate would match the header and hand
#: the client an experiment name as a URL.
EXPLORE_URL_RE = re.compile(r"Explore:\s*(https?://\S+)")


#: The hosted server's own settings (``ABK_SERVE_*``, m17 D2/D3: the per-door
#: bearer tokens, the confirm and settings secrets). A job is ``abk run``, not
#: the server, and it needs none of them, so they never reach a child —
#: detectkit's ``subprocess_env`` scrubs its ``DTK_SERVE_*`` the same way.
SERVE_ENV_PREFIX = "ABK_SERVE_"


def subprocess_env() -> dict[str, str]:
    """The spawned CLI's environment: the server's own, minus its secrets, plus
    unbuffered I/O.

    Without ``PYTHONUNBUFFERED`` a child whose stdout is a pipe block-buffers it,
    so a job's log would sit empty for minutes and then arrive all at once —
    the pump can only stream what the child flushes. The warehouse credentials
    a profile interpolates from the environment do pass through: the child
    connects with them exactly as a typed ``abk run`` would.
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith(SERVE_ENV_PREFIX)}
    env["PYTHONUNBUFFERED"] = "1"
    return env


def run_argv(
    *, select: str, metric: str | None, profile: str | None, prefix: Sequence[str]
) -> list[str]:
    """``abk run --select … [--metric …] [--profile …]`` (m11 DASH-4a's flag)."""
    argv = [*prefix, "run", "--select", select]
    if metric:
        argv += ["--metric", metric]
    if profile:
        argv += ["--profile", profile]
    return argv


def validate_argv(
    *, select: str, metric: str | None, profile: str | None, prefix: Sequence[str]
) -> list[str]:
    """``abk validate --select … [--metric …] [--profile …]``."""
    argv = [*prefix, "validate", "--select", select]
    if metric:
        argv += ["--metric", metric]
    if profile:
        argv += ["--profile", profile]
    return argv


def clean_preview_argv(*, select: str, profile: str | None, prefix: Sequence[str]) -> list[str]:
    """``abk clean --select …`` WITHOUT ``--execute``: the CLI's own dry run.

    The preview half of the hosted door's two-step clean (m17 APP-5). Running
    the command itself — rather than the server re-deriving what it would
    prune — keeps "what the preview showed" and "what clean does" one code
    path.
    """
    argv = [*prefix, "clean", "--select", select]
    if profile:
        argv += ["--profile", profile]
    return argv


def unlock_argv(*, select: str, profile: str | None, prefix: Sequence[str]) -> list[str]:
    """``abk unlock --select … [--profile …]``."""
    argv = [*prefix, "unlock", "--select", select]
    if profile:
        argv += ["--profile", profile]
    return argv


def clean_argv(*, select: str, profile: str | None, prefix: Sequence[str]) -> list[str]:
    """``abk clean --select … --execute [--profile …]``.

    ``--execute`` is what makes the job do anything (``abk clean`` is a dry run
    by default), so this is the destructive form and the door owns the
    confirmation — which is also why the flag rides in the job LABEL rather than
    only in the argv: a log must show what actually ran. ``--orphaned-
    experiments`` is deliberately not offered: purging an experiment's whole
    history is not a one-click action, and it is the only ``clean`` path that
    prompts.
    """
    argv = [*prefix, "clean", "--select", select, "--execute"]
    if profile:
        argv += ["--profile", profile]
    return argv


def explore_argv(*, select: str, profile: str | None, prefix: Sequence[str]) -> list[str]:
    """``abk explore --select … --no-open [--profile …]``.

    ``--no-open`` because the DOOR opens the tab, from the URL the child
    prints: without it the operator gets two.
    """
    argv = [*prefix, "explore", "--select", select, "--no-open"]
    if profile:
        argv += ["--profile", profile]
    return argv


def label_for(argv: Sequence[str], prefix: Sequence[str]) -> str:
    """The job label: the command an operator would have typed.

    Derived from the argv that actually ran rather than formatted a second time,
    so a log cannot show a command that differs from the process — which
    matters most for the flags a caller does not choose (``--execute``,
    ``--no-open``, the profile).
    """
    return " ".join(["abk", *argv[len(prefix) :]])


def explore_url(line: str) -> str | None:
    """The cockpit URL in *line*, or ``None`` — the predicate AND the extractor.

    One function for both so the wait and the parse cannot drift onto different
    patterns (detectkit kept a loose ``in`` predicate beside a strict regex,
    which is what let its header line qualify).
    """
    match = EXPLORE_URL_RE.search(line)
    return match.group(1) if match else None


def escape_glob(pattern: str) -> str:
    """Make ``*``, ``?`` and ``[`` in a real file name match themselves.

    ``pathlib`` has no escape API, but a one-character class is one:
    ``[`` → ``[[]``, ``*`` → ``[*]``, ``?`` → ``[?]``. A bare ``]`` needs
    nothing — outside a class it is already literal. ``[`` is escaped FIRST, or
    the brackets introduced for ``*``/``?`` would be escaped in turn.
    """
    return pattern.replace("[", "[[]").replace("*", "[*]").replace("?", "[?]")


def selector_for(experiment_path: Path, experiment: ExperimentConfig, project_root: Path) -> str:
    """The ``--select`` value naming EXACTLY one experiment.

    The YAML path relative to the project root, not the experiment name — and
    that is not cosmetic. ``config.discovery.select_configs`` resolves a bare
    name by trying ``<experiments>/<name>.yml`` FIRST and only then searching the
    ``name:`` fields, so in a project where one file is named after ANOTHER
    experiment (``experiments/alpha.yml`` declaring ``name: beta``, with ``alpha``
    declared in some other file) a name selector resolves to the wrong
    experiment. A job would then run, unlock, clean or explore something other
    than the one requested, with nothing anywhere saying so. A path contains a
    ``/``, which takes ``select_configs``' glob branch and resolves to exactly
    one file, and it also satisfies ``abk explore``'s "must match exactly ONE"
    by construction.

    A glob metacharacter in the file name is ESCAPED rather than made a reason to
    fall back (see :func:`escape_glob`): the fallback is a name, and a name is
    the hazard this function exists to avoid — ``checkout[v2].yml`` is a legal,
    unremarkable file name, and ``experiments/star*.yml`` left raw would match a
    SIBLING as well. Only two cases genuinely have no path form: a file outside
    the project root, and one with no directory part (neither is something
    discovery produces). Those do fall back to the name, which resolves through
    ``select_experiments`` — including under a renamed ``paths.experiments`` —
    which is why no job uses this function directly: :func:`verified_selector`
    re-resolves whatever comes out of it and refuses to spawn unless it lands on
    the requested experiment.
    """
    try:
        rel = experiment_path.relative_to(project_root).as_posix()
    except ValueError:
        return experiment.name
    if "/" not in rel:
        return experiment.name
    return escape_glob(rel)


def verified_selector(
    project_root: Path, entry: tuple[Path, ExperimentConfig], *, stale_hint: str
) -> str:
    """The ``--select`` value for *entry*, proven to still name that experiment.

    :func:`selector_for` derives it; this re-resolves it through
    ``select_experiments`` — **the child's own resolver** — and refuses to spawn
    unless it lands on exactly the requested experiment. Two failures need that,
    and neither is loud on its own:

    * **A selection outliving the file.** After a YAML is renamed, moved or
      deleted the served entry is still there and the selector still points at
      the old path — and ``abk run``/``unlock``/``clean`` answer an unmatched
      selector with a warning line, "Nothing selected." and **exit 0**. The job
      would read as a success, having computed nothing.
    * **The name fallback re-opening the shadow.** Where a path cannot be a
      selector (see :func:`selector_for`), the fallback is a name — which
      resolves file-first and can therefore land on a DIFFERENT experiment.
      Refusing beats running the wrong one: for ``clean --execute`` or an
      explore Apply, "the wrong experiment" means the wrong rows deleted or the
      wrong YAML rewritten.

    The residual window (the file moves between this check and ``Popen``) is
    microseconds, and its outcome is the old exit-0 "Nothing selected." — the
    check narrows the hazard rather than pretending to close it.

    *stale_hint* is the door's own advice (``DoorWording.stale_selection``).
    Raises :class:`~abkit.control.errors.InvalidRequestError` (a 400).
    """
    from abkit.config import select_experiments
    from abkit.control.errors import InvalidRequestError

    experiment_path, experiment = entry
    selector = selector_for(experiment_path, experiment, project_root)
    resolved, _warnings = select_experiments(project_root, (selector,))
    names = [config.name for _path, config in resolved]
    if names != [experiment.name]:
        landed = ", ".join(names) if names else "nothing"
        raise InvalidRequestError(
            f"'{selector}' no longer resolves to {experiment.name} (it now matches "
            f"{landed}) — {stale_hint}"
        )
    return selector
