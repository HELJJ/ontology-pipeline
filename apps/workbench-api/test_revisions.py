import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from ledger import Ledger
from main import app, docs
from models import Command
from samples import source_dir
from test_contract import real

pytestmark = real


@pytest.fixture
def sample():
    return next(iter(docs.values()))


@pytest.fixture
def api(tmp_path, monkeypatch, sample):
    monkeypatch.setenv("WB_DB", str(tmp_path / "test.sqlite3"))
    with TestClient(
        app, base_url="http://testserver/api/v1/documents/" + sample[0].id + "/"
    ) as client:
        yield client


def command(version, summary=None, **fields):
    fields["result_sha256"] = (summary or next(iter(docs.values()))[0]).result_sha256
    return dict(base_version=version, actor="pytest", reason="复核", **fields)


def edit(block, field, value):
    return {"block_id": block.id, "field": field, "value": value}


def run(api, version, status="succeeded"):
    result = api.post("recompute", json=command(version))
    assert result.status_code == 202
    job = result.json()
    assert job["status"] == "queued"
    final = api.get("jobs/" + job["id"]).json()
    assert final["version"] == version and final["status"] == status, final
    assert bool(final["error"]) == (status == "failed")
    return job["id"]


def snapshot(sample):
    key = sample[0].id
    src = source_dir(key)
    trial = src.parents[1]
    paths = [
        sample[1],
        src,
        *(
            base / stage / key
            for base in (trial, trial / "v2")
            for stage in ("m5", "m6", "m7")
        ),
    ]
    return {
        f: sha256(f.read_bytes()).digest()
        for path in paths
        for f in ([path] if path.is_file() else path.rglob("*"))
        if f.is_file()
    }


def test_rebuild_and_rollback(api, sample, tmp_path, monkeypatch):
    untouched = snapshot(sample)
    summary, _, pages, _ = sample
    block = pages[0].blocks[7]
    path = "/api/v1/documents/" + summary.id

    def detail():
        return api.get("http://testserver" + path).json()

    def patch(version, edits):
        response = api.post("patches", json=command(version, edits=edits))
        assert response.status_code == 200
        return response.json()

    changes = [edit(block, "excluded", True)]
    assert patch(0, changes) == {"version": 1, "gate_version": 0, "review": "in_review"}
    assert not any(p["released"] for p in detail()["gate"].values())
    with monkeypatch.context() as env:
        env.delenv("WB_TRIALS", raising=False)
        assert api.get("preview").status_code == 200
        jid = run(api, 1)
    assert detail()["gate_version"] == 1
    released = detail()["gate"]["rag"]["released"]
    assert set(released) < set(summary.gate.rag.released)
    assert api.get("pages/1").json()["blocks"][7]["excluded"]
    with closing(sqlite3.connect(app.state.ledger.path)) as db:
        output = json.loads(
            db.execute("SELECT artifacts FROM jobs WHERE id=?", (jid,)).fetchone()[0]
        )
        unit = next(
            u
            for u in output["units"]["units"]
            if any(s["block"] == block.id for s in u["sources"])
        )
        assert unit["status"] == "excluded" and unit["id"] not in released
    old_issues = api.get("issues").json()
    patch(
        1,
        [
            edit(block, "excluded", False),
            edit(block, "content", block.content + " 123"),
        ],
    )
    with monkeypatch.context() as env:
        env.setattr(Ledger, "archive", lambda self, sample: tmp_path / "missing")
        run(api, 2, "failed")
    assert detail()["gate_version"] == 1 and api.get("issues").json() == old_issues
    run(api, 2)
    assert detail()["gate"]["rag"]["decision"] == "block"
    api.post("review", json=command(2, review="approved")).raise_for_status()
    assert detail()["gate_version"] == 3 and not detail()["gate"]["rag"]["released"]
    events = api.get("audit").json()
    assert events[0]["command"] == command(0, edits=changes)
    assert events[1]["job_id"] == jid
    assert events[2]["before"] == [
        edit(block, "excluded", True),
        edit(block, "content", block.content),
    ]
    assert patch(3, events[2]["before"])["review"] == "in_review"
    patch(4, events[0]["before"])
    run(api, 5)
    assert detail()["gate"] == summary.gate.model_dump()
    assert snapshot(sample) == untouched
    assert app.state.ledger.state(list(docs.values())[1]).summary.version == 0


