"""The hosted web (m17 APP-8): the page shell and the report pages.

Two routes, both behind the web door's token (the gate decides that):

- ``GET /`` — one shell for every project. It bakes nothing but the version:
  the client (``assets/platform.js``, the dashboard renderer in its platform
  mode) asks ``/api/v1`` who the caller is, which projects exist and what is
  in them. A baked project list would be one more thing to keep in step with
  the selection a reload or a refresh moves.
- ``GET /report/<project>/<experiment>`` — the SAME report ``abk run
  --report`` writes and the localhost dashboard's Open button renders
  (``queries.report_payload`` → ``render_report_html``), built per request.

Pages are framed by nobody (``X-Frame-Options: DENY`` and ``frame-ancestors
'none'``): the web carries write buttons, and a page that can be framed can
have them clicked for it.
"""

from __future__ import annotations

import functools
import re
import sys
import traceback
from collections.abc import Callable
from html import escape
from importlib.resources import files
from typing import Any

from abkit import __version__
from abkit.control import BusyError, ControlError
from abkit.control.registry import ProjectRegistry

#: The paths this module serves (the gate routes them here).
ROOT_PATH = "/"
REPORT_PREFIX = "/report/"

_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>abkit</title>
<link rel="icon" href="__FAVICON__" />
<style>
/* Page shell only — the renderer injects its own scoped styles under the
   abk-dashboard root. System fonts: zero network requests. The two hexes are
   the dashboard shell's, unchanged (the CI hex-containment gate). */
html,body{margin:0;background:#f5f1e8;color:#1b1916;
  font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;}
*{box-sizing:border-box;}
</style>
</head>
<body>
<div id="abk-platform"></div>
<script>window.__ABK_PLATFORM_CONFIG__ = __CONFIG__;</script>
<script>__PLATFORM_JS__</script>
<script>
(function(){
  var mount = document.getElementById('abk-platform');
  try { window.__ABK_PLATFORM__.boot(window.__ABK_PLATFORM_CONFIG__, mount); }
  catch (e) { mount.textContent = 'Failed to start: ' + e; }
})();
</script>
</body>
</html>
"""

_PLACEHOLDER_RE = re.compile(r"__(FAVICON|CONFIG|PLATFORM_JS)__")


def platform_js() -> str:
    """The committed platform bundle (named in both wheel namelists; a missing
    one raises, like every other bundle reader)."""
    return (files("abkit.serve") / "assets" / "platform.js").read_text(encoding="utf-8")


def render_platform_html() -> str:
    """The hosted shell: the bundle plus ``{"version": …}``, nothing else."""
    from abkit.tuning.html import _FAVICON, _bake_payload_json  # noqa: PLC0415

    values = {
        "FAVICON": _FAVICON,
        "CONFIG": _bake_payload_json({"version": __version__, "api": "/api/v1"}),
        "PLATFORM_JS": platform_js(),
    }
    return _PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], _TEMPLATE)


_PAGE_HEADERS = [
    (b"content-type", b"text/html; charset=utf-8"),
    (b"cache-control", b"no-store"),
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
]


async def _send_page(send: Any, status: int, html: str) -> None:
    body = html.encode("utf-8")
    headers = [*_PAGE_HEADERS, (b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _message_page(title: str, detail: str) -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8" />'
        f"<title>{escape(title)}</title></head><body>"
        f"<h1>{escape(title)}</h1><p>{escape(detail)}</p></body></html>"
    )


class WebPages:
    """The ``/`` and ``/report/…`` ASGI handler; the gate has checked the bearer."""

    def __init__(
        self,
        registry: ProjectRegistry,
        *,
        timeout: float,
        log: Callable[[str], None],
        inflight: Any = None,
    ) -> None:
        self._registry = registry
        self._timeout = timeout
        self._log = log
        self._inflight = inflight
        self._shell: str | None = None

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        import anyio  # noqa: PLC0415 - an SDK dependency, present with the extra

        if scope.get("method") not in ("GET", "HEAD"):
            await _send_page(send, 405, _message_page("Method not allowed", "GET only"))
            return
        path = scope.get("path") or ""
        if path == ROOT_PATH:
            if self._shell is None:
                self._shell = render_platform_html()  # the bundle never changes at runtime
            await _send_page(send, 200, self._shell)
            return
        parts = path[len(REPORT_PREFIX) :].split("/") if path.startswith(REPORT_PREFIX) else []
        if len(parts) != 2 or not all(parts):
            await _send_page(send, 404, _message_page("Not found", f"no page {path}"))
            return
        project, experiment = parts
        self._log(f"  [serve] GET {path}")
        deadline: Any = None
        try:
            if self._inflight is not None and not self._inflight.try_enter():
                raise BusyError(
                    "this server is busy (too many calls still running) — retry shortly"
                )
            work = functools.partial(self._report, project, experiment)
            with anyio.fail_after(self._timeout) as deadline:
                html = await anyio.to_thread.run_sync(work, abandon_on_cancel=True)
        except TimeoutError as exc:
            if deadline is not None and deadline.cancel_called:
                await _send_page(
                    send,
                    504,
                    _message_page(
                        "Timed out", f"the report did not build within {self._timeout:g}s"
                    ),
                )
                return
            await self._unexpected(send, exc)
            return
        except ControlError as exc:
            await _send_page(send, exc.http_status, _message_page("Not available", str(exc)))
            return
        except Exception as exc:  # noqa: BLE001 — a server bug answers, never kills the app
            await self._unexpected(send, exc)
            return
        await _send_page(send, 200, html)

    def _report(self, project: str, experiment: str) -> str:
        from abkit.control import queries  # noqa: PLC0415
        from abkit.reporting import render_report_html  # noqa: PLC0415

        try:
            handle = self._registry.get(project)
            payload = queries.report_payload(handle, experiment)
        finally:
            if self._inflight is not None:
                self._inflight.leave()  # by the THREAD: an abandoned one still counts
        return render_report_html(payload)

    async def _unexpected(self, send: Any, exc: BaseException) -> None:
        traceback.print_exception(exc, file=sys.stderr)
        await _send_page(
            send,
            500,
            _message_page(
                "Internal error", f"internal error ({type(exc).__name__}) — see the server log"
            ),
        )


__all__ = ["REPORT_PREFIX", "ROOT_PATH", "WebPages", "platform_js", "render_platform_html"]
