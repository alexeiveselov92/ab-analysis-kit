"""Experiment config changes as proposals: plan, then hand to a store (m17 D6, APP-6).

The experiment YAML that runs is the YAML in the served project. A hosted door
therefore never edits "its copy" behind anyone's back: every change is
**planned** here — the caller's input checked, a draft's assignment filled,
the digest the caller read required — and **submitted** to a
:class:`ConfigStore`:

- ``local`` — :class:`LocalStore` writes in place through the editor seam
  (``tuning/config_files.py``: validate BOTH levels → archive verbatim →
  atomic write) and re-resolves the selection, like ``abk dashboard``'s editor.
  For a single-box install whose checkout is what runs; refused beside
  ``--replicas`` > 1 (D15), since each replica has its own checkout.
- ``pr`` — a pull request on the project repository, opened by a bot naming
  the person; nothing is live until someone merges it, then
  ``refresh_project`` brings the checkout up to date. Not built yet: it needs
  the deployment's bot account (m17 §6 Q4).

A proposal covers experiment YAML only; metric YAML stays the UI-3 deferral.
Paths are project-relative POSIX paths, so a store maps them onto its own
location.

**A draft is incomplete by construction** (review #16). ``plan_draft`` emits
YAML whose assignment is the marked placeholder, and level 1 refuses it — so
``propose_experiment_create`` takes the assignment as an argument, either the
SQL itself or a ``query_file`` that already exists in the project, and refuses
a placeholder left unfilled.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, Protocol

import yaml

from abkit.control import actions
from abkit.control.errors import ConflictError, InvalidRequestError, NotFoundError
from abkit.control.serialize import relative

if TYPE_CHECKING:
    from abkit.control.actor import Actor
    from abkit.control.project import ProjectHandle

ChangeKind = Literal["create", "update", "delete"]

#: The largest experiment YAML a proposal carries. It is the dashboard editor's
#: cap too (``tuning/dashboard_server`` imports it), so whatever is proposed can
#: be read back whole for review.
MAX_SOURCE_BYTES = 512_000


@dataclass(frozen=True)
class ConfigChange:
    """One planned change to one experiment file."""

    kind: ChangeKind
    #: the experiment the change is about (for a create, the name it declares)
    experiment: str
    #: project-relative POSIX path (for a create: the folder under experiments/)
    path: str
    #: the new content; ``None`` for a delete
    text: str | None
    #: the digest of the text the change was planned against (``None`` for a create)
    base_digest: str | None
    summary: str
    #: a create's folder under the experiments directory
    folder: str = ""


class ConfigStore(Protocol):
    """Where experiment YAML lives, and how a change lands there."""

    mode: str

    def read(self, handle: ProjectHandle, path: str) -> str | None:
        """The current text of *path* in the source of truth, or ``None``."""

    def submit(
        self, handle: ProjectHandle, change: ConfigChange, actor: Actor, audit: dict[str, Any]
    ) -> dict[str, Any]:
        """Apply or propose *change*; what it produced goes into *audit* too."""

    def list_proposals(self, handle: ProjectHandle, limit: int, cursor: str | None) -> dict:
        """This project's open proposals, newest first."""


def source_name(store: ConfigStore) -> str:
    return "default branch" if store.mode == "pr" else "project directory"


