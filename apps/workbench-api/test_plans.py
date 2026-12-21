"""Offline integration test. Supply copies of demo.sqlite, builds.sqlite and V6 cq.json."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import deepseek_build
import ontology_api
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from src.ontology.integration import Workbench

origin = "http://127.0.0.1:8546"
url = "/api/v1/ontology/plans"
local = {"origin": origin}
paid = {**local, "x-authorize": "deepseek-v4-pro-once"}


@pytest.fixture
def offline(tmp_path, monkeypatch):
    if not os.getenv("O8_PLAN_FIXTURE"):
        pytest.skip("requires closed V6 copies")
    source = Path(os.environ["O8_PLAN_FIXTURE"])
    with closing(
        sqlite3.connect((source / "builds.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as db:
        snapshot = json.loads(
            db.execute("SELECT snapshot FROM builds ORDER BY rowid LIMIT 1").fetchone()[
                0
            ]
        )
    documents = snapshot["state"]["request"]["documents"]
    draft = json.loads((source / "cq.json").read_bytes())

    def generate(self, prompt, schema):
        if schema is deepseek_build.cq.Response:
            excerpts = json.loads(prompt.split("\n")[-1])["excerpts"]
            data = {
                "questions": [
                    dict(q, source=i)
                    for i, text in enumerate(excerpts)
                    for q in draft["response"]["questions"]
                    if q["anchor"] in text and q["category"] == "definition"
                ][:10]
            }
            assert data["questions"]
        else:
            inputs = json.loads(prompt.split("\n")[-1])
            if "questions" in inputs:
                data = {
                    "synonyms": [],
                    "hierarchy": [],
                    "properties": [],
                    "coverage": [
                        {"question": i, "terms": terms or [0], "properties": []}
                        for i, (_, terms) in enumerate(inputs["questions"])
                    ],
                }
            else:
                data = {
                    "units": [
                        {"unit": i, "mentions": [], "facts": []}
                        for i in range(len(inputs["units"]))
                    ]
                }
                # Synthetic mention only exercises the offline compiler, never business output.
                name = inputs["units"][0].strip()[:12]
                data["units"][0]["mentions"].append(
                    {
                        "name": name,
                        "quote": name,
                        "aliases": [],
                        "qualifier": None,
                        "class_index": 0,
                    }
                )
        return schema.model_validate_json(json.dumps(data))

    monkeypatch.setattr(deepseek_build.DeepSeek, "generate", generate)
    monkeypatch.setattr(ontology_api, "credential", lambda: SecretStr("offline"))
    monkeypatch.setattr(ontology_api, "configured", lambda: True)
    app = FastAPI()
    app.include_router(ontology_api.router)

    def restart():
        app.state.ontology = Workbench(tmp_path, source / "demo.sqlite")
        return app.state.ontology

    restart()
    client = TestClient(app, base_url=origin)

    try:
        yield app, client, documents, generate, restart, source
    finally:
        app.state.ontology.close()


def test_modes(offline, monkeypatch):
    app, client, documents, generate, restart, _ = offline
    svc = app.state.ontology

    def submit(mode, target, headers, op=None, code=202):
        response = client.post(
            url,
            headers=headers,
            json={
                "mode": mode,
                "target": target,
                "documents": documents,
                "operation": op or uuid4().hex,
            },
        )
        assert response.status_code == code, response.text
        return response.json().get("build_id")

    def settle(key):
        svc.pool.submit(lambda: None).result(timeout=40)
        b = svc.jobs.status(key)
        print(b.mode, b.status, b.error, b.completed, len(svc.calls(key)))
        assert (
            client.get(
                url.replace("plans", "builds") + "/" + key + "/report"
            ).status_code
            == 200
        )
        return b

    def advance(b, headers, code=202):
        response = client.post(
            url + "/" + b.build_id + "/continue",
            headers=headers,
            json={"attempt": b.attempt},
        )
        assert response.status_code == code, response.text

    submit("full", "validation", local, code=403)
    submit("module", "validation", paid, code=409)
    submit("module", "cq", local, code=403)
    submit("module", "terms", {}, code=403)
    op = uuid4().hex
    terms = submit("module", "terms", local, op)
    assert settle(terms).completed == ("terms",) and not svc.calls(terms)
    assert submit("module", "terms", local, op) == terms
    cq = submit("module", "cq", paid)
    assert settle(cq).completed == ("cq",)
    stages = ("terms", "cq", "tbox", "abox", "validation")
    key = submit("guided", "validation", local)
    b = settle(key)
    assert b.status == "waiting" and not svc.calls(key)
    submit("guided", "validation", local, code=409)
    svc.close()
    svc = restart()
    assert svc.jobs.status(key) == b
    advance(b, local, 403)
    for i in range(1, 5):
        assert b.completed == stages[:i] and b.status == "waiting"
        advance(b, paid if i < 4 else local)
        advance(b, paid, 409)
        b = settle(key)
    assert b.completed == stages and b.status in ("invalid", "succeeded")
    full = submit("full", "validation", paid)
    assert settle(full).completed == stages
    assert len(svc.calls(full)) == 3

    def fail(*args):
        raise RuntimeError("offline")

    monkeypatch.setattr(deepseek_build.DeepSeek, "generate", fail)
    broken = submit("full", "validation", paid)
    b = settle(broken)
    assert b.status == "failed" and b.completed == ("terms",)
    advance(b, local, 403)
    monkeypatch.setattr(deepseek_build.DeepSeek, "generate", generate)
    advance(b, paid)
    assert settle(broken).completed == stages
    assert svc.jobs.status(broken).attempt == 6
    assert (
        client.get(
            url.replace("plans", "builds") + "/" + full + "/files/ontology.ttl"
        ).status_code
        == 409
    )
    # Queue loss at restart must never resurrect consent.
    monkeypatch.setattr(deepseek_build.DeepSeek, "generate", fail)
    interrupted = submit("module", "cq", paid)
    b = settle(interrupted)
    svc.jobs.transition_plan(interrupted, b.attempt)
    svc.close()
    svc = restart()
    b = svc.jobs.status(interrupted)
    assert b.status == "failed" and b.error == "interrupted"
    assert svc.calls(interrupted)[0]["count"] == 1
    with closing(sqlite3.connect(svc.jobs.path)) as db, db:
        db.executemany(
            "INSERT INTO calls(build_id,stage,model) VALUES(?,?,?)",
            [(interrupted, "cq", deepseek_build.MODEL)] * 11,
        )
    advance(b, paid, 409)
    assert svc.calls(interrupted)[0]["count"] == 12


@pytest.mark.skipif(
    not os.getenv("O8_BROWSER"), reason="requires headless browser and built dist"
)
def test_page(offline, monkeypatch):
    from urllib.parse import urlsplit

    from playwright.sync_api import sync_playwright

    app, client, documents, generate, _, source = offline
    dist = Path(__file__).resolve().parents[1] / "workbench-web/dist"
    calls = []

    def intercept(route):
        request = route.request
        path = urlsplit(request.url).path
        if path == "/api/v1/documents":
            return route.fulfill(path=source / "docs.json")
        if path.startswith("/api/v1/ontology/"):
            headers = dict(local)
            if "x-authorize" in request.headers:
                headers["x-authorize"] = request.headers["x-authorize"]
            if request.method == "POST":
                calls.append(path)
                response = client.post(
                    path, json=request.post_data_json, headers=headers
                )
            else:
                response = client.get(path)
            return route.fulfill(status=response.status_code, json=response.json())
        if path == "/ontology":
            return route.fulfill(path=dist / "index.html")
        if path.startswith("/assets/") and ".." not in path:
            return route.fulfill(path=dist / path[1:])
        return route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.environ["O8_BROWSER"], headless=True
        )
        page = browser.new_page(
            viewport={"width": 1440, "height": 1024}, service_workers="block"
        )
        page.route("**/*", intercept)
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def shot(name):
            page.wait_for_timeout(300)
            page.screenshot(path=source / (name + ".png"), full_page=True)

        def click(name):
            page.get_by_role("button", name=name).first.click()

        page.goto(
            "http://127.0.0.1:17999/ontology?doc=" + documents[0]["document_sha256"]
        )
        page.locator("tr.picked").wait_for()
        assert (
            page.locator(".modes [aria-pressed=true]")
            .inner_text()
            .startswith("完整构建")
        )
        shot("full")
        click("授权并启动")
        page.locator("dialog[open]").wait_for()
        shot("consent")
        click("取消")
        assert not calls
        click("分阶段构建")
        click("启动第一阶段")
        page.get_by_text("已保存术语提取", exact=False).wait_for()
        shot("guided")
        page.reload()
        page.get_by_text("已保存术语提取", exact=False).wait_for()
        assert len(calls) == 1
        click("确认继续")
        click("同意外发并构建")
        page.get_by_text("已保存CQ 提炼", exact=False).wait_for()
        shot("resumed")
        click("指定模块构建")
        page.locator(".el-radio-group").get_by_text("CQ 提炼").click()
        shot("module")
        click("授权并启动")
        click("同意外发并构建")
        page.locator(".history .el-tag").get_by_text("已完成").wait_for()
        assert len(calls) == 3 and not errors, errors
        assert app.state.ontology.jobs.list_status()[0].completed == ("cq",)

        def fail(*args):
            raise RuntimeError("offline")

        monkeypatch.setattr(deepseek_build.DeepSeek, "generate", fail)
        click("完整构建")
        click("授权并启动")
        click("同意外发并构建")
        page.locator(".history .el-tag").get_by_text("执行失败").wait_for()
        shot("failed")
        monkeypatch.setattr(deepseek_build.DeepSeek, "generate", generate)
        click("重试")
        click("同意外发并构建")
        page.locator(".history .el-tag").get_by_text("未验证").wait_for()
        shot("validation")
        assert len(calls) == 5 and not errors, errors
        browser.close()
