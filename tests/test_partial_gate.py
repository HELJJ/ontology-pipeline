import pytest

from src.step1_ingest.processing.partial_gate import (
    assess,
    identity,
    independent,
    order_risk,
)
from src.step1_ingest.processing.quality_gate import fingerprint

TITLE = "隧道施工技术规范"
CODE = "DB32/T 1234—2024"


def unit(n, text, role="metadata", p=1, kind="text"):
    return {
        "id": str(n),
        "role": role,
        "text": text,
        "section_path": ["heading"],
        "status": "ready",
        "review_reasons": [],
        "section": "heading",
        "sources": [
            {
                "block": f"/pages/{p - 1}/blocks/{n}",
                "physical_page": p,
                "type": kind,
                "evidence": {"bbox": [0, n * 0.08, 1, n * 0.08 + 0.04]},
            }
        ],
    }


def fixture():
    return [
        unit(0, CODE),
        unit(1, TITLE),
        unit(2, CODE, p=2, kind="header"),
        unit(3, TITLE, "heading", 2),
        unit(4, "1.1 施工准备。", "clause", 2),
        unit(5, "1.2 施工记录。", "clause", 2),
    ]


def verdict(us, groups, holds=()):
    a = {"units": us, "document_sha256": "x"}
    g = {
        "groups": groups,
        "semantic_digest": fingerprint(a),
        "purposes": {"rag": {"scope": ["4", "5"], "decision": "review"}},
    }
    return assess(
        TITLE + ".pdf",
        a,
        {"gate": g, "document_sha256": "x", "pages": 2, "source_verified": True},
        [CODE + TITLE, CODE + TITLE + "1.1 施工准备。1.2 施工记录。"],
        holds,
    )[2]


@pytest.mark.parametrize(
    "pos,bad",
    [
        (0, CODE.replace("—", "")),
        (0, "\x1a"),
        (1, "损坏题名"),
        (2, CODE.replace("1234", "1235")),
        (3, "另一标题"),
    ],
)
def test_identity(pos, bad):
    us = fixture()
    assert not identity(TITLE + ".pdf", us)[0]
    us[pos]["text"] = bad
    assert identity(TITLE + ".pdf", us)[0]


def test_filename_and_order():
    us = fixture()
    assert identity("DB32T1235-2024" + TITLE + ".pdf", us)[0]
    assert not order_risk(us)
    assert order_risk(us[:-2] + us[-2:][::-1])


def test_isolation():
    us = fixture()
    assert verdict(us, []) == {"4": [], "5": []}
    assert all(verdict(us, [], {"专项真实缺陷"}).values())
    g = {
        "id": 0,
        "risk": "medium",
        "family": "decimal_spacing",
        "locations": [{"page_idx": 1, "block_idx": 4}],
        "unit_ids": ["4"],
    }
    assert not verdict(us, [g])["5"]
    for f in [
        "boundary",
        "continued_table",
        "unverified_continued_table",
        "unresolved_boundary",
        "unknown",
    ]:
        assert all(verdict(us, [dict(g, family=f)]).values())
    assert all(verdict(us, [dict(g, locations=[])]).values())
    assert all(verdict(us, [dict(g, risk="high")]).values())
    us[5]["section_path"] = [us[4]["sources"][0]["block"]]
    assert verdict(us, [g])["5"]


def test_orphan():
    assert not independent("距爆区300 m 范围内有省级文物。", False)
    assert not independent("[0026] 3 .通过在阻隔板上连接。", True)


def test_unlocated_block():
    g = {
        "id": 3,
        "risk": "medium",
        "family": "decimal_spacing",
        "unit_ids": ["4"],
        "locations": [{"page_idx": 1, "block_idx": 100}],
    }
    assert all(verdict(fixture(), [g]).values())


def test_trial_export():
    import json
    from pathlib import Path

    from pydantic import ValidationError

    from src.step1_ingest.path_b_rag.contracts import RagChunk, TrialChunk

    path = Path("data/m7-batch2-sandbox/local-partial.json")
    if not path.exists():
        pytest.skip("Requires local batch")
    exports = json.loads(path.read_text(encoding="utf8"))
    seen = set()
    for raw in exports:
        fields = {k: raw[k] for k in TrialChunk.model_fields}
        trial = TrialChunk.model_validate(fields)
        assert trial.export() == raw and not trial.contexts
        assert trial.incomplete and trial.text == trial.embed_text
        with pytest.raises(ValidationError):
            RagChunk.model_validate(fields)
        with pytest.raises(ValidationError):
            TrialChunk.model_validate(
                dict(fields, contexts=[{"document_title": "隔离标题"}])
            )
        for j, u in enumerate(trial.units):
            assert u.id not in seen
            assert not j or trial.units[j - 1].order + 1 == u.order
            seen.add(u.id)
    assert len(seen) == 262 and len(exports) == 92
