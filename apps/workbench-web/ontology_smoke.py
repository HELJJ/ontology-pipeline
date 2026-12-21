"""Opt-in browser check against a closed QA copy and one genuine pending trial."""

import os
import socket
import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import uvicorn
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parent
ROOT = WEB.parents[1]
OUT = ROOT / "data/o8/browser"


def check(home):
    ledger = home / "demo.sqlite"
    source = Path(os.environ["O1_QA_LEDGER"])
    assert not Path(str(source) + "-wal").exists()
    copyfile(source, ledger)
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("select status from parse_tasks").fetchall() == [
            ("succeeded",)
        ]
        assert db.execute("select status from preparations").fetchall() == [("ready",)]
    os.environ.update(
        WB_DB=str(ledger), WB_HOME=str(home), WB_TRIALS=os.environ["RAG_TRIAL_ROOT"]
    )
    os.environ.pop("WB_BENCH", None)
    sys.path[:0] = [str(ROOT), str(WEB.parent / "workbench-api")]
    import samples

    items = [s for s in samples.sources() if s[1].startswith("c4d032c8")]
    assert len(items) == 1
    samples.sources = lambda: items
    from main import app

    from src.ontology.integration import workbench_factory

    app.state.ontology_factory = workbench_factory(revision="offline-smoke")

    if os.getenv("O3_QA_ROOT"):
        from src.ontology.builds import Builds

        archive = Path(os.environ["O3_QA_ROOT"])
        assert not (archive / "builds.sqlite-wal").exists()
        db_path = home / "ontology/builds.sqlite"
        db_path.parent.mkdir()
        copyfile(archive / "builds.sqlite", db_path)
        past = Builds(db_path, ledger)
        (state,) = past.list_status()
        assert state.status == "succeeded" and past.results(state.build_id)
        draft = db_path.parent / "drafts" / state.build_id
        draft.mkdir(parents=True)
        copyfile(archive / state.build_id / "cq.json", draft / "cq.json")
    dist = WEB / "dist"

    @app.get("/review/{key}")
    @app.get("/review")
    @app.get("/ontology")
    @app.get("/rag")
    def shell():
        return FileResponse(dist / "index.html")

    app.mount("/", StaticFiles(directory=dist))
    OUT.mkdir(parents=True, exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        assert sock.getsockname()[1] != 8546
        url = "http://127.0.0.1:" + str(sock.getsockname()[1])
        service = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(
            target=service.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while (
                not service.started
                and thread.is_alive()
                and time.monotonic() < deadline
            ):
                time.sleep(0.1)
            assert service.started
            browser_check(url)
        finally:
            service.should_exit = True
            thread.join(10)


def browser_check(url):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.environ["O8_CHROME"],
            headless=True,
            args=["--disable-background-networking"],
        )
        page = browser.new_page(viewport={"width": 1480, "height": 990})
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", errors.append)
        page.context.route(
            "**/*",
            lambda r: (
                r.continue_() if r.request.url.startswith(url + "/") else r.abort()
            ),
        )
        page.goto(url + "/ontology")
        (OUT / "docs.json").write_bytes(
            page.request.get(url + "/api/v1/documents").body()
        )
        page.get_by_text("缺少术语放行", exact=False).wait_for()
        assert page.get_by_role("button", name="发起构建").is_disabled()
        assert page.get_by_role("checkbox").first.is_disabled()
        if os.getenv("O3_QA_ROOT"):
            page.get_by_text("原文锚点", exact=False).wait_for()
            page.get_by_text(
                "图谱可回答性未验证，已阻断导出 · 实际查询 0 条"
            ).wait_for()
            assert not page.get_by_text("验证通过", exact=False).count()
            page.wait_for_timeout(400)
            page.screenshot(path=OUT / "cq.png", full_page=True)
            page.get_by_role("button", name="来源 1").click()
            page.locator(".source a").first.wait_for()
            assert page.locator(".source a").count() == 2
            page.keyboard.press("Escape")
            page.locator(".source a").first.wait_for(state="hidden")
        page.screenshot(path=OUT / "gates.png", full_page=True)
        page.get_by_text("去审核", exact=True).click()
        page.wait_for_url("**/review/c4d032c8*")
        page.get_by_text("人工审核 · 待审核", exact=False).wait_for()
        page.get_by_role("button", name="修订与审核").click()
        page.get_by_text("以上为机器质检结果", exact=False).wait_for()
        assert page.get_by_role("button", name="开始审核").is_disabled()
        page.screenshot(path=OUT / "pending-review.png")
        page.go_back()
        page.locator(".action .el-select").click()
        page.get_by_role("option", name="能力问题（独立）").click()
        page.get_by_role("button", name="发起构建").click()
        page.get_by_text("等待配置").wait_for()
        base = url + "/api/v1/ontology/builds"
        listing = page.request.get(base).json()
        assert listing["external"] is False
        assert set(listing["handlers"]) == {"terms", "validation", "export"}
        for build in listing["builds"]:
            assert not build["calls"]
            endpoint = base + "/" + build["build_id"]
            for name in ("ontology.owl", "ontology.ttl", "ontology.jsonld"):
                assert page.request.get(endpoint + "/files/" + name).status == 409
            if build["status"] == "succeeded":
                report = page.request.get(endpoint + "/report").json()
                assert report["reports"]["validation"] == "unverified"
                assert report["reports"]["queries_executed"] == 0
                (audit,) = report["reports"]["diagnostic"].values()
                assert audit["status"] == "unverified" and audit["source_count"] == 2
        page.get_by_placeholder("输入关键词", exact=False).fill("爆破作业")
        page.get_by_role("button", name="本地检索").click()
        page.locator(".entry").first.wait_for()
        assert page.locator(".entry").count() == 5
        page.wait_for_timeout(400)
        page.screenshot(path=OUT / "search.png", full_page=True)
        page.locator(".entry").first.click()
        page.locator(".source a").first.wait_for()
        page.wait_for_timeout(450)
        page.screenshot(path=OUT / "sources.png")
        with page.expect_popup() as event:
            page.locator(".source a").first.click()
        dest = event.value
        dest.locator(".sheet .chosen").first.wait_for(timeout=12000)
        dest.wait_for_timeout(500)
        dest.screenshot(path=OUT / "pdf.png")
        assert "version=2" in dest.url
        assert not errors
        print(url, "PDF highlighted", dest.url.split("?page=")[-1][:30], OUT)
        browser.close()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        check(Path(folder))
