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
    assert bind(cq(), "k", c)[1] is None
    assert bind(cq(), "k", c, [{"quote": "所有工况均适用", "span": [0, 7]}])[1] == [
        "object",
        "metric",
        "role",
        [],
        [],
    ]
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
        cq(expected_answer="不得大于10 mm", object="抽查", metric="间距"),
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
    assert any(
        r["operator"] == "asymmetric" for r in c["approved"]["value_normalization"]
    )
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


@pytest.mark.parametrize(
    "token",
    [
        "m3",
        "m²",
        "mm",
        "MPa",
        "I型",
        "50型",
        "50型(柴、电)",
        "X2",
        "P2",
        "DK0",
        "K12+300",
        "X2DK0+018--X2DK0+235",
        "C35",
        "C30",
        "HRB400",
        "HPB300",
        "25m³/h",
        "标识标牌",
    ],
)
def test_engineering_tokens(token):
    generic(token)
    assert cq(object=token).object == token


@pytest.mark.parametrize(
    "token",
    [
        "CAT320D",
        "ABC-50型",
        "三一重工50型",
        "小松PC200",
        "某品牌X2",
        "X2-900",
        "徐工C35",
    ],
)
def test_commercial(token):
    with pytest.raises(ValueError, match="possible product instance"):
        generic(token)


def test_292_intro():
    t = "12.1 公路隧道工程机械化施工信息化工作应包括以下主要内容:"
    r = row(t)
    with pytest.raises(ValueError, match="recopy_list_intro"):
        anchor(r, "现场踏勘", lambda _: Copy(quote=t))
    with pytest.raises(ValueError, match="missing list items"):
        check(
            cq(cq_type="process", expected_answer="踏勘；培训"),
            r,
            [{"span": [0, len(t)], "quote": t, "recopied": True}] * 5,
        )


def test_cross_item_recopy():
    a = {"span": [0, 2], "quote": "踏勘", "recopied": True}
    q = cq(cq_type="process", expected_answer="踏勘；培训")
    with pytest.raises(ValueError, match="collapsed_recopy"):
        check(q, row("踏勘；培训"), [a, a])
    with pytest.raises(ValueError, match="unsupported_recopy_item"):
        check(q, row("踏勘；培训"), [a])


@pytest.mark.parametrize(
    "text",
    [
        "应达到90%以上",
        "应当通知",
        "应符合规范",
        "必须验收",
        "严禁超限",
        "不得施工",
        "JTG F80/1-2017 第8.3.2条",
        "标准有何要求？",
    ],
)
@pytest.mark.parametrize("field", ["question", "expected_answer"])
def test_370_case(text, field):
    q = cq(cq_type="risk", modality="case", **{field: text})
    with pytest.raises(ValueError, match="case escalation"):
        check(q, {"role": "case"}, [])


def test_300_missing_prerequisite():
    t = "完成连网后，所有人员和设备撤离至安全距离外，进行起爆。"
    r = row(t)
    r["role"] = "procedure"
    with pytest.raises(ValueError, match="missing_prerequisite"):
        check(
            cq(cq_type="process", expected_answer="进行起爆"),
            r,
            [{"quote": t[6:], "span": [6, len(t)]}],
        )


@pytest.mark.parametrize("operator", ["大于", "不大于", "不得大于", "小于", "≤", ""])
def test_comparison(operator):
    from src.ontology.o3_verify import paired_support

    t = "衬砌厚度不小于10 mm"
    with pytest.raises(ValueError, match="unsupported_comparator"):
        paired_support(
            cq(expected_answer=operator + "10 mm"), [{"quote": t, "span": [0, len(t)]}]
        )


def test_pair_rows():
    from src.ontology.o3_verify import paired_support

    with pytest.raises(ValueError, match="table_row_mismatch"):
        paired_support(
            cq(),
            [
                {
                    "quote": "衬砌厚度",
                    "span": [0, 4],
                    "cells": [{"row": 1, "columns": [1]}],
                },
                {
                    "quote": "不小于10 mm",
                    "span": [6, 14],
                    "cells": [{"row": 2, "columns": [2]}],
                },
            ],
        )


