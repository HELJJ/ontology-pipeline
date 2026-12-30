import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.ontology.o3_model import CQ, inputs
from src.ontology.o3_pipeline import verify
from src.ontology.o3_verify import paired_support, physical


def test_do_not_borrow_numeric_premise():
    q = SimpleNamespace(
        object="台车",
        metric="长度",
        conditions=None,
        qualifiers=[],
        question="半径小于1200m的台车长度大于多少？",
        expected_answer="9 m",
    )
    with pytest.raises(ValueError, match="unsupported_comparator"):
        paired_support(
            q, [{"span": [0, 18], "quote": "半径小于1200m的台车长度不应大于9 m"}]
        )


@pytest.mark.skipif(not os.getenv("O3_FIXED_ROWS"), reason="230 regression fixtures")
def test_five_report_rows():
    c, u = inputs(Path(os.environ["O3_LITE"]), True)
    physical(u)
    rows = Path(os.environ["O3_FIXED_ROWS"]).read_text().splitlines()
    for i in [89, 107, 114, 255, 500]:
        x = json.loads(rows[i - 1])
        q = CQ.model_validate({k: x[k] for k in CQ.model_fields})
        uid = x["provenance"]["unit_id"]
        result = verify((i - 1, (uid, 1, q)), SimpleNamespace(o2="fixture"), c, u, None)
        if i == 500:
            assert x["cq_id"].startswith("e89f7782")
            assert "case escalation" in result["issues"]
            assert any(
                "判定标准》第11条" in d["ref"] and d["status"] == "upstream_blocked"
                for d in result["dependency_checks"]
            )
        else:
            assert "unsupported_comparator" in x["issues"]
            assert "unsupported_comparator" not in result["issues"]
            assert all(
                issue.startswith(("unbound_", "unknown_")) for issue in result["issues"]
            ), result["issues"]


@pytest.mark.skipif(not os.getenv("O3_LITE"), reason="230 handoff")
def test_two_owner_questions(tmp_path):
    from scripts.guide_draft import approved, build

    results = build(Path(os.environ["O3_LITE"]), tmp_path / "graph")
    assert [
        (r["lower"], r["upper"], r["start"], r["end"]) for r in results.values()
    ] == [("-10", "10", "134", "223"), ("-5", "10", "574", "679")]
    assert all(
        r["include_lower"] == r["include_upper"] == "true"
        and r["conditions"] == "unknown"
        and r["block"] == "/pages/7/blocks/3"
        for r in results.values()
    )
    (tmp_path / "handoff").mkdir()
    (tmp_path / "handoff/draft.json").write_text('{"dataset":"blind_test"}')
    with pytest.raises(ValueError, match="outside owner confirmation"):
        approved(tmp_path)
