from copy import deepcopy

import pytest
from pydantic import ValidationError

from src.step1_ingest.path_b_rag.chunker import p1_chunks
from src.step1_ingest.path_b_rag.contracts import RagChunk, TrialChunk
from src.step1_ingest.processing import p1_gate as gate
from src.step1_ingest.processing.quality_gate import fingerprint
from tests.test_partial_gate import CODE, TITLE, fixture, unit


def _full_unit(
    n,
    text,
    role="body",
    p=2,
    kind="text",
    section="heading",
    section_path=None,
    review_reasons=(),
    status="ready",
):
    return {
        "id": f"{n:064x}",
        "order": n,
        "role": role,
        "section": section,
        "section_path": list(section_path if section_path is not None else [section]),
        "number": "",
        "text": text,
        "source_text": text,
        "sources": [
            {
                "block": f"/pages/{p - 1}/blocks/{n}",
                "physical_page": p,
                "printed": str(p),
                "type": kind,
                "evidence": {
                    "document_sha256": "a" * 64,
                    "result_sha256": "b" * 64,
                    "page_idx": p - 1,
                    "block_idx": n,
                    "bbox": [
                        0.1,
                        min(0.85, 0.05 + n * 0.04),
                        0.9,
                        min(0.95, 0.08 + n * 0.04),
                    ],
                },
                "span": [0, len(text)],
                "formulas": [],
                "image_source": None,
            }
        ],
        "term": None,
        "review_reasons": list(review_reasons),
        "status": status,
    }


def evaluate(
    us, groups=(), original=None, filename=None, stage="P1-B3", cover_page=None
):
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
    pages = [
        cover_page or (CODE + TITLE),
        original
        or "".join(u["text"] for u in us if u["sources"][0]["physical_page"] == 2),
    ]
    return gate.assess_with_groups(
        filename or (TITLE + ".pdf"), a, report, pages, stage=stage
    )


def sample():
    us = fixture() + [unit(6, "1.3 施工监理。", "clause", 2)]
    for i, u in enumerate(us):
        u["order"] = i
        u["section_path"] = [us[3]["sources"][0]["block"]]
        u["section"] = us[3]["sources"][0]["block"]
    return us


def test_p1_a1_canonical_verify_and_ocr_safety():
    # Inline LaTeX formulas, '~' math space, '\times10', HTML tags/entities, Markdown escapes, PDF '---' bullets.
    raw = gate.canonical_verify_text(
        "6.2单个竖井的开口净面积宜为15m2~27m2，工作压力不大于6×105Pa，绝缘电阻大于20×106Ω，参见[1]。"
        "5.2.1.2勘测任务书内容应当包括:---爆破对象的形态;---爆破对象的结构。"
    )
    assert gate.verify_on_page(
        r"6.2 单个竖井的开口净面积宜为 15 $\mathrm{m}^2\sim 27~\mathrm{m}^2$ ，工作压力不大于 $6\times10^{5}\mathrm{~Pa}$ ，绝缘电阻大于 $20\times10^{6}\Omega$ ，参见 $^{[1]}$ 。",
        raw,
    )
    assert gate.verify_on_page(
        "5.2.1.2 勘测任务书内容应当包括:\n爆破对象的形态;\n爆破对象的结构。",
        raw,
    )
    # Genuine OCR substitutions MUST still fail!
    assert not gate.verify_on_page(
        "采用 $0_{2}$ 浓度传感器。", gate.canonical_verify_text("采用O2浓度传感器。")
    )
    assert not gate.verify_on_page(
        "采用 $^{2}$ mm 药卷。", gate.canonical_verify_text("采用●32mm药卷。")
    )


