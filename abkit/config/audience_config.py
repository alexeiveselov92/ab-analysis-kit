"""Audiences: who a change reaches, as a reusable config (declarative-config.md §3a).

An experiment's assignment answers "who was in the test" — but only once the
test runs. Planning happens before, and without knowing who the test is about
it can only read everyone a metric sees: a rough upper bound on traffic and the
wrong population's level and spread. An audience is the missing third entity
beside metrics and experiments: a small SQL that answers ONE question over a
window — who qualified, and when they first did::

    name: paywall_android
    description: Opened the paywall in the Android app
    owner: growth
    tags: [paywall, android]
    sql: |
      SELECT user_id AS unit_id, min(event_time) AS entry_ts
      FROM {{ data_database }}.events
      WHERE event = 'paywall_open' AND platform = 'android'
        AND event_time >= '{{ ab_start_ts }}' AND event_time < '{{ ab_end_ts }}'
      GROUP BY user_id

The SQL sees the window's built-ins (``ab_start_ts``/``ab_end_ts``,
``ab_start_date``/``ab_end_date``), ``data_database`` and ``ab_dialect`` —
nothing that names an experiment, because the audience IS the cohort.
The result contract is two columns, ``unit_id`` and ``entry_ts``. Several rows
per unit are allowed — abkit keeps the earliest — so a plain event scan works.
A plan then substitutes the audience where a running experiment's cohort goes
(the packaged macro's cohort join), so every metric is measured for exactly
these people, from the moment each of them entered, with no edit to the metric.

Audiences live in ``audiences/`` (``paths.audiences``); the directory is
optional, and a project without one simply plans against the population.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator

from abkit.database.tables import MAX_METRIC_NAME_LENGTH

#: The two columns an audience query returns.
AUDIENCE_COLUMNS = ("unit_id", "entry_ts")


class AudienceConfig(BaseModel):
    """One audience: the people a change reaches and when each first qualified."""

    name: str = Field(..., description="Audience name (unique among audiences)")
    description: str | None = Field(default=None, description="What a person reads in a picker")
    owner: str | None = Field(default=None, description="Who maintains it")
    tags: list[str] | None = Field(default=None, description="Optional tags for filtering")
    query: str | None = Field(
        default=None,
        validation_alias=AliasChoices("sql", "query"),
        description="Inline SQL returning unit_id and entry_ts",
    )
    query_file: Path | None = Field(default=None, description="Path to the SQL file")

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v:
            raise ValueError("Audience name cannot be empty")
        if v.lower() == "all":
            # `--audience all` / `audience: all` mean the whole population, so an
            # audience under that name could never be planned on.
            raise ValueError("'all' is reserved for the whole population; name it otherwise")
        if not all(c.isalnum() or c in ("_", "-") for c in v):
            raise ValueError(
                "Audience name can only contain alphanumeric characters, underscores, and dashes"
            )
        if len(v) > MAX_METRIC_NAME_LENGTH:
            raise ValueError(f"Audience name is longer than {MAX_METRIC_NAME_LENGTH} characters")
        return v

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        if len(v) != len(set(v)):
            raise ValueError("Duplicate tags not allowed")
        for tag in v:
            if not tag or not all(c.isalnum() or c in ("_", "-") for c in tag):
                raise ValueError(
                    f"Invalid tag {tag!r}: only alphanumeric characters, underscores, "
                    "and dashes allowed"
                )
        return v

    @model_validator(mode="after")
    def validate_query_source(self) -> AudienceConfig:
        if (self.query is None) == (self.query_file is None):
            raise ValueError("Exactly one of 'sql' (or 'query') and 'query_file' is required")
        return self

    def get_query_text(self, project_root: Path | None = None) -> str:
        """The SQL template (inline, or the file relative to the project root)."""
        if self.query is not None:
            return self.query
        assert self.query_file is not None
        path = project_root / self.query_file if project_root is not None else self.query_file
        # An audience file must stay inside the project, like a metric's: the
        # path is resolved against the root and READ, so `..` or an absolute
        # path would read any file the process can.
        if project_root is not None:
            root = project_root.resolve()
            if not path.resolve().is_relative_to(root):
                raise ValueError(f"audience {self.name!r}: query_file is outside the project")
        if not path.exists():
            raise FileNotFoundError(f"Query file not found: {path}")
        return path.read_text()

    @classmethod
    def from_yaml_file(cls, path: Path) -> AudienceConfig:
        import yaml

        data = yaml.safe_load(path.read_text())
        if not data:
            raise ValueError(f"Empty audience config file: {path}")
        if "audience" in data and isinstance(data["audience"], dict):
            data = data["audience"]
        return cls.model_validate(data)


def load_audiences(
    project_root: Path, directory: str = "audiences"
) -> tuple[dict[str, AudienceConfig], list[str]]:
    """Every audience in ``<root>/<directory>``, by name, plus what could not be read.

    Never raises for one bad file: an audience nobody can parse is reported and
    left out, so a broken file cannot take planning away for every other
    audience. A missing directory is an empty library. A duplicate name is
    refused for BOTH files — keeping either would make a plan depend on
    discovery order.
    """
    from abkit.config.validator import discover_config_files

    base = project_root / directory
    if not base.exists():
        return {}, []
    found: dict[str, tuple[Path, AudienceConfig]] = {}
    problems: list[str] = []
    duplicated: set[str] = set()
    for path in discover_config_files(base):
        try:
            config = AudienceConfig.from_yaml_file(path)
        except Exception as exc:  # noqa: BLE001 — one bad file is reported, never fatal
            problems.append(f"{path.relative_to(project_root)}: {exc}")
            continue
        if config.name in found:
            duplicated.add(config.name)
            problems.append(
                f"audience {config.name!r} is defined twice: "
                f"{found[config.name][0].relative_to(project_root)} and "
                f"{path.relative_to(project_root)}"
            )
            continue
        found[config.name] = (path, config)
    return (
        {name: config for name, (_path, config) in found.items() if name not in duplicated},
        problems,
    )
