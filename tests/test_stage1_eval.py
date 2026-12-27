from scripts.stage1_eval import rank


def test_evidence_requires_all_groups_and_accepts_alternatives():
    groups = [{"a", "b"}, {"c"}]
    hits = [{"units": [{"id": k}]} for k in ("x", "b", "a", "c")]
    assert rank(groups, hits) == (2, 4, 2)
    assert rank(groups, hits[:3]) == (2, 0, 1)
    assert rank(groups, hits[:1]) == (0, 0, 0)
