"""The M17 exit gate's whole-session spy (m17 APP-9), and the reason it is here.

A hosted door is a launcher: the pipeline lock belongs to the ``abk`` child it
spawns, and a number reaches it only through a named library seam. This spy
watches the SERVING process for the two ways that could break at run time:

* **the pipeline lock**, by name AND by effect. The four lock-write calls
  (``acquire_lock``, ``release_lock``, ``clear_lock``, every backend's
  ``try_acquire_lock``) raise; so does any write that names ``_ab_tasks`` through
  a manager's write methods (``upsert_record``, ``insert_batch``,
  ``delete_rows``, or a non-read ``execute_query``), which is how a lock is
  taken without saying "lock". A ``SELECT`` stays allowed (``check_lock`` is the
  read behind a row's ``locked`` chip), and so does a ``CREATE … IF NOT EXISTS``.
* **an ``abkit.stats`` import from ``abkit.control``, ``abkit.serve`` or
  ``abkit.mcp``**, in every spelling a function body can use: an absolute or
  relative import statement, a bare ``__import__`` call, or
  ``importlib.import_module``. A MODULE-level import ran before the spy was
  installed and is the static gate's (``tests/control/test_control_gates.py``).

It lives in a helper so that the test proving it bites
(``tests/control/test_session_spy.py``) runs everywhere, without Docker, and
never chains onto a live exit-gate spy.
"""

from __future__ import annotations

import builtins
import importlib
import importlib.util
import sys
import threading
from typing import Any

LOCK_WRITE_API = ("acquire_lock", "release_lock", "try_acquire_lock", "clear_lock")
DOOR_PACKAGES = ("abkit.control", "abkit.serve", "abkit.mcp")
LOCK_TABLE = "_ab_tasks"
_WRITE_METHODS = ("upsert_record", "insert_batch", "delete_rows", "execute_query")
#: statements that take no lock: the reads, and the `CREATE TABLE IF NOT EXISTS`
#: a pooled slot's first checkout may issue (DDL, not a claim)
#: (not WITH: PostgreSQL's `WITH x AS (…) DELETE FROM _ab_tasks` is a write)
_READ_PREFIXES = ("SELECT", "SHOW", "DESCRIBE", "EXISTS", "CREATE")


def _is_stats(name: str) -> bool:
    return name == "abkit.stats" or name.startswith("abkit.stats.")


def _writes_lock_table(method: str, args: tuple, kwargs: dict) -> bool:
    texts = [a for a in (*args, *kwargs.values()) if isinstance(a, str)]
    if not any(LOCK_TABLE in text for text in texts):
        return False
    if method == "execute_query":
        sql = next((t for t in texts if LOCK_TABLE in t), "")
        return not sql.lstrip().upper().startswith(_READ_PREFIXES)
    return True


class SessionSpy:
    """Records, for the whole serving session, what the doors must never do."""

    def __init__(self) -> None:
        self.lock_calls: list[str] = []
        self.stats_imports: list[str] = []
        self._undo: list[tuple[Any, str, Any]] = []

    # ── installing ───────────────────────────────────────────────────────────

    def _patch(self, owner: Any, name: str, replacement: Any) -> None:
        self._undo.append((owner, name, owner.__dict__[name]))
        setattr(owner, name, replacement)

    def _lock_owners(self) -> list[tuple[Any, tuple[str, ...]]]:
        from abkit.database._sql_manager import SQLDatabaseManager
        from abkit.database.clickhouse_manager import ClickHouseDatabaseManager
        from abkit.database.internal_tables._tasks import _TasksMixin
        from abkit.database.manager import BaseDatabaseManager

        managers = (BaseDatabaseManager, SQLDatabaseManager, ClickHouseDatabaseManager)
        owners: list[tuple[Any, tuple[str, ...]]] = [
            (_TasksMixin, ("acquire_lock", "release_lock", "clear_lock"))
        ]
        for cls in managers:
            names = tuple(n for n in ("try_acquire_lock", *_WRITE_METHODS) if n in cls.__dict__)
            owners.append((cls, names))
        return owners

    def install(self) -> None:
        for owner, names in self._lock_owners():
            for name in names:
                original = owner.__dict__[name]
                if name in _WRITE_METHODS:
                    self._patch(owner, name, self._write_guard(name, original))
                else:
                    self._patch(owner, name, self._forbidden(name))
        self._install_import_hooks()

    def _forbidden(self, name: str) -> Any:
        def forbidden(*_args: Any, **_kwargs: Any) -> Any:
            self.lock_calls.append(f"{name} on {threading.current_thread().name}")
            raise AssertionError(f"the serving process called {name}")

        return forbidden

    def _write_guard(self, name: str, original: Any) -> Any:
        def guarded(*args: Any, **kwargs: Any) -> Any:
            if _writes_lock_table(name, args, kwargs):
                self.lock_calls.append(
                    f"{name} on {LOCK_TABLE} on {threading.current_thread().name}"
                )
                raise AssertionError(f"the serving process wrote {LOCK_TABLE} via {name}")
            return original(*args, **kwargs)

        return guarded

    def _install_import_hooks(self) -> None:
        spy = self
        real_import = builtins.__import__
        real_import_module = importlib.import_module

        def note(importer: str, target: str) -> None:
            if importer.startswith(DOOR_PACKAGES) and _is_stats(target):
                spy.stats_imports.append(f"{importer} imported {target}")

        def spying_import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
            # A bare `__import__("x")` passes no globals: the importer is the caller.
            scope = globals if globals is not None else sys._getframe(1).f_globals
            importer = str(scope.get("__name__") or "")
            if importer.startswith(DOOR_PACKAGES):
                base = name
                if level:
                    package = scope.get("__package__") or importer.rpartition(".")[0]
                    try:
                        base = importlib.util.resolve_name("." * level + name, package)
                    except (ImportError, ValueError):
                        base = name
                for target in (base, *(f"{base}.{item}" for item in fromlist or ())):
                    note(importer, target)
            return real_import(name, globals, locals, fromlist, level)

        def spying_import_module(name: str, package: str | None = None) -> Any:
            importer = str(sys._getframe(1).f_globals.get("__name__") or "")
            target = importlib.util.resolve_name(name, package) if name.startswith(".") else name
            note(importer, target)
            return real_import_module(name, package)

        self._patch(builtins, "__import__", spying_import)
        self._patch(importlib, "import_module", spying_import_module)

    # ── tearing down and asserting ───────────────────────────────────────────

    def uninstall(self) -> None:
        for owner, name, original in reversed(self._undo):
            setattr(owner, name, original)
        self._undo.clear()

    def assert_clean(self) -> None:
        assert self.lock_calls == [], self.lock_calls
        assert self.stats_imports == [], self.stats_imports
