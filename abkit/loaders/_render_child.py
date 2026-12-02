"""The bounded-render child (see ``query_template.bounded_renders``).

Run as ``python -I <this file>`` with an empty environment, NEVER imported as
part of the package: ``abkit.loaders`` imports numpy and scipy, and this
process exists to render one template under a few hundred megabytes.

Reads ``{"query", "globals", "bounds"}`` on stdin and writes one JSON line:
``{"sql": …}`` or ``{"error": …}``. The limits are set before jinja is even
imported, so the import counts against them too.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _limit(bounds: dict) -> None:
    try:
        import resource
    except ImportError:  # not on this platform: the parent's wall timeout remains
        return

    def cap(which: int, want: int) -> None:
        # never ABOVE a hard limit the host already set (raising one is refused)
        _soft, hard = resource.getrlimit(which)
        value = want if hard == resource.RLIM_INFINITY else min(want, hard)
        resource.setrlimit(which, (value, value))

    cap(resource.RLIMIT_CPU, int(bounds["cpu_seconds"]))
    cap(resource.RLIMIT_AS, int(bounds["memory_bytes"]))
    if hasattr(resource, "RLIMIT_NPROC"):
        cap(resource.RLIMIT_NPROC, 0)  # it starts no process


def main() -> None:
    request = json.loads(sys.stdin.read())
    bounds = request["bounds"]
    _limit(bounds)
    # jinja's own location, from the parent: `-I` ignores PYTHONPATH/user site
    sys.path[:0] = [p for p in request.get("paths", []) if isinstance(p, str)]
    here = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("_abk_query_template", here / "query_template.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up by name
    spec.loader.exec_module(module)
    from jinja2 import FileSystemLoader

    template = module.QueryTemplate(loader=FileSystemLoader(str(here / "templates")))
    try:
        sql = template.render(request["query"], request["globals"])
    except module.TemplateRenderError as exc:
        reply = {"error": str(exc)[:4000]}
    except MemoryError:
        reply = {"error": "rendering the SQL template ran out of memory"}
    else:
        if len(sql.encode("utf-8")) > int(bounds["max_output_bytes"]):
            reply = {"error": f"the rendered SQL is larger than {bounds['max_output_bytes']} bytes"}
        else:
            reply = {"sql": sql}
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(json.dumps(reply, ensure_ascii=False))


if __name__ == "__main__":
    main()
