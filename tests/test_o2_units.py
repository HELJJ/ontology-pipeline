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
    assert "后方可" in d["raw"] and "或" in d["value"]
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
