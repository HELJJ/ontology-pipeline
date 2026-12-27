from copy import deepcopy

import pytest

from src.step1_ingest.processing import p0_gate as gate
from src.step1_ingest.processing.quality_gate import fingerprint
from tests.test_partial_gate import CODE, TITLE, fixture, unit


def evaluate(us, groups=(), original=None):
    a = {"units": us, "document_sha256": "source"}
    scope = [u["id"] for u in us if u["role"] in gate.READABLE]
    g = {
        "groups": groups,
        "semantic_digest": fingerprint(a),
        "purposes": {"rag": {"scope": scope, "decision": "review"}},
    }
    report = {
        "gate": g,
        "document_sha256": "source",
        "pages": 2,
        "source_verified": True,
    }
    pages = [CODE + TITLE, original or "".join(u["text"] for u in us[2:])]
    return gate.assess(TITLE + ".pdf", a, report, pages)


def sample():
    us = fixture() + [unit(6, "1.3 施工监理。", "clause", 2)]
    for u in us:
        u["section_path"] = [us[3]["sources"][0]["block"]]
    return us


def test_local_and_global():
    us = sample()
    g = {
        "family": "boundary",
        "risk": "medium",
        "unit_ids": ["4"],
        "locations": [{"page_idx": 1, "block_idx": 4}],
    }
    assert evaluate(us, [g])[2] == {"4": ["boundary"], "5": ["邻块待核"], "6": []}
    assert evaluate(us, [dict(g, family="open_condition")])[0]
    assert evaluate(us, [dict(g, locations=[])])[0]
    assert evaluate(us, [dict(g, family="unknown")])[0]
    assert evaluate(us, original=CODE + TITLE)[2]["6"] == ["原页文本未互证"]
    us[2]["text"] = CODE.replace("1234", "1235")
    assert evaluate(us)[0]


def test_dependency():
    us = sample()
    us[4]["text"] = "1.1 标题"
    us[6]["section_path"].append(us[4]["sources"][0]["block"])
    assert not evaluate(us)[2]["6"]
    us[4]["review_reasons"] = ["missing_section_parent"]
    assert "章节依赖隔离" in evaluate(us)[2]["6"]


def test_columns():
    us = sample()[3:]
    for u, box in zip(
        us,
        [
            [0.1, 0.1, 0.46, 0.3],
            [0.1, 0.5, 0.46, 0.7],
            [0.51, 0.1, 0.9, 0.3],
            [0.51, 0.4, 0.9, 0.6],
        ],
        strict=True,
    ):
        u["sources"][0]["evidence"]["bbox"] = box
    assert not gate.order_risk(us)
    assert gate.order_risk(us[::-1])
    assert gate.order_risk(us[:2] + us[2:][::-1])
    broken = deepcopy(us)
    broken[1]["sources"][0]["evidence"]["bbox"][2] = 0.91
    assert gate.order_risk(broken)
    broken[2]["sources"][0]["evidence"]["bbox"] = None
    assert gate.order_risk(broken)


def test_patent():
    us = sample()
    code = "CN123456789B"
    us[0]["text"] = "(12)发明专利(10)授权公告号 " + code
    us[2]["text"] = code
    us.insert(1, unit(7, "(56)对比文件 CN987654321A"))
    pages = [gate.fold("".join(u["text"] for u in us[:3])), code + TITLE]
    assert gate.genre(TITLE, us) == "专利"
    fatal, info = gate.verify(TITLE, us, pages, "专利")
    assert not fatal and info[0] == code
    us[3]["text"] = "CN987654321A"
    assert gate.verify(TITLE, us, pages, "专利")[0]


@pytest.mark.parametrize(
    "kind,text",
    [
        ("专利", "[0041] 图中标记:1、爆破面，2、装渣箱。"),
        ("专利", "[0043] 优化实施方式，所述管材3优选可弯曲的薄壁PVC管。"),
        ("论文", "国内盾构隧道接缝防水设计主要包含以下几个方面。"),
        ("论文", "方案一，海域段最小顶板覆盖层厚度为20m，最大为25m。"),
        ("报告", "人行横通道建筑限界:宽度为 2m，高度为 2.5m。"),
        ("论文", "①在开挖施工时应当注意周边围岩变化。"),
    ],
)
def test_dependent(kind, text):
    assert gate.grade(unit(4, text, "body", 2), kind)


def test_guard_and_unit_grade():
    assert not gate.grade(
        unit(4, "[0002] 隧道穿越活动断层时，断层错动会造成结构破损。", "body", 2),
        "专利",
    )
    assert not gate.grade(
        unit(4, "3.1 竖井 vertical shaft 通风排烟通道.", "term", 2), "标准"
    )
    assert gate.grade(unit(4, "表1 内容", "table", 2), "标准")
    u = unit(4, "文字。", "body", 2)
    u["review_reasons"] = ["unresolved_boundary"]
    assert gate.safeguards([u], [], ["", "文。"])
    assert not gate.safeguards([u], [], ["", "文字。"])


def test_real_p0_sandbox():
    import json

    from scripts.m7_p0 import OUT, TMP, load
    from src.step1_ingest.path_b_rag.contracts import TrialChunk

    if not (TMP / "r2-148.jsonl").exists():
        pytest.skip("Requires the offline P0 replay")
    units = load(OUT / "单元.csv")
    docs = load(OUT / "文档.csv")
    assert len(docs) == 135
    assert all(x["S4"] == "0" for x in load(OUT / "逐项测漏.csv"))
    assert all(x["S4"] == "0" for x in load(OUT / "整篇反例.csv"))
    for doc in docs:
        n = doc["编号"]
        expected = [u["单元ID"] for u in units if u["编号"] == n and u["S4"] == "1"]
        actual = []
        for line in (TMP / f"r2-{n}.jsonl").read_text(encoding="utf8").splitlines():
            raw = json.loads(line)
            chunk = TrialChunk.model_validate(
                {k: raw[k] for k in TrialChunk.model_fields}
            )
            assert chunk.export() == raw and chunk.document_sha256 == doc["SHA256"]
            assert (
                not chunk.contexts
                and chunk.incomplete
                and chunk.embed_text == chunk.text
            )
            assert all(
                b.order == a.order + 1 for a, b in zip(chunk.units, chunk.units[1:])
            )
            actual.extend(u.id for u in chunk.units)
        assert expected == actual and len(actual) == int(doc["S4"])
