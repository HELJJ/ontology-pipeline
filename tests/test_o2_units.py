"""Archive-independent checks using excerpts from the four pilot records."""

from types import SimpleNamespace

import pytest

from src.ontology.scope.archive import read_archive, table_context
from src.ontology.scope.bindings import branches, examples
from src.ontology.scope.candidates import candidates


def unit(text, table=False):
    return SimpleNamespace(
        quote=text,
        unit_id="sample",
        id="ev-test",
        document_sha256="local",
        section_path=("正文",),
        fact_status="normative_source",
        table_context=table_context(text, "") if table else None,
    )


def propose(e):
    return candidates(
        [(e, None, "guaranteed")],
        SimpleNamespace(
            terms_and_keywords={},
            document_types={"local": SimpleNamespace(basis="test")},
        ),
        [
            dict(
                b,
                unit_id=e.unit_id,
                id=i,
                evidence_ids=[],
                inspection=b.get("inspection", []),
            )
            for i, b in enumerate(examples(e))
        ],
    )


def test_subitem_isolation_and_removal():
    # A119, excerpts from two contiguous rows.
    text = "表 8（续）<table><tbody><tr><td>序号</td><td>控制要素</td><td>控制指标</td></tr><tr><td>3</td><td>混凝土浇筑</td><td>6.拌和后的混凝土，在温暖干燥条件下一般要求在1 h内使用完毕，低温湿润条件下一般要求在2 h内使用完毕，已经达到初凝的混凝土，不得重新搅拌使用；</td></tr><tr><td>4</td><td>混凝土脱模、养生</td><td>1.不承受荷载的拱墙混凝土强度应达到5MPa或达到设计要求的拆模强度后方可拆模；</td></tr></tbody></table>"
    e = unit(text, True)
    a, b, c, d = list(examples(e))
    assert (a["condition"], a["value"], b["condition"], b["value"]) == (
        "在温暖干燥条件下",
        "1",
        "低温湿润条件下",
        "2",
    )
    assert (
        c["polarity"] == "prohibition"
        and c["comparator"] is None
        and c["row"] != d["row"]
    )
    assert (
        "后方可" in d["raw"]
        and "或" in d["raw"]
        and d["value"] == "5"
        and d["prerequisite"]["logic"] == "OR"
    )
    _, links = propose(e)
    assert all("强度" not in y for _, _, _, x, y, *_ in links if "不得" in x)
    assert any(y == "重新搅拌使用" for _, _, _, _, y, *_ in links)
    _, without = propose(unit(text.replace(c["raw"], ""), True))
    assert not any(y == "重新搅拌使用" for _, _, _, _, y, *_ in without)


def test_header_and_predicate_perturbation():
    # Move a real metric name into the header band to probe new header recall.
    text = "表 3 衬砌钢筋实测项目<table><tr><td>序号</td><td>检查项目</td></tr></table>"
    assert not propose(unit(text, True))[0]
    mentions, _ = propose(unit(text.replace("检查项目", "钢筋保护层厚度（mm）"), True))
    assert mentions[0][:2] == ("指标", "钢筋保护层厚度（mm）")
    clause = "——二衬台车应具备隧道二次衬砌拱墙混凝土一次浇筑功能；"
    for predicate in ("具备", "支持"):
        _, links = propose(unit(clause.replace("具备", predicate)))
        assert [verb for _, verb, *_ in links if verb in ("具备", "支持")] == [
            predicate
        ]


def test_no_equipment_name_edges_or_position_inheritance():
    assert not propose(
        unit("拱架安装机、湿喷机械手、混凝土滑模摊铺机、自行式仰拱栈桥")
    )[1]
    a, b = branches(
        "两侧混凝土灌注面高差宜控制在 1.0 m以内，同一侧混凝土浇筑面高差不大于 0.5 m。"
    )
    assert a["modality"] == "宜" and b["modality"] is None


def test_reject_layout_before_archive_open(tmp_path, monkeypatch):
    from pathlib import Path

    def guard(path):
        assert path.name == "locations.json"
        return b"{}"

    monkeypatch.setattr(Path, "read_bytes", guard)
    with pytest.raises(ValueError, match="locator digest"):
        read_archive(tmp_path, [])


