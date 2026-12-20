"""From workbench-api with the W0 trial environment and both servers running:
python ../workbench-web/src/viewer/check_positions.py http://127.0.0.1:5178
Checks live CSS bounds and canvas ink without saving PDF data or screenshots.
"""

import sys
from pathlib import Path
from urllib.parse import urlparse

import pymupdf
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "workbench-api"))
from samples import load


def check(page, physical, source, rotation):
    blocks = {b.id: b.bbox for b in physical.blocks if b.source == source and b.bbox}
    page.locator(".viewer .sheet:visible canvas").wait_for()
    boxes = page.locator(".viewer .sheet button").evaluate_all("""buttons => {
        const canvas = document.querySelector('.viewer canvas');
        const ctx = canvas.getContext('2d');
        const c = canvas.getBoundingClientRect();
        return buttons.map(button => {
            const r = button.getBoundingClientRect();
            const x = (r.left-c.left)/c.width, y = (r.top-c.top)/c.height;
            const w = r.width/c.width, h = r.height/c.height;
            const data = ctx.getImageData(x*canvas.width, y*canvas.height,
                Math.max(1,w*canvas.width), Math.max(1,h*canvas.height)).data;
            return [button.ariaLabel, [x,y,x+w,y+h],
                data.some((value,i) => i%4 === 0 && value < 170)];
        });
    }""")
    assert {item[0] for item in boxes} == blocks.keys()
    matrix = pymupdf.Matrix(rotation)
    unit = pymupdf.Rect(0, 0, 1, 1) * matrix
    offset = (-unit.x0, -unit.y0, -unit.x0, -unit.y0)
    for key, actual, _ in boxes:
        expected = pymupdf.Rect(blocks[key]) * matrix + offset
        assert max(abs(a - b) for a, b in zip(actual, expected)) < 0.001, key
    ink = sum(item[2] for item in boxes)
    print(source, rotation, ink, "/", len(boxes))
    assert ink >= 0.9 * len(boxes)


def run(url):
    if urlparse(url).hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Use the local trial server")
    docs = list(load().values())
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(device_scale_factor=2)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        for index in (0, 4):  # S01 double-column, S05 scanned original
            doc, _, pages, _ = docs[index]
            page.goto(url.rstrip("/") + "/review/" + doc.id)
            viewer = page.locator(".viewer")
            check(page, pages[0], "mineru", 0)
            viewer.get_by_label("定位来源").select_option("docling")
            check(page, pages[0], "docling", 0)
            if index == 0:
                viewer.get_by_label("放大").click()
                for angle in (90, 180, 270, 0):
                    viewer.get_by_title("顺时针旋转 90°").click()
                    check(page, pages[0], "docling", angle)
            else:
                viewer.get_by_text("下一页", exact=True).click()
                viewer.get_by_text("PDF 原文 · 第 2 页").wait_for()
                viewer.get_by_label("定位来源").select_option("mineru")
                check(page, pages[1], "mineru", 0)
                viewer.get_by_text("本页无该来源的解析块").wait_for()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    run(sys.argv[1])
