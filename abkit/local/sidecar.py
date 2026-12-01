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

import json
from dataclasses import asdict, dataclass, field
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
    abkit_version: str | None = None
    format: int = SIDECAR_FORMAT

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["end_ts"] = self.end_ts.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Sidecar:
        if not isinstance(data, dict):
            raise LocalError("a sidecar is a JSON object")
        if data.get("format") != SIDECAR_FORMAT:
            raise LocalError(
                f"sidecar format {data.get('format')!r} is not {SIDECAR_FORMAT} — "
                "it was written by a different abkit version"
            )
        try:
            fields = dict(data)
            fields["end_ts"] = datetime.fromisoformat(str(fields["end_ts"]))
            return cls(**fields)
        except (KeyError, TypeError, ValueError) as exc:
            raise LocalError(f"the sidecar is malformed: {exc}") from exc

    def write(self, file_path: str | Path) -> Path:
        path = sidecar_path(file_path)
        path.write_text(json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n", "utf-8")
        return path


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


__all__ = ["SIDECAR_FORMAT", "SIDECAR_SUFFIX", "Sidecar", "read_sidecar", "sidecar_path"]