# ── input checks ────────────────────────────────────────────────────────────


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidRequestError("'yaml' must be a non-empty string (the whole experiment YAML)")
    if len(value.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise InvalidRequestError(
            f"'yaml' is larger than {MAX_SOURCE_BYTES} bytes — an experiment file that "
            "large cannot be read back for review"
        )
    return value if value.endswith("\n") else value + "\n"


def _digest(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidRequestError(
            "'base_digest' is required: read the experiment with get_experiment_source "
            "and pass its digest, so a change cannot silently overwrite a newer version"
        )
    return value.strip()


def _parse(text: str) -> Any:
    from abkit.tuning import config_files

    try:
        config, _body = config_files.parse_experiment_text(text)
    except ValueError as exc:
        raise InvalidRequestError(str(exc)) from exc
    return config


def experiment_rel_path(handle: ProjectHandle, name: str) -> str:
    """The project-relative POSIX path of a served experiment's file."""
    experiment_path, _config = handle.require_experiment(name)
    return relative(experiment_path, handle.project_root)


# ── the draft's assignment ──────────────────────────────────────────────────


class _BlockDumper(yaml.SafeDumper):
    """Multi-line strings (an assignment query) as ``|`` blocks a person can read."""


def _represent_str(dumper: yaml.SafeDumper, value: str) -> Any:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_BlockDumper.add_representer(str, _represent_str)


def _safe_rel_path(raw: str) -> str:
    path = PurePosixPath(raw.strip().replace("\\", "/"))
    if not raw.strip() or path.is_absolute() or ".." in path.parts or str(path) == ".":
        raise InvalidRequestError(
            f"assignment_query_file must be a path inside the project, relative to its "
            f"root: {raw!r}"
        )
    return str(path)


def fill_assignment(
    handle: ProjectHandle,
    store: ConfigStore,
    text: str,
    query: Any = None,
    query_file: Any = None,
) -> tuple[str, bool]:
    """*text* with a draft's placeholder assignment replaced; ``(text, filled)``.

    A file whose assignment is real is returned untouched, and naming an
    assignment for it is refused: two answers to "which units are in the
    experiment" is a question, not a merge. A filled draft is RE-EMITTED (the
    draft header says the query is a placeholder, which is no longer true),
    so comments added to the draft do not survive.
    """
    from abkit.config.experiment_config import UNFILLED_ASSIGNMENT

    for label, value in (("assignment_query", query), ("assignment_query_file", query_file)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise InvalidRequestError(f"'{label}' must be a non-empty string when given")
    if query is not None and query_file is not None:
        raise InvalidRequestError(
            "give assignment_query OR assignment_query_file, not both — an experiment "
            "has one assignment"
        )
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise InvalidRequestError(f"the YAML does not parse: {exc}") from exc
    assignment = data.get("assignment") if isinstance(data, dict) else None
    placeholder = (
        isinstance(assignment, dict)
        and isinstance(assignment.get("query"), str)
        and assignment["query"].strip() == UNFILLED_ASSIGNMENT
    )
    if not placeholder:
        if query is not None or query_file is not None:
            raise InvalidRequestError(
                "the YAML already declares its assignment — drop assignment_query / "
                "assignment_query_file, or put the placeholder back"
            )
        return text, False
    if query is None and query_file is None:
        raise InvalidRequestError(
            "the YAML's assignment is still the draft placeholder — pass "
            "assignment_query (the SQL: one row per unit with unit_key, variant, "
            "exposure_ts) or assignment_query_file (an SQL file already in the project)"
        )
    assert isinstance(assignment, dict)  # placeholder ⇒ a dict
    if query is not None:
        filled = {k: (query.strip() + "\n" if k == "query" else v) for k, v in assignment.items()}
    else:
        rel = _safe_rel_path(query_file)
        if store.read(handle, rel) is None:
            raise InvalidRequestError(
                f"assignment_query_file {rel} is not in the {source_name(store)} — add the "
                "file first, or pass the SQL as assignment_query"
            )
        filled = {
            ("query_file" if k == "query" else k): (rel if k == "query" else v)
            for k, v in assignment.items()
        }
    data["assignment"] = filled
    emitted = yaml.dump(
        data, Dumper=_BlockDumper, sort_keys=False, allow_unicode=True, width=float("inf")
    )
    return emitted, True


# ── planning ────────────────────────────────────────────────────────────────


def plan_change(
    handle: ProjectHandle, store: ConfigStore, name: str, text: Any, base_digest: Any
) -> ConfigChange:
    from abkit.tuning.config_files import text_digest

    body = _text(text)
    digest = _digest(base_digest)
    path = experiment_rel_path(handle, name)
    current = store.read(handle, path)
    if current is None:
        raise NotFoundError(f"{path} is not in the {source_name(store)}")
    if text_digest(current) != digest:
        raise ConflictError(
            f"{path} changed in the {source_name(store)} since it was read; nothing was "
            "proposed — read it again with get_experiment_source and redo the change"
        )
    if text_digest(body) == text_digest(current if current.endswith("\n") else current + "\n"):
        raise InvalidRequestError("the proposed YAML is identical to the current one")
    config = _parse(body)
    summary = (
        f"change experiment {name}"
        if config.name == name
        else f"change experiment {name} (renamed to {config.name})"
    )
    return ConfigChange("update", name, path, body, digest, summary)


def plan_create(
    handle: ProjectHandle,
    store: ConfigStore,
    text: Any,
    folder: Any = "",
    assignment_query: Any = None,
    assignment_query_file: Any = None,
) -> ConfigChange:
    body, filled = fill_assignment(
        handle, store, _text(text), assignment_query, assignment_query_file
    )
    body = _text(body)
    if folder is None:
        folder = ""
    if not isinstance(folder, str):
        raise InvalidRequestError("'folder' must be a string")
    config = _parse(body)
    summary = f"create experiment {config.name}" + (" (from a draft plan)" if filled else "")
    return ConfigChange("create", config.name, folder, body, None, summary, folder=folder)


def plan_delete(
    handle: ProjectHandle, store: ConfigStore, name: str, base_digest: str
) -> ConfigChange:
    path = experiment_rel_path(handle, name)
    return ConfigChange("delete", name, path, None, base_digest, f"delete experiment {name}")


def current_source(handle: ProjectHandle, store: ConfigStore, name: str) -> dict[str, Any]:
    """The experiment's YAML as the store holds it now, plus the digest a change echoes."""
    from abkit.tuning.config_files import text_digest

    path = experiment_rel_path(handle, name)
    text = store.read(handle, path)
    if text is None:
        raise NotFoundError(
            f"{path} is not in the {source_name(store)} (it may have been removed there)"
        )
    oversized = len(text.encode("utf-8")) > MAX_SOURCE_BYTES
    return {
        "experiment": name,
        "path": path,
        "source": source_name(store),
        "mode": store.mode,
        "yaml": None if oversized else text,
        "digest": None if oversized else text_digest(text),
        "editable": not oversized,
    }


# ── local mode ──────────────────────────────────────────────────────────────


class LocalStore:
    """``local`` mode: the change is applied in place, through the editor seam."""

    mode = "local"

    def read(self, handle: ProjectHandle, path: str) -> str | None:
        root = handle.project_root.resolve()
        target = (root / PurePosixPath(path)).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            return None  # outside the project is "not in the project directory"
        try:
            return target.read_bytes().decode("utf-8", errors="replace")
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            return None

    def submit(
        self, handle: ProjectHandle, change: ConfigChange, actor: Actor, audit: dict[str, Any]
    ) -> dict[str, Any]:
        if change.kind == "update":
            assert change.text is not None
            reply = actions.apply_save(
                handle,
                change.experiment,
                change.text,
                digest=change.base_digest,
                force=False,
                max_bytes=MAX_SOURCE_BYTES,
                audit=audit,
            )
        elif change.kind == "create":
            assert change.text is not None
            reply = actions.apply_create(
                handle, change.text, folder=change.folder, force=False, audit=audit
            )
        else:
            reply = actions.apply_delete(handle, change.experiment, digest=change.base_digest)
        # the selection list is the dashboard's page state; an agent has list_experiments
        reply.pop("experiments", None)
        if reply.get("digest"):
            audit["digest"] = reply["digest"]  # what landed: the audit names the bytes
        return {"mode": "local", "applied": True, "summary": change.summary, **reply}

    def list_proposals(self, handle: ProjectHandle, limit: int, cursor: str | None) -> dict:
        return {
            "mode": "local",
            "proposals": [],
            "next_cursor": None,
            "note": (
                "This server applies a change the moment it is proposed (local mode), so "
                "nothing is ever pending. What was changed, by whom, is in the audit log."
            ),
        }


__all__ = [
    "MAX_SOURCE_BYTES",
    "ConfigChange",
    "ConfigStore",
    "LocalStore",
    "current_source",
    "experiment_rel_path",
    "fill_assignment",
    "plan_change",
    "plan_create",
    "plan_delete",
    "source_name",
]
