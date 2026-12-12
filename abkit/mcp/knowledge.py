"""The project-free MCP tools: the abkit guides and a config YAML check.

They need no project and no warehouse, so they work in an ``abk mcp`` started
outside a project, on ``abk serve``'s ``/mcp`` and next to the project tools.
Plain functions with no ``mcp`` SDK import; :mod:`abkit.mcp.server` registers
them from the declaration table, adds every guide as a resource and every
workflow as a prompt (:func:`register_knowledge`). The same move detectkit made
in its RFC 0005: the knowledge an agent needs is served live for the installed
version instead of copied into a user's repository by ``abk init-claude``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from abkit import agent
from abkit.control.errors import InvalidRequestError

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

RESOURCE_PREFIX = "abkit://guides/"

#: workflow guide → (prompt name, what its optional argument is for)
WORKFLOW_PROMPTS: dict[str, tuple[str, str]] = {
    "workflow/setup-project": ("setup_project", "the warehouse type and host, if known"),
    "workflow/new-metric": ("new_metric", "what to measure (a table, a query, a KPI)"),
    "workflow/new-experiment": ("new_experiment", "the test: arms, metrics, dates"),
    "workflow/plan": ("plan_experiment_size", "the experiment, or the idea to size"),
    "workflow/validate": ("validate_method", "the experiment and metric to calibrate"),
    "workflow/explore": ("explore_method", "the experiment to tune"),
    "workflow/explore-locally": ("explore_locally", "the experiment and the breakdown"),
    "workflow/feedback": ("feedback", "the bug, feature or feedback to send upstream"),
}

CONFIG_KINDS = ("experiment", "metric")


def list_guides() -> dict[str, Any]:
    return agent.list_guides()


def get_guide(topic: str, section: str | None = None) -> dict[str, Any]:
    try:
        return agent.get_guide(topic, section)
    except agent.GuideNotFound as exc:
        raise InvalidRequestError(str(exc)) from exc


def search_guides(query: str, limit: int = 8) -> dict[str, Any]:
    try:
        return agent.search_guides(query, limit)
    except agent.GuideNotFound as exc:
        raise InvalidRequestError(str(exc)) from exc


def get_config_check(yaml: str, kind: str = "experiment") -> dict[str, Any]:
    """Check one experiment or metric YAML on its own, writing nothing.

    Level 1 only — the file's own schema, what ``abk``'s loader checks before
    anything else. Level 2 (the metrics an experiment references, the SQL
    render, the cadence over the real grid) needs the project and is
    ``abk run --steps validate``'s. An invalid file is an ANSWER (``valid:
    false`` and the reason), not a tool error. The text goes through the
    proposal door's input checks (size, no YAML anchors), because the hosted
    door serves this tool to remote callers too.
    """
    import yaml as pyyaml  # noqa: PLC0415

    from abkit.control.proposals import MAX_SOURCE_BYTES, refuse_yaml_aliases  # noqa: PLC0415

    if kind not in CONFIG_KINDS:
        raise InvalidRequestError(f"'kind' must be one of {', '.join(CONFIG_KINDS)}")
    if not isinstance(yaml, str) or not yaml.strip():
        raise InvalidRequestError(f"'yaml' must be the whole {kind} YAML as a string")
    if len(yaml.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise InvalidRequestError(f"'yaml' is larger than {MAX_SOURCE_BYTES} bytes")
    try:
        refuse_yaml_aliases(yaml)
    except InvalidRequestError as exc:
        return {"valid": False, "kind": kind, "error": str(exc)}
    raw = pyyaml.safe_load(yaml)
    body = raw.get(kind) if isinstance(raw, dict) and isinstance(raw.get(kind), dict) else raw
    if not isinstance(body, dict) or not body:
        return {"valid": False, "kind": kind, "error": f"a {kind} config is a YAML mapping"}
    try:
        if kind == "experiment":
            return _experiment_answer(body)
        return _metric_answer(body)
    except Exception as exc:  # noqa: BLE001 — a pydantic/config refusal is the answer
        return {"valid": False, "kind": kind, "error": str(exc)}


def _experiment_answer(body: dict[str, Any]) -> dict[str, Any]:
    from abkit.config.experiment_config import ExperimentConfig  # noqa: PLC0415

    config = ExperimentConfig.model_validate(body)
    return {
        "valid": True,
        "kind": "experiment",
        "name": config.name,
        "arms": list(config.assignment.variants),
        "control": config.control,
        "metrics": [c.metric for c in config.comparisons],
        "methods": sorted({c.method.name for c in config.comparisons}),
        "error": None,
        "next": (
            "Level 1 only. Write it under experiments/, then `abk run --select "
            f"{config.name} --steps validate` checks it against the project (the "
            "metrics it references, the SQL, the grid)."
        ),
    }


def _metric_answer(body: dict[str, Any]) -> dict[str, Any]:
    from abkit.config.metric_config import MetricConfig  # noqa: PLC0415

    config = MetricConfig.model_validate(body)
    return {
        "valid": True,
        "kind": "metric",
        "name": config.name,
        "type": str(config.type),
        "error": None,
        "next": (
            "Level 1 only. Write it under metrics/ and reference it from an "
            "experiment's comparisons; `abk run --steps validate` renders its SQL."
        ),
    }


def prompt_text(topic: str, details: str = "") -> str:
    """A workflow as a prompt: its guide, then what the user asked for."""
    guide = agent.get_guide(topic)["markdown"]
    ask = details.strip()
    tail = f"\n\n---\n\nThe user's request: {ask}\n" if ask else ""
    return f"Follow this abkit workflow.\n\n{guide}{tail}"


def register_knowledge(server: FastMCP) -> None:
    """Add every guide as a resource and every workflow as a prompt.

    The tools themselves come from the declaration table like every other
    tool; resources and prompts are the same text for clients that list them
    (support is uneven across clients, tools are not).
    """
    for guide in agent.load_guides().values():
        _add_resource(server, guide)
    for topic, (name, arg_help) in WORKFLOW_PROMPTS.items():
        _add_prompt(server, topic, name, arg_help)


def _add_resource(server: FastMCP, guide: agent.Guide) -> None:
    topic = guide.topic

    def read() -> str:
        return str(agent.get_guide(topic)["markdown"])

    server.resource(
        RESOURCE_PREFIX + topic,
        name=topic,
        description=guide.summary,
        mime_type="text/markdown",
    )(read)


def _add_prompt(server: FastMCP, topic: str, name: str, arg_help: str) -> None:
    summary = agent.load_guides()[topic].summary

    def prompt(details: str = "") -> str:
        return prompt_text(topic, details)

    prompt.__doc__ = f"{summary}\n\ndetails: {arg_help} (optional)."
    server.prompt(name=name, description=summary)(prompt)
