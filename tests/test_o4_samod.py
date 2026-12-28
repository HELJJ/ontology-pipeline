"""Offline, including on a checkout without any untracked runs."""

from copy import deepcopy

import pytest

from scripts import o4_samod as pilot
from src import samod as s


@pytest.fixture
def bundle():
    answers = pilot.verify(pilot.o3.review.lines(pilot.OUT / "sources.jsonl"))
    model = {
        "ontology": pilot.read(pilot.OUT / "model.jsonld"),
        "queries": pilot.read(pilot.OUT / "queries.json"),
    }
    return answers, model


@pytest.mark.parametrize("n", pilot.LOCK)
def test_against_report(bundle, n):
    answers, m = bundle
    a = answers[n]
    ev = a["evidence"]
    loc = ev["locator"]
    r = next(r for r in s.validate(m, answers) if r["cq_id"] == pilot.LOCK[n])
    report = (pilot.ROOT / "O3-samod-5cq-report.md").read_text("utf8")
    section = report.split("## 二、")[1].split("## 三、")[0]
    block = next(b for b in section.split("### ") if pilot.LOCK[n] in b)
    for token in [
        a["question"],
        ev["quote"],
        r["answer"],
        a["standard_code"],
        "§" + a["clause"],
        ev["id"],
        ev["unit_id"],
        "p" + str(loc["physical_page"]),
        loc["block_path"],
        str(loc["bbox"]),
    ]:
        assert token in block
    for k, span in [
        ("source_span", r["source_span"]),
        ("quote_span", a["quote_span"]),
        ("evidence_span", ev["span"]),
    ]:
        assert f"{k}=[{span[0]}, {span[1]})" in block
    assert r["answer"] == ev["source_text"][slice(*r["source_span"])]
    assert r["answer"] == ev["quote"][slice(*a["quote_span"])]


def test_rebuild_and_all_assertions(bundle):
    answers, m = bundle
    assert s.build(answers) == m
    assert s.validate(m, answers) == pilot.read(pilot.OUT / "results.json")
    graphs = m["ontology"]["@graph"][len(s.tbox()) :]
    ids = set()
    for g in graphs:
        src = g["source"]
        ev = src["evidence"]
        assert ev == next(
            a["evidence"] for a in answers.values() if a["cq_id"] == src["cq_id"]
        )
        assert src["fragment"] == ev["source_text"][slice(*src["source_span"])]
        for _, node in s.walk(g["@graph"][0], ""):
            assert node["@id"].startswith(g["@id"] + ".rule")
            ids.add(node["@id"])
    assert len(ids) == 29
    for q in m["queries"]:
        assert q["constraint"] == {"var": "?constraint", "elem_id": s.RULE}
        assert all(x["elem_id"] in s.OBJECTS | s.DATA for x in q["where"] + q["select"])


def test_no_cross_product(bundle):
    answers, m = bundle
    ontology = m["ontology"]
    q = next(q for q in m["queries"] if q["n"] == 101)
    ((general, _, row),) = s.execute(ontology, q)
    assert (row["operator"], row["lower"], row["upper"], row["unit"]) == (
        "[]",
        9,
        12,
        "m",
    )
    special = next(
        g
        for g in ontology["@graph"]
        if g.get("source", {}).get("source_span") == [30, 65]
    )
    branch = special["@graph"][0]
    assert (branch["operator"], branch["upper"], branch["unit"]) == ("<=", 9, "m")
    assert "lower" not in branch
    condition = branch["applies"]
    assert (
        condition["radiusOperator"],
        condition["radius"],
        condition["radiusUnit"],
    ) == ("<", 1200, "m")
    assert condition["logic"] == "pending"
    # Even a projection shared by both branches cannot leak exception values.
    q = {**q, "select": [{"elem_id": "upper"}]}
    base = [w for w in q["where"] if w["elem_id"] != "applies"]
    for name in (None, "黄土隧道", "平曲线半径小于 1200 m", condition["name"]):
        where = base + ([{"elem_id": "applies", "name": name}] if name else [])
        assert not list(s.execute(ontology, {**q, "where": where}))
    assert [r for _, _, r in s.execute(ontology, q)] == [{"upper": 12}]
    # A second in-scope constraint yields two tuples, never four pairs.
    other = deepcopy(general)
    other["@graph"][0].update(lower=4, upper=6.0)
    ontology["@graph"].append(other)
    q["select"].append({"elem_id": "lower"})
    assert [(r["lower"], r["upper"]) for _, _, r in s.execute(ontology, q)] == [
        (9, 12),
        (4, 6),
    ]
    with pytest.raises(ValueError):
        s.validate(m, answers)


@pytest.mark.parametrize(
    "index,field,bad",
    [
        (0, "operator", "<"),
        (0, "unit", "cm"),
        (0, "upper", 2.3),
        (1, "mode", "应"),
        (2, "mode", "必须"),
        (3, "lower", 8),
        (4, "upper", 12.0),
        (5, "mode", "禁止"),
    ],
)
def test_drift(bundle, index, field, bad):
    answers, m = bundle
    m["ontology"]["@graph"][len(s.tbox()) + index]["@graph"][0][field] = bad
    with pytest.raises(ValueError):
        s.validate(m, answers)


def test_source_and_partition_drift(bundle):
    answers, m = bundle
    m["ontology"]["@graph"][-1]["source"]["evidence"]["locator"]["physical_page"] = 8
    with pytest.raises(ValueError):
        s.validate(m, answers)
    records = pilot.o3.review.lines(pilot.OUT / "sources.jsonl")
    records[0]["cq_registry"]["eval_partition"] = "other"
    with pytest.raises(ValueError):
        pilot.verify(records)


def test_complete_lists_and_alternate_risk_lookup(bundle):
    answers, m = bundle
    distance, mix, device, _, risk = [r["bindings"] for r in s.validate(m, answers)]
    assert (distance["upper"], distance["operator"], distance["unit"]) == (
        2.2,
        "<=",
        "m",
    )
    assert [(c["name"], c["example"]["name"]) for c in mix["coAdd"]] == [
        ("掺和料", "硅粉"),
        ("外加剂", "减水剂"),
    ]
    assert [c["name"] for c in device[s.DEVICE]["requires"]] == [
        "全液压自动行走",
        "满足分仓布料",
    ]
    assert [c["name"] for c in risk["prevent"]] == ["划伤", "刺破", "烧伤"]
    q = m["queries"][-1]
    for term in q["where"]:
        assert [r for _, _, r in s.execute(m["ontology"], {**q, "where": [term]})] == [
            risk
        ]
