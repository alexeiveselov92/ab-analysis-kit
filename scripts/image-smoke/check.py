"""The HTTP half of scripts/image-smoke/run.sh: a gateway-shaped client.

Stdlib only, run on the host against the container's published port. Exits
non-zero with the first failed check.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE, MCP_TOKEN, WEB_TOKEN, EXP = sys.argv[1:5]
ACCEPT = "application/json, text/event-stream"


def send(path: str, *, token: str | None, body: dict | None = None) -> tuple[int, str]:
    headers = {"Accept": ACCEPT, "Content-Type": "application/json", "X-Identity": "smoke@x.io"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 — loopback
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def tool(name: str, arguments: dict) -> dict:
    status, text = send(
        "/mcp",
        token=MCP_TOKEN,
        body={
            "jsonrpc": "2.0",
            "id": "1",
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert status == 200, (name, status, text)
    result = json.loads(text)["result"]
    assert not result["isError"], (name, result)
    return json.loads(result["content"][0]["text"])


def check(label: str, ok: bool, detail: object = "") -> None:
    print(f"  {'ok ' if ok else 'FAIL'} {label}{'' if ok else f' — {detail}'}")
    if not ok:
        sys.exit(1)


status, text = send("/health", token=None)
health = json.loads(text)
check("/health answers and names nothing", status == 200 and set(health) == {"status", "version"}, text)
print(f"  image version: {health['version']}")

status, _ = send("/mcp", token=None, body={})
check("/mcp without a bearer is refused", status == 401, status)
status, _ = send("/mcp", token=WEB_TOKEN, body={})
check("/mcp refuses the web door's token", status == 401, status)
status, _ = send(f"/api/v1/projects/demo/experiments/{EXP}/readout", token=MCP_TOKEN)
check("/api/v1 refuses the MCP door's token", status == 401, status)

projects = tool("list_projects", {})
check("list_projects", [p["name"] for p in projects["projects"]] == ["demo"], projects)
rows = tool("list_experiments", {})["experiments"]
[row] = [r for r in rows if r["name"] == EXP]
check("list_experiments has a verdict", row["verdict"] is not None, row)
readout = tool("get_readout", {"name": EXP})
verdicts = readout["readout"]["verdicts"]
check("get_readout verdicts every main metric", bool(verdicts), readout)
status, text = send(f"/api/v1/projects/demo/experiments/{EXP}/readout", token=WEB_TOKEN)
check("the web door answers the same readout", status == 200 and json.loads(text) == readout, text)
for v in verdicts:
    print(f"  {v['metric']}: {v['name_1']} vs {v['name_2']} → {v['verdict']} (p={v['pvalue']})")
print("image smoke: all checks passed")
