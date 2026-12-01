"""The sidecar — what a per-unit file cannot say about itself (m17 APP-7a).

A JSON file next to the per-unit file (``<file>.abk.json``) recording where it
came from: the experiment and metric, the cutoff it was cut at, the arm pairs
in their orientation, how its covariate and stratum were written, the settings
it was exported under and — when ``abk export`` could certify it — the
confirmatory row's numbers.

The cutoff is what makes a bootstrap reproducible: the pipeline derives each
row's seed from ``(experiment, metric, name_1, name_2, end_ts, n_samples)``,
and a file alone carries none of the first five.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import MISSING, asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from abkit.local.errors import LocalError

SIDECAR_SUFFIX = ".abk.json"
SIDECAR_FORMAT = 1


def sidecar_path(file_path: str | Path) -> Path:
    path = Path(file_path)
    return path.with_name(path.name + SIDECAR_SUFFIX)


@dataclass(frozen=True)
class Sidecar:
    experiment: str
    metric: str
    end_ts: datetime  # naive UTC, the cutoff's exclusive right edge
    pairs: list[list[str]]
    n_samples: int | None
    min_units_per_arm: int
    covariate_joined: bool
    stratum_column: str | None
    stratum_type: str | None
    settings: dict[str, Any]
    #: canonical name → the file's column (identity for an ``abk export`` file)
    columns: dict[str, str] = field(default_factory=dict)
    #: "name_1|name_2" → the confirmatory row's numbers, when export certified
    #: that the file reproduces them; ``None`` otherwise (see ``rows_note``)
    rows: dict[str, dict[str, Any]] | None = None
    rows_note: str | None = None
    #: sha256 of the data file as written, and its row count — a file edited
    #: after export (or a re-export that failed half way) no longer matches,
    #: and nothing then claims to reproduce the row it describes
    file_sha256: str | None = None
    file_rows: int | None = None
    #: when the CUPED covariate is a pre-period render the caller ran
    #: separately (``get_unit_query``): that result's ``unit`` / ``variant`` /
    #: ``value`` column names, for ``compare_file(covariate_file=...)``
    covariate_from: dict[str, str] | None = None
    abkit_version: str | None = None
    #: reserved for the hosted door (m17 APP-7b): the signature it issues
    signature: str | None = None
    #: keys this version does not know, kept verbatim — a newer writer may add
    #: one (format 1 is additive-only) without breaking an older reader
    extra: dict[str, Any] = field(default_factory=dict)
    format: int = SIDECAR_FORMAT

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        extra = data.pop("extra")
        data["end_ts"] = self.end_ts.isoformat()
        return {**extra, **data}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Sidecar:
        if not isinstance(data, dict):
            raise LocalError("a sidecar is a JSON object")
        if "format" not in data:
            raise LocalError(
                "not an abkit sidecar (no 'format' key) — to read a file with other "
                "column names, pass columns= to compare_file instead"
            )
        if data["format"] != SIDECAR_FORMAT:
            raise LocalError(
                f"sidecar format {data['format']!r} is not {SIDECAR_FORMAT} — "
                "it was written by a different abkit version"
            )
        known = {f.name for f in fields(cls)} - {"extra"}
        values = {k: v for k, v in data.items() if k in known}
        extra = {k: v for k, v in data.items() if k not in known}
        missing = [
            f.name
            for f in fields(cls)
            if f.name in known
            and f.name not in values
            and f.default is MISSING
            and f.default_factory is MISSING
        ]
        if missing:
            raise LocalError(f"the sidecar is missing {', '.join(missing)}")
        try:
            values["end_ts"] = datetime.fromisoformat(str(values["end_ts"]))
            return cls(**values, extra=extra)
        except (TypeError, ValueError) as exc:
            raise LocalError(f"the sidecar is malformed: {exc}") from exc

    def write(self, file_path: str | Path) -> Path:
        path = sidecar_path(file_path)
        path.write_text(json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n", "utf-8")
        return path


def file_digest(path: str | Path) -> str:
    """The sha256 of a file's bytes (what the sidecar's ``file_sha256`` holds)."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_sidecar(path: str | Path) -> Sidecar:
    """Read a sidecar by its own path or by its data file's path."""
    path = Path(path)
    if not path.name.endswith(SIDECAR_SUFFIX):
        path = sidecar_path(path)
    try:
        data = json.loads(path.read_text("utf-8"))
    except OSError as exc:
        raise LocalError(f"{path}: cannot read the sidecar ({exc.strerror})") from exc
    except json.JSONDecodeError as exc:
        raise LocalError(f"{path}: the sidecar is not JSON ({exc.msg})") from exc
    return Sidecar.from_dict(data)


__all__ = [
    "SIDECAR_FORMAT",
    "SIDECAR_SUFFIX",
    "Sidecar",
    "file_digest",
    "read_sidecar",
    "sidecar_path",
]