def test_different_paragraph():
    from src.ontology.o3_verify import paragraph_locator

    assert paragraph_locator(["甲甲", "甲"], "甲") is None
    assert paragraph_locator(["aaa"], "aa") is None
    assert paragraph_locator(["乙", "乙甲"], "甲")["paragraph"] == 1


@pytest.mark.parametrize(
    "t", ["应设置警示标牌", "长度5米", "宽度4毫米", "3立方米", "20兆帕"]
)
def test_features(t):
    r = row(t)
    assert eligible(r)
    r["locations"]["a"] = None
    assert not eligible(r)


def test_invalid_index_is_not_empty():
    calls = []

    def reply(p):
        calls.append(p)
        return ExtractedCQBatch(items=[cq(i=2)])

    result, errors = extract(
        SimpleNamespace(request=reply),
        {"u": row("必须设置")},
        {"unit_scopes": {"u": "s"}, "dictionaries": {}},
    )
    assert not result and errors[0]["error"] == "foreign_index" and len(calls) == 1


def test_union():
    from src.ontology.o3_pipeline import union

    assert union([[3, 6], [1, 4], [6, 8], [10, 12]]) == [[1, 8], [10, 12]]


@pytest.mark.parametrize("text", ["题目?", "题目？", "题 目。"])
def test_punctuation(text):
    with pytest.raises(ValueError, match="evaluation overlap"):
        segregate(
            [{"split": "modeling", "question": "题目", "cq_id": "one"}],
            [{"split": "blind_test", "question": text, "cq_id": "two"}],
        )


def test_evidence_overlap():
    with pytest.raises(ValueError, match="evaluation evidence overlap"):
        segregate(
            [
                {
                    "split": "modeling",
                    "question": "甲",
                    "cq_id": "a",
                    "verbatim_quotes": [{"quote": "同一段"}],
                }
            ],
            [
                {
                    "split": "blind_test",
                    "question": "乙",
                    "cq_id": "b",
                    "verbatim_quotes": [{"quote": "同 一段。"}],
                }
            ],
        )


def test_no_free_live():
    from scripts.o3_run import transport

    with pytest.raises(ValueError, match="isolated online forbidden"):
        transport(True, True, None)
    with pytest.raises(ValueError, match="offline only"):
        transport(False, False, "prior")