def test_p1_a2_patent_cover_strip_and_order_bands():
    us = sample()
    code = "CN123456789B"
    us[0]["text"] = "(12)发明专利(10)授权公告号 " + code
    us[2]["text"] = code
    cover_h = unit(14, "(57)摘要", "heading", 1)
    cover_h["order"] = 2
    us.insert(2, cover_h)
    us[5]["section_path"] = ["/pages/0/blocks/14"]
    us[5]["section"] = "/pages/0/blocks/14"
    us[5]["text"] = "[0002] 隧道穿越活动断层时，断层错动会造成衬砌结构破损。"
    us[5]["role"] = "body"
    us[6]["section_path"] = ["/pages/0/blocks/14"]
    us[6]["section"] = "/pages/0/blocks/14"
    us[6]["text"] = "[0003] 隧道通风系统用于排出洞内爆破烟尘。"
    us[6]["role"] = "body"
    us.pop()
    cover_txt = gate.fold("".join(u["text"] for u in us[:3]))
    orig = code + TITLE + us[5]["text"] + us[6]["text"]
    # P0 blocks patent units referencing /pages/0/ in section_path; P1-A2 strips cover path safely.
    _, _, r_p0, _ = evaluate(us, original=orig, cover_page=cover_txt, stage="P0")
    assert "章节缺失或源自封面" in r_p0["4"]
    fatal, _, r_a2, _ = evaluate(us, original=orig, cover_page=cover_txt, stage="P1-A2")
    assert not fatal and r_a2["4"] == [] and r_a2["5"] == []

    # Horizontal band reset below a full-width figure/table in a two-column paper.
    mc = sample()[3:]
    for u, box in zip(
        mc,
        [
            [0.1, 0.1, 0.46, 0.3],  # upper left
            [0.52, 0.1, 0.9, 0.3],  # upper right
            [0.1, 0.45, 0.46, 0.65],  # lower left (new horizontal band below 0.3!)
            [0.52, 0.45, 0.9, 0.65],  # lower right
        ],
        strict=True,
    ):
        u["sources"][0]["evidence"]["bbox"] = box
    assert not gate.order_risk(mc, horizontal_bands=True)
    # True same-column vertical inversion MUST still be rejected!
    bad = deepcopy(mc)
    bad[1]["sources"][0]["evidence"]["bbox"] = [0.1, 0.02, 0.46, 0.08]
    assert gate.order_risk(bad, horizontal_bands=True)


def test_p1_b1_atomic_list_grouping_and_truncation_guard():
    us = sample()
    us[4]["text"] = "1.1 爆破工程遇下列情况应提高级别:"
    us[4]["role"] = "clause"
    us[5]["text"] = "距爆区1000 m范围内有国家一级文物;"
    us[5]["role"] = "clause"
    us[6]["text"] = "距爆区500 m范围内有省级文物保护单位。"
    us[6]["role"] = "clause"
    fatal, _, reasons, groups = evaluate(us, stage="P1-B1")
    assert not fatal
    assert reasons["4"] == [] and reasons["5"] == [] and reasons["6"] == []
    assert groups == [("4", "5", "6")]

    # If ANY member of the list fails verification, the ENTIRE group is rejected atomically.
    orig_missing_item = CODE + TITLE + us[4]["text"] + us[5]["text"]
    _, _, reasons_bad, groups_bad = evaluate(
        us, original=orig_missing_item, stage="P1-B1"
    )
    assert groups_bad == []
    assert reasons_bad["4"] and reasons_bad["5"] and reasons_bad["6"]

    # Truncated bare-digit numbered list (item 1 admitted without item 2) MUST be rejected!
    us2 = sample()
    us2[4]["text"] = "5.2.4 薄壁钢管连接应符合下列要求:"
    us2[5]["text"] = "1 当采用套筒连接时，套筒钢管壁厚不应小于主管壁厚。"
    us2[6]["text"] = "2 当采用承插式连接时，节段之间宜焊接（见图 5.2.4）。"
    _, _, r_trunc, _g_trunc = evaluate(us2, stage="P1-B1")
    # Item 2 fails figure-only/short or is included; never emit item 1 without item 2.
    if not r_trunc["5"]:
        assert not r_trunc["6"]


def test_p1_b2_markdown_table_appendix_and_defects():
    md_tbl = (
        "表 A.1 隧道围岩力学参数\n"
        "| 序号 | 地层名称 | 抗拉强度/MPa |\n"
        "| --- | --- | --- |\n"
        "| 1 | 强风化粉砂质泥岩 | 0.005 |\n"
        "| 2 | 中风化粉砂质泥岩 | 0.010 |"
    )
    raw = gate.canonical_verify_text(md_tbl)
    assert gate.verify_table_unit({"text": md_tbl}, raw, "标准") == ""

    # Continuation table MUST be rejected.
    cont = md_tbl.replace("表 A.1", "表 A.1(续)")
    assert (
        gate.verify_table_unit({"text": cont}, gate.canonical_verify_text(cont), "标准")
        == "续表未证实"
    )

    # Double caption glued into prefix MUST be rejected (visual audit S13 fix).
    dbl = "表 3 爆破方案参数\n表 4 炸药参数\n" + "\n".join(md_tbl.splitlines()[1:])
    assert (
        gate.verify_table_unit({"text": dbl}, gate.canonical_verify_text(dbl), "论文")
        == "多表题混挂"
    )

    # Vertically scrambled Chinese prose cell MUST be rejected (visual audit S12 fix).
    scrambled = md_tbl.replace("强风化粉砂质泥岩", "强粉风砂化质泥岩")
    assert gate.verify_table_unit({"text": scrambled}, raw, "标准") == "表格原页未互证"


