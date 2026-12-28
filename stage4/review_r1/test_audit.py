import csv
import os
from pathlib import Path

import pytest

from stage4.review_r1 import audit


def test_criteria():
    _, rules = audit.decisions()
    assert rules["09"]["target"] == "部分"
    for n, rule in rules.items():
        yes = "1" * len(rule["required"])
        assert audit.satisfies(rule, yes, False)
        assert not audit.satisfies(rule, yes, True)
        assert not audit.satisfies(rule, yes, None)
        with pytest.raises(ValueError):
            audit.satisfies(rule, yes[:-1], False)
        for i in range(len(yes)):
            assert not audit.satisfies(rule, yes[:i] + "0" + yes[i + 1 :], False)
        assert [audit.satisfies(rule, *x) for x in audit.OBSERVED[n]] == [
            n in {"14", "28"},
            n != "09",
        ]


def test_review():
    with (audit.HERE / "scores.csv").open(encoding="utf8") as file:
        rows = list(csv.DictReader(file))
    assert [x["序号"] for x in rows] == [x[0] for x in audit.decisions()[0]]
    assert {x["序号"] for x in rows if x["封存对象变化"] == "是"} == audit.SIX
    answerable = [x for x in rows if x["冻结类别"] == "answer"]
    assert len(answerable) == 37
    for v, full, groups, old, leak, refs, failures in [
        ("v2", 31, 33, 29, 1, 60, {"09", "10", "11", "15", "23", "30", "41"}),
        ("v3", 34, 34, 30, 0, 59, {"09", "10", "11", "23"}),
    ]:
        assert {x["序号"] for x in rows if x[v + "R1达标"] == "0"} == failures
        assert sum(x[v + "R1内容"] == "完整" for x in answerable) == full
        assert sum(x[v + "旧严格内容"] == "完整" for x in answerable) == old
        assert sum(int(x[v + "原组齐"]) for x in answerable) == groups
        assert (
            sum(x[v + "状态"] != x["冻结类别"] for x in rows if x not in answerable)
            == leak
        )
        assert sum(x[v + "支持"] == "是" for x in rows) == 37
        assert (
            sum(
                len(x[v + "引用排名"].split("/"))
                for x in rows
                if x[v + "引用排名"] != "-"
            )
            == refs
        )


def test_reject_changed_input(tmp_path):
    p = tmp_path / "blind.json"
    p.write_bytes(b"[]")
    with pytest.raises(ValueError):
        audit.read(p, audit.BLIND)


@pytest.mark.skipif(
    "QA4_REVIEW" not in os.environ, reason="local sealed papers required"
)
def test_sealed():
    assert audit.render(Path(os.environ["QA4_REVIEW"])) == (
        audit.HERE / "scores.csv"
    ).read_text("utf8")
