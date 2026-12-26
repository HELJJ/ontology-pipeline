"""Exercise real trial PDFs and archives only, with a fresh, local ledger."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from shutil import copytree
from zipfile import ZipFile

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import samples
from ledger import Ledger
from models import Patch, Transition
from upload import Activate, router
from version_store import VersionStore


@pytest.fixture(scope="module")
def docs():
    data = samples.load()
    if not data:
        pytest.skip("WB_TRIALS with real MinerU outputs required")
    return data


def select(docs, condition):
    for sample in docs.values():
        if condition(sample[0]):
            return sample
    pytest.skip("No matching real evidence in WB_TRIALS")


def setup_store(tmp_path, sample, archive=None):
    summary, pdf, *_ = sample
    key, digest = summary.id, summary.result_sha256
    archive = archive or samples.source_dir(key, digest)
    ledger = Ledger(tmp_path / "versions.sqlite3")
    with ledger.transaction() as db:
        db.execute(
            """INSERT INTO assets(document_id,name,pdf_path,byte_size,pages,origin)
            VALUES(?,?,?,?,?,'trial')""",
            (key, pdf.name, str(pdf), pdf.stat().st_size, summary.pages),
        )
        assert ledger.add_candidate(db, key, digest, archive)
        assert not ledger.add_candidate(db, key, digest, archive)
    return VersionStore(ledger, tmp_path, {})


def first(summary):
    return Activate(
        result_sha256=summary.result_sha256,
        base_result_sha256=None,
        base_version=0,
        actor="pytest",
        reason="核对原件和解析结果",
    )


def purposes(item):
    return item.gate.terms, item.gate.rag, item.gate.cq


def test_failed_quality_can_preview(tmp_path, docs):
    sample = select(docs, lambda s: s.quality == "FAILED")
    s = sample[0]
    versions = setup_store(tmp_path, sample)
    app = FastAPI()
    app.include_router(router)
    path = f"/api/v1/assets/{s.id}"
    base = path + "/versions/" + s.result_sha256
    with TestClient(app) as client:
        assert client.get(base + "/preview").status_code == 501
        app.state.versions = versions
        preview = client.get(base + "/preview").json()
        assert len(preview["pages"]) == s.pages
        for n, page in enumerate(preview["pages"]):
            expected = [b for b in sample[2][n].blocks if b.source == "mineru"]
            assert [b["original"] for b in page] == [
                b.model_dump(mode="json") for b in expected
            ]
        assert client.get(base + "/pages/0/images/-1").status_code == 404
        response = client.post(path + "/active", json=first(s).model_dump())
        assert response.status_code == 200
        item = response.json()
        assert item["active"] and item["quality"] == "FAILED"
        assert not any(p["released"] for p in item["gate"].values())
        assert client.get(path + "/versions").json() == [item]
        assert (
            client.post(path + "/active", json=first(s).model_dump()).status_code == 409
        )


def test_image_bound_to_digest_and_position(tmp_path, docs):
    for sample in docs.values():
        s = sample[0]
        root = samples.source_dir(s.id, s.result_sha256)
        with ZipFile(root / "result.zip") as archive:
            raw = samples.read(root / "raw/structured_content.json")
            for n, page in enumerate(raw["pages"], 1):
                for i, block in enumerate(page.get("blocks", [])):
                    name = block.get("image_source")
                    if name and name.endswith(".webp"):
                        store = setup_store(tmp_path, sample)
                        args = s.id, s.result_sha256
                        assert store.preview(*args).pages[n - 1][i].image
                        assert store.image(*args, n, i) == archive.read(name)
                        return
    pytest.skip("No real WebP in WB_TRIALS")


def test_single_activation_and_restore(tmp_path, docs):
    sample = select(docs, lambda s: any(p.released for p in purposes(s)))
    s = sample[0]
    store = setup_store(tmp_path, sample)
    (before,) = store.candidates(s.id)
    assert not before.active and not any(p.released for p in purposes(before))

    def run(_):
        try:
            return store.activate(s.id, first(s)).active
        except HTTPException as exc:
            assert exc.status_code == 409
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(run, range(2))) == 1
    with store.ledger.transaction() as db:
        assert db.execute(
            "SELECT document_id, actor, reason, base_version FROM activations"
        ).fetchall() == [(s.id, "pytest", first(s).reason, 0)]
    restored = VersionStore(Ledger(store.ledger.path), tmp_path, {})
    restored.restore()
    assert restored.reviews[s.id][0] == s
    (item,) = restored.candidates(s.id)
    assert item.active and item.gate == s.gate


def test_review_head_and_conflicts_preserve_overlay(tmp_path, docs):
    sample = select(docs, lambda s: any(p.released for p in purposes(s)))
    s = sample[0]
    store = setup_store(tmp_path, sample)
    store.activate(s.id, first(s))
    args = {"result_sha256": s.result_sha256, "actor": "pytest", "reason": "复核"}
    for version, review in enumerate(("in_review", "approved")):
        store.ledger.submit(
            sample, Transition(**args, base_version=version, review=review)
        )
    (approved,) = store.candidates(s.id)
    assert approved.review == "approved" and approved.gate == s.gate
    block = next(b for p in sample[2] for b in p.blocks if b.source == "mineru")
    edit = {"block_id": block.id, "field": "excluded", "value": True}
    store.ledger.submit(sample, Patch(**args, base_version=2, edits=[edit]))
    (current,) = store.candidates(s.id)
    assert current.version == 3 and current.gate_version == 2
    assert not any(p.released for p in purposes(current))
    for digest, version in ((None, 3), (s.result_sha256, 2)):
        with pytest.raises(HTTPException) as error:
            store.activate(
                s.id, Activate(**args, base_result_sha256=digest, base_version=version)
            )
        assert error.value.status_code == 409 and "修订" in error.value.detail
    assert len(store.ledger.audit(sample)) == 3
    store.restore()
    view = store.preview(s.id, s.result_sha256)
    entry = next(b for p in view.pages for b in p if b.original.id == block.id)
    assert view.version == 3 and entry.revised.excluded and not entry.original.excluded


def test_only_m3(tmp_path, docs, monkeypatch):
    for root, key, _ in samples.sources():
        if key not in docs or (root / "v2/m7" / key / "quality_report.json").exists():
            continue
        archive = root / "m3" / key
        s = docs[key][0]
        if sha256((archive / "result.zip").read_bytes()).hexdigest() != s.result_sha256:
            continue
        monkeypatch.delenv("WB_TRIALS")
        store = setup_store(tmp_path, docs[key], archive)
        item = store.activate(key, first(s))
        assert item.active and item.result.readable and item.quality is None
        assert item.gate is item.review is item.gate_version is None
        store.restore()
        assert not store.reviews
        assert len(store.preview(key, s.result_sha256).pages) == s.pages
        return
    pytest.skip("Requires standalone M3 result with no M7 report")


def test_cross_document_digest_rejected(tmp_path, docs):
    if len(docs) < 2:
        pytest.skip("Requires two real documents")
    sample, other, *_ = docs.values()
    store = setup_store(tmp_path, sample)
    with pytest.raises(HTTPException) as error:
        store.preview(sample[0].id, other[0].result_sha256)
    assert error.value.status_code == 404


def test_switch_and_return_to_previous_review(tmp_path, docs):
    for root, key, _ in samples.sources():
        if key not in docs:
            continue
        sample = docs[key]
        s = sample[0]
        archive = root / "m3" / key
        digest = sha256((archive / "result.zip").read_bytes()).hexdigest()
        if digest == s.result_sha256:
            continue
        store = setup_store(tmp_path, sample)
        store.activate(key, first(s))
        review = Transition(
            result_sha256=s.result_sha256,
            base_version=0,
            actor="pytest",
            reason="复核",
            review="in_review",
        )
        store.ledger.submit(sample, review)
        with store.ledger.transaction() as db:
            assert store.ledger.add_candidate(db, key, digest, archive)
        target = Activate(
            result_sha256=digest,
            base_result_sha256=s.result_sha256,
            base_version=1,
            actor="pytest",
            reason="核对新解析",
        )
        assert store.activate(key, target).active
        old = next(v for v in store.candidates(key) if not v.active)
        assert old.review == "in_review" and not any(p.released for p in purposes(old))
        assert store.preview(key, s.result_sha256).version == 1
        with pytest.raises(HTTPException) as error:
            store.ledger.submit(
                sample,
                review.model_copy(update={"base_version": 1, "review": "approved"}),
            )
        assert error.value.status_code == 409
        restored = store.activate(
            key, first(s).model_copy(update={"base_result_sha256": digest})
        )
        assert restored.version == 1 and restored.review == "in_review"
        assert len(store.ledger.audit(sample)) == 1
        return
    pytest.skip("Requires two distinct real results of one PDF")


def test_missing_archive_blocks_release_and_restore(tmp_path, docs):
    sample = select(docs, lambda s: any(p.released for p in purposes(s)))
    s = sample[0]
    root = samples.source_dir(s.id, s.result_sha256)
    archive = tmp_path / s.id
    for filename in ("record.json", "result.zip", "raw"):
        source = root / filename
        if source.is_dir():
            copytree(source, archive / filename)
        else:
            archive.mkdir(exist_ok=True)
            (archive / filename).write_bytes(source.read_bytes())
    store = setup_store(tmp_path, sample, archive)
    store.activate(s.id, first(s))
    assert s.id in store.reviews
    (archive / "result.zip").rename(archive / "unavailable.zip")
    (item,) = store.candidates(s.id)
    assert item.active and not item.result.readable
    assert not any(p.released for p in purposes(item))
    store.restore()
    assert s.id not in store.reviews
    with pytest.raises(HTTPException) as error:
        store.preview(s.id, s.result_sha256)
    assert error.value.status_code == 409