def test_headerless_continuation_uses_only_matching_parent():
    parent = unit(
        "表 10 拱墙衬砌混凝土实测项目<table><tr><td>序号</td><td>检查项目</td><td>规定值或允许偏差</td><td>检查频率</td><td>检查方法</td></tr></table>",
        True,
    )
    parent.id = "parent"
    continued = unit(
        "表 10（续）<table><tr><td>8</td><td>中间偏差（mm）</td><td>≤20 mm</td><td>每模检查2个断面</td><td>卷尺、全站仪、经纬仪</td></tr></table>",
        True,
    )
    (item,) = examples(continued, parent=parent)
    assert (item["row"], item["subject_evidence_id"], item["value"], item["unit"]) == (
        1,
        "parent",
        "20",
        "mm",
    )
    parent.document_sha256 = "unrelated"
    with pytest.raises(ValueError, match="unrelated"):
        list(examples(continued, parent=parent))


def test_open_column_retains_reason():
    from src.ontology.scope.candidates import boundary_proposals

    e = unit(
        "表 8（续）<table><tr><td>序号</td><td>控制要素</td><td>控制指标</td></tr><tr><td>5</td><td>带模注浆</td><td>注浆结束后，灌浆管孔应封堵密实。</td></tr></table>",
        True,
    )
    proposals = list(
        boundary_proposals(
            [(e, SimpleNamespace(zones=[]), "guaranteed")],
            SimpleNamespace(terms_and_keywords={}),
        )
    )
    assert {p["candidate"] for p in proposals} == {"控制要素", "控制指标"}
    assert all(p["reason"] and not p["merge_role"] for p in proposals)


def test_alternative_gate_wording_and_boundary():
    check, use = branches("材料和设备必须开展检查，检查合格后才可进场。")
    assert check["modality"] == "必须" and check["parameter_or_action"] == "检查"
    assert use["modality"] == "后才可" and use["parameter_or_action"] == "进场"
    assert (
        check["objects"]
        == use["objects"]
        == [{"noun": "材料", "role": "材料"}, {"noun": "设备", "role": "设备"}]
    )
    assert not list(branches("设备应进行验收。合格后方可使用。"))
    (location,) = branches("作业区边界线宜设置反光标识。")
    assert (
        location["location"] == "作业区边界线" and location["subject_role"] == "pending"
    )


def test_modal_and_pointer_variants():
    import re

    from src.ontology.scope.o1_lite_contract import MODAL, SIGNALS
    from src.ontology.scope.rules_drafter import table_navigation

    assert re.findall(MODAL, "供应相应设备，台车应符合对应要求，适应现场。") == ["应"]
    assert re.findall(SIGNALS["condition"], "应当及时处理，当出现偏移时应调整。") == [
        "当出现偏移时"
    ]
    assert table_navigation("检查方法详见表 15。")
    assert not table_navigation("应进行检测，检查方法见表 15。")
    assert not table_navigation("浇筑前检查项目见表 15。")


def test_homographs_and_compounds():
    import re

    from src.ontology.scope.o1_lite_contract import MODAL

    assert (
        re.findall(
            MODAL,
            "施工前应对纵向施工缝进行凿毛处理，过程中应对称浇筑，间隙应用喷射混凝土填充密实",
        )
        == ["应"] * 3
    )
    assert (
        re.findall(
            MODAL,
            "应用最广泛、围岩应力释放前、采取应急处置措施、因地制宜、适宜、不得不停止通行",
        )
        == []
    )
    assert re.findall(MODAL, "不应、不宜、应当、方可、禁止、不得、应不低于") == [
        "不应",
        "不宜",
        "应当",
        "方可",
        "禁止",
        "不得",
        "应",
    ]
    assert (
        re.findall(
            MODAL, "应对风险、应用范围、应变监测、响应、相应、适应、感应、供应、对应"
        )
        == []
    )
    assert re.findall(MODAL, "应对材料开展检查，应用砂浆封堵，应对称安装") == ["应"] * 3


def test_reference_identity_and_year():
    import re

    from src.ontology.scope.references import REF, canonical, resolve

    key = canonical("DB 62/T 4970—2024")
    assert key == canonical("DB62/T 4970-2024") == canonical("DB62/T 4970 | 2024")
    assert canonical("JGJ46") == canonical("JGJ 46")
    assert not re.search(REF, "DB61") and not re.search(REF, "DB 62")
    assert resolve(key, key, {key})[0] == "self"
    assert resolve(key, "", {key})[0] == "present"
    assert resolve("DB62/T4970-2023", key, {key})[0] == "missing"
    assert resolve("DB62/T4970", key, {key})[0] == "unknown"
