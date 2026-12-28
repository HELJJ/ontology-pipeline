"""Offline unit tests for O3 candidate v3.3.2 general fixes, replay, and counterfactual check."""

import re

import pytest

from scripts import o3_candidate as v31
from scripts import o3_candidate_v4 as v4

v = v4.v
rt = v4.rt


@pytest.fixture
def cached_inputs(monkeypatch):
    if not (rt.OUT / "all.jsonl").exists() or not (v.OUT / "sample.jsonl").exists():
        pytest.skip("local caches absent")

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected upstream or network call")

    monkeypatch.setattr(v, "load", forbidden)
    monkeypatch.setattr(v4.httpx.Client, "post", forbidden)
    monkeypatch.setattr(v4.httpx.Client, "send", forbidden)
    monkeypatch.setattr(v4.httpx.Client, "stream", forbidden)
    return v31.load_cached_inputs()


def test_input_normalization_preserves_provenance_and_business_numbers(cached_inputs):
    scoped_ns = []
    for n, x in cached_inputs.items():
        m = v4.annotate(x)
        item = v4.prompt_item(x)
        # Raw provenance preserved in local annotation; leading chapter digits stripped from prompt.
        assert m["原始章名"] == x["evidence"]["section_path"][0]
        assert not re.match(r"^\d", m["章名"])
        assert not re.match(r"^\d+\.\d+", item["允许分句"])
        assert item["允许分句"] in x["evidence"]["quote"]
        assert "章" not in item
        if "限定章名" in item:
            scoped_ns.append(n)
            assert not re.search(r"\d", item["限定章名"])

    # Only generic unqualified objects (台车, 混凝土浇筑) get 限定章名.
    assert sorted(scoped_ns) == [77, 103]

    # All business numbers in numeric & source clauses are preserved verbatim.
    for n, expected_num in [
        (82, "70%"),
        (101, "9 m～12 m"),
        (102, "10 mm"),
        (107, "5.0 cm～8.0 cm"),
        (112, "2.2 m"),
        (113, "1.0 m"),
        (56, "JTG/T 3660"),
        (47, "JTG/T 3660"),
    ]:
        assert expected_num in v4.prompt_item(cached_inputs[n])["允许分句"]

    # Special/exception clause excluded from A101 prompt_item allowed clause & listed in 禁止特例.
    item101 = v4.prompt_item(cached_inputs[101])
    assert "黄土隧道" not in item101["允许分句"]
    assert "1200" not in item101["允许分句"]
    assert set(item101["禁止特例"]) == {"黄土隧道", "平曲线半径小于"}

    # Single-goal annotation on purpose-governed joint actions (A059).
    item59 = v4.prompt_item(cached_inputs[59])
    assert item59["单一目标"] == "防止发生偏位"
    assert item59["目标"] == "围绕防止发生偏位的联合措施"

    # Negative enumeration flag on A054; verbatim stage & empty modals on A076.
    assert v4.prompt_item(cached_inputs[54])["否定列举"] is True
    assert v4.prompt_item(cached_inputs[76])["必含阶段"] == ["施工前"]
    assert v4.prompt_item(cached_inputs[76])["允许语气"] == []