def test_p1_b3_policy_hints_and_strict_rag_contract():
    # Digesting M6 missing_section_parent works in TrialChunk ONLY; RagChunk still rejects it!
    h = "/pages/1/blocks/3"
    u0 = _full_unit(0, CODE, "metadata", p=1, section=h, section_path=[h])
    u1 = _full_unit(1, TITLE, "metadata", p=1, section=h, section_path=[h])
    u2 = _full_unit(
        2, CODE, "metadata", p=2, kind="header", section=h, section_path=[h]
    )
    u3 = _full_unit(3, TITLE, "heading", p=2, section=h, section_path=[h])
    u4 = _full_unit(
        4,
        "1.1 施工准备应符合设计要求。",
        "clause",
        p=2,
        section=h,
        section_path=[h],
        review_reasons=["missing_section_parent"],
        status="review",
    )
    us = [u0, u1, u2, u3, u4]
    a = {"units": us, "document_sha256": "a" * 64}
    g = {
        "cleaner_mode": "v2",
        "groups": [
            {
                "id": 1,
                "family": "missing_section_parent",
                "risk": "medium",
                "unit_ids": [u4["id"]],
                "locations": [{"page_idx": 1, "block_idx": 4}],
            }
        ],
        "semantic_digest": fingerprint(a),
        "purposes": {"rag": {"scope": [u4["id"]], "decision": "review"}},
    }
    report = {
        "gate": g,
        "document_sha256": "a" * 64,
        "result_sha256": "b" * 64,
        "pages": 2,
        "source_verified": True,
    }
    pages = [CODE + TITLE, CODE + TITLE + u4["text"]]
    chunks = p1_chunks(a, report, TITLE + ".pdf", pages, stage="P1-B3")
    assert len(chunks) == 1 and chunks[0].units[0].id == u4["id"]
    exported = chunks[0].export()
    assert (
        TrialChunk.model_validate(
            {k: exported[k] for k in TrialChunk.model_fields}
        ).export()
        == exported
    )
    # Strict RagChunk contract MUST still reject TrialChunk & review-status units!
    with pytest.raises(ValidationError):
        RagChunk.model_validate({k: exported[k] for k in TrialChunk.model_fields})


def test_real_p1_sandbox():
    import json

    from scripts import m7_trial
    from scripts.m7_p1 import OUT, TMP, load

    if not (TMP / "r2-148.jsonl").exists():
        pytest.skip("Requires the offline P1 replay")
    units = load(OUT / "单元.csv")
    docs = load(OUT / "文档.csv")
    groups = load(OUT / "列表组.csv")
    assert len(docs) == 135 and len(units) == 13650
    # Zero-leakage on 34 known defects, 5 cover OCR defects, 6 blocks, and Doc 39 Table 83.
    assert all(x["P1-B3"] == "0" for x in load(OUT / "整篇反例.csv"))
    for row in load(OUT / "逐项测漏.csv"):
        if row["专项判定"] in m7_trial.DEFECT | {"证据不足", "源文档问题"}:
            assert row["P1-B3"] == "0", row

    chunk_by_uid = {}
    for doc in docs:
        n = doc["编号"]
        expected = [u["单元ID"] for u in units if u["编号"] == n and u["P1-B3"] == "1"]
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
            for u in chunk.units:
                chunk_by_uid[(n, u.order)] = chunk.chunk_id
            actual.extend(u.id for u in chunk.units)
        assert expected == actual and len(actual) == int(doc["P1-B3"])

    # Every admitted atomic list group MUST stay intact in one single TrialChunk.
    for g in groups:
        ords = [int(x) for x in g["顺序序列"].split()]
        cids = {chunk_by_uid[(g["编号"], o)] for o in ords}
        assert len(cids) == 1 and next(iter(cids)) == g["切块ID"]