def test_no_rule_writers():
    import ast

    root = Path(__file__).resolve().parents[1] / "src" / "ontology"
    for path in root.glob("o3*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, ast.FunctionDef):
                assert node.name not in ("enrich", "question", "discover", "_generate")
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
                assert getattr(node.slice, "value", None) != "question"
            if isinstance(node, ast.JoinedStr):
                assert not any(
                    "？" in str(getattr(v, "value", "")) for v in node.values
                )


def test_permanent_rejection():
    from src.ontology.o3_pipeline import Candidate, disposition

    a = [{"match": "hallucination", "similarity": 0.91}]
    assert disposition(["fuzzy"], a) == "rejected_hallucination"
    assert (
        disposition([], [{"match": "fuzzy", "similarity": 0.92}])
        == "fuzzy_needs_review"
    )
    data = dict(
        **cq().model_dump(),
        cq_id="a",
        config_set_version=None,
        doc_role="standard",
        split="isolated",
        provenance={},
        verbatim_quotes=a,
        dependency_checks=[],
        elem_bindings=[],
        normalized_quantity=None,
        condition_key_preview=None,
        condition_state="unverified_empty",
        issues=["hallucination"],
        review_status="rejected_hallucination",
    )
    assert Candidate.model_validate(data)
    for state in ("approved", "pending_review", "blocked", "fuzzy_needs_review"):
        with pytest.raises(ValidationError):
            Candidate.model_validate(data | {"review_status": state})


@pytest.mark.skipif(os.name != "posix", reason="private POSIX model cache")
def test_instructor_attempt_limit(tmp_path, monkeypatch):
    import json

    http = pytest.importorskip("httpx2")
    pytest.importorskip("instructor")
    from src.ontology.o3_model import CAND, PIN

    calls = []

    def respond(request):
        calls.append(1)
        invalid = cq().model_dump() | {"object": "SecretCompany-900"}
        return http.Response(
            200,
            json={
                "id": str(len(calls)),
                "object": "chat.completion",
                "created": 1,
                "model": "deepseek-v4-pro",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps({"items": [invalid]}),
                        },
                    }
                ],
                "usage": {
                    "prompt_tokens": 2,
                    "completion_tokens": 1,
                    "total_tokens": 3,
                },
            },
        )

    original = http.Client

    class Offline(original):
        def __init__(self, **kw):
            super().__init__(transport=http.MockTransport(respond), **kw)

    monkeypatch.setattr(http, "Client", Offline)
    c = {
        "candidate_id": CAND,
        "snapshot_id": PIN,
        "unit_scopes": {"u": "s"},
        "dictionaries": {},
    }
    u = {"u": row("应设置")}
    m = Model(tmp_path / "cache", "mock-only", c, u)
    assert m.request(context(["u"], u, c, 1)) is None
    assert len(calls) == 3
    responses = m.calls[0]["responses"]
    assert len(responses) == 3 and responses[-1]["same_response"]
    assert responses[0]["errors"][0]["loc"] == ["items", 0, "object"]
    assert responses[0][
        "finish_reason"
    ] == "stop" and "SecretCompany" not in json.dumps(m.calls)


@pytest.mark.parametrize("mutation", ["queue", "failed", "reserve", "digest"])
@pytest.mark.skipif(os.name != "posix", reason="POSIX immutable files")
def test_receipt_relative_and_tamper(tmp_path, monkeypatch, mutation):
    import json
    from hashlib import sha256

    from scripts.o3_receipt import verify
    from src.ontology.o3 import canonical
    from src.ontology.o3_model import MODEL, VERSION

    monkeypatch.chdir(tmp_path)
    (tmp_path / "nested").mkdir()
    out = tmp_path / "result"
    private = tmp_path / "private"
    manifest = {
        "schema_version": "o3/1",
        "state": "isolated",
        "config_set_version": None,
        "candidate_id": "test",
        "snapshot_id": "test",
        "o2_digest": "test",
        "model": MODEL,
        "prompt_version": VERSION,
        "generated": 1,
        "program_passed": 0,
        "human_approved": 0,
        "published": 0,
        "blocked": 1,
        "failed_batches": 1,
        "history_sha256": None,
    }
    candidate = dict(
        **cq().model_dump(),
        cq_id="one",
        config_set_version=None,
        doc_role="standard",
        split="isolated",
        provenance={},
        verbatim_quotes=[],
        dependency_checks=[],
        elem_bindings=[],
        normalized_quantity=None,
        condition_key_preview=None,
        condition_state="unverified_empty",
        issues=["unverified_empty"],
        review_status="blocked",
    )
    files = {
        "cq_modeling.jsonl": [],
        "cq_rejected.jsonl": [],
        "cq_gaps.jsonl": [],
        "isolated_candidates.jsonl": [candidate],
        "o3_coverage_audit.json": {},
        "failures.jsonl": [{"error": "request_failed"}],
        "cq_adjudication_queue.jsonl": [{"reason": "blocked", "candidate": candidate}],
    }
    save(out, private, [], manifest, files)
    rel = Path("nested/../result")
    assert verify(rel, private)["reserve_state"] == "not_provided"

    def replace(path, obj):
        path.chmod(0o600)
        path.write_text(canonical(obj), encoding="utf8")
        path.chmod(0o400)

    if mutation == "reserve":
        replace(private / "cq_blind_test.jsonl", {})
    elif mutation == "failed":
        manifest["failed_batches"] = 0
    else:
        path = out / "cq_adjudication_queue.jsonl"
        entry = json.loads(path.read_text(encoding="utf8"))
        entry["candidate"]["cq_id"] = "substitute"
        replace(path, entry)
        if mutation == "queue":
            manifest["files"][path.name] = sha256(path.read_bytes()).hexdigest()
    replace(out / "o3_manifest.json", manifest)
    with pytest.raises(
        ValueError,
        match="queue mismatch|failed batch accounting|private receipt mismatch|changed file",
    ):
        verify(rel, private)


