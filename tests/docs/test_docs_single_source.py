"""Cross-body single-source drift gate (M6 WP9).

The "single source" contract is **three separately-authored Markdown bodies kept
in lockstep** (docs/specs/cli-and-dx.md §5, docs/specs/branding-and-site.md §1;
m6-implementation-plan.md D2 / WP3 hotspots / WP9), NOT one file rendered three
ways:

  (a) contributor rules  — ``.claude/rules/{architecture,contributing}.md``
  (b) agent guides      — ``abkit/agent/guides/*.md`` (shipped in the wheel and
      served live to any agent by ``abk mcp``'s ``get_guide``; they replaced the
      operator rules ``abk init-claude`` used to copy into a user's project)
  (c) user docs body     — ``docs/**`` (rendered on the site by ``sync-docs``)

No content is machine-generated across the bodies; human review enforces
*agreement*. This gate — promised in the WP8 CHANGELOG/spec prose as "landing in
WP9" — enforces *coverage*: **every agent guide topic in (b) has a
corresponding published guide/reference page in (c)**, so a new agent guide
cannot ship without a user-facing documentation home (and a docs page cannot be
deleted out from under the rule that points readers at the deeper treatment).

The reverse direction is deliberately NOT required: (c) legitimately carries
pages with no agent guide of their own (e.g. sequential analysis, reading a
readout, notification channels, visualizing results, installation/quickstart).
"""

from pathlib import Path

from abkit import agent

# tests/docs/test_docs_single_source.py -> repo root
_REPO_ROOT = Path(__file__).resolve().parents[2]

# Each packaged agent guide (b) -> the docs page(s) (c) that give its topic a
# published home. Keyed by rule filename; values are repo-relative doc paths.
# Keep in lockstep with the shipped rule set (the coverage assertion below fails
# loudly if a rule is added/removed without updating this map).
RULE_TO_DOCS: dict[str, tuple[str, ...]] = {
    "overview.md": ("docs/README.md",),
    "cli.md": ("docs/reference/cli.md",),
    # the operator "project" rule covers both project config and the profiles /
    # database connection surface
    "project.md": ("docs/guides/configuration.md", "docs/guides/databases.md"),
    "experiments.md": ("docs/guides/experiments.md",),
    "metrics.md": ("docs/guides/metrics.md",),
    "methods.md": ("docs/guides/compute-methods.md",),
    "explore.md": ("docs/guides/explore.md",),
    "validate.md": ("docs/guides/validate.md",),
    "plan.md": ("docs/guides/plan.md",),
}


def _shipped_rule_files() -> set[str]:
    return {f"{g.topic}.md" for g in agent.load_guides().values() if g.kind == "guide"}


class TestDocsSingleSource:
    """The (b) agent guides ↔ (c) user docs coverage gate."""

    def test_mapping_covers_exactly_the_shipped_operator_rules(self):
        """A rule added or removed without updating RULE_TO_DOCS fails here.

        This is the forcing function: you cannot ship a new agent guide
        without consciously choosing (and asserting) its docs home.
        """
        shipped = _shipped_rule_files()
        mapped = set(RULE_TO_DOCS)
        missing = shipped - mapped
        extra = mapped - shipped
        assert (
            not missing
        ), f"agent guides with no docs mapping (add them to RULE_TO_DOCS): {sorted(missing)}"
        assert not extra, f"RULE_TO_DOCS names rules that are no longer shipped: {sorted(extra)}"

    def test_every_operator_rule_has_an_existing_docs_page(self):
        """Every mapped docs page exists and is non-trivial (real coverage)."""
        for rule, doc_paths in sorted(RULE_TO_DOCS.items()):
            assert doc_paths, f"{rule} maps to no docs page"
            for rel in doc_paths:
                doc = _REPO_ROOT / rel
                assert doc.is_file(), f"{rule}: missing docs page {rel}"
                assert doc.read_text(encoding="utf-8").strip(), f"{rule}: empty docs page {rel}"

    def test_every_user_docs_page_is_published_on_the_site(self):
        # The site syncs an explicit page list; a page missing from it is
        # written, linked to from other pages, and never served — which is
        # what happened to docs/guides/local.md for two releases.
        sync = (_REPO_ROOT / "website/scripts/sync-docs.mjs").read_text()
        pages = sorted(
            p.relative_to(_REPO_ROOT).as_posix()
            for folder in ("getting-started", "guides", "reference")
            for p in (_REPO_ROOT / "docs" / folder).glob("*.md")
        )
        missing = [p for p in pages if f"src: '{p}'" not in sync]
        assert pages and not missing, f"not published on the site: {missing}"
