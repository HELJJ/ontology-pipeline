"""Offline audit tests for the single executed Round 4 run (o3_trial_v4 / o3.3.2)."""

import pytest

from scripts import o3_candidate_v4 as v4
from scripts import o3_round4 as r4

v = r4.v


def test_round4_offline_audit(monkeypatch):
    if not (r4.OUT / "checkpoint.json").exists():
        pytest.skip("local o3_trial_v4 checkpoint absent")

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected network access during offline Round 4 audit")

    monkeypatch.setattr(r4.q.httpx.Client, "post", forbidden)
    monkeypatch.setattr(r4.q.httpx.Client, "stream", forbidden)

    before_hist = v4.all_history_snapshot()
    summary = r4.audit(r4.OUT)
    assert v4.all_history_snapshot() == before_hist
    assert summary["plan_key"] == v.read(v4.PLAN)["key"]
    assert summary["batches_total"] == 20
    assert summary["batches_attempted"] == 20
    assert summary["batches_succeeded"] == 20
    assert summary["attempts_total"] == 20
    assert summary["attempts_failed"] == 0
    assert summary["pause"] is None
    assert summary["delivery_counts"] == {"responded_ok": 20}
    assert summary["retry_cost"]["attempts"] == 0
    assert summary["total_cost"]["unmetered"] == 0
    assert summary["sample_verdicts"] == {"usable": 13, "abstain": 1, "reject": 6}
    assert summary["all_verdicts"] == {"usable": 24, "abstain": 1, "reject": 6}
    assert summary["location_all_ok"] is True
    assert summary["meets_threshold"] is False
    assert summary["candidates_count"] == 0


def test_round4_blocks_second_run(tmp_path, monkeypatch):
    monkeypatch.setattr(r4, "OUT", tmp_path)
    v.save(tmp_path / "timing.json", {"wall_seconds": 1.0})
    with pytest.raises(ValueError, match="already executed"):
        r4.run_once(tmp_path)
