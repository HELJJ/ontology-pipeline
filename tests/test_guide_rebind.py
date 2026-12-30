"""Guide regression on the isolated, hash-pinned 230 inputs only."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import guide_rebind as guide
from src.ontology.o3_pipeline import quantity

pytestmark = pytest.mark.skipif(
    not os.getenv("GUIDE_REBIND"), reason="needs private guide run"
)


@pytest.fixture(scope="module")
def cut():
    folder = Path(os.environ["GUIDE_REBIND"])
    c = guide.read(folder / "candidate.json")
    guide.verify(c)
    return c, guide.read(folder / "ledger.json")


@pytest.mark.parametrize("n,answer", [(29, "0 p～2.0 p"), (65, "不少于3 m")])
def test_no_token_fallback(cut, n, answer):
    c, rows = cut
    x = rows[n - 1]
    assert x["落地"] == "暂扣"
    uid = x["证据单元"]
    with pytest.raises(ValueError, match="unknown_quantity_rule"):
        quantity(
            SimpleNamespace(expected_answer=answer),
            uid,
            c,
            [{"quote": answer, "span": [0, len(answer)]}],
        )


def test_guide_scope_and_original(cut):
    c, rows = cut
    old, units = guide.inputs(guide.H, False)
    assert len(units) == 55
    assert len(rows) == len({x["审核键"] for x in rows}) == 200
    assert sum(len(v) for v in old["approved"].values()) == 9
    for part, records in c["approved"].items():
        for r in records:
            if r not in old["approved"][part]:
                assert "AI" in r["review"]["reviewer"]
                assert all(a["unit_id"] in units for a in r["basis"])
    assert sum(x["落地"] == "暂扣" for x in rows) == 26


def test_tampering_blocked(tmp_path, monkeypatch):
    for name in guide.PINS:
        (tmp_path / name).write_bytes(Path(name).read_bytes())
    monkeypatch.chdir(tmp_path)
    Path("新版明细.jsonl").write_bytes(b"")
    with pytest.raises(ValueError):
        guide.source()
    with pytest.raises(ValueError):
        guide.check_cache(tmp_path)