def test_transitions_and_conflicts(api, sample):
    assert api.post("review", json=command(0, review="approved")).status_code == 422
    for n, state in enumerate(
        ("in_review", "changes_requested", "in_review", "approved", "in_review")
    ):
        assert api.post("review", json=command(n, review=state)).json() == {
            "version": n + 1,
            "gate_version": n + 1,
            "review": state,
        }
    b = sample[2][0].blocks[0]
    edits = [edit(b, "level", 2), edit(b, "type", "text")]
    for route, fields in (
        ("patches", {"edits": edits}),
        ("review", {"review": "approved"}),
        ("recompute", {}),
    ):
        response = api.post(route, json=command(4, **fields))
        assert response.status_code == 409 and response.json() == {
            "code": "version_conflict",
            "current_version": 5,
        }
    for invalid in (
        edits[0],
        edit(b, "bbox", None),
        edit(sample[2][0].blocks[-1], "content", ""),
        dict(edits[0], block_id="/pages/999/blocks/0"),
    ):
        assert (
            api.post("patches", json=command(5, edits=edits + [invalid])).status_code
            == 422
        )

    def save(_):
        return api.post("patches", json=command(5, edits=edits)).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(save, range(2))) == [200, 409]
    assert len(api.get("audit").json()) == 6
    assert api.post("review", json=command(6, review="approved")).status_code == 422
    stale = api.get("http://testserver/api/v1/documents/" + sample[0].id).json()
    assert stale["gate_version"] == 5 and stale["review"] == "in_review"
    assert not any(p["released"] for p in stale["gate"].values())


def test_restart_and_stale_job(api, sample):
    ledger = app.state.ledger
    job = ledger.submit(sample, Command(**command(0)))
    api.post("review", json=command(0, review="in_review")).raise_for_status()
    ledger.run(sample, job.id)
    assert api.get("jobs/" + job.id).json()["status"] == "superseded"
    interrupted = ledger.submit(sample, Command(**command(1)))

    reopened = Ledger(ledger.path)
    reopened.recover()
    assert reopened.job(sample, interrupted.id).status == "failed"
    assert reopened.state(sample).summary.version == 1
    assert len(reopened.audit(sample)) == 3
    run(api, 1)


def test_review_does_not_override_purpose_decisions(api):
    summary = list(docs.values())[3][0]
    url = "http://testserver/api/v1/documents/" + summary.id
    for n, review in enumerate(("in_review", "approved")):
        api.post(
            url + "/review", json=command(n, summary, review=review)
        ).raise_for_status()
    approved = api.get(url).json()
    assert approved["review"] == "approved"
    assert approved["gate"] == summary.gate.model_dump()
    assert approved["gate"]["terms"]["released"]
    for purpose in ("rag", "cq"):
        assert approved["gate"][purpose]["decision"] == "review"
        assert not approved["gate"][purpose]["released"]


def test_preview_separates_original_and_revisions(api, sample):
    block = sample[2][0].blocks[4]
    edits = [edit(block, "content", "修订"), edit(block, "excluded", True)]
    api.post("patches", json=command(0, edits=edits)).raise_for_status()
    data = api.get("preview").json()
    entry = data["pages"][0][4]
    assert data["version"] == 1
    assert entry["original"]["content"] == block.content
    assert not entry["original"]["excluded"]
    assert entry["revised"]["content"] == "修订"
    assert entry["revised"]["excluded"]
