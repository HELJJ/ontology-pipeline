"""Local-only browser exercise. Never use an externally supplied base URL."""

import json
import socket
import threading
import time
from pathlib import Path

import uvicorn
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright

from scripts.check_mirror import DATA, configure


def run():
    configure(DATA / "wb")
    from main import app
    from samod_preview import ROOT

    from src.storage.runtime import mode

    assert mode() in ("dual_verify", "v2")
    dist = Path("apps/workbench-web/dist").resolve()
    for path in (
        "/ontology",
        "/rag",
        "/tasks",
        "/library",
        "/library/{rest:path}",
        "/review",
        "/review/{id}",
    ):
        app.get(path, include_in_schema=False)(
            lambda: FileResponse(dist / "index.html")
        )
    app.mount("/", StaticFiles(directory=dist, html=True))
    payload = json.loads((ROOT / "workbench_8546_payload.json").read_bytes())
    doc = payload["build"]["request"]["documents"][0]["document_sha256"]
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    origin = "http://127.0.0.1:" + str(sock.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
    thread.start()
    try:
        while not server.started:
            assert thread.is_alive()
            time.sleep(0.1)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1500, "height": 960})
            page.set_default_timeout(60000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on(
                "response",
                lambda r: print(r.status, r.url[:100]) if r.status >= 400 else None,
            )
            page.goto(origin + "/ontology?doc=" + doc)
            page.locator(".answer").first.wait_for()
            queries = payload["report"]["reports"]["queries"]
            assert page.locator(".answer").all_inner_texts() == [
                q["answer"] for q in queries
            ]
            page.get_by_text("逐题查询、答案与原文证据").click()
            for i, q in enumerate(queries):
                row = page.locator("details details").nth(i)
                row.locator("summary").click()
                assert json.loads(row.locator("pre").inner_text()) == [
                    q["query"],
                    q["answers"],
                    q["sparql_rows"],
                ]
                row.get_by_role("button").click()
                with page.expect_popup() as popup:
                    page.locator(".source a").first.click()
                proof = popup.value
                chosen = proof.locator(".sheet .chosen")
                chosen.wait_for()
                box = chosen.evaluate(
                    "el => ['left','top','width','height'].map(k=>parseFloat(el.style[k])/100)"
                )
                x, y, w, h = box
                unit = payload["report"]["outputs"][1]["items"][i]["evidence"][0][
                    "unit_id"
                ]
                source = next(
                    m["unit"]["sources"][0]
                    for m in payload["report"]["materials"]
                    if m["unit_id"] == unit
                )
                assert [round(z, 3) for z in (x, y, x + w, y + h)] == source[
                    "evidence"
                ]["bbox"]
                print(
                    "query",
                    i + 1,
                    "rows",
                    len(q["sparql_rows"]),
                    "page",
                    source["physical_page"],
                )
                proof.close()
                page.keyboard.press("Escape")
                page.locator(".el-drawer").wait_for(state="hidden")
                row.locator("summary").click()
            page.get_by_text("逐题查询、答案与原文证据").click()

            def tab(name):
                page.get_by_role("tab", name=name, exact=True).click()

            tab("实例图")
            page.locator(".record").first.wait_for()
            assert page.locator(".record").count() == 35
            assert page.locator(".catalog p").count() == 171
            page.screenshot(path=str(DATA / "graph.png"))
            tab("双放行检索")
            page.locator("form input").last.fill("软管")
            page.get_by_text("本地检索", exact=True).last.click()
            page.locator(".entry").first.wait_for()
            print("hits", page.locator(".entry").count())
            page.locator("tr").filter(has_text="炮孔钻机").locator(".peek").click()
            page.get_by_text("逐题查询、答案与原文证据").wait_for(state="hidden")
            tab("验证报告")
            page.locator("tr").filter(has_text="二次衬砌施工质量控制指南").locator(
                ".peek"
            ).click()
            page.get_by_text("逐题查询、答案与原文证据").wait_for()
            assert not errors, errors
            print("switch and return PASS")
            browser.close()
    finally:
        server.should_exit = True
        thread.join()


if __name__ == "__main__":
    run()
