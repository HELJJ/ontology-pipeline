import pytest

from scripts import o3_trial as o


def test_scope():
    if not o.UP.exists():
        pytest.skip("pinned snapshot absent")
    _, d, e, r, _, q, _ = o.load()
    s = o.select(d, e, r, q)
    assert len(s) == 31
    assert all(a["m7_status"] == "WARNING" for a in s.values())
    r[s[44]["id"]]["selection"] = "excluded"
    with pytest.raises(ValueError):
        o.select(d, e, r, q)


def test_answer():
    s = {1: {"quote": "示例台车不大于 9 m。"}}
    x = {
        "n": 1,
        "anchor": "台车",
        "question": "示例台车长度限值是多少？",
        "answer": s[1]["quote"],
    }
    assert o.validate(x, [1], s).n == 1
    for change in [
        {"n": 2},
        {"anchor": "钢筋"},
        {"answer": "台车不大于 9 mm。"},
        {"question": "示例台车是否不大于10米？"},
    ]:
        with pytest.raises(ValueError):
            o.validate(x | change, [1], s)


def test_cache(tmp_path, monkeypatch):
    hits = []

    def post(self, url, **kwargs):
        hits.append(url)
        return o.httpx.Response(
            200,
            request=o.httpx.Request("POST", url),
            json={
                "model": "test",
                "id": "test",
                "usage": {},
                "choices": [
                    {"finish_reason": "stop", "message": {"content": '{"rows":[]}'}}
                ],
            },
        )

    monkeypatch.setattr(o.httpx.Client, "post", post)
    s = {n: {"quote": "fixture"} for n in o.GROUPS["工序"]}
    for _ in range(2):
        o.ask("工序", s, "test", tmp_path)
    assert hits == [o.URL]
    s[44]["quote"] = "changed"
    o.ask("工序", s, "test", tmp_path)
    assert len(hits) == 2


def test_gate():
    r = {
        "source_grade": "core",
        "selection": "guaranteed",
        "use": None,
        "statement_status": "normative_source",
    }
    assert o.eligible(r)
    for change in (
        {"source_grade": "quality_pending"},
        {"selection": "excluded"},
        {"use": "reference_only"},
        {"statement_status": "none"},
        {"statement_status": "reference_only"},
    ):
        assert not o.eligible(r | change)


def test_snapshot_trace():
    if not o.UP.exists():
        pytest.skip("snapshot absent")
    ctx = o.load()
    _idx, d, e, r, _refs, q, _c = ctx
    s = o.select(d, e, r, q)
    assert sum(o.eligible(x) for x in r.values()) == 59
    appendix = list(r.values())[553:572]
    assert len(appendix) == 19 and all(
        x["use"] == "reference_only" and not o.eligible(x) for x in appendix
    )
    assert sum(x["statement_status"] == "none" for x in appendix) == 1
    assert o.trace(ctx, s, None, "保护层")["search_status"] == "not_in_seeds"
    assert o.trace(ctx, s, None, "脱空")["search_status"] == "not_found_in_corpus"
    t = o.trace(ctx, s, "test", "环向受力钢筋", s[56]["id"])
    assert t["gap_classification"] == "no_gap"
    assert any(x["ref_canonical"] == "JTG/T3660" for x in t["hop2_expansion_edges"])


def test_downstream():
    if not (o.OUT / "timing.json").exists() or not o.UP.exists():
        pytest.skip("local calls absent")
    ctx = o.load()
    _idx, d, e, r, _refs, q, c = ctx
    s = o.select(d, e, r, q)
    rows, answers, traces, _bad = o.audit(
        ctx, s, {g: o.ask(g, s, None, o.OUT) for g in o.GROUPS}
    )
    assert len(rows) == len(answers) == len(traces) > 0
    for row, a, t in zip(rows, answers, traces):
        assert row["eval_partition"] == "dev_check"
        assert a["evidence"]["id"] in t["full_scan_ids"]
        assert row["two_hop_trace_id"] == t["trace_id"]
        assert a["evidence"]["locator"]["bbox"] and a["clause"]
        assert a["currency"] == "unknown"
        if a["answer_span"]:
            assert (
                a["expected_answer"] == a["evidence"]["quote"][slice(*a["answer_span"])]
            )
        assert set(row["expected_skeleton_classes"]) <= set(c.values())


def test_multivalue():
    if not o.UP.exists():
        pytest.skip("snapshot absent")
    _, d, e, r, _, q, _ = o.load()
    s = o.select(d, e, r, q)
    with pytest.raises(ValueError, match="parameter"):
        o.validate(
            {
                "n": 113,
                "question": "两侧混凝土灌注面高差如何控制？",
                "anchor": "高差",
                "answer": "同一侧混凝土浇筑面高差不大于 0.5 m",
            },
            o.GROUPS["条件限值"],
            s,
        )
    with pytest.raises(ValueError, match="A101"):
        o.validate(
            {
                "n": 101,
                "question": "黄土隧道台车长度限值多少？",
                "anchor": "黄土隧道",
                "answer": "不应大于 9 m",
            },
            o.GROUPS["条件限值"],
            s,
        )
