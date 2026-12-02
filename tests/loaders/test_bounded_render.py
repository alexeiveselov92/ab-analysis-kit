"""``bounded_renders`` — a template the server did not write renders in a
limited child process (m17 APP-6's named limitation, closed).

The sandbox decides what a template can REACH; these tests pin what it can
COST: CPU, memory, wall clock and output size, each refused rather than
paid, and a render that is within bounds identical to the in-process one.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from datetime import datetime

import pytest

import abkit.loaders.query_template as qt
from abkit.loaders.query_template import (
    QueryTemplate,
    RenderBounds,
    RenderWindow,
    TemplateRenderError,
    bounded_renders,
    build_builtins,
)

MACRO_SQL = """{% import 'abkit_assignment.jinja' as ab %}
SELECT {{ ab_unit_key }} AS unit, variant, exposure_ts FROM t
WHERE ts >= '{{ ab_start_ts }}' AND ts < '{{ ab_end_ts }}' {{ ab_added_filters }}
{% for v in ab_variants %}-- {{ v }}
{% endfor %}"""

TIGHT = RenderBounds(cpu_seconds=1, memory_bytes=256 * 1024 * 1024, wall_seconds=15.0)


def builtins() -> dict:
    return build_builtins(
        experiment_id="exp",
        unit_key="user_id",
        variants=["control", "treatment"],
        added_filters="AND x = 1",
        window=RenderWindow(datetime(2026, 1, 1), datetime(2026, 1, 2)),
        data_database="d",
        internal_database="i",
        exposures_table="_ab_exposures",
        dialect="clickhouse",
    )


def test_a_bounded_render_is_the_in_process_render():
    template = QueryTemplate()
    plain = template.render(MACRO_SQL, builtins())
    with bounded_renders():
        assert template.render(MACRO_SQL, builtins()) == plain


def test_a_refusal_reads_the_same_in_the_child():
    template = QueryTemplate()
    with pytest.raises(TemplateRenderError) as in_process:
        template.render("{{ nope }}", {})
    with bounded_renders(), pytest.raises(TemplateRenderError) as bounded:
        template.render("{{ nope }}", {})
    assert str(bounded.value) == str(in_process.value)


def test_the_sandbox_still_applies_in_the_child():
    with bounded_renders(), pytest.raises(TemplateRenderError, match="unsafe"):
        QueryTemplate().render("{{ cycler.__init__.__globals__ }}", {})


def test_a_cpu_bomb_is_stopped_at_its_cpu_bound():
    bomb = "{% for i in range(100000) %}{% for j in range(100000) %}{% endfor %}{% endfor %}"
    started = time.monotonic()
    with bounded_renders(TIGHT), pytest.raises(TemplateRenderError, match="exceeded its bounds"):
        QueryTemplate().render(bomb, {})
    assert time.monotonic() - started < 10


def test_a_memory_bomb_is_stopped_at_its_memory_bound():
    # one call that allocates a gigabyte: the `*` cap does not see it
    with bounded_renders(TIGHT), pytest.raises(TemplateRenderError, match="out of memory"):
        QueryTemplate().render("{{ 'x'.ljust(10**9) }}", {})


def test_a_huge_rendered_sql_is_refused_not_returned():
    bounds = RenderBounds(max_output_bytes=1000)
    with bounded_renders(bounds), pytest.raises(TemplateRenderError, match="larger than 1000"):
        QueryTemplate().render("{{ 'a' * 800 }}{{ 'b' * 800 }}", {})


def test_a_child_that_never_answers_is_killed_at_the_wall_clock(tmp_path, monkeypatch):
    stuck = tmp_path / "stuck.py"
    stuck.write_text("import time\ntime.sleep(30)\n")
    monkeypatch.setattr(qt, "_CHILD", stuck)
    started = time.monotonic()
    with (
        bounded_renders(RenderBounds(wall_seconds=0.5)),
        pytest.raises(TemplateRenderError, match="within 0.5s"),
    ):
        QueryTemplate().render("SELECT 1", {})
    assert time.monotonic() - started < 5


def test_the_child_is_isolated_and_sees_no_environment(monkeypatch):
    seen: dict = {}
    real = subprocess.run

    def spy(argv, **kwargs):
        seen.update(argv=argv, env=kwargs.get("env"))
        return real(argv, **kwargs)

    monkeypatch.setattr(qt.subprocess, "run", spy)
    monkeypatch.setenv("ABK_SERVE_CONFIRM_SECRET", "s" * 40)
    with bounded_renders():
        QueryTemplate().render("SELECT 1", {})
    assert seen["argv"][:2] == [sys.executable, "-I"]
    assert seen["env"] == {}


def test_the_child_imports_no_numerics():
    """It runs the module BY PATH: importing `abkit.loaders` would load numpy
    and scipy into every render (~0.8 s and a hundred megabytes)."""
    probe = (
        "import runpy, sys, io, json\n"
        f"sys.argv = [{str(qt._CHILD)!r}]\n"
        "sys.stdin = io.StringIO(json.dumps({'query': 'SELECT 1', 'globals': {}, 'bounds': "
        "{'cpu_seconds': 5, 'memory_bytes': 536870912, 'wall_seconds': 20, "
        "'max_output_bytes': 1000}}))\n"
        f"runpy.run_path({str(qt._CHILD)!r}, run_name='__main__')\n"
        "print('\\nLOADED', sorted(m for m in ('numpy', 'scipy', 'abkit.loaders') if m in sys.modules))\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().splitlines()[-1] == "LOADED []"


def test_the_scope_is_this_thread_only(monkeypatch):
    def forbidden(*_a, **_k):
        raise AssertionError("rendered in a child outside the bounded scope")

    other: list = []
    monkeypatch.setattr(qt, "_render_in_child", forbidden)
    with bounded_renders():
        worker = threading.Thread(target=lambda: other.append(QueryTemplate().render("ok", {})))
        worker.start()
        worker.join()
    assert other == ["ok"]
    assert QueryTemplate().render("ok", {}) == "ok"  # and not after the scope


def test_a_process_wide_bound_covers_every_render_while_it_is_open(monkeypatch):
    calls: list = []
    real = qt._render_in_child

    def spy(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(qt, "_render_in_child", spy)
    with qt.bound_every_render():
        other: list = []
        worker = threading.Thread(target=lambda: other.append(QueryTemplate().render("a", {})))
        worker.start()
        worker.join()
        assert QueryTemplate().render("b", {}) == "b"
    assert other == ["a"] and len(calls) == 2  # this thread AND another one
    QueryTemplate().render("c", {})
    assert len(calls) == 2, "the bound ends with its scope"


def test_a_non_ascii_sql_under_the_cap_is_not_refused():
    """The cap is the SQL's UTF-8 size; JSON escaping must not count against it
    (a 1.4 MB Cyrillic SQL was refused as "exceeded its bounds")."""
    text = "SELECT '" + "ж" * 700_000 + "'"
    with bounded_renders():
        assert QueryTemplate().render(text, {}) == text


def test_a_lower_hard_limit_on_the_host_is_respected_not_fatal():
    """A host's own hard limit below the configured bound (systemd LimitCPU=,
    `ulimit -t`) clamps the child's limit; raising it would kill every render."""
    probe = (
        "import resource\n"
        "resource.setrlimit(resource.RLIMIT_CPU, (30, 30))\n"
        "from abkit.loaders.query_template import QueryTemplate, RenderBounds, bounded_renders\n"
        "with bounded_renders(RenderBounds(cpu_seconds=60)):\n"
        "    print(QueryTemplate().render('SELECT 1', {}))\n"
    )
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "SELECT 1"


