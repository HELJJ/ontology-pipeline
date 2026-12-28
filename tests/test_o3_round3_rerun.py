"""Offline audit tests for the authorized 6-batch Round 3 single-shot rerun."""

import pytest

from scripts import o3_candidate as cand
from scripts import o3_round3_rerun as rr

v = rr.v


def test_round3_rerun_offline_audit(monkeypatch):
    if not (rr.OUT / "checkpoint.json").exists():
        pytest.skip("local o3_trial_v3_rerun checkpoint absent")

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected upstream or network access during offline audit")

    monkeypatch.setattr(v, "load", forbidden)
    monkeypatch.setattr(rr.httpx.Client, "post", forbidden)
    monkeypatch.setattr(rr.httpx.Client, "stream", forbidden)

    before_hist = rr.history_snapshot()
    summary = rr.audit(rr.OUT)
    assert rr.history_snapshot() == before_hist
    assert summary["plan_key"] == v.read(cand.PLAN)["key"]
    assert summary["target_batches"] == [2, 5, 6, 10, 12, 16]
    assert summary["rerun_batches_total"] == 6
    assert summary["rerun_batches_succeeded"] == 6
    assert summary["rerun_batches_failed"] == 0
    assert summary["remaining_failures"] == []
    assert summary["rerun_cost"]["attempts"] == 6
    assert summary["rerun_cost"]["unmetered"] == 0
    assert summary["combined_cost"]["attempts"] == 26
    assert summary["combined_cost"]["unmetered"] == 6
    assert summary["v3_original_sample_verdicts"] == {
        "usable": 6,
        "reject": 8,
        "empty": 6,
    }
    assert summary["rerun_sample_verdicts"] == {"usable": 2, "reject": 4}
    assert summary["rerun_all_verdicts"] == {"usable": 4, "reject": 6}
    assert summary["merged_sample_verdicts"] == {"usable": 8, "reject": 12}
    assert summary["merged_all_verdicts"] == {"usable": 13, "reject": 18}
    assert summary["merged_meets_threshold"] is False


def test_round3_rerun_blocks_second_run(tmp_path, monkeypatch):
    monkeypatch.setattr(rr, "OUT", tmp_path)
    v.save(tmp_path / "timing.json", {"wall_seconds": 1.0})
    with pytest.raises(ValueError, match="already executed"):
        rr.run_once(tmp_path)
