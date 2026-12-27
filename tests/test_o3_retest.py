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
