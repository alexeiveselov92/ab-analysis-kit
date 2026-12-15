"""The saved report: the web's experiment page as one self-contained HTML file.

``render_saved_report_html(snapshot)`` bakes :func:`abkit.control.snapshot.build_snapshot`'s
replies, the web's own bundle (``abkit/serve/assets/platform.js``) and the brand
fonts (as data URIs — a file opened from disk reaches no server) into one page.
Every surface that hands out a report writes this: the hosted ``/report`` route,
the localhost dashboard's Open button and ``abk run --report``. It is the page
a person sees in the web, so it cannot drift from it.

The bundle is read through ``files("abkit")`` rather than ``files("abkit.serve")``:
the hosted door's package stays unimported outside ``abk serve``
(``tests/serve/test_isolation_and_image.py``).
"""

from __future__ import annotations

import base64
import re
from html import escape
from importlib.resources import files
from typing import Any

from abkit.reporting.html_report import _FAVICON, _bake_payload_json

#: The fonts the web's stylesheet names (``url(fonts/<file>)``), inlined.
FONT_FILES = (
    "schibsted-grotesk-400.woff2",
    "schibsted-grotesk-500.woff2",
    "schibsted-grotesk-600.woff2",
    "schibsted-grotesk-700.woff2",
    "jetbrains-mono-400.woff2",
    "jetbrains-mono-500.woff2",
    "jetbrains-mono-600.woff2",
)


def _assets() -> Any:
    return files("abkit") / "serve" / "assets"


def _platform_js() -> str:
    return (_assets() / "platform.js").read_text(encoding="utf-8")


def _fonts() -> dict[str, str]:
    out: dict[str, str] = {}
    for name in FONT_FILES:
        data = (_assets() / "fonts" / name).read_bytes()
        out[name] = "data:font/woff2;base64," + base64.b64encode(data).decode("ascii")
    return out


_PLACEHOLDER_RE = re.compile(r"__(TITLE|FAVICON|CONFIG|PLATFORM_JS)__")

_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<title>__TITLE__</title>
<link rel="icon" href="__FAVICON__" />
<script>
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
  catch (e) { mount.textContent = 'Failed to open the report: ' + e; }
})();
</script>
</body>
</html>
"""


def render_saved_report_html(snapshot: dict[str, Any]) -> str:
    """One experiment's saved report (``build_snapshot``'s dict) as an HTML page."""
    config = {
        "version": snapshot.get("version"),
        "api": "",
        "snapshot": snapshot,
        "fonts": _fonts(),
    }
    values = {
        "TITLE": escape(f"{snapshot['experiment']} · {snapshot['project']} · abkit report"),
        "FAVICON": _FAVICON,
        "CONFIG": _bake_payload_json(config),
        "PLATFORM_JS": _platform_js(),
    }
    return _PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], _TEMPLATE)
