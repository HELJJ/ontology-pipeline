"""Offline unit tests for O3 candidate pre-annotation, adopted boundary rules, and batching."""

from collections import Counter

import pytest

from scripts import o3_candidate as cand

v = cand.v
rt = cand.rt


@pytest.fixture
def cached_inputs(monkeypatch):
    if not (rt.OUT / "all.jsonl").exists() or not (v.OUT / "sample.jsonl").exists():
        pytest.skip("local caches absent")

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected upstream or network call")

    monkeypatch.setattr(v, "load", forbidden)
    monkeypatch.setattr(cand.httpx.Client, "post", forbidden)
    monkeypatch.setattr(cand.httpx.Client, "send", forbidden)
    monkeypatch.setattr(cand.httpx.Client, "stream", forbidden)
    return cand.load_cached_inputs()


def test_full_62_slot_replay_and_history_immutability(cached_inputs):
    before = cand.snapshot()
    results, plan = cand.replay()
    assert cand.snapshot() == before
    assert plan == v.read(cand.PLAN)
    assert plan["history"] == before
    assert len(results) == 62
    assert sum(r["state"] == "empty" for r in results) == 6

    expected_counts = {
        ("v1", False): (
            Counter(pass_=21, reject=8, empty=1, abstain=1),
            [58, 76, 77, 60, 103, 110, 114, 101],
        ),
        ("v1", True): (Counter(pass_=14, reject=5, abstain=1), [58, 76, 103, 110, 114]),
        ("v2", False): (
            Counter(pass_=20, reject=6, empty=5),
            [76, 77, 54, 59, 114, 80],
        ),
        ("v2", True): (Counter(pass_=13, reject=4, empty=3), [76, 54, 59, 80]),
    }
    for (ver, sample_only), (exp_ctr, exp_rej) in expected_counts.items():
        subset = [
            r
            for r in results
            if r["version"] == ver and (not sample_only or r["sample"])
        ]
        got_ctr = Counter(r["state"] for r in subset)
        exp_clean = {k.rstrip("_"): val for k, val in exp_ctr.items()}
        assert dict(got_ctr) == exp_clean
        assert [r["n"] for r in subset if r["state"] == "reject"] == exp_rej

    # Every passed non-currency item must have exact verbatim dual-column answers and offsets.
    for r in results:
        if r["state"] == "pass":
            ev = cached_inputs[r["n"]]["evidence"]
            assert ev["quote"][slice(*r["quote_span"])] == r["quote_answer"]
            assert ev["source_text"][slice(*r["source_span"])] == r["quote_answer"]
            assert r["display_answer"] in ev["quote"]
        elif r["state"] == "abstain":
            assert r["display_answer"] == "unknown"
            assert r["metadata"] == cand.CURRENCY_SOURCE


def test_adopted_boundary_negative_enumeration(cached_inputs):
    x = cached_inputs[54]
    # Legacy replay: complete negative state clause passes, truncated fails.
    ok_legacy = cand.check(
        {
            "n": 54,
            "question": "钢筋表面应无哪些缺陷？",
            "anchor": "钢筋表面",
            "answer": "无削弱钢筋截面伤痕、无污染、无锈蚀",
        },
        x,
        legacy=True,
    )
    assert not ok_legacy["errors"]
    assert ok_legacy["quote_answer"] == "无削弱钢筋截面伤痕、无污染、无锈蚀"
    assert ok_legacy["display_answer"] == "钢筋表面应无削弱钢筋截面伤痕、无污染、无锈蚀"

    bad_trunc = cand.check(
        {
            "n": 54,
            "question": "钢筋表面应无哪些缺陷？",
            "anchor": "钢筋表面",
            "answer": "削弱钢筋截面伤痕、无污染、无锈蚀",
        },
        x,
        legacy=True,
    )
    assert "negative list" in bad_trunc["errors"]

    # Strict candidate mode additionally requires a neutral question stem.
    ok_cand = cand.check(
        {
            "n": 54,
            "target": "钢筋表面",
            "question": "钢筋表面应满足什么状态要求？",
            "anchor": "钢筋表面",
            "answer": "无削弱钢筋截面伤痕、无污染、无锈蚀",
        },
        x,
    )
    assert not ok_cand["errors"]
    assert ok_cand["display_answer"] == "钢筋表面应无削弱钢筋截面伤痕、无污染、无锈蚀"

    bad_double_neg = cand.check(
        {
            "n": 54,
            "target": "钢筋表面",
            "question": "钢筋表面应无哪些缺陷？",
            "anchor": "钢筋表面",
            "answer": "无削弱钢筋截面伤痕、无污染、无锈蚀",
        },
        x,
    )
    assert "negative question" in bad_double_neg["errors"]


