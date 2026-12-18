"""Only real M4 inputs. Set M7_REAL_ROOT to the parent of the two SHA directories."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from src.common.schemas import Document
from src.step1_ingest.processing.quality_checker import check_quality

ROOT = Path(os.environ.get("M7_REAL_ROOT", "../feat-raw-storage/data/outputs/m3-m4"))
PAPER = "4b9558d83f77f8cb07351168a081674e4e21513080d003be8e160fc69ef98a14"
STANDARD = "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33"


def source(key):
    return ROOT / key / "normalized/document.json"


@unittest.skipUnless(
    all(source(k).is_file() for k in (PAPER, STANDARD)), "real M4 documents unavailable"
)
class QualityChecks(unittest.TestCase):
    def findings(self, key, pages, blocks):
        doc = Document.model_validate_json(source(key).read_bytes())
        before = doc.model_dump_json()
        report = check_quality(doc, ROOT / key)
        self.assertEqual(before, doc.model_dump_json())
        self.assertTrue(report["source_verified"])
        self.assertEqual(report["status"], "WARNING")
        self.assertEqual((report["pages"], report["blocks"]), (pages, blocks))
        findings = []
        for issue in report["issues"]:
            locations = []
            for ref in issue["evidence"]:
                self.assertEqual(
                    (ref["document_sha256"], ref["result_sha256"]),
                    (key, doc.result_sha256),
                )
                locations.append((ref["page_idx"] + 1, ref["block_idx"]))
            findings.append((issue["code"], locations))
        self.assertNotIn("special_character", dict(findings))
        return findings

    def test_paper(self):
        hits = self.findings(PAPER, 4, 93)
        self.assertIn(("continuation_conflict", [(4, 3), (3, 18), (4, 8)]), hits)
        self.assertIn(
            ("order_crosses_marker", [(4, 8), *((4, i) for i in range(11, 17))]), hits
        )
        self.assertIn(("split_header", [(4, 5)]), hits)
        self.assertIn(("split_model", [(2, 11), (2, 12)]), hits)
        self.assertIn(("split_range", [(2, 24), (3, 3)]), hits)
        self.assertIn(("printed_jump", [(2, 2), (3, 0)]), hits)
        self.assertIn(("printed_jump", [(3, 0), (4, 0)]), hits)

    def test_standard(self):
        hits = self.findings(STANDARD, 13, 324)
        self.assertIn(("multiple_printed", [(12, 17), (12, 18)]), hits)
        self.assertIn(("printed_jump", [(11, 22), (12, 18)]), hits)
        self.assertIn(("interleaved_page_number", [(11, 22)]), hits)
        self.assertIn(("continued_table", [(6, 1)]), hits)
        self.assertIn(("continued_list", [(12, 16), (13, 1)]), hits)
        self.assertEqual(
            [loc for code, loc in hits if code == "split_constraint"],
            [[(6, 21), (7, 1)], [(7, 34), (8, 1)], [(10, 32), (11, 1)]],
        )

    def test_without_root(self):
        doc = Document.model_validate_json(source(PAPER).read_bytes())
        result = check_quality(doc)
        self.assertFalse(result["source_verified"])
        self.assertIn("source_unchecked", [i["code"] for i in result["issues"]])

    def test_assets_and_formulas(self):
        assets = set()
        types = Counter()
        formulas = Counter()
        for key in (PAPER, STANDARD):
            doc = Document.model_validate_json(source(key).read_bytes())
            report = check_quality(doc, ROOT / key)
            self.assertTrue(report["source_verified"])
            self.assertNotIn("FAILED", report["counts"])
            for page in doc.pages:
                for block in page.blocks:
                    formulas.update(f.kind for f in block.formulas)
                    if block.type in {"image", "table"}:
                        types[block.type] += 1
                        asset = ROOT / key / "raw" / block.image_source
                        self.assertTrue(asset.is_file())
                        assets.add(asset)
        self.assertEqual(types, {"image": 2, "table": 6})
        self.assertEqual(len(assets), 8)
        self.assertEqual(formulas, {"inline": 20, "table": 22})

    def test_downstream(self):
        m5 = Path(
            os.environ.get("M7_M5_ROOT", "../feat-content-cleaner/data/outputs/m5")
        )
        m6 = Path(
            os.environ.get(
                "M7_M6_ROOT", "../feat-structure-builder/data/outputs/m6-from-m5"
            )
        )
        for key in (PAPER, STANDARD):
            paths = [
                source(key),
                m5 / key / "cleaned.json",
                m6 / key / "structured.json",
            ]
            if not all(p.is_file() for p in paths):
                self.skipTest("real downstream documents unavailable")
            baseline, clean, structured = [
                check_quality(Document.model_validate_json(p.read_bytes()), ROOT / key)
                for p in paths
            ]
            self.assertEqual(baseline, clean)
            self.assertTrue(structured["source_verified"])
            self.assertEqual(
                [i for i in structured["issues"] if i["code"] != "possible_neighbor"],
                clean["issues"],
            )
            neighbors = [
                (r["page_idx"] + 1, r["block_idx"])
                for i in structured["issues"]
                if i["code"] == "possible_neighbor"
                for r in i["evidence"]
            ]
            self.assertEqual(
                neighbors,
                [(4, j) for j in (*range(3, 8), *range(11, 17))]
                if key == PAPER
                else [],
            )

    def test_cli_real_roots(self):
        Path("data/outputs/m7").mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir="data/outputs/m7") as output:
            for root, status, rc in [(PAPER, "WARNING", 0), (STANDARD, "FAILED", 1)]:
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "src.step1_ingest.processing.quality_checker",
                        str(source(PAPER)),
                        "--output-dir",
                        output,
                        "--doc-dir",
                        str(ROOT / root),
                    ],
                    check=False,
                    capture_output=True,
                )
                self.assertEqual(proc.returncode, rc, proc.stderr)
                result = json.loads((Path(output) / "quality_report.json").read_bytes())
                self.assertEqual(result["status"], status)
                if rc:
                    self.assertIn(
                        "source_identity", [i["code"] for i in result["issues"]]
                    )
