"""Make public/og.png, the picture a chat shows when somebody shares the site.

Run it after shoot_demo_shop.py: the list on it is that script's phone shot.
"""

import base64
import pathlib

from playwright.sync_api import sync_playwright

SITE = pathlib.Path(__file__).resolve().parents[1]
FONTS = SITE.parent / "abkit" / "serve" / "assets" / "fonts"


def b64(path):
    return base64.b64encode(path.read_bytes()).decode()


faces = "".join(
    f"@font-face{{font-family:S;font-weight:{w};"
    f"src:url(data:font/woff2;base64,{b64(FONTS / f'schibsted-grotesk-{w}.woff2')})}}"
    for w in (400, 700)
)
page = f"""<style>{faces}
*{{box-sizing:border-box;margin:0}}
body{{width:1200px;height:630px;background:#f5f1e8;color:#1b1916;font-family:S;overflow:hidden;position:relative}}
.l{{position:absolute;left:64px;top:60px;width:620px}}
.b{{display:flex;gap:14px;align-items:center;font-size:34px;font-weight:700}}
h1{{font-size:82px;line-height:1;letter-spacing:-.035em;margin:70px 0 28px}}
h1 span{{color:#6a45c4}}
p{{font-size:29px;line-height:1.4;color:#6e675b}}
.s{{position:absolute;left:742px;top:56px;width:400px;border:1px solid #e6e0d4;border-radius:22px;
overflow:hidden;box-shadow:0 30px 70px -30px rgba(27,25,22,.45)}}
img{{width:100%;display:block}}
</style>
<div class=l><div class=b><svg width=46 height=46 viewBox="0 0 100 100">
<rect x=3 y=3 width=94 height=94 rx=26 fill="#6a45c4"/>
<path d="M13 50H34M34 50 86 27M34 50 86 61" fill=none stroke="#fbf9f3" stroke-width=8
 stroke-linecap=round stroke-linejoin=round /><circle cx=86 cy=27 r=6.5 fill="#fbf9f3"/>
</svg>abkit</div>
<h1>Know when an A/B test is <span>ready to call.</span></h1>
<p>Open-source test analysis<br>on your own warehouse</p></div>
<div class=s><img src="data:image/webp;base64,{b64(SITE / 'public/shots/list-phone-light.webp')}"></div>"""

with sync_playwright() as p:
    browser = p.chromium.launch()
    tab = browser.new_page(viewport={"width": 1200, "height": 630})
    tab.set_content(page)
    tab.wait_for_timeout(800)
    tab.screenshot(path=SITE / "public" / "og.png")
    browser.close()
