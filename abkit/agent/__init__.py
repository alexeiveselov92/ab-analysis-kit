"""What an AI agent needs to know about abkit, for any agent.

The guides (references) and workflows (step-by-step procedures) ship with the
package and are served live by ``abk mcp`` and ``abk serve``'s ``/mcp`` —
``list_guides`` / ``get_guide`` / ``query_guides`` — so an agent always reads
the installed version's text, whatever client it runs in. They replaced the
files ``abk init-claude`` used to copy into a user's repository (detectkit's
RFC 0005, the same move): a copy froze at the version that wrote it and reached
only one vendor's layout.

Sources reference each other with two tokens, rendered per door:

- ``{{guide:<topic>}}`` — a reference guide;
- ``{{workflow:<name>}}`` — a workflow.

Pure: reads packaged files only, never the project, the warehouse or the pipeline
(``tests/agent/test_agent_guides.py`` checks nothing there imports it).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Any

import yaml

WORKFLOW_PREFIX = "workflow/"
_TOKEN = re.compile(r"\{\{(guide|workflow):([a-z-]+)\}\}")
_FRONT = re.compile(r"\A---\n(.*?)\n---\n+", re.DOTALL)
_SECTION = re.compile(r"^(#{2,3}) +(.+?)\s*$", re.MULTILINE)


class GuideNotFound(LookupError):
    """No guide or section by that name; the message lists what exists."""


@dataclass(frozen=True)
class Guide:
    """One guide: ``topic`` is ``metrics`` or ``workflow/new-metric``."""

    topic: str
    kind: str  # "guide" | "workflow"
    summary: str
    body: str  # raw markdown, tokens unrendered, frontmatter stripped


def mcp_reference(kind: str, name: str) -> str:
    """How a token reads to an agent on MCP."""
    if kind == "workflow":
        return f"the `{WORKFLOW_PREFIX}{name}` guide"
    return f"the `{name}` guide"


def render(text: str, reference: Callable[[str, str], str] = mcp_reference) -> str:
    """Replace every ``{{guide:x}}`` / ``{{workflow:x}}`` token with ``reference(kind, x)``."""
    return _TOKEN.sub(lambda m: reference(m.group(1), m.group(2)), text)


def references(text: str) -> list[tuple[str, str]]:
    """Every token in *text*, as ``(kind, name)``."""
    return [(m.group(1), m.group(2)) for m in _TOKEN.finditer(text)]


def _parse(text: str) -> tuple[dict[str, Any], str]:
    m = _FRONT.match(text)
    if not m:
        return {}, text
    meta = yaml.safe_load(m.group(1)) or {}
    return meta, text[m.end() :]


@lru_cache(maxsize=1)
def load_guides() -> dict[str, Guide]:
    """Every packaged guide and workflow, keyed by topic (guides first, then workflows)."""
    root = files("abkit.agent")
    out: dict[str, Guide] = {}
    for kind, folder, prefix in (
        ("guide", "guides", ""),
        ("workflow", "workflows", WORKFLOW_PREFIX),
    ):
        entries = [e for e in root.joinpath(folder).iterdir() if e.name.endswith(".md")]
        for entry in sorted(entries, key=lambda e: e.name):
            meta, body = _parse(entry.read_text(encoding="utf-8"))
            topic = prefix + entry.name[: -len(".md")]
            summary = " ".join(str(meta.get("summary", "")).split())
            out[topic] = Guide(topic=topic, kind=kind, summary=summary, body=body)
    return out


def instructions() -> str:
    """The short always-on text an MCP server sends at initialize."""
    return files("abkit.agent").joinpath("instructions.md").read_text(encoding="utf-8").strip()


def _require(topic: str) -> Guide:
    guides = load_guides()
    key = topic.strip().removesuffix(".md")
    if key in guides:
        return guides[key]
    if WORKFLOW_PREFIX + key in guides:
        return guides[WORKFLOW_PREFIX + key]
    raise GuideNotFound(f"No guide {topic!r}. Topics: {', '.join(guides)}.")


def _sections(body: str) -> list[tuple[str, int, int]]:
    """``(heading, start, end)`` for every ``##`` / ``###`` section of *body*."""
    fences = [m.start() for m in re.finditer(r"^```", body, re.MULTILINE)]
    blocks = list(zip(fences[::2], fences[1::2], strict=False))
    marks = [m for m in _SECTION.finditer(body) if not any(a < m.start() < b for a, b in blocks)]
    out = []
    for i, m in enumerate(marks):
        level = len(m.group(1))
        end = len(body)
        for nxt in marks[i + 1 :]:
            if len(nxt.group(1)) <= level:
                end = nxt.start()
                break
        out.append((m.group(2).strip(), m.start(), end))
    return out


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def list_guides() -> dict[str, Any]:
    """Every topic with its kind, one-line summary, size and section headings."""
    rows = []
    for g in load_guides().values():
        rows.append(
            {
                "topic": g.topic,
                "kind": g.kind,
                "summary": g.summary,
                "chars": len(g.body),
                "sections": [h for h, _a, _b in _sections(g.body) if not h.startswith("Step ")]
                or None,
            }
        )
    return {
        "guides": rows,
        "how_to_read": (
            "get_guide(topic) returns a whole guide; get_guide(topic, section) returns one "
            "section by its heading (case and punctuation ignored, a unique prefix is "
            "enough); query_guides(query) finds sections across every guide."
        ),
    }