def test_split_preserves_headers_and_single_pass():
    t = (
        '<table><tr><td rowspan="2">类</td><td colspan="2">规格</td></tr><tr><td>上</td><td>下</td></tr><tr><td rowspan="4">甲</td><td>一</td></tr>'
        + "".join(f"<tr><td>{v}</td></tr>" for v in "二三四")
        + "</table>"
    )
    u = {"u": row(t, "table")}
    c = {"unit_scopes": {"u": "s"}, "dictionaries": {}}
    calls = []

    def reply(payload):
        calls.append(payload)
        return ExtractedCQBatch(items=[cq()] if len(calls) == 1 else [])

    proposals, errors = extract(SimpleNamespace(request=reply), u, c)
    assert len(calls) == 2 and len(proposals) == 1 and not errors
    r = calls[1]["units"][0]
    assert (
        "上" in r["text"]
        and "规格" in r["text"]
        and "四" in r["text"]
        and "三" not in r["text"]
    )
    assert "甲" in r["carried_cells"][0]


@pytest.mark.skipif(not os.getenv("O3_HISTORY"), reason="retained pilot")
def test_real_three_fail_closed():
    from src.ontology.o3_pipeline import verify
    from src.ontology.o3_repair import history

    c, u = inputs(Path(os.environ["O2_TRANSCRIPT"]), True)
    physical(u)
    old, failed, copies = history(Path(os.environ["O3_HISTORY"]))
    assert len(failed) == 8 and len(copies) == 5
    assert sum(None in r["locations"].values() for r in u.values()) == 6
    model = SimpleNamespace(prior_copies=copies, o2="pilot")
    for i, short, reason in [
        (292, "f66d1d46", "recopy_list_intro"),
        (300, "171d77ed", "missing_prerequisite"),
        (370, "9de2db71", "case escalation"),
    ]:
        x = old[i - 1]
        assert x["cq_id"].startswith(short)
        q = CQ.model_validate({k: x[k] for k in CQ.model_fields})
        result = verify((i - 1, (x["provenance"]["unit_id"], 1, q)), model, c, u, None)
        assert reason in result["issues"] and result["review_status"] == "blocked"


def test_parallel_numeric_columns():
    from src.ontology.o3_verify import paired_support

    t = "<table><tr><td>指标</td><td>上行</td><td>下行</td></tr><tr><td>衬砌厚度</td><td>不小于10 mm</td><td>不小于20 mm</td></tr></table>"

    def cell(value, r, c):
        return {
            "quote": value,
            "span": [t.index(value), t.index(value) + len(value)],
            "cells": [{"row": r, "columns": [c]}],
        }

    quotes = [cell("衬砌厚度", 1, 0), cell("不小于10 mm", 1, 1), cell("下行", 0, 2)]
    with pytest.raises(ValueError, match="table_row_mismatch"):
        paired_support(cq(question="下行厚度？"), quotes, row(t, "table"))
    paired_support(
        cq(question="上行厚度？"), quotes[:2] + [cell("上行", 0, 1)], row(t, "table")
    )


def test_reject_unit_swap():
    from src.ontology.o3_verify import paired_support

    with pytest.raises(ValueError, match="unsupported_comparator"):
        paired_support(cq(), [{"span": [0, 10], "quote": "衬砌厚度不小于10 m"}])
