"""SQL query templating with Jinja2 — the ``ab_*`` render surface.

Renders metric/assignment SQL with the authoritative built-ins table
(declarative-config.md §5) under ``StrictUndefined`` (an undeclared variable
hard-fails), and loads the PACKAGED assignment macro
(``{% import 'abkit_assignment.jinja' as ab %}``) from ``abkit.loaders.templates``
via ``PackageLoader`` so correctness-critical cohort/window/dedup SQL is never
hand-repeated.

Deliberate deviation from the detectkit donor (recorded in CHANGELOG):
built-ins WIN over caller context — a context key shadowing ``ab_end_ts``
would silently change the analysis window, so a collision raises
:class:`TemplateRenderError` instead.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from jinja2 import (
    BaseLoader,
    Environment,
    PackageLoader,
    StrictUndefined,
    TemplateSyntaxError,
)
from jinja2.exceptions import SecurityError
from jinja2.sandbox import SandboxedEnvironment

#: The largest string or list a template's ``*`` may build, and the largest
#: exponent of ``**``. SQL never needs either near these. This refuses the
#: crudest one-liners (``"x" * 3*10**9``); it is a FLOOR, not a bound —
#: ``ljust``, ``format`` and big-int towers still allocate, so a template's
#: cost is not bounded in-process. The bound is :func:`bounded_renders`: a
#: render in a child process under rlimits.
MAX_REPEAT_ITEMS = 1_000_000
MAX_EXPONENT = 64


class _SqlSandbox(SandboxedEnvironment):
    """The sandbox, plus a bound on what ``*`` and ``**`` may allocate.

    Intercepting them also stops Jinja folding such an expression at COMPILE
    time (its optimizer will not fold an intercepted operator in a sandbox).
    """

    intercepted_binops = frozenset({"*", "**"})

    def call_binop(self, context: Any, operator: str, left: Any, right: Any) -> Any:
        if operator == "**":
            if isinstance(right, int | float) and abs(right) > MAX_EXPONENT:
                raise SecurityError(f"an exponent above {MAX_EXPONENT} is not allowed in SQL")
        elif operator == "*":
            for seq, count in ((left, right), (right, left)):
                if (
                    isinstance(seq, str | list | tuple)
                    and isinstance(count, int)
                    and len(seq) * count > MAX_REPEAT_ITEMS
                ):
                    raise SecurityError(
                        f"a repetition longer than {MAX_REPEAT_ITEMS} is not allowed in SQL"
                    )
        return super().call_binop(context, operator, left, right)


class TemplateRenderError(Exception):
    """Raised for template syntax errors, undefined variables, or built-in shadowing."""


@dataclass(frozen=True)
class RenderBounds:
    """What one bounded render may spend (see :func:`bounded_renders`).

    SQL templating needs a few megabytes and milliseconds; these leave room
    for a large real template and stop a hostile one long before the server
    notices.
    """

    #: CPU seconds (``RLIMIT_CPU``) — a busy loop, a big-int tower
    cpu_seconds: int = 5
    #: address space (``RLIMIT_AS``) — the interpreter itself takes ~30 MB
    memory_bytes: int = 512 * 1024 * 1024
    #: wall-clock seconds, the backstop for a child blocked rather than busy
    wall_seconds: float = 20.0
    #: the rendered SQL's own size; a bigger one is refused, never returned
    max_output_bytes: int = 2_000_000


#: what :func:`bounded_renders` applies when given no bounds of its own
DEFAULT_RENDER_BOUNDS = RenderBounds()

_BOUNDS: ContextVar[RenderBounds | None] = ContextVar("abkit_render_bounds", default=None)

#: the PROCESS-wide bounds (:func:`bound_every_render`); a scope's own win
_PROCESS_BOUNDS: RenderBounds | None = None

#: at most this many bounded children at once, process-wide: each may take its
#: whole memory bound, so concurrent proposals and reads cannot multiply it
MAX_CHILDREN = 4
_CHILD_SLOTS = threading.BoundedSemaphore(MAX_CHILDREN)

#: the child process's script (run BY PATH: importing ``abkit.loaders`` would
#: import numpy and scipy into every render)
_CHILD = Path(__file__).with_name("_render_child.py")


@contextmanager
def bounded_renders(bounds: RenderBounds | None = None) -> Iterator[RenderBounds]:
    """Every :meth:`QueryTemplate.render` in this scope runs in a child process.

    For a template text the server did not write: a hosted proposal's
    assignment SQL is rendered by the §8 validation smoke (m17 APP-6). The
    sandbox decides what a template can REACH; this decides what it can COST.
    The child runs ``python -I`` with an EMPTY environment, so even a sandbox
    escape would find no secret to read, under ``RLIMIT_CPU``/``RLIMIT_AS``
    (where the platform has them) and a wall-clock timeout. Per thread
    (a ``ContextVar``): it never leaks into another request.
    """
    limits = bounds or DEFAULT_RENDER_BOUNDS
    token = _BOUNDS.set(limits)
    try:
        yield limits
    finally:
        _BOUNDS.reset(token)


@contextmanager
def bound_every_render(bounds: RenderBounds | None = None) -> Iterator[RenderBounds]:
    """Bound EVERY render in this process while the scope is open.

    ``abk serve`` holds it for its lifetime. A template accepted by a bounded
    validation is not thereby harmless: it can branch on the built-ins
    (``data_database`` is ``__data__`` only in the validation fixture) and
    spend nothing there, then explode when a report, a plan or
    ``get_unit_query`` renders it with real values. So on the hosted door no
    template renders in the server process at all.
    """
    global _PROCESS_BOUNDS
    previous = _PROCESS_BOUNDS
    _PROCESS_BOUNDS = bounds or DEFAULT_RENDER_BOUNDS
    try:
        yield _PROCESS_BOUNDS
    finally:
        _PROCESS_BOUNDS = previous


def _import_paths() -> list[str]:
    """Where jinja and markupsafe were imported from, for the ``-I`` child: an
    isolated interpreter ignores PYTHONPATH and the user site, and an install
    that lives there would otherwise fail every bounded render."""
    import jinja2
    import markupsafe

    paths = [os.path.dirname(os.path.dirname(m.__file__ or "")) for m in (jinja2, markupsafe)]
    return list(dict.fromkeys(p for p in paths if p))


def _render_in_child(query: str, template_globals: dict[str, Any], bounds: RenderBounds) -> str:
    """Render *query* in a fresh, limited interpreter; its error, or its SQL."""
    try:
        payload = json.dumps(
            {
                "query": query,
                "globals": template_globals,
                "bounds": asdict(bounds),
                "paths": _import_paths(),
            }
        )
    except (TypeError, ValueError) as exc:  # a non-JSON built-in: a caller bug
        raise TemplateRenderError(f"a bounded render takes JSON built-ins only: {exc}") from exc
    if not _CHILD_SLOTS.acquire(timeout=bounds.wall_seconds):
        raise TemplateRenderError(
            "the server is busy rendering other SQL templates — retry in a moment"
        )
    try:
        done = subprocess.run(
            [sys.executable, "-I", str(_CHILD)],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=bounds.wall_seconds,
            env={},
            cwd=os.path.dirname(_CHILD),
        )
    except subprocess.TimeoutExpired:
        raise TemplateRenderError(
            f"the SQL template did not render within {bounds.wall_seconds:g}s"
        ) from None
    finally:
        _CHILD_SLOTS.release()
    reply: dict[str, Any] | None = None
    # The child has already capped the SQL in UTF-8 bytes; JSON escaping can
    # still grow it (a control character becomes six), hence the slack.
    if done.returncode == 0 and len(done.stdout) <= 6 * bounds.max_output_bytes + 4096:
        try:
            reply = json.loads(done.stdout)
        except ValueError:
            reply = None
    if not isinstance(reply, dict):
        # killed by RLIMIT_CPU (SIGXCPU), out of address space mid-allocation,
        # or a child that could not start at all — the operator's log says which
        tail = (done.stderr or "").strip()[-2000:]
        print(
            f"abkit: a bounded SQL render failed (exit {done.returncode})"
            + (f": {tail}" if tail else ""),
            file=sys.stderr,
            flush=True,
        )
        raise TemplateRenderError(
            "rendering the SQL template failed or exceeded its bounds "
            f"({bounds.cpu_seconds}s CPU, {bounds.memory_bytes // (1024 * 1024)} MB)"
        )
    if "error" in reply:
        raise TemplateRenderError(str(reply["error"]))
    return str(reply["sql"])


#: SQL-safe formats shared by ClickHouse / PostgreSQL / MySQL
_TS_FORMAT = "%Y-%m-%d %H:%M:%S"
_DATE_FORMAT = "%Y-%m-%d"

#: The arm label the POPULATION render (``apply_cohort_join=False``, PLAN-2) stamps on
#: every row. It is deliberately NOT a declared variant name: a population baseline has
#: no arms, and ``load_metric`` validates observed variants against the declared list,
#: so a label that collided with one would let a cohort-free render masquerade as arm
#: data. Callers of the population path pass it as the sole declared variant.
POPULATION_VARIANT = "_abk_population"


@dataclass(frozen=True)
class RenderWindow:
    """One cumulative window's render-time bounds (naive UTC; end EXCLUSIVE)."""

    start_ts: datetime
    end_ts: datetime

    @property
    def start_date(self) -> date:
        return self.start_ts.date()

    @property
    def end_date(self) -> date:
        """The last date the half-open window covers (partition-pruning bound)."""
        return (self.end_ts - timedelta(microseconds=1)).date()