def test_new_general_validator_guards(cached_inputs):
    # 1) Awkward question catches A110 false pass automatically.
    x110 = cached_inputs[110]
    bad_110 = v4.check(
        {
            "n": 110,
            "target": "堵头模板安装",
            "question": "堵头模板安装应拼缝如何？",
            "anchor": "拼缝",
            "answer": "严密不漏浆",
        },
        x110,
    )
    assert "awkward question" in bad_110["errors"]
    ok_110 = v4.check(
        {
            "n": 110,
            "target": "堵头模板安装",
            "question": "堵头模板安装应达到什么要求？",
            "anchor": "堵头模板安装",
            "answer": "拼缝严密不漏浆、支撑牢固",
        },
        x110,
    )
    assert not ok_110["errors"]

    # 2) Missing modality catches dropped 宜 on A107.
    x107 = cached_inputs[107]
    bad_107 = v4.check(
        {
            "n": 107,
            "target": "设计衬砌轮廓线",
            "question": "放样时将设计衬砌轮廓线扩大多少？",
            "anchor": "设计衬砌轮廓线",
            "answer": "5.0 cm～8.0 cm",
        },
        x107,
    )
    assert "missing modality" in bad_107["errors"]
    ok_107 = v4.check(
        {
            "n": 107,
            "target": "设计衬砌轮廓线",
            "question": "放样时宜将设计衬砌轮廓线扩大多少？",
            "anchor": "设计衬砌轮廓线",
            "answer": "5.0 cm～8.0 cm",
        },
        x107,
    )
    assert not ok_107["errors"]

    # 3) Answer leak catches leaking defect name in A054 question.
    x54 = cached_inputs[54]
    bad_54 = v4.check(
        {
            "n": 54,
            "target": "钢筋表面",
            "question": "钢筋表面应满足哪些削弱钢筋截面伤痕状态？",
            "anchor": "钢筋表面",
            "answer": "无削弱钢筋截面伤痕、无污染、无锈蚀",
        },
        x54,
    )
    assert "answer leak" in bad_54["errors"]
    ok_54 = v4.check(
        {
            "n": 54,
            "target": "钢筋表面",
            "question": "钢筋表面应满足什么状态要求？",
            "anchor": "钢筋表面",
            "answer": "无削弱钢筋截面伤痕、无污染、无锈蚀",
        },
        x54,
    )
    assert not ok_54["errors"]

    # 4) Joint goal catches answering goal phrase itself on A059.
    x59 = cached_inputs[59]
    bad_59 = v4.check(
        {
            "n": 59,
            "target": "围绕防止发生偏位的联合措施",
            "question": "预埋件钢筋应防止发生什么？",
            "anchor": "预埋件钢筋",
            "answer": "防止发生偏位",
        },
        x59,
    )
    assert "joint goal" in bad_59["errors"]
    ok_59 = v4.check(
        {
            "n": 59,
            "target": "围绕防止发生偏位的联合措施",
            "question": "预埋件钢筋应如何防止发生偏位？",
            "anchor": "预埋件钢筋",
            "answer": "预埋准确，固定牢固",
        },
        x59,
    )
    assert not ok_59["errors"]


def test_full_offline_replay_history_immutability_and_plan(cached_inputs):
    before = v4.all_history_snapshot()
    summary = v4.replay_all()
    assert v4.all_history_snapshot() == before
    assert summary["history_verified"] == before
    assert summary["plan_key"] == v.read(v4.PLAN)["key"]

    # v1 and v2 regression unchanged (zero unintended regressions).
    assert summary["v1"]["before"] == summary["v1"]["after"]
    assert summary["v1"]["after_vs_ref"]["false_pass_count"] == 0
    assert summary["v1"]["after_vs_ref"]["false_reject_count"] == 0
    assert summary["v2"]["before"] == summary["v2"]["after"]

    # v3 original & v3 merged: single false pass (A110) eliminated -> 0 false pass, 0 false reject.
    assert summary["v3_original"]["before_vs_ref"]["false_pass"] == [110]
    assert summary["v3_original"]["after_vs_ref"]["false_pass"] == []
    assert summary["v3_original"]["after_vs_ref"]["false_reject"] == []

    assert summary["v3_merged"]["before_vs_ref"]["false_pass"] == [110]
    assert summary["v3_merged"]["after_vs_ref"]["false_pass"] == []
    assert summary["v3_merged"]["after_vs_ref"]["false_reject"] == []
    assert summary["v3_merged"]["after"]["sample"] == {"pass": 8, "reject": 12}
    assert summary["v3_merged"]["after"]["all"] == {"pass": 13, "reject": 18}
    assert summary["v3_merged"]["root_causes_all"] == {
        "usable": 13,
        "input_induced": 9,
        "model_error": 4,
        "validator_false_pass": 1,
        "multiple_issues": 4,
    }
    assert summary["v3_merged"]["root_causes_sample"] == {
        "usable": 8,
        "input_induced": 6,
        "model_error": 2,
        "validator_false_pass": 1,
        "multiple_issues": 3,
    }
    # Separate counterfactual simulation: stripping ONLY chapter prefix gives 14/20 (<16/20).
    assert summary["v3_merged"]["counterfactual_strip_prefix_only"]["sample"] == {
        "pass": 14,
        "reject": 6,
    }
    assert summary["v3_merged"]["counterfactual_strip_prefix_only"]["all"] == {
        "pass": 22,
        "reject": 9,
    }
    assert summary["v4_budget_estimate"]["total_bytes"] < 36281
    assert summary["v4_budget_estimate"]["cny_hard_cap_low_high"][1] < 3
