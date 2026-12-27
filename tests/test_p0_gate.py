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


def test_standard_table_and_internal_lists_and_tightening():
    flat_tbl = (
        "质量控制指标见表1。\n表 1 质量控制指标\n"
        "<table><tbody><tr><td>序号</td><td>指标</td></tr>"
        "<tr><td>1</td><td>间距不小于10mm</td></tr></tbody></table>"
    )
    assert not gate.grade(unit(4, flat_tbl, "table", 2), "标准")
    assert gate.grade(unit(4, flat_tbl, "table", 2), "论文")
    merged_tbl = flat_tbl.replace("<td>1</td>", '<td rowspan="2">1</td>')
    assert gate.grade(unit(4, merged_tbl, "table", 2), "标准")
    orphan_cont = flat_tbl.replace("表 1 质量控制指标", "表 1（续）")
    assert gate.grade(unit(4, orphan_cont, "table", 2), "标准")

    # Self-contained internal list with safe MinerU escapes passes; external table/fig ref fails.
    self_list = (
        "10.2.1 设备选型（以下简称“二衬台车”）应满足以下要求:\n"
        "——喷头距面宜在  $0.3 \\, m \\sim 0.5 \\, m$  之间；\n"
        "\\- 模板厚度应不小于10 mm。"
    )
    assert not gate.grade(unit(4, self_list, "clause", 2), "标准")
    # Real formula still rejected
    real_formula = "10.2.1 应力满足 $\\sigma = F / A$ 要求。"
    assert gate.grade(unit(4, real_formula, "clause", 2), "标准") == "异常文字"
    # Dangling table/figure references tightened
    assert (
        gate.grade(unit(4, "6.3.5 设备配置及参数应符合表4。", "clause", 2), "标准")
        == "引导或依赖上下文"
    )
    assert (
        gate.grade(
            unit(4, "[0033] 参照图1和图2，一种特长隧道钻爆法施工用通风系统包括阻隔装置。", "body", 2),
            "专利",
        )
        == "引导或依赖上下文"
    )


def test_ocr_dual_corroboration_invariants():
    u = unit(4, "10.2.3 管口垂距应小于1.2 m，及时维护或更换千斤顶。", "clause", 2)
    u["sources"][0]["span"] = [0, len(u["text"])]
    bkey = u["sources"][0]["block"]
    # Single glyph confusion (千->于) with exact numbers/units/controls passes
    assert gate._verify_ocr_unit(
        u,
        "",
        {bkey: "10.2.3 管口垂距应小于1.2m，及时维护或更换于斤顶。"},
    )
    # Any digit mismatch fails closed
    assert not gate._verify_ocr_unit(
        u,
        "",
        {bkey: "10.2.3 管口垂距应小于1.5m，及时维护或更换千斤顶。"},
    )
    # Any unit mismatch fails closed
    assert not gate._verify_ocr_unit(
        u,
        "",
        {bkey: "10.2.3 管口垂距应小于1.2cm，及时维护或更换千斤顶。"},
    )
    # Any control/negation mismatch fails closed
    assert not gate._verify_ocr_unit(
        u,
        "",
        {bkey: "10.2.3 管口垂距应大于1.2m，及时维护或更换千斤顶。"},
    )


def test_ooxml_docx_pipeline(tmp_path):
    import zipfile

    from src.step1_ingest.parsers.pdf.normalizer import normalize
    from src.step1_ingest.parsers.word.normalizer import (
        materialize_docx,
        ooxml_paragraphs,
    )
    from src.step1_ingest.path_b_rag.chunker import p0_chunks
    from src.step1_ingest.processing.quality_gate import (
        analyze,
        check_gate,
        clean_with_log,
        project,
    )

    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>示例隧道工序文档</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>案例1：某隧道测试案例</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>二、事故概况</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>二次衬砌钢筋保护层厚度检测合格率应达到90%以上，不合格部位应进行整改。</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>起爆顺序为掏槽眼 $\\rightarrow$ 辅助眼。</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>以上流程构成了一个完整的测试循环。</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    docx_file = tmp_path / "示例隧道工序文档.docx"
    with zipfile.ZipFile(docx_file, "w") as z:
        z.writestr("word/document.xml", xml.encode("utf-8"))

    dest, _ = materialize_docx(docx_file, tmp_path / "out")
    doc = normalize(dest)
    cleaned, _ = clean_with_log(doc, "v2")
    structured, review = analyze(cleaned)
    artifact = project(structured, review)
    artifact["cleaner_mode"] = "v2"
    report = check_gate(structured, dest, artifact)
    assert report["source_verified"]
    assert report["status"] == "WARNING"
    assert report["gate"]["purposes"]["rag"]["decision"] == "review"
    assert report["gate"]["purposes"]["cq"]["decision"] == "review"
    pages = ["\n".join(ooxml_paragraphs(docx_file))]
    fatal, _, why = gate.assess(docx_file.name, artifact, report, pages)
    assert not fatal
    chunks = p0_chunks(artifact, report, docx_file.name, pages)
    assert len(chunks) == 1
    assert len(chunks[0].units) == 1
    assert "90%以上" in chunks[0].text
    # Ensure hierarchical section_path includes doc_title, case, and subsection
    assert len(chunks[0].units[0].section_path) == 3
    # Ensure LaTeX arrow and 以上流程 were isolated
    reasons = [v for v in why.values() if v]
    assert ["异常文字"] in reasons and ["引导或依赖上下文"] in reasons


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