def get_guide(topic: str, section: str | None = None) -> dict[str, Any]:
    """One guide (or one of its sections), tokens rendered for an agent."""
    g = _require(topic)
    body = g.body
    heading = None
    if section:
        want = _norm(section)
        found = [(h, a, b) for h, a, b in _sections(body) if _norm(h) == want]
        if not found:
            found = [(h, a, b) for h, a, b in _sections(body) if _norm(h).startswith(want)]
        if len(found) != 1:
            names = "; ".join(h for h, _a, _b in _sections(body))
            what = "matches several sections" if found else "is not a section"
            raise GuideNotFound(f"{section!r} {what} of {g.topic!r}. Sections: {names}.")
        heading, a, b = found[0]
        body = body[a:b]
    return {
        "topic": g.topic,
        "kind": g.kind,
        "section": heading,
        "markdown": render(body).strip() + "\n",
    }


def search_guides(query: str, limit: int = 8) -> dict[str, Any]:
    """Sections whose heading or text match *query*, best first.

    Plain token scoring: each query word found in a section's heading counts 3, in its
    text 1, a whole-phrase hit adds 5. No index, no dependency.
    """
    words = [w for w in _norm(query).split() if len(w) > 1]
    if not words:
        raise GuideNotFound("Give query_guides a word or two to look for.")
    phrase = " ".join(words)
    limit = max(1, min(int(limit), 30))
    hits = []
    for g in load_guides().values():
        parts = _sections(g.body) or [(g.topic, 0, len(g.body))]
        for heading, a, b in parts:
            text = _norm(g.body[a:b])
            head = _norm(heading)
            score = sum(3 for w in words if w in head) + sum(1 for w in words if w in text)
            if phrase in text:
                score += 5
            if score and all(w in text or w in head for w in words):
                raw = render(g.body[a:b])
                at = raw.lower().find(words[0])
                start = max(0, at - 120) if at >= 0 else 0
                snippet = " ".join(raw[start : start + 320].split())
                hits.append((score, g.topic, heading, snippet))
    hits.sort(key=lambda h: (-h[0], h[1], h[2]))
    return {
        "query": query,
        "results": [
            {"topic": t, "section": h, "snippet": s, "score": sc} for sc, t, h, s in hits[:limit]
        ],
        "total": len(hits),
    }


__all__ = [
    "Guide",
    "GuideNotFound",
    "WORKFLOW_PREFIX",
    "get_guide",
    "instructions",
    "list_guides",
    "load_guides",
    "mcp_reference",
    "references",
    "render",
    "search_guides",
]
