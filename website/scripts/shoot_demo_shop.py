"""Retake public/shots/ from the running demo shop (see demo_shop.py)."""

import io
import pathlib
from playwright.sync_api import sync_playwright
from PIL import Image

out = pathlib.Path(__file__).resolve().parents[1] / "public" / "shots"
U = "http://127.0.0.1:47832/"


def top(pg, text):
    return pg.evaluate(
        """t=>{const w=document.createTreeWalker(document.body,4);let n;while(n=w.nextNode()){if(n.nodeValue.trim()===t){const r=n.parentElement.getBoundingClientRect();if(r.height&&r.top>60)return r.top+scrollY}}return null}""",
        text,
    )


with sync_playwright() as p:
    b = p.chromium.launch()
    for kind, w, H in (("", 1240, 800), ("-phone", 390, 620)):
        for th in ("light", "dark"):
            c = b.new_context(
                viewport={"width": w, "height": 2200}, color_scheme=th, device_scale_factor=2
            )
            pg = c.new_page()
            for n, route, anchor, pad in (
                ("list", "#/", "Experiments", 22),
                ("results", "#/e/checkout_one_page", "Ship one_page", 30),
                ("plan", "#/plan", "RUN TIME" if kind else "Plan an experiment", 30),
            ):
                pg.goto(U + route)
                pg.wait_for_timeout(6000 if n == "plan" else 3500)
                y = top(pg, anchor) or top(pg, "Run time") or 90
                shot = pg.screenshot(clip={"x": 0, "y": max(64, y - pad), "width": w, "height": H})
                im = Image.open(io.BytesIO(shot)).convert("RGB")
                im.save(out / f"{n}{kind}-{th}.webp", quality=84, method=6)
                if (
                    n == "list" and not kind
                ):  # the README, and its copy on PyPI, load this one by path
                    im.save(out / f"web-list-{th}.jpg", quality=82, optimize=True, progressive=True)
            c.close()
    b.close()
