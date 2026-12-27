import pytest

from scripts import o3_retest as o


def test_registered():
    assert o.ordered()[:20] == o.v1.read(o.PLAN)["sample"]
    assert len(set(o.ordered())) == len(o.ordered()) == 31


def test_regression():
    if not o.v1.OUT.exists() or not o.v1.UP.exists():
        pytest.skip("snapshot absent")
    _, s = o.inputs()
    rows = o.regression(s)
    assert len(rows) == 22
    for row in rows:
        assert bool(row["errors"]) == (
            row["old_review"] not in ("ok", "expected_abstention")
        )


def test_no_resample(tmp_path, monkeypatch):
    monkeypatch.setattr(o, "OUT", tmp_path)
    hits = []

    def post(self, url, **kwargs):
        hits.append(url)
        if len(hits) == 1:
            raise o.httpx.RemoteProtocolError("test")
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
    monkeypatch.setattr(o.time, "sleep", lambda n: None)
    for _ in range(2):
        assert len(o.call("test", {}, "test")) == 2
    assert len(hits) == 2


def test_registered_report():
    from scripts import o3_retest_report as report

    if not (o.OUT / "timing.json").exists() or not o.v1.UP.exists():
        pytest.skip("local batch absent")
    ctx, seeds = o.inputs()
    rows, traces, logs = report.inspect(ctx, seeds)
    assert [x["n"] for x in rows[:20]] == o.v1.read(o.PLAN)["sample"]
    assert len(rows) == 31
    assert len(traces) == len({x["cq_id"] for x in rows if x["cq_id"]})
    for x in rows:
        if not x["question"]:
            assert x["verdict"] == "reject" and x["answer_span"] is None
        if x["verdict"] == "usable":
            assert not x["errors"]
            assert (
                x["expected_answer"] == x["evidence"]["quote"][slice(*x["answer_span"])]
            )
        assert x["business_review"] == "pending"
    assert all(t["allowed_doc_shas"] == [seeds[44]["document_sha256"]] for t in traces)
    assert report.costs(logs)["attempts"] == len(logs)
    assert report.costs([x for x in logs if x["attempt"] > 1])["attempts"] == len(
        logs
    ) - len(o.v1.GROUPS)
    p = {x["hop1_query"]: x for x in report.probes(ctx, seeds)}
    assert p["保护层"]["search_status"] == "not_in_seeds"
    assert p["脱空"]["search_status"] == "not_found_in_corpus"
    assert p["衬砌钢筋实测项目"]["hop2_hits"]
