"""Offline replay of a real unpaired receipt. Never submit to a remote service."""

import json
import os
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import main
from mineru_engine import _finish
from parse_scheduler import ParseScheduler


def replay(client, missing_pdf=False):
    pdf = Path(os.environ["WB_TEST_PDF"])
    src = Path(os.environ["WB_TEST_ARCHIVE"])
    record = json.loads((src / "record.json").read_bytes())
    batch = client.post(
        "/api/v1/batches",
        files={"files": (pdf.name, pdf.read_bytes(), "application/pdf")},
    ).json()
    assert batch["items"][0]["disposition"] == "created"
    key = batch["items"][0]["document_id"]
    assert key == record["sha256"]
    state = main.app.state
    queue = state.tasks
    assert not queue._threads
    res = client.post(
        "/api/v1/tasks", json={"document_id": key, "batch_id": batch["id"]}
    )
    assert res.status_code == 202, res.text
    task = queue._claim()
    local = state.assets.pdf(key)
    marker = state.engine._reserve(task.attempts[0].request_key)
    state.engine._remember(marker, record, local)
    remote = state.engine.recover(task.attempts[0].request_key)
    assert remote == record["task_id"]
    lease = queue._advance(task, "running", remote_id=remote)
    stage = queue.storage / "replay"
    root = stage / key
    root.mkdir(parents=True)
    shutil.copyfile(src / "result.zip", root / "result.zip")
    result = _finish(root, record, local)
    if missing_pdf:
        local.rename(local.with_suffix(".offline"))
    queue._publish(lease, result, stage)
    assert queue.get(task.id).status == "succeeded"
    return key, result.result_sha256, local


def wait(client, url, status):
    for _ in range(150):
        (row,) = client.get(url).json()
        if row["preparation"]["status"] == status:
            return row
        time.sleep(0.05)
    pytest.fail(str(row["preparation"]))


@pytest.mark.skipif(
    not os.getenv("WB_TEST_ARCHIVE") or not os.getenv("WB_TEST_PDF"),
    reason="requires matched business PDF and real MinerU M3",
)
@pytest.mark.parametrize("fault", ["none", "missing", "restart"])
def test_unpaired_preparation(tmp_path, monkeypatch, fault):
    for name in ("WB_DB", "WB_TRIALS", "WB_BENCH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WB_HOME", str(tmp_path))
    monkeypatch.setattr(main, "docs", {})
    monkeypatch.setattr(ParseScheduler, "concurrency", 0)
    with TestClient(main.app) as client:
        assert client.get("/api/v1/documents").json()["total"] == 0
        if fault == "restart":
            main.app.state.preparation.close()
        k, d, pdf = replay(client, fault == "missing")
        versions = f"/api/v1/assets/{k}/versions"
        preview = f"{versions}/{d}/preview"
        retry = f"{versions}/{d}/prepare"
        doc = f"/api/v1/documents/{k}"
        if fault == "missing":
            failed = wait(client, versions, "failed")
            assert not failed["gate"] and not failed["active"]
            assert client.get(doc).status_code == 404
            assert client.get(preview).status_code == 200
            pdf.with_suffix(".offline").rename(pdf)
            assert client.post(retry).status_code == 202
        if fault == "restart":
            assert client.get(preview).status_code == 200
            assert main.app.state.preparation._claim()
        else:
            wait(client, versions, "ready")
    with TestClient(main.app) as client:
        ready = wait(client, versions, "ready")
        assert ready["active"] and ready["gate_version"] == ready["version"] == 0
        assert client.post(retry).status_code == 409
        assert client.get(doc).json()["name"] == Path(os.environ["WB_TEST_PDF"]).name
        assert client.get(doc + "/preview").json() == client.get(preview).json()
        block = client.get(doc + "/pages/1").json()["blocks"][0]
        args = dict(actor="U7", reason="核对原始证据", result_sha256=d)
        edit = dict(block_id=block["id"], field="excluded", value=True)
        assert (
            client.post(
                doc + "/patches", json=dict(args, base_version=0, edits=[edit])
            ).status_code
            == 200
        )
        stale = client.get(doc).json()
        assert stale["version"] == 1 and stale["gate_version"] == 0
        assert not any(g["released"] for g in stale["gate"].values())
        assert not any(
            g["released"] for g in client.get(versions).json()[0]["gate"].values()
        )
        job = client.post(doc + "/recompute", json=dict(args, base_version=1)).json()
        assert client.get(doc + "/jobs/" + job["id"]).json()["status"] == "succeeded"
        before = client.get(doc).json()
        assert before["gate_version"] == 1
        assert (
            client.post(
                doc + "/review", json=dict(args, base_version=1, review="approved")
            ).status_code
            == 200
        )
    with TestClient(main.app) as client:
        final = client.get(doc).json()
        assert final["result_sha256"] == d and final["review"] == "approved"
        assert final["version"] == final["gate_version"] == 2
        assert final["gate"] == before["gate"]
        assert client.get(doc + "/pages/1").json()["blocks"][0]["excluded"]
        assert len(client.get(doc + "/audit").json()) == 3
        assert client.get("/api/v1/tasks").json()["total"] == 1
        with main.app.state.ledger.transaction() as db:
            assert db.execute("SELECT count(*) FROM activations").fetchone() == (1,)
            assert db.execute("SELECT count(*) FROM attempts").fetchone() == (1,)
