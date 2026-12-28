"""Offline audit tests for the single executed Round 3 run (o3_trial_v3)."""

import pytest

from scripts import o3_candidate as cand
from scripts import o3_round3 as r3

v = r3.v


def test_round3_offline_audit(monkeypatch):
    if not (r3.OUT / "checkpoint.json").exists():
        pytest.skip("local o3_trial_v3 checkpoint absent")

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected upstream or network access during offline audit")

    monkeypatch.setattr(v, "load", forbidden)
    monkeypatch.setattr(r3.httpx.Client, "post", forbidden)
    monkeypatch.setattr(r3.httpx.Client, "stream", forbidden)

    before = cand.snapshot()
    summary = r3.audit(r3.OUT)
    assert cand.snapshot() == before
    assert summary["plan_key"] == v.read(cand.PLAN)["key"]
    assert summary["batches_total"] == 20
    assert summary["batches_attempted"] == 20
    assert summary["batches_succeeded"] == 14
    assert summary["attempts_total"] == 20
    assert summary["attempts_failed"] == 6
    assert summary["retry_cost"]["attempts"] == 0
    assert summary["sample_verdicts"] == {"usable": 6, "reject": 8, "empty": 6}
    assert summary["all_verdicts"] == {"usable": 9, "reject": 12, "empty": 10}
    assert len(summary["failures"]) == 6
    for fail in summary["failures"]:
        assert fail["http"] == 200
        assert fail["last_phase"] == "receive_response_body.failed"
        assert fail["error"] == "RemoteProtocolError"
        assert fail["write_started"] is True and fail["written"] is True


def test_round3_blocks_second_run(tmp_path, monkeypatch):
    monkeypatch.setattr(r3, "OUT", tmp_path)
    v.save(tmp_path / "timing.json", {"wall_seconds": 1.0})
    with pytest.raises(ValueError, match="already executed"):
        r3.run_once(tmp_path)
