"""The hosted web (m17 APP-8): the page shell and the report pages.

Two routes, both behind the web door's token (the gate decides that):

- ``GET /`` — one shell for every project. It bakes nothing but the version:
  the client (``assets/platform.js``, the dashboard renderer in its platform
  mode) asks ``/api/v1`` who the caller is, which projects exist and what is
  in them. A baked project list would be one more thing to keep in step with
  the selection a reload or a refresh moves.
- ``GET /manifest.webmanifest``, ``GET /icon.svg`` and ``GET /icons/<png>`` —
  the install half of a PWA (a phone's "Add to Home Screen", a desktop's
  install button). The page asks for the manifest WITH credentials: behind a
  sign-in gateway an anonymous fetch is a redirect to the login page, and the
  app is then not installable. Deliberately no service worker: every
  answer here is live warehouse state, and a cached page that shows yesterday's
  verdict as today's is worse than no page.
- ``GET /report/<project>/<experiment>`` — the saved report, a download: the
  experiment page itself, every reply it reads baked into one HTML file
  (``control.snapshot.build_snapshot`` → ``render_saved_report_html``), built
  per request.

Pages are framed by nobody (``X-Frame-Options: DENY`` and ``frame-ancestors
'none'``): the web carries write buttons, and a page that can be framed can
have them clicked for it.
"""

from __future__ import annotations

import functools
import json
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
MANIFEST_PATH = "/manifest.webmanifest"
ICON_PATH = "/icon.svg"
#: The brand fonts (Schibsted Grotesk, JetBrains Mono — SIL OFL 1.1, the
#: licence beside them), served from the wheel: a page behind the sign-in proxy
#: may not reach a font CDN, and without them every system falls back to its
#: own sans (DejaVu on Linux), which is not the designed page. A fixed list,
#: so a path never reaches the filesystem.
FONT_FILES = frozenset(
    {
        "schibsted-grotesk-400.woff2",
        "schibsted-grotesk-500.woff2",
        "schibsted-grotesk-600.woff2",
        "schibsted-grotesk-700.woff2",
        "jetbrains-mono-400.woff2",
        "jetbrains-mono-500.woff2",
        "jetbrains-mono-600.woff2",
    }
)
FONT_PREFIX = "/fonts/"
#: The PNG app icons (abkit/serve/assets/icons/, rendered from ICON_SVG): Chrome's install wants a raster icon
#: of 192 and 512 px, Android crops a ``maskable`` one to its own shape (so the glyph sits inside the safe
#: circle), and iOS ignores an SVG touch icon altogether.
ICON_PREFIX = "/icons/"
ICON_FILES = frozenset(
    {"icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"}
)
STATIC_PATHS = frozenset(
    {
        MANIFEST_PATH,
        ICON_PATH,
        *(FONT_PREFIX + name for name in FONT_FILES),
        *(ICON_PREFIX + name for name in ICON_FILES),
    }
)

#: The Diverge mark on the Iris tile (docs/design): the home-screen icon.
ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
    '<rect width="100" height="100" rx="22" fill="#6a45c4"/>'
    '<g fill="none" stroke="#fbf9f3" stroke-width="8" stroke-linecap="round" '
    'stroke-linejoin="round"><polyline points="16 52 36 52"/>'
    '<polyline points="36 52 82 30"/><polyline points="36 52 82 64"/></g>'
    '<circle cx="82" cy="30" r="7" fill="#fbf9f3"/></svg>'
)

