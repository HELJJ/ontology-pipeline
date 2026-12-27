"""Frozen real evidence regression. Never accesses the independent review files."""

import os
from pathlib import Path

import pytest

from stage4.answer import digest, read
from stage4.v3.compare import compare, verify
from stage4.v3.replay import BLIND, extract, run


@pytest.fixture
def base():
    if not os.getenv("STAGE4_DEV"):
        pytest.skip("set STAGE4_DEV to the frozen 41-question developer directory")
    d = Path(os.environ["STAGE4_DEV"])
    assert digest(d / "blind.json") == BLIND
    return d


@pytest.fixture
def records(base):
    return [(p, extract(p)) for p in read(base / "blind.json")]


def test_seal(base, tmp_path):
    dest = tmp_path / "sealed"
    run(base / "blind.json", dest)
    expected = read(Path("stage4/v3/metrics.json"))
    assert compare(base, base.parent / "v2b", dest, expected["receipt"]) == expected
    with pytest.raises(FileExistsError):
        run(base / "blind.json", dest)
    raw = dest / "raw.json"
    raw.write_bytes(raw.read_bytes() + b" ")
    with pytest.raises(ValueError, match="integrity"):
        compare(base, base.parent / "v2b", dest, expected["receipt"])


def test_actor(records):
    p, a = next((p, a) for p, a in records if "施工方" in p["question"])
    (item,) = a["items"]
    assert a["status"] == "answer"
    assert item["actor"] == "施工单位" and item["actor"] in item["quote"]
    assert all(t in item["quote"] for t in ("双层", "单层", "规格", "间距"))
    assert "漏绑" not in item["quote"]
    verify(p, a)


def test_method(records):
    p, a = next((p, a) for p, a in records if "现场检测" in p["question"])
    (item,) = a["items"]
    assert all(
        t in item["quote"] for t in ("钻孔取芯", "压水试验", "不合格", "重新注浆")
    )
    assert item["scope"] == "case" and a["reservation"] and a["status"] == "partial"
    verify(p, a)


def test_limits(records):
    cases = [(p, a) for p, a in records if "瓦斯浓度" in p["question"]]
    assert len(cases) == 2
    for p, a in cases:
        (item,) = a["items"]
        assert a["status"] == "partial" and a["reservation"]
        assert "不证明已经实施" in item["limit"]
        assert all(t in item["quote"] for t in ("全程监测", "超标", "停工撤人"))
        verify(p, a)


def test_timing(records):
    p, a = next((p, a) for p, a in records if "时机" in p["question"])
    assert a["status"] == "missing" and "触发" in a["items"][0]["reason"]
    assert "quote" not in a["items"][0]
    verify(p, a)
    assert any("何时" in p["question"] and a["status"] == "answer" for p, a in records)


def test_joint_negation(records):
    p, a = next((p, a) for p, a in records if "每次" in p["question"])
    (item,) = a["items"]
    assert item["relation"] == "joint_negative" and len(item["operands"]) == 2
    assert all(t in item["quote"] for t in ["未对每次", *item["operands"]])
    main, actor = item["refs"]
    assert main["id"] == actor["id"] and "公司" in actor["quote"]
    verify(p, a)
    a["items"].append(item)
    with pytest.raises(ValueError, match="replay mismatch"):
        verify(p, a)