def test_too_many_children_at_once_are_refused_not_queued_forever(monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(qt, "_CHILD_SLOTS", slots)
    slots.acquire()
    try:
        with (
            bounded_renders(RenderBounds(wall_seconds=0.3)),
            pytest.raises(TemplateRenderError, match="busy rendering"),
        ):
            QueryTemplate().render("SELECT 1", {})
    finally:
        slots.release()


def test_the_child_is_told_where_jinja_lives(monkeypatch):
    """`-I` drops PYTHONPATH and the user site; the parent hands the child its
    own jinja/markupsafe locations so such an install still renders."""
    import jinja2

    sent: dict = {}
    real = subprocess.run

    def spy(argv, **kwargs):
        sent.update(json.loads(kwargs["input"]))
        return real(argv, **kwargs)

    monkeypatch.setattr(qt.subprocess, "run", spy)
    with bounded_renders():
        QueryTemplate().render("SELECT 1", {})
    import os

    assert os.path.dirname(os.path.dirname(jinja2.__file__)) in sent["paths"]


def test_escaping_never_counts_against_the_cap():
    """A control character is ONE byte of SQL and SIX characters of JSON
    (\\u0001) whatever `ensure_ascii` says, so the parent's check of the reply
    must leave room for the escape — the child has already capped the bytes."""
    text = "SELECT '" + "\x01" * 400_000 + "'"
    with bounded_renders():
        assert QueryTemplate().render(text, {}) == text
