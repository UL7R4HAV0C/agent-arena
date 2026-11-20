import sys
from playwright.sync_api import sync_playwright
svg, png = sys.argv[1], sys.argv[2]
txt = open(svg).read()
import re
w, h = map(int, re.search(r'width="(\d+)" height="(\d+)"', txt).groups())
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={"width": w, "height": h})
    pg.set_content(f'<body style="margin:0">{txt}</body>'); pg.screenshot(path=png, timeout=120000); b.close()
