"""The agent guides ``abk mcp`` serves (the replacement for ``abk init-claude``).

The texts are served live for the installed version to any MCP client, so they
must read the same in every agent (no vendor layout), every cross-reference
must land on a topic that exists, and nothing in the pipeline may load them.
"""

from __future__ import annotations

import re
import subprocess
import sys

import pytest

from abkit import agent

GUIDES = {
    "overview",
    "cli",
    "project",
    "experiments",
    "metrics",
    "methods",
    "plan",
    "validate",
    "explore",
}
WORKFLOWS = {
    "setup-project",
    "new-metric",
    "new-experiment",
    "plan",
    "validate",
    "explore",
    "explore-locally",
    "feedback",
}
#: The texts must read the same in any agent: no Claude Code layout, no "skill".
VENDOR = re.compile(r"\.claude/|CLAUDE\.md|\bskills?\b|init-claude", re.IGNORECASE)
MAX_CHARS = 40_000


def test_the_topic_set_is_exact():
    assert set(agent.load_guides()) == GUIDES | {f"workflow/{w}" for w in WORKFLOWS}


def test_every_guide_has_a_summary_and_stays_readable():
    for guide in agent.load_guides().values():
        assert guide.summary, guide.topic
        assert len(guide.body) < MAX_CHARS, guide.topic
        assert not guide.body.startswith("---"), guide.topic


def test_every_reference_resolves_to_a_topic():
    topics = agent.load_guides()
    for guide in topics.values():
        for kind, name in agent.references(guide.body):
            key = name if kind == "guide" else f"workflow/{name}"
            assert key in topics, (guide.topic, kind, name)


def test_the_texts_name_no_vendor_layout():
    for guide in agent.load_guides().values():
        for line in guide.body.splitlines():
            assert not VENDOR.search(line), f"{guide.topic}: {line.strip()}"
    assert not VENDOR.search(agent.instructions())


def test_rendering_and_sections():
    text = agent.get_guide("workflow/new-experiment")["markdown"]
    assert not agent.references(text)
    assert "the `metrics` guide" in text and "the `workflow/setup-project` guide" in text
    part = agent.get_guide("cli", "abk mcp")
    assert part["markdown"].startswith("## `abk mcp`")
    assert agent.get_guide("new-metric")["topic"] == "workflow/new-metric"
    with pytest.raises(agent.GuideNotFound, match="Topics:"):
        agent.get_guide("nope")
    with pytest.raises(agent.GuideNotFound, match="Sections:"):
        agent.get_guide("cli", "no such heading")


def test_search_finds_a_field():
    hits = agent.search_guides("guardrail_correction")["results"]
    assert hits and {h["topic"] for h in hits} & {"experiments", "project", "methods"}
    with pytest.raises(agent.GuideNotFound):
        agent.search_guides("  ")


def test_instructions_stay_short_and_point_at_the_tools():
    text = agent.instructions()
    assert len(text) < 3000
    assert "list_guides" in text and "get_config_check" in text


def test_the_pipeline_does_not_load_the_guides():
    probe = (
        "import sys, abkit.pipeline.driver, abkit.cli.main; " "print('abkit.agent' in sys.modules)"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    ).stdout.strip()
    assert out == "False"
