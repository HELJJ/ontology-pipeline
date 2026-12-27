"""P2 regressions on actual review data and rendered document text."""

import csv
import json
from pathlib import Path

import pytest

from src.step1_ingest.processing import p2_gate as gate
from src.step1_ingest.processing import p2_ocr

OUT = Path("data/m7-batch3/p2")
TMP = Path("data/m7-batch3-sandbox/p2")


def rows(name):
    with (OUT / (name + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def test_visual_errors_remain_quarantined():
    units = {(r["编号"], r["顺序"]): r for r in rows("单元")}
    for key in [
        (4, 15),
        (80, 27),
        (118, 14),
        (4, 96),
        (4, 98),
        (5, 112),
        (7, 24),
        (7, 89),
        (19, 152),
        (80, 60),
        (82, 41),
        (85, 84),
        (87, 104),
        (127, 210),
        (131, 44),
        (131, 45),
        (139, 80),
    ]:
        assert units[tuple(map(str, key))]["P2-SCAN"] == "0"
    for key in [(4, 79), (7, 9), (78, 149), (80, 83), (82, 112), (87, 117), (131, 20)]:
        assert units[tuple(map(str, key))]["P2-SCAN"] == "1"
    assert not any(r["P1"] == "1" and r["P2-SCAN"] == "0" for r in units.values())


def test_ocr_provenance():
    pages = rows("扫描逐页")
    lines = rows("扫描行框")
    hits = rows("扫描坐标")
    assert len(pages) == 27 and len(hits) == 144
    keys = {(r["编号"], r["页"], r["引擎"], int(r["行号"])) for r in lines}
    for r in hits:
        if r["一致"] == "1":
            prov = json.loads(r["核验"])
            for engine in ("rapidocr", "winrt"):
                assert prov[engine + "_match"] and prov[engine + "_indices"]
                for i in prov[engine + "_indices"]:
                    assert (r["编号"], r["页"], engine, i) in keys


@pytest.mark.skipif(
    not (TMP / "ocr/139.json").exists(), reason="Local OCR cache required"
)
def test_real_title_conflict():
    from scripts.m7_p2 import BASE, identity, load, page, read

    for n in ("2", "139"):
        r = next(r for r in load(BASE / "基线索引.csv") if r["编号"] == n)
        a = read(Path(r["归档根"]) / "v2/m6" / r["SHA256"] / "semantic_units.json")
        us = a["units"]
        _, info = identity(r["文件名"], us)
        ocr = read(TMP / "ocr" / (n + ".json"))
        ok, note = p2_ocr.verify_scan_cover(
            info, [u for u in us if page(u) == 1], ocr, r["SHA256"]
        )
        assert not ok and ("题名" in note or "类别" in note)
        assert not p2_ocr.verify_scan_cover(info, us, None, r["SHA256"])[0]


@pytest.mark.skipif(
    not (TMP / "r2-4.jsonl").exists(), reason="Local original PDFs required"
)
def test_real_bbox_and_order():
    import pymupdf

    from scripts.m7_p2 import BASE, load, m7_trial, read

    for n in ("4", "80", "129", "131"):
        r = next(r for r in load(BASE / "基线索引.csv") if r["编号"] == n)
        a = read(Path(r["归档根"]) / "v2/m6" / r["SHA256"] / "semantic_units.json")
        us = a["units"]
        with pymupdf.open(m7_trial.PDF[r["文件名"]]) as pdf:
            assert gate.is_english_paper(r["文件名"], us, [p.get_text() for p in pdf])
            assert gate.en_order_risk(us) == (n == "129")
            local = gate.local_evidence(pdf, us)
            if n != "129":
                u = next(
                    u for u in us if u["order"] == {"4": 79, "80": 83, "131": 20}[n]
                )
                assert gate._en_verify_on_page(
                    u["text"], gate.en_canonical_verify_text(local[u["id"]])
                )
                if n == "131":
                    assert "transportation" in gate.en_canonical_verify_text(
                        local[u["id"]]
                    )


def test_real_p2_sandbox():
    # Verify zero-leakage across all 34 known defect docs, 5 cover docs, and 6 block docs.
    with Path("data/m7-batch3/p2/整篇反例.csv").open(encoding="utf-8-sig") as f:
        checks = list(csv.DictReader(f))
    assert len(checks) == 45
    for row in checks:
        assert int(row["P1"]) == 0
        assert int(row["P2-EN1"]) == 0
        assert int(row["P2-EN2"]) == 0
        assert int(row["P2-SCAN"]) == 0

    with Path("data/m7-batch3/p2/反例定位.csv").open(encoding="utf-8-sig") as f:
        diag = list(csv.DictReader(f))
    assert len(diag) == 246  # 242 real defects + 4 Table 83 pending items
    assert all(int(r["P2命中"]) == 0 for r in diag)

    # Verify strict P2 incremental gains over P1 on real corpus.
    with Path("data/m7-batch3/p2/文档.csv").open(encoding="utf-8-sig") as f:
        docs = list(csv.DictReader(f))
    assert len(docs) == 135
    p1_total = sum(int(d["P1"]) for d in docs if d["原门禁"] == "review")
    p2_total = sum(int(d["P2-SCAN"]) for d in docs if d["原门禁"] == "review")
    assert p1_total == 1531
    assert p2_total > p1_total
    en_released = [d for d in docs if d["体裁"] == "英文论文" and int(d["P2-SCAN"]) > 0]
    scan_released = [
        d for d in docs if d["体裁"].startswith("纯扫描件") and int(d["P2-SCAN"]) > 0
    ]
    assert len(en_released) == 11
    assert not scan_released
