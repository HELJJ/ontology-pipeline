"""O3 v1 regression suite. No network or synthetic approvals."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from scripts.o3_run import registration
from src.ontology.o3 import block_at, checked_anchors, generic, guard_batch
from src.ontology.o3_discovery import coverage, rows
from src.ontology.o3_model import (
    CQ,
    Copy,
    ExtractedCQBatch,
    Model,
    context,
    eligible,
    extract,
    inputs,
)
from src.ontology.o3_pipeline import bind, collisions, save, segregate
from src.ontology.o3_search import SEEDS, classify
from src.ontology.o3_verify import anchor, check, dependencies, locate, physical


def row(t, role="clause"):
    return {
        "unit": {
            "status": "ready",
            "review_reasons": [],
            "role": role,
            "sources": [{"span": [0, len(t)], "block": "a"}],
            "order": 1,
        },
        "blocks": [{"content": t, "type": "text"}],
        "source_text": t,
        "locations": {"a": {"paragraph": 2, "offset": 0}},
        "role": "standard",
        "heading": "h",
        "continuations": [],
        "cross_page_gaps": [],
        "filename": "x",
        "figure_links": [],
        "document_sha256": "d",
    }


def cq(**fields):
    data = {
        "question": "厚度下限是多少？",
        "expected_answer": "不小于10 mm",
        "object": "衬砌",
        "metric": "厚度",
        "role": "下限",
        "cq_type": "limit",
        "i": 0,
        "modality": "descriptive",
        "quotes": ["不小于10 mm"],
        "conditions": {},
        "qualifiers": [],
        "exceptions": [],
        "dependencies": [],
    }
    return CQ(**(data | fields))


@pytest.mark.parametrize(
    "label", ["O9", "O９", "business_blind", "holdout", "盲测", "留出集"]
)
def test_forbidden(label):
    with pytest.raises(ValueError):
        guard_batch({"nested": [label]})


@pytest.mark.parametrize(
    "name", ["制造商", "厂商型号", "ABC-200", "XX有限公司", "机械厂"]
)
def test_product(name):
    with pytest.raises(ValueError):
        generic("JTG 1234 " + name)
    with pytest.raises(ValidationError):
        cq(question=name)


@pytest.mark.parametrize(
    "fields",
    [{"quotes": []}, {"expected_answer": " "}, {"cq_type": "free"}, {"approved": True}],
)
def test_schema(fields):
    with pytest.raises(ValidationError):
        cq(**fields)


def test_coordinates():
    with pytest.raises(ValueError):
        block_at([{"page_idx": 0, "blocks": []}], {"page_idx": 0, "block_idx": 0})
    with pytest.raises(ValueError):
        checked_anchors(row("abc"), [1, 2], "a")
    assert locate("😀Ａ ３。", "A3") == ([1, 4], "normalized")
    with pytest.raises(ValueError):
        locate("abcabc", "abc")


def test_table():
    t = "<table><tr><td rowspan='2'>名称</td><td>备注</td></tr><tr><td>内容</td></tr></table>"
    assert list(rows(t))[1][1][0]["columns"] == [1]
    audit = coverage(
        t,
        [{"footnotes": [{"content": "注"}]}],
        [[t.index("内容"), t.index("内容") + 2]],
    )
    assert audit["review_notes"] and sum(x["cited"] for x in audit["cells"]) == 1


@pytest.mark.parametrize(
    "replacement,expected",
    [
        ("abcdefghijklmnopqrstuvwxy", "exact"),
        ("abXXefghijklmnopqrstuvwxy", "fuzzy"),
        ("完全虚构", "hallucination"),
    ],
)
def test_recopy(replacement, expected):
    calls = []

    def copy(p):
        calls.append(p)
        return Copy(quote=replacement)

    a = anchor(row("abcdefghijklmnopqrstuvwxy"), "bad", copy)
    assert len(calls) == 1 and a["match"] == expected
    if expected == "fuzzy":
        assert a["similarity"] == 0.92


def test_no_recopy():
    a = anchor(row("段落Ａ B"), "AB", None)
    assert a["match"] == "normalized" and a["locations"][0]["interval"] == [2, 5]
    assert "page" not in a["locations"][0]


def test_no_case_escalation():
    with pytest.raises(ValueError, match="case escalation"):
        check(cq(), {"role": "case"}, [])


def test_numbering():
    with pytest.raises(ValueError, match="numbering_only"):
        check(cq(), row("3.2 检测要求"), [{"quote": "3.2 检测要求", "span": [0, 8]}])


def test_list():
    with pytest.raises(ValueError, match="list introduction"):
        check(cq(expected_answer="应符合下列规定："), row("x"), [])


def test_reference():
    r = row("见图3，见表4，见附录A")
    assert [d["status"] for d in dependencies(cq(), r, {"k": r})] == [
        "upstream_blocked"
    ] * 3


def test_targeted():
    units = {
        k: row(t)
        for k, t in enumerate(["必须检查", "不少于10 mm", "文字", "应符合条件", "图4"])
    }
    units[3]["unit"]["status"] = "review"
    assert not eligible(units[3])
    c = {"unit_scopes": dict.fromkeys(units, "s"), "dictionaries": {}}

    class Fake:
        def request(self, p):
            if p["pass"] == 2:
                assert [v["text"] for v in p["units"]] == ["不少于10 mm"]
            return ExtractedCQBatch(items=[cq()])

    proposals, errors = extract(Fake(), units, c)
    assert not errors and [(k, n) for k, n, q in proposals] == [(0, 1), (1, 2)]
    failed, errors = extract(SimpleNamespace(request=lambda p: None), units, c)
    assert not failed and len(errors) == 1


def test_conflicts():
    items = [
        {
            "cq_id": str(i),
            "condition_key_preview": ["a", "b", "c", [], []],
            "provenance": {"document": d},
            "expected_answer": str(i),
            "modality": "case",
            "issues": [],
        }
        for i, d in enumerate("aab")
    ]
    assert len(collisions(items)[0]["members"]) == 3
    assert all(x["conflict_flag"] and x["review_status"] == "blocked" for x in items)
    assert "same_document_collision" in items[0]["issues"]


def test_binding():
    d = {
        k: {v: {"elem_id": k}}
        for k, v in [("object", "衬砌"), ("metric", "厚度"), ("role", "下限")]
    }
    c = {
        "unit_scopes": {"k": "s"},
        "dictionaries": {"s": d},
        "approved": {"terms": [{"elem_id": k} for k in d], "redirects": []},
    }
    assert bind(cq(), "k", c)[1] == ["object", "metric", "role", [], []]
    assert bind(cq(conditions=None), "k", c)[1] is None
    assert bind(cq(object="新词"), "k", c)[1] is None
    d["object"]["衬 砌"] = {"elem_id": "metric"}
    assert "ambiguous" in bind(cq(), "k", c)[2]


def test_gap():
    assert classify([{"score": 0.9, "document": "other"}]) == "not_in_seeds"
    assert classify([{"score": 0.9, "document": next(iter(SEEDS))}]) == "seed_recheck"
    assert classify([{"score": 0.1, "document": "other"}]) == "not_found_in_corpus"


def test_holdout(tmp_path):
    held = [{"split": "blind_test", "question": "甲 题", "cq_id": "1"}]
    rows = [{"split": "modeling", "question": "甲题", "cq_id": "2"}]
    with pytest.raises(ValueError):
        segregate(rows, held)
    with pytest.raises(ValueError):
        save(tmp_path / "a", tmp_path / "a" / "b", held, {}, {})
    save(tmp_path / "a", tmp_path / "b", held, {}, {"cq_modeling.jsonl": []})
    assert not (tmp_path / "a" / "cq_blind_test.jsonl").exists()
    assert (tmp_path / "b" / "cq_blind_test.jsonl").exists()
    with pytest.raises(ValueError):
        save(tmp_path / "a", tmp_path / "b", held, {}, {})


@pytest.mark.skipif(not os.getenv("O2_TRANSCRIPT"), reason="230 only")
def test_pilot(tmp_path):
    c, u = inputs(Path(os.environ["O2_TRANSCRIPT"]), True)
    assert len(u) == 270 and len(physical(u)) == 4
    with pytest.raises(ValueError):
        registration(None, None, c, u)
    m = Model(tmp_path / "cache", "", c, u)
    payload = context([next(k for k, v in u.items() if eligible(v))], u, c, 1)
    with pytest.raises(RuntimeError, match="cache miss"):
        m.request(payload)
    payload["units"][0]["text"] = "other"
    with pytest.raises(ValueError, match="unauthorized"):
        m.request(payload)
    with pytest.raises(ValueError, match="unauthorized"):
        m.request({"text": "other", "error": "x"}, True)


def test_recopy_failure():
    with pytest.raises(ValueError, match="copy_failed"):
        anchor(row("原文"), "错引", lambda p: None)


def test_recall_safety():
    from src.ontology.o3_inventory import check_fragments

    assert not check_fragments([], [], "")
    r = row("0.1 mm")
    r["continuations"] = [{"verified": False}]
    assert not eligible(r)
    r["continuations"] = [{"verified": True}]
    assert eligible(r)


def test_wrong_number():
    with pytest.raises(ValueError, match="unsupported number"):
        check(cq(), row("不小于12 mm"), [{"quote": "不小于12 mm", "span": [0, 8]}])


def test_procedure_keeps_role():
    data = row("抽查间距不得大于10 mm")
    data["role"] = "procedure"
    check(
        cq(expected_answer="不得大于10 mm"),
        data,
        [{"quote": data["source_text"], "span": [0, 13]}],
    )
    with pytest.raises(ValueError, match="wrong role"):
        check(cq(modality="case"), data, [])


def test_alias_and_redirect():
    c = {
        "approved": {
            "terms": [{"elem_id": "new"}],
            "redirects": [{"elem_id": "old", "action": "merge", "targets": ["new"]}],
        },
        "unit_scopes": {"u": "s"},
        "dictionaries": {"s": {"object": {"衬砌": {"elem_id": "old"}}}},
    }
    assert bind(cq(), "u", c)[0][0]["elem_id"] == "new"


def test_empty_search():
    with pytest.raises(ValueError):
        classify([])


def test_incomplete_search(monkeypatch, tmp_path):
    import src.ontology.o3_pipeline as pipeline

    def fail(*args):
        raise OSError("missing corpus")

    monkeypatch.setattr(pipeline, "Search", fail)
    x = row("附录A")
    x["cross_page_gaps"] = ["a"]
    assert (
        pipeline.gaps_for([], {"u": x}, tmp_path)[0]["hop2"]["status"]
        == "search_incomplete"
    )


@pytest.mark.skipif(not os.getenv("O2_TRANSCRIPT"), reason="230 only")
def test_real_quantity_and_old_snapshot():
    from src.ontology.o3_lite import evidence
    from src.ontology.o3_pipeline import quantity

    root = Path(os.environ["O2_TRANSCRIPT"])
    with pytest.raises(ValueError, match="unpinned snapshot"):
        evidence(root / "evidence", "0" * 64)
    c, _ = inputs(root, False)
    for r in c["approved"]["value_normalization"]:
        if r["operator"] == "asymmetric":
            t = r["token"] + " mm"
            out = quantity(
                cq(expected_answer=t),
                r["basis"][0]["unit_id"],
                c,
                [{"quote": t, "span": [0, len(t)]}],
            )
            assert out["lower"] == "-5" and out["upper"] == "10"


def test_receipt_usage():
    from scripts.o3_receipt import cost

    e = {"responses": [{"id": "one", "input": 10, "cached": 4, "output": 2}]}
    assert cost([e, e])["responses"] == 1
