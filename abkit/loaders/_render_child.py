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
    cpu = int(bounds["cpu_seconds"])
    memory = int(bounds["memory_bytes"])
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    if hasattr(resource, "RLIMIT_NPROC"):
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))  # and starts no process


def main() -> None:
    request = json.loads(sys.stdin.read())
    bounds = request["bounds"]
    _limit(bounds)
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
    sys.stdout.write(json.dumps(reply))


if __name__ == "__main__":
    main()
