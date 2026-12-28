"""Structural regression on sealed developer material, without a scoring key."""

import os
from pathlib import Path

import pytest

from stage4.answer import read
from stage4.v4 import regression, replay


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    if not os.environ.get("STAGE4_DEV"):
        pytest.skip("set STAGE4_DEV to the frozen developer check directory")
    base = Path(os.environ["STAGE4_DEV"])
    blind = base / "blind.json"
    previous = base.parent / "v3"
    path = tmp_path_factory.mktemp("v4") / "replay"
    replay.run(blind, path)
    expected = read(Path("stage4/v4/diff.json"))
    assert regression.diff(blind, previous, path, expected["v4"]) == expected
    with pytest.raises(FileExistsError):
        replay.run(blind, path)
    with pytest.raises(ValueError, match="receipt"):
        regression.diff(blind, previous, path, expected["v3"])
    return read(previous / "raw.json"), read(path / "raw.json")


def test_unchanged(result):
    old, new = result
    assert len(old) == len(new) == 41
    assert [i for i, (a, b) in enumerate(zip(old, new, strict=True), 1) if a != b] == [
        9,
        10,
        11,
        23,
    ]


def test_insufficient(result):
    old, new = result
    assert [new[i - 1]["status"] for i in (8, 9, 12, 25)] == [
        "clarify",
        "partial",
        "missing",
        "missing",
    ]
    a = new[8]
    (item,) = a["items"]
    assert item["relation"] == "decision_principle"
    assert all(s in item["quote"] for s in ("宜", "量测反馈", "安全步距"))
    assert "具体" in a["reservation"] and "时点" in a["reservation"]
    assert a["reservation"] == old[8]["items"][0]["reason"]
    assert "稳定后" not in item["quote"]


@pytest.mark.parametrize("row", [10, 23])
def test_purpose(result, row):
    old, new = result
    overview, detail = new[row - 1]["items"]
    assert all(s in overview["quote"] for s in ("承载结构", "安全储备", "美化外观"))
    assert detail["quote"] == old[row - 1]["items"][0]["quote"]
    assert overview["refs"][0]["file"] != detail["refs"][0]["file"]
    assert overview["limit"] and detail["limit"]


def test_method(result):
    old, new = result
    workflow, equipment, setup = new[10]["items"]
    assert all(
        s in workflow["quote"] for s in ("全断面", "绑扎钢筋（如有）", "浇筑模筑混凝土")
    )
    assert equipment["quote"] == old[10]["items"][0]["quote"]
    assert all(
        s in setup["quote"]
        for s in ("放线位置就位", "位置、尺寸、方向、标高、坡度、稳定性")
    )
    assert equipment["refs"][0]["file"] == setup["refs"][0]["file"]


def test_case_limits(result):
    _, new = result
    for row in (14, 28, 30):
        a = new[row - 1]
        assert a["status"] == "partial" and a["reservation"]
        assert (
            a["items"][0]["scope"] == "case"
            and "不证明已经实施" in a["items"][0]["limit"]
        )
    (actor,) = new[14]["items"]
    assert actor["actor"] in actor["quote"] and "改为" in actor["quote"]
    assert all(s in new[29]["items"][0]["quote"] for s in ("钻孔取芯", "压水试验"))
    (joint,) = new[40]["items"]
    assert joint["relation"] == "joint_negative" and len(joint["operands"]) == 2
    assert len({r["id"] for r in joint["refs"]}) == 1