def test_adopted_boundary_joint_actions(cached_inputs):
    x = cached_inputs[59]
    ok = cand.check(
        {
            "n": 59,
            "target": "防止发生偏位",
            "question": "预埋件钢筋应如何防止发生偏位？",
            "anchor": "预埋件钢筋",
            "answer": "预埋准确，固定牢固",
        },
        x,
    )
    assert not ok["errors"]
    assert ok["quote_answer"] == ok["display_answer"] == "预埋准确，固定牢固"

    bad = cand.check(
        {
            "n": 59,
            "target": "防止发生偏位",
            "question": "预埋件钢筋应如何预埋和固定？",
            "anchor": "预埋件钢筋",
            "answer": "预埋准确，固定牢固",
        },
        x,
    )
    assert "joint goal" in bad["errors"]


def test_adopted_boundary_general_condition_and_numeric(cached_inputs):
    x101 = cached_inputs[101]
    ok_101 = cand.check(
        {
            "n": 101,
            "target": "拱墙衬砌模板台车的长度",
            "question": "拱墙衬砌模板台车的长度一般为多少？",
            "anchor": "拱墙衬砌模板台车的长度",
            "answer": "9 m～12 m",
        },
        x101,
    )
    assert not ok_101["errors"]
    assert ok_101["quote_answer"] == "9 m～12 m"
    assert ok_101["display_answer"] == "拱墙衬砌模板台车的长度一般为 9 m～12 m"

    # Missing general condition in question must be rejected.
    bad_no_general = cand.check(
        {
            "n": 101,
            "target": "拱墙衬砌模板台车的长度",
            "question": "拱墙衬砌模板台车的长度为多少？",
            "anchor": "拱墙衬砌模板台车的长度",
            "answer": "9 m～12 m",
        },
        x101,
    )
    assert "parameter/value/condition" in bad_no_general["errors"]

    # Partial range value must be rejected.
    bad_partial = cand.check(
        {
            "n": 101,
            "target": "拱墙衬砌模板台车的长度",
            "question": "拱墙衬砌模板台车的长度一般为多少？",
            "anchor": "拱墙衬砌模板台车的长度",
            "answer": "9 m",
        },
        x101,
    )
    assert bad_partial["errors"]

    # Special/exception branch with digits must be rejected.
    bad_exception = cand.check(
        {
            "n": 101,
            "target": "拱墙衬砌模板台车的长度",
            "question": "黄土隧道及平曲线半径小于1200m的隧道台车长度不应大于多少？",
            "anchor": "台车长度",
            "answer": "9 m",
        },
        x101,
    )
    assert "digits" in bad_exception["errors"]

    # Comparator verification on A102: wrong comparator or omitted comparator rejected.
    x102 = cached_inputs[102]
    bad_comp = cand.check(
        {
            "n": 102,
            "target": "拱墙衬砌台车面板厚度",
            "question": "拱墙衬砌台车面板厚度不大于多少？",
            "anchor": "拱墙衬砌台车面板厚度",
            "answer": "10 mm",
        },
        x102,
    )
    assert "parameter/value/condition" in bad_comp["errors"]

    bad_drop_comp = cand.check(
        {
            "n": 102,
            "target": "拱墙衬砌台车面板厚度",
            "question": "拱墙衬砌台车面板厚度是多少？",
            "anchor": "拱墙衬砌台车面板厚度",
            "answer": "10 mm",
        },
        x102,
    )
    assert "parameter/value/condition" in bad_drop_comp["errors"]

    # Comparator carried in answer with neutral question passes jointly.
    ok_comp_in_ans = cand.check(
        {
            "n": 102,
            "target": "拱墙衬砌台车面板厚度",
            "question": "拱墙衬砌台车面板厚度要求是多少？",
            "anchor": "拱墙衬砌台车面板厚度",
            "answer": "不小于 10 mm",
        },
        x102,
    )
    assert not ok_comp_in_ans["errors"]
    assert ok_comp_in_ans["display_answer"] == "拱墙衬砌台车面板厚度不小于 10 mm"