def as_derived_table(rendered_sql: str, alias: str) -> str:
    """Wrap rendered SQL as a derived table, syntax-safely.

    Executed DIRECTLY, a trailing ``;`` or a trailing ``-- line comment``
    (both common copy-paste artifacts) run fine; nested inside
    ``FROM (<rendered>) <alias>`` a trailing ``;`` terminates the statement
    early and a trailing line comment swallows the closing paren/alias — a
    syntax error on ClickHouse/PostgreSQL/MySQL. Strip the trailing
    terminator and put the closing paren on its OWN line so neither artifact
    can break the wrap (a WP2 review finding; shared by the exposure
    validation pushdown and the ``ab_cohort_source`` builtin).
    """
    inner = rendered_sql.rstrip(" \t\r\n;")
    return f"(\n{inner}\n) {alias}"


def build_builtins(
    *,
    experiment_id: str,
    unit_key: str,
    variants: list[str],
    added_filters: str,
    window: RenderWindow,
    data_database: str,
    internal_database: str,
    exposures_table: str,
    dialect: str,
    apply_exposure_filter: bool = True,
    cov_window: RenderWindow | None = None,
    direct_source_sql: str | None = None,
    has_stratum: bool = True,
    apply_cohort_join: bool = True,
    unit_sample: int | None = None,
) -> dict[str, Any]:
    """The authoritative ``ab_*`` built-ins dict (declarative-config.md §5).

    ``apply_exposure_filter=False`` is set by the loader's COVARIATE render:
    the pre-period window precedes exposure by construction, so the
    ``event_time >= exposure_ts`` predicate must be dropped there
    (statistics-changes.md §5 fixed-lookback mechanics). It drops **only that
    predicate** — the cohort INNER JOIN stays, which is exactly right for CUPED
    (a covariate is per ENROLLED unit).

    ``apply_cohort_join=False`` (PLAN-2) is the different thing: the POPULATION
    render, for `abk plan --from-history` on an experiment that has not enrolled
    anybody yet, where an inner join to the cohort would return zero rows. The
    macro then swaps the cohort subquery for a **one-row synthetic relation**
    (``CROSS JOIN (SELECT '<population>' AS _abk_variant, NULL AS _abk_stratum)
    AS _abk_exposures``) rather than dropping the join: the ``_abk_exposures``
    alias survives, so ``ab.variant_col()``/``ab.stratum_col()`` and the
    loader's macro-usage runtime lint keep working on an UNCHANGED metric SQL,
    and ``GROUP BY variant`` still groups by a relation's column instead of a
    bare constant (which PostgreSQL rejects). ``unit_sample`` (per mille, only
    there) keeps the units whose hash bucket falls below it, in every subquery
    the macro joins, so a sampled metric still sees whole units.

    ``ab_cohort_source`` (m8-implementation-plan.md WP3) is the ONE cohort
    fragment the packaged macro reads, built here in one of two modes:

    - **copy mode** (``direct_source_sql is None``): the persisted
      ``_ab_exposures`` table (``FINAL`` on ClickHouse — a mid-merge
      ``ReplacingMergeTree`` must never yield a unit twice; PG/MySQL enforce
      the PK).
    - **direct mode**: a deduping subquery wrapping the rendered assignment
      SQL — ``MIN(exposure_ts)`` per ``(unit, variant)``, the SAME
      aggregation the validation pushdown runs
      (``exposure_source._pushdown_sql`` — keep the two in lockstep; the
      §0.5(e) semantic-parity contract). The projection is normalized to the
      persisted-table column names plus an ``experiment`` literal so the
      macro's cohort projection and its ``WHERE experiment = ...`` predicate
      work identically in both modes.
    """
    if unit_sample and not 0 < int(unit_sample) < 1000:
        raise ValueError(f"unit_sample is per mille, 1..999 (got {unit_sample})")
    if direct_source_sql is None:
        cohort_source = f"{internal_database}.{exposures_table}"
        if dialect == "clickhouse":
            cohort_source += " FINAL"
    else:
        # NULL AS stratum keeps ab.stratum_col() renderable (StrictUndefined
        # never trips) against a stratum-less assignment source. The outer
        # alias is mandatory: PG/MySQL reject an unaliased derived table.
        stratum_sel = "MIN(stratum) AS stratum" if has_stratum else "NULL AS stratum"
        cohort_source = (
            f"(SELECT {unit_key} AS unit_id, variant, "
            f"MIN(exposure_ts) AS exposure_ts, {stratum_sel}, "
            f"'{experiment_id}' AS experiment "
            f"FROM {as_derived_table(direct_source_sql, '_abk_raw')} "
            f"GROUP BY {unit_key}, variant) _abk_cohort"
        )
    builtins: dict[str, Any] = {
        "ab_experiment_id": experiment_id,
        "ab_unit_key": unit_key,
        "ab_variants": list(variants),
        "ab_added_filters": added_filters,
        "ab_start_date": window.start_date.strftime(_DATE_FORMAT),
        "ab_end_date": window.end_date.strftime(_DATE_FORMAT),
        "ab_start_ts": window.start_ts.strftime(_TS_FORMAT),
        "ab_end_ts": window.end_ts.strftime(_TS_FORMAT),
        "data_database": data_database,
        "internal_database": internal_database,
        # kept for external consumers/back-compat only — the packaged macro
        # reads ab_cohort_source (canonical); never diverge the two silently
        "ab_exposures_table": f"{internal_database}.{exposures_table}",
        "ab_cohort_source": cohort_source,
        "ab_dialect": dialect,
        "ab_apply_exposure_filter": apply_exposure_filter,
        "ab_apply_cohort_join": apply_cohort_join,
        "ab_population_variant": POPULATION_VARIANT,
        # Per-mille of units the POPULATION render keeps (0 = all of them): a
        # plan's history read samples units by a hash when the full read does
        # not fit the warehouse's limits. Never applied to a cohort render.
        "ab_unit_sample": 0 if apply_cohort_join else int(unit_sample or 0),
    }
    # Only present when a covariate window exists — otherwise a template
    # referencing ab_cov_* hard-fails under StrictUndefined instead of
    # silently rendering the string 'None' into SQL.
    if cov_window is not None:
        builtins["ab_cov_start"] = cov_window.start_date.strftime(_DATE_FORMAT)
        builtins["ab_cov_end"] = cov_window.end_date.strftime(_DATE_FORMAT)
    return builtins


