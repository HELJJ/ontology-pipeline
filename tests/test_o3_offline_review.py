"""Cache-only regression. Do not open the upstream snapshot or make a request."""

import pytest

from scripts import o3_offline_review as review

rt = review.rt
v = rt.v1


@pytest.fixture
def batch(monkeypatch):
    if not (rt.OUT / "all.jsonl").exists() or not (v.OUT / "sample.jsonl").exists():
        pytest.skip("local caches absent")

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected upstream/network access")

    monkeypatch.setattr(v, "load", forbidden)
    monkeypatch.setattr(v.httpx.Client, "post", forbidden)
    return review.replay()


def test_old_and_new(batch):
    rows, states = batch
    assert len(rows) == 62
    assert [
        (x["version"], x["n"]) for x in rows if x.get("before") != x.get("after")
    ] == [("v2", 101), ("v2", 80)]
    assert {(x["version"], x["n"]) for x in rows if x.get("review")} == {
        ("v1", 54),
        ("v2", 54),
        ("v2", 59),
    }
    assert states["设备"]["state"] == "exhausted"
    assert sum(x["state"] == "completed" for x in states.values()) == 6
    for ver, empty, passed in [("v1", 1, 22), ("v2", 5, 22)]:
        counts = review.metrics([x for x in rows if x["version"] == ver])
        assert counts["empty"] == empty
        assert counts["after_pass"] == passed


def test_branches_and_currency(batch):
    rows, _ = batch
    lookup = {(x["version"], x["n"]): x for x in rows}
    assert "unresolved branches" in lookup["v1", 101]["after"]
    assert not lookup["v2", 101]["after"]
    assert "currency intent" in lookup["v2", 80]["after"]
    assert not lookup["v1", 80]["after"]
    assert "added modality" in lookup["v2", 76]["after"]


def test_recovery_stops(batch, monkeypatch, tmp_path):
    _, states = batch
    logs = v.read(rt.OUT / "calls" / (states["设备"]["hash"] + ".json"))
    assert rt.recovery_state(logs[:2]) == "retry"
    assert rt.recovery_state(logs) == "exhausted"
    assert not any("http" in x or "usage" in x for x in logs)
    seeds = {x["n"]: x["evidence"] for x in review.lines(rt.OUT / "all.jsonl")}
    monkeypatch.setattr(rt, "OUT", tmp_path)
    v.save(tmp_path / "calls" / (states["设备"]["hash"] + ".json"), logs)
    assert rt.call("设备", rt.request("设备", seeds), None) == logs