def test_adopted_boundary_currency(cached_inputs):
    x80 = cached_inputs[80]
    ok = cand.check(
        {
            "n": 80,
            "target": "标准现行性",
            "question": "规定仰拱衬砌横向施工缝与填充混凝土横向施工缝宜错开设置的标准是否仍然现行？",
            "anchor": "仰拱衬砌横向施工缝",
            "answer": "unknown",
        },
        x80,
    )
    assert not ok["errors"]
    assert ok["display_answer"] == "unknown"
    assert ok["metadata"] == cand.CURRENCY_SOURCE

    bad_content = cand.check(
        {
            "n": 80,
            "target": "标准现行性",
            "question": "仰拱衬砌横向施工缝与填充混凝土横向施工缝错开设置的现行规定是什么？",
            "anchor": "仰拱衬砌横向施工缝",
            "answer": "unknown",
        },
        x80,
    )
    assert "currency intent/metadata" in bad_content["errors"]

    bad_meta = cand.check(
        {
            "n": 80,
            "target": "标准现行性",
            "question": "规定仰拱衬砌横向施工缝与填充混凝土横向施工缝宜错开设置的标准是否仍然现行？",
            "anchor": "仰拱衬砌横向施工缝",
            "answer": "unknown",
        },
        {**x80, "currency": "current"},
    )
    assert "currency intent/metadata" in bad_meta["errors"]


def test_locate_disambiguation_modality_stage_and_scope(cached_inputs):
    # Duplicate substring inside allowed range -> ambiguous answer span.
    span, err = cand.locate("甲宜设甲", "甲", [0, 4])
    assert span is None and err == "ambiguous answer span"
    # Outside allowed span.
    span, err = cand.locate("前段，后段内容", "后段", [0, 2])
    assert span is None and err == "outside allowed span"
    # Unique inside allowed span.
    span, err = cand.locate("甲，乙甲", "甲", [2, 4])
    assert span == [3, 4] and err is None

    # Modality on A076: added 应 rejected, neutral accepted.
    x76 = cached_inputs[76]
    assert (
        "modality"
        in cand.check(
            {
                "n": 76,
                "target": "仰拱和底板",
                "question": "仰拱和底板施工前应清除哪些杂物？",
                "anchor": "仰拱和底板",
                "answer": "底面虚渣、积水、淤泥等杂物",
            },
            x76,
        )["errors"]
    )
    assert not cand.check(
        {
            "n": 76,
            "target": "仰拱和底板",
            "question": "仰拱和底板施工前清除哪些杂物？",
            "anchor": "仰拱和底板",
            "answer": "底面虚渣、积水、淤泥等杂物",
        },
        x76,
    )["errors"]

    # Scope on A103: unqualified 台车 rejected, chapter-qualified accepted.
    x103 = cached_inputs[103]
    assert (
        "stage/scope"
        in cand.check(
            {
                "n": 103,
                "target": "台车",
                "question": "台车宜采用哪些装置？",
                "anchor": "台车",
                "answer": "分仓布料系统、软搭接装置和智能化端头模板",
            },
            x103,
        )["errors"]
    )
    assert not cand.check(
        {
            "n": 103,
            "target": "台车",
            "question": "拱墙衬砌台车宜采用哪些装置？",
            "anchor": "台车",
            "answer": "分仓布料系统、软搭接装置和智能化端头模板",
        },
        x103,
    )["errors"]

    # Inherited modal on A058 connection.
    x58 = cached_inputs[58]
    assert not cand.check(
        {
            "n": 58,
            "target": "连接对象",
            "question": "仰拱预留钢筋应与什么连接？",
            "anchor": "仰拱预留钢筋",
            "answer": "拱墙钢筋",
        },
        x58,
    )["errors"]


def test_fixed_batching_and_budget_invariants(cached_inputs):
    items = cand.batches()
    assert len(items) == 20
    flat = [n for _, ns in items for n in ns]
    assert len(flat) == len(set(flat)) == 31
    assert set(flat) == set(cached_inputs)
    # Device group (5 slots) split into 3 batches, max 2 items and 1 sample each.
    dev_batches = [ns for g, ns in items if g == "设备"]
    assert dev_batches == [[45, 103], [46, 115], [79]]

    plan = cand.manifest(cached_inputs)
    assert plan == v.read(cand.PLAN)
    budget = cand.estimate_budget(plan)
    assert budget["batch_count"] == 20
    assert budget["slot_count"] == 31
    assert budget["sample_count"] == 20
    assert budget["group_batches"] == {
        "工序": 4,
        "材料": 3,
        "设备": 3,
        "风险": 3,
        "条件限值": 3,
        "来源时效": 3,
        "时效": 1,
    }
    assert budget["cny_hard_cap_low_high"][1] < budget["budget_cny_cap"]