MANIFEST = {
    "name": "abkit",
    "short_name": "abkit",
    "description": "A/B experiments: results, metrics, plans",
    "id": "/",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "background_color": "#f5f1e8",
    "theme_color": "#6a45c4",
    "icons": [
        {
            "src": ICON_PREFIX + "icon-192.png",
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": ICON_PREFIX + "icon-512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": ICON_PREFIX + "icon-maskable-512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
        {"src": ICON_PATH, "sizes": "any", "type": "image/svg+xml", "purpose": "any"},
    ],
}

_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<meta name="theme-color" content="#6a45c4" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-title" content="abkit" />
<title>abkit</title>
<link rel="icon" href="__FAVICON__" />
<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png" />
<!-- use-credentials: a browser fetches the manifest WITHOUT cookies by default, and behind a sign-in gateway
     that answers a redirect to the login page, so the app could never be installed. -->
<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials" />
<script>
/* The theme is chosen BEFORE the first paint: a stored choice, else the
   system's. The renderer owns every colour; the two backgrounds below only
   keep the first frame from flashing the other theme. */
(function(){
  var t = null;
  try { t = localStorage.getItem('abk-theme'); } catch (e) {}
  if (t !== 'light' && t !== 'dark') {
    t = window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  document.documentElement.setAttribute('data-theme', t);
})();
</script>
<style>
html,body{margin:0;background:#f5f1e8;color:#1b1916;}
html[data-theme=dark],html[data-theme=dark] body{background:#1b1916;color:#f5f1e8;}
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


def _report_filename(experiment: str) -> str:
    """``<experiment>-report.html`` with anything outside the name charset dropped
    (the name sits inside a quoted header value)."""
    safe = "".join(ch for ch in experiment if ch.isascii() and (ch.isalnum() or ch in "-_."))
    return f"{safe or 'experiment'}-report.html"


async def _send_page(
    send: Any,
    status: int,
    html: str,
    *,
    retry_after: str | None = None,
    filename: str | None = None,
) -> None:
    body = html.encode("utf-8")
    headers = [*_PAGE_HEADERS, (b"content-length", str(len(body)).encode())]
    if filename is not None:  # a saved report: the browser keeps it as a file
        headers.append((b"content-disposition", f'attachment; filename="{filename}"'.encode()))
    if retry_after is not None:  # the same hint `/api/v1` gives a 429 / 503
        headers.append((b"retry-after", retry_after.encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _send_static(send: Any, body: bytes, content_type: bytes, max_age: int = 3600) -> None:
    headers = [
        (b"content-type", content_type),
        (b"content-length", str(len(body)).encode()),
        (b"cache-control", f"public, max-age={max_age}".encode()),
        (b"x-content-type-options", b"nosniff"),
    ]
    await send({"type": "http.response.start", "status": 200, "headers": headers})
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
        identity_header: bytes | None = None,
        admit: Callable[[str, str | None], None] | None = None,
    ) -> None:
        self._registry = registry
        self._timeout = timeout
        self._log = log
        self._inflight = inflight
        self._identity_header = identity_header
        self._admit = admit
        self._shell: str | None = None

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        import anyio  # noqa: PLC0415 - an SDK dependency, present with the extra

        if scope.get("method") not in ("GET", "HEAD"):
            await _send_page(send, 405, _message_page("Method not allowed", "GET only"))
            return
        path = scope.get("path") or ""
        if path == MANIFEST_PATH:
            body = json.dumps(MANIFEST).encode("utf-8")
            await _send_static(send, body, b"application/manifest+json")
            return
        if path == ICON_PATH:
            await _send_static(send, ICON_SVG.encode("utf-8"), b"image/svg+xml")
            return
        if path.startswith(ICON_PREFIX) and path[len(ICON_PREFIX) :] in ICON_FILES:
            body = (
                files("abkit.serve") / "assets" / "icons" / path[len(ICON_PREFIX) :]
            ).read_bytes()
            await _send_static(send, body, b"image/png", max_age=86400)
            return
        if path.startswith(FONT_PREFIX) and path[len(FONT_PREFIX) :] in FONT_FILES:
            body = (
                files("abkit.serve") / "assets" / "fonts" / path[len(FONT_PREFIX) :]
            ).read_bytes()
            await _send_static(send, body, b"font/woff2", max_age=86400)
            return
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
        who = self._identity(scope)
        self._log(f"  [serve] GET {path} actor={who or 'anonymous'}")
        deadline: Any = None
        try:
            if self._inflight is not None and not self._inflight.try_enter():
                raise BusyError(
                    "this server is busy (too many calls still running) — retry shortly"
                )
            work = functools.partial(self._report, project, experiment, who)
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
            retry = {429: "60", 503: "5"}.get(exc.http_status)
            page = _message_page("Not available", str(exc))
            await _send_page(send, exc.http_status, page, retry_after=retry)
            return
        except Exception as exc:  # noqa: BLE001 — a server bug answers, never kills the app
            await self._unexpected(send, exc)
            return
        await _send_page(send, 200, html, filename=_report_filename(experiment))

    def _report(self, project: str, experiment: str, who: str | None) -> str:
        from abkit.control.snapshot import build_snapshot  # noqa: PLC0415
        from abkit.reporting.saved_report import render_saved_report_html  # noqa: PLC0415

        try:
            handle = self._registry.get(project)
            entry = handle.experiment_entry(experiment)
            # A saved report is every read the experiment page makes, at once
            # (one evaluate() per row, one series per metric and version): it
            # spends the caller's budget like a plan_* call does.
            if self._admit is not None and entry:
                self._admit("report", who)
            # The same reads `/api/v1` answers with, so the same redactions
            # (row errors, metric SQL) hold in the file.
            snapshot = build_snapshot(handle, experiment)
            # the bake is CPU the abandoned-thread cap must keep counting
            return render_saved_report_html(snapshot)
        finally:
            if self._inflight is not None:
                self._inflight.leave()  # by the THREAD: an abandoned one still counts

    def _identity(self, scope: Any) -> str | None:
        if self._identity_header is None:
            return None
        for key, value in scope.get("headers") or ():
            if key.lower() == self._identity_header:
                return value.decode("latin-1").strip() or None
        return None

    async def _unexpected(self, send: Any, exc: BaseException) -> None:
        traceback.print_exception(exc, file=sys.stderr)
        await _send_page(
            send,
            500,
            _message_page(
                "Internal error", f"internal error ({type(exc).__name__}) — see the server log"
            ),
        )


__all__ = [
    "FONT_FILES",
    "ICON_FILES",
    "FONT_PREFIX",
    "ICON_PATH",
    "MANIFEST_PATH",
    "REPORT_PREFIX",
    "ROOT_PATH",
    "STATIC_PATHS",
    "WebPages",
    "platform_js",
    "render_platform_html",
]