class QueryTemplate:
    """SQL query template renderer using Jinja2 (StrictUndefined always).

    Example:
        >>> template = QueryTemplate()
        >>> sql = template.render(
        ...     "SELECT 1 FROM t WHERE ts < '{{ ab_end_ts }}'",
        ...     builtins,
        ... )
    """

    def __init__(self, loader: BaseLoader | None = None) -> None:
        # The loader is shared across renders; the Environment is rebuilt per
        # render so the ab_* built-ins can live in env.globals — plain
        # {% import 'abkit_assignment.jinja' as ab %} (no `with context`)
        # resolves names against globals, never the caller's render context.
        # (The bounded-render child passes a FileSystemLoader: PackageLoader
        # imports the `abkit.loaders` package, i.e. numpy and scipy.)
        self._loader = loader or PackageLoader("abkit.loaders", "templates")

    def _make_env(self, template_globals: dict[str, Any]) -> Environment:
        # SANDBOXED (m17 APP-6): a hosted door renders SQL a remote analyst
        # wrote (the §8 render smoke of a proposal), and a plain Environment
        # hands that text the interpreter — `{{ cycler.__init__.__globals__.os
        # .system(...) }}` ran, and `os.environ` read the server's secrets. The
        # sandbox refuses underscore attributes and unsafe callables; SQL
        # templating (macros, loops, filters, the ab_* built-ins) needs none of
        # them. It bounds what a template can REACH; what it COSTS is
        # bounded by `bounded_renders` (a limited child process).
        env = _SqlSandbox(
            autoescape=False,  # SQL, not HTML
            trim_blocks=True,
            lstrip_blocks=True,
            undefined=StrictUndefined,
            loader=self._loader,
        )
        env.globals.update(template_globals)
        return env

    def render(
        self,
        query: str,
        builtins: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> str:
        """Render a SQL template.

        Args:
            query: the SQL template text
            builtins: the ``ab_*`` built-ins (:func:`build_builtins`)
            context: optional extra variables; a key colliding with a
                built-in raises (shadowing ``ab_end_ts`` must never be silent)

        Raises:
            TemplateRenderError: on syntax errors, undefined variables, or
                built-in shadowing
        """
        template_context = dict(builtins)
        if context:
            collisions = sorted(set(context) & set(builtins))
            if collisions:
                raise TemplateRenderError(
                    f"context must not shadow built-ins: {collisions} "
                    "(the ab_* window bounds are authoritative)"
                )
            template_context.update(context)

        bounds = _BOUNDS.get() or _PROCESS_BOUNDS
        if bounds is not None:
            return _render_in_child(query, template_context, bounds)
        try:
            env = self._make_env(template_context)
            template = env.from_string(query)
            return template.render()
        except TemplateSyntaxError as e:
            raise TemplateRenderError(f"Invalid template syntax: {e.message}") from e
        except TemplateRenderError:
            raise
        except MemoryError:
            # its str() is empty: say what happened rather than "failed: "
            raise TemplateRenderError("rendering the SQL template ran out of memory") from None
        except Exception as e:
            raise TemplateRenderError(f"Template rendering failed: {e}") from e
