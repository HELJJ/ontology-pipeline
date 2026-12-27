"""O2 acceptance on the four actual archives. No approval or downstream calls."""

import json
import os
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pydantic import ValidationError

from src.ontology.scope.archive import PILOT
from src.ontology.scope.o1_lite_contract import DIMENSIONS, Lite
from src.ontology.scope.review_bridge import apply_human_review, run
from src.ontology.support.ir import JsonlRepository
from src.ontology.support.ir.base import fingerprint
from src.ontology.support.ir.config_store import ORDER

CACHE = Path(
    os.getenv(
        "O2_PILOT",
        Path(__file__).resolve().parents[2]
        / "pearlside/runs/evidence_pipeline/evidence_five",
    )
)
pytestmark = pytest.mark.skipif(not CACHE.exists(), reason="O2_PILOT archive absent")


def lines(path):
    return list(map(json.loads, path.read_bytes().splitlines()))


@pytest.fixture(scope="module")
def trial(tmp_path_factory):
    root = tmp_path_factory.mktemp("o2") / "isolated"
    run(CACHE, root)
    return JsonlRepository(root)


def test_contract_and_admission(trial):
    data = json.loads((trial.root / "o1_lite.trial.json").read_bytes())
    lite = Lite.model_validate_json(json.dumps(data))
    for key in DIMENSIONS:
        with pytest.raises(ValidationError):
            Lite.model_validate_json(
                json.dumps({k: v for k, v in data.items() if k != key})
            )
    scope = trial.current_config("scope")
    assert scope.o1_lite_digest == fingerprint(data)
    assert not scope.documents.holdout
    assert {x.document_sha256[:8] for x in scope.documents.drafting} == {
        "cc4aa4ac",
        "4e083948",
        "1b6a1e6d",
        "63b9166c",
    }
    assert {x.document_sha256 for x in scope.documents.drafting} == {
        x.document_sha256 for x in trial.iter_evidences()
    }
    for x in scope.documents.drafting:
        assert x.currency == "unknown"
        if x.m7_status != "WARNING":
            assert x.release_eligibility == "trial_only" and x.quality_risk_note
    db62 = PILOT[1]["document_id"]
    quality = lite.parse_quality[db62]
    assert quality.m7_status == "FAILED" and quality.empty_pages == [1, 34]
    assert "continued_table" in quality.gate_reasons["rag"]
    assert sum(len(w.terms) for w in lite.terms_and_keywords.values()) == 8
    assert lite.terms_and_keywords[db62].aliases
    assert lite.normative_references[db62].citations
    tables = [t for ts in lite.table_headers.values() for t in ts]
    assert len(tables) == 29 and all(t.no_th_only_td and t.needs_review for t in tables)
    assert sum(t.is_continued and bool(t.parent_id) for t in tables) == 7
    assert any(len(t.headers) == 2 for t in tables)


def test_routes(trial):
    rows = lines(trial.root / "routes.jsonl")
    assert len(rows) == 737 and sum(bool(x["rules"]) for x in rows) == 680
    by_id = {r["unit_id"]: r for r in rows}
    inspection = [r for r in rows if "5.5 质量检测" in r["section_path"]]
    assert inspection and all(r["selection"] == "guaranteed" for r in inspection)
    assert by_id["cc4aa4ac-069"]["rules"] == [ORDER[0]]
    assert by_id["cc4aa4ac-033"]["rules"] == [ORDER[1]]
    assert by_id["cc4aa4ac-057"]["rules"] == [ORDER[2]]
    assert by_id["4e083948-031"]["rules"] == [ORDER[1]]
    assert by_id["4e083948-287"]["rules"] == list(ORDER[1:3])
    for r in rows:
        if r["unit_id"].startswith(("63b9166c", "1b6a1e6d")):
            assert r["fact_status"] == (
                "case_pending_verification"
                if r["unit_id"].startswith("63")
                else "process_source"
            )
            assert r["rules"] in ([], [ORDER[3]])
        assert (not r["rules"]) == (r["selection"] == "excluded")


def test_trace(trial):
    sk = trial.current_config("skeleton")
    assert 8 <= len(sk.top_classes) <= 10
    records = {e.id: e for e in trial.iter_evidences()}
    trace = lines(trial.root / "grounding.jsonl")
    assert {t["target"] for t in trace} == {
        x.id for x in sk.top_classes + sk.backbone_relations
    }
    assert len({t["layer"] for t in trace if "layer" in t}) == 4
    for t in trace:
        e = records[t["evidence_id"]]
        assert e.unit_id == t["unit_id"]
        words = (
            t["anchors"] if "anchors" in t else t["domain_anchors"] + t["range_anchors"]
        )
        assert words and all(w in e.quote for w in words)
    for cls in sk.top_classes:
        assert {
            records[t["evidence_id"]].document_sha256
            for t in trace
            if t["target"] == cls.id
        } == set(cls.corpus_grounding.supporting_doc_shas)


def test_export_and_replay_protection(trial):
    meta = json.loads((trial.root / "index.json").read_bytes())
    xlsx = trial.root / meta["exports"]["xlsx"]
    csv = trial.root / meta["exports"]["csv"]
    book = load_workbook(xlsx, read_only=True)
    assert len(book.sheetnames) == 4 and set(book.sheetnames) == {
        p.stem for p in csv.glob("*.csv")
    }
    book.close()
    for path in (xlsx, csv):
        with pytest.raises(ValueError, match="unresolved decision"):
            apply_human_review(trial.root, path)
    with pytest.raises(FileExistsError):
        run(CACHE, trial.root)
    assert not list(trial.iter_reviews())
    assert all(
        trial.current_config(k).review_status == "draft" for k in meta["configs"]
    )


def test_replay_digests(trial, tmp_path):
    replay = tmp_path / "fresh"
    run(CACHE, replay, when=trial.current_config("scope").created_at)
    for name in (
        "coverage.json",
        "o1_lite.trial.json",
        "configs/current/manifest.json",
        "routes.jsonl",
        "grounding.jsonl",
        "evidence_index.csv",
    ):
        assert (trial.root / name).read_bytes() == (replay / name).read_bytes()
