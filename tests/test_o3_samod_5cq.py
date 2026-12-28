"""Offline tests for SAMOD 5-CQ selection and 5-dimension verification from Round 4 usable CQs."""

import pytest

from scripts import o3_round4 as r4
from scripts import o3_samod_5cq as samod

v = samod.v


def test_samod_5cq_offline_verification(monkeypatch, tmp_path):
    if not (r4.OUT / "summary.json").exists():
        pytest.skip("local o3_trial_v4 outputs absent")

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected upstream or network call during SAMOD verification")

    monkeypatch.setattr(v, "load", forbidden)
    monkeypatch.setattr(v.httpx.Client, "post", forbidden)
    monkeypatch.setattr(v.httpx.Client, "send", forbidden)
    monkeypatch.setattr(v.httpx.Client, "stream", forbidden)

    before_hist = samod.all_five_history_snapshot()
    summary = samod.run_verification(tmp_path)
    assert samod.all_five_history_snapshot() == before_hist
    assert summary["history_verified"] == before_hist

    # Batch gate conclusion strictly retained (13/20 < 16/20), no blind set, no O4 started.
    assert summary["batch_gate_retained"] == {
        "locked_20_usable": 13,
        "locked_20_abstain": 1,
        "locked_20_reject": 6,
        "threshold": 16,
        "meets_batch_threshold": False,
    }
    assert summary["blind_test_used"] is False
    assert summary["o4_started"] is False

    # 24 usable inventory proves strict prohibition absence (0/24) without force-fitting.
    inv = summary["inventory_24_usable"]
    assert inv["total_usable"] == 24
    assert inv["sample_usable"] == 13
    assert inv["non_sample_usable"] == 11
    assert inv["strict_prohibition_in_qa"] == []
    assert [x["n"] for x in inv["strict_prohibition_in_unasked_subclause"]] == [101, 77]
    assert inv["mandatory_negative_or_preventive_in_qa"] == [57, 54]

    # All 5 selected CQs pass all 5 verification dimensions.
    assert summary["selected_count"] == 5
    assert summary["all_5_checks_passed"] is True
    assert summary["excluded_usable_count"] == 19
    assert [x["n"] for x in summary["selected_summary"]] == [112, 111, 45, 101, 57]

    verified = v.read(tmp_path / "verified_5cq.json")
    assert len(verified) == 5
    for item in verified:
        assert item["all_checks_passed"] is True
        for dim in (
            "evidence_and_span",
            "verbatim_alignment",
            "scope_and_condition",
            "numeric_unit_comparator",
            "negation_and_modality",
        ):
            assert item["checks"][dim]["passed"] is True
