"""The landing's A/A tile shows the matrix the validate guide documents.

The tile once carried invented FPRs in a shape no abkit surface produces. Its
numbers now come from the worked matrix in ``docs/guides/validate.md``; this
test keeps the two from drifting apart in silence.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROW = re.compile(
    r"metric: '(?P<metric>[\w-]+)', method: '(?P<method>[\w-]+)', "
    r"fpr: (?P<fpr>[\d.]+), peek: (?P<peek>[\d.]+), coverage: (?P<cov>[\d.]+)"
)


def _pct(v: str) -> str:
    return f"{float(v) * 100:.1f}".rstrip("0").rstrip(".") + "%"


def _tile_rows() -> list[dict[str, str]]:
    src = (ROOT / "website/src/pages/index.astro").read_text()
    rows = [m.groupdict() for m in ROW.finditer(src)]
    assert len(rows) == 3, "the landing's A/A rows moved — update this test's pattern"
    return rows


def _guide_rows() -> dict[tuple[str, str], list[str]]:
    text = (ROOT / "docs/guides/validate.md").read_text()
    out: dict[tuple[str, str], list[str]] = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 7 and cells[1].startswith("`"):
            metric = cells[0].split("`")[1]
            method = cells[1].strip("`")
            out[(metric, method)] = [c.replace("*", "") for c in cells[2:6]]
    return out


def test_every_tile_row_is_the_guides_measured_row() -> None:
    guide = _guide_rows()
    for row in _tile_rows():
        key = (row["metric"], row["method"])
        assert key in guide, f"{key} is on the landing but not in the validate guide"
        fpr, peek, _power, cov = guide[key]
        assert (_pct(row["fpr"]), _pct(row["peek"]), _pct(row["cov"])) == (fpr, peek, cov), key
