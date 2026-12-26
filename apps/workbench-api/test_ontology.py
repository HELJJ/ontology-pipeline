"""O8 regression. Closed QA copy only, no review transitions or remote requests."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from shutil import copyfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from main import ontology_router as router

from src.ontology.contracts import Revision
from src.ontology.integration import Workbench

BASE = "/api/v1/ontology/builds"
QA = Revision(
    document_sha256="7b181bb83664b2ca2617b1965267092e725b087881022718d5fa90f881370ec9",
    result_sha256="09b08fc64d975819bef02909a12d6833620cb0a876276433fad33d19243c654c",
    version=2,
)
BODY = {"target": "cq", "documents": [QA.model_dump()]}


@pytest.fixture
def ledger_path(tmp_path):
    source = os.getenv("O1_QA_LEDGER")
    if not source:
        pytest.skip("requires closed QA ledger")
    path = tmp_path / "demo.sqlite"
    copyfile(source, path)
    return path


@pytest.fixture
def local(tmp_path, ledger_path):
    app = FastAPI()
    app.include_router(router)
    service = Workbench(tmp_path / "ontology", ledger_path)
    app.state.ontology = service
    try:
        with TestClient(app) as client:
            yield client, service
    finally:
        service.close()


def settle(service):
    service.pool.submit(lambda: None).result(timeout=15)


def test_approved(local):
    client, service = local
    assert client.get(BASE).json()["external"] is False
    for field in ["permit", "config_digest", "model", "accept"]:
        assert client.post(BASE, json={**BODY, field: True}).status_code == 422
    for stage in ["terms", "tbox", "abox", "validation", "export"]:
        assert client.post(BASE, json={**BODY, "target": stage}).status_code == 409
    assert (
        client.post(
            BASE, json={"target": "cq", "documents": [dict(QA.model_dump(), version=1)]}
        ).status_code
        == 409
    )
    assert not service.jobs.list_status()
    response = client.post(BASE, json=BODY)
    assert response.status_code == 202
    key = response.json()["build_id"]
    url = BASE + "/" + key
    settle(service)
    assert client.post(BASE, json=BODY).json()["build_id"] == key
    (state,) = client.get(BASE).json()["builds"]
    assert state["status"] == "waiting" and state["calls"] == []
    assert client.post(url + "/resume", json={"attempt": 0}).status_code == 409
    assert client.post(url + "/resume", json={"attempt": 1}).status_code == 202
    settle(service)
    assert service.jobs.status(key).attempt == 2
    report = client.get(url + "/report").json()
    assert not report["outputs"] and len(report["materials"]) == 7
    assert client.get(url + "/files/ontology.ttl").status_code == 409
    assert client.get(url + "/files/cq.json").status_code == 404
    if service.modules["terms"]:
        result = client.post(url + "/search", json={"query": "爆破作业"}).json()
        assert result["chunks"] == 5 and result["hits"]
        assert all(
            ref["release"]["version"] == 2
            for h in result["hits"]
            for ref in h["evidence"]
        )
    # Simulate loss of active result only in the disposable copy.
    with closing(sqlite3.connect(service.jobs.ledger)) as db, db:
        db.execute("DELETE FROM active_results")
    assert client.get(url + "/report").status_code == 409
    if service.modules["terms"]:
        assert (
            client.post(url + "/search", json={"query": "爆破作业"}).status_code == 409
        )
    assert client.post(url + "/resume", json={"attempt": 2}).status_code == 409


def test_pending(local, monkeypatch):
    if not (root := os.getenv("RAG_TRIAL_ROOT")):
        pytest.skip("requires trial_ad209/recheck")
    import ledger

    monkeypatch.setenv("WB_TRIALS", root)
    sources = [s for s in ledger.sources() if s[1].startswith("c4d032c8")]
    assert len(sources) == 1
    monkeypatch.setattr(ledger, "sources", lambda: sources)
    client, service = local
    ledger.Ledger(service.jobs.ledger).register({})
    doc = sources[0][1]
    with closing(sqlite3.connect(service.jobs.ledger)) as db:
        (digest,) = db.execute(
            "SELECT result_sha256 FROM candidates WHERE document_id=?", (doc,)
        ).fetchone()
    for stage in ("terms", "cq", "export"):
        res = client.post(
            BASE,
            json={
                "target": stage,
                "documents": [
                    {"document_sha256": doc, "result_sha256": digest, "version": 0}
                ],
            },
        )
        assert res.status_code == 409 and "审核" in res.json()["detail"]
    assert not service.jobs.list_status()


def test_interrupted(tmp_path, ledger_path):
    def crash(ctx, progress):
        progress(31)
        raise KeyboardInterrupt

    root = tmp_path / "worker"
    worker = Workbench(root, ledger_path, plugins=lambda service: {"cq": crash})
    try:
        state = worker.submit([QA], "cq")
        settle(worker)
        assert worker.jobs.status(state.build_id).percent == 31
        with pytest.raises(sqlite3.OperationalError):
            Workbench(root, ledger_path)
    finally:
        worker.close()
    worker = Workbench(root, ledger_path)
    try:
        stopped = worker.jobs.status(state.build_id)
        assert stopped.error == "interrupted"
        worker.resume(stopped.build_id, stopped.attempt)
        settle(worker)
        assert worker.jobs.status(state.build_id).status == "waiting"
    finally:
        worker.close()


def test_denied_prompt(tmp_path, ledger_path, monkeypatch):
    cq = pytest.importorskip("src.ontology.cq")
    pytest.importorskip("src.ontology.terms.rag")
    from src.common.llm_client import MODELS, LLMClient
    from src.ontology.contracts import STAGES, Request
    from src.ontology.integration import Policy, workbench_factory
    from src.ontology.release import fingerprint, read_release

    req = Request(
        schema_version="1.0",
        target="cq",
        documents=(QA,),
        config_digest=fingerprint({}),
    )
    unit = next(
        m for m in read_release(ledger_path, req) if m.unit_id.startswith("24a20388")
    )
    scope = cq.Scope(
        topic="爆破作业", cleared=(cq.Excerpt(citation=unit.citation, text="爆破作业"),)
    )
    checked = []

    def deny(context, prompt):
        for model in MODELS:
            with pytest.raises(PermissionError, match="no permission"):
                service.record(context.build_id, model)
        checked.append(context.stage)
        return False

    monkeypatch.setattr(
        LLMClient, "from_env", lambda **kw: pytest.fail("credentials requested")
    )
    with pytest.raises(TypeError, match="Scope"):
        Policy("denied", scope.model_dump(), deny, 2)
    with pytest.raises(ValueError, match="budget"):
        Policy("denied", scope, deny, True)
    factory = workbench_factory(
        revision="offline", policy=Policy("denied", scope, deny, 2)
    )
    service = factory(tmp_path / "deny", ledger_path)
    try:
        assert tuple(service.handlers) == STAGES
        assert service.accept is None
        key = service.submit([QA], "cq").build_id
        settle(service)
        assert checked == ["cq"]
        assert service.jobs.status(key).error == "PermissionError"
        for model in MODELS:
            with pytest.raises(PermissionError, match="no permission"):
                service.record(key, model)
        assert service.calls(key) == []
    finally:
        service.close()


def test_offline_cq_report(tmp_path, ledger_path):
    """Use the real, closed O3 QA build and its matching direct-mode draft."""
    if not (source := os.getenv("O3_QA_ROOT")):
        pytest.skip("requires closed O3 QA v1")
    pytest.importorskip("src.ontology.cq")
    from src.ontology.builds import OUTPUT, Builds
    from src.ontology.integration import acceptance_digest, workbench_factory
    from src.ontology.integration.plans import Decision, check_decisions, worksheet
    from src.ontology.validation import _answer

    source = Path(source)
    root = tmp_path / "historical"
    root.mkdir()
    path = root / "builds.sqlite"
    copyfile(source / "builds.sqlite", path)
    original = Builds(path, ledger_path)
    (state,) = original.list_status()
    key = state.build_id
    saved = OUTPUT.validate_json((source / key / "questions.json").read_bytes())
    assert state.status == "succeeded" and original.results(key) == (saved,)
    sheet = worksheet(original, key)
    assert sheet["graph_digest"] is None
    assert [row["cq_id"] for row in sheet["questions"]] == [q.id for q in saved.items]
    assert all(not row["candidates"] for row in sheet["questions"])
    unresolved = tuple(
        Decision(cq_id=q.id, query=None, reason="no_graph") for q in saved.items
    )
    assert not check_decisions(sheet, unresolved)
    for missing_or_duplicate in ((), unresolved + unresolved):
        with pytest.raises(PermissionError, match="incomplete CQ decisions"):
            check_decisions(sheet, missing_or_duplicate)
    folder = root / "drafts" / key
    folder.mkdir(parents=True)
    copyfile(source / key / "cq.json", folder / "cq.json")

    def unavailable(key):
        pytest.fail("incomplete build must not request business acceptance")

    service = workbench_factory(revision="offline", accepted_digest=unavailable)(
        root, ledger_path
    )
    try:
        with pytest.raises(PermissionError, match="incomplete"):
            acceptance_digest(key, original.results(key))
        with pytest.raises(PermissionError, match="incomplete"):
            service.verified(key)
        report = service.report(key)
        assert report["reports"]["validation"] == "unverified"
        assert report["reports"]["queries_executed"] == 0
        assert _answer(saved.items[0], None, None, None) == (
            "unverified",
            "no_plan",
            (),
        )
        (question,) = report["outputs"][0]["items"]
        (candidate,) = report["reports"]["cq"][question["id"]]
        assert question["question"] == saved.items[0].question
        assert candidate.anchor == "爆破作业"
        assert len(report["reports"]["draft_calls"]) == 2
        if hasattr(service.modules["validation"], "audit_questions"):
            diagnostic = report["reports"]["diagnostic"][question["id"]]
            assert (
                diagnostic["status"] == "unverified" and diagnostic["source_count"] == 2
            )
        assert service.calls(key) == []
        assert (
            len(
                next(
                    m for m in report["materials"] if m.unit_id.startswith("24a20388")
                ).unit.sources
            )
            == 2
        )
        (folder / "cq.json").write_bytes(b"")
        with pytest.raises(ValueError):
            service.report(key)
    finally:
        service.close()


def test_deepseek_server_only(monkeypatch):
    from unittest.mock import Mock

    import deepseek_build
    import ontology_api
    from main import app
    from pydantic import SecretStr

    origin = "http://127.0.0.1:8546"
    client = TestClient(app, base_url=origin)
    monkeypatch.setattr(app.state, "ontology", object(), raising=False)
    submit = Mock(return_value={"build_id": "offline"})
    monkeypatch.setattr(deepseek_build, "submit", submit)
    monkeypatch.setattr(ontology_api, "credential", lambda: None)
    url = "/api/v1/ontology/deepseek"
    headers = {"Origin": origin, "X-Authorize": "deepseek-v4-pro-once"}
    assert client.post(url, json=BODY).status_code == 403
    assert client.post(url, json=BODY, headers=headers).status_code == 503
    marker = "offline-invalid-input"
    for field in ("api_key", "base_url", "model"):
        response = client.post(url, json={**BODY, field: marker}, headers=headers)
        assert response.status_code == 422 and marker not in response.text
    assert (
        client.post(url + "?url=invalid", json=BODY, headers=headers).status_code == 400
    )
    stale = {**headers, "X-DeepSeek-Key": marker}
    assert client.post(url, json=BODY, headers=stale).status_code == 400
    submit.assert_not_called()
    token = SecretStr(marker)
    monkeypatch.setattr(ontology_api, "credential", lambda: token)
    response = client.post(url, json=BODY, headers=headers)
    assert response.status_code == 202 and marker not in response.text
    submit.assert_called_once()
    assert submit.call_args.args[-1] is token


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_v6_unavailable(tmp_path, monkeypatch):
    import deepseek_config

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert not deepseek_config.configured()
    folder = tmp_path / "OntologyPipeline"
    folder.mkdir()
    (folder / "deepseek-v6-058822c5.dpapi").write_text("00", encoding="ascii")
    assert not deepseek_config.configured()
