"""Offline regression on the two reviewed documents via M4 and M5."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.common.schemas import Document
from src.step1_ingest.processing.structure_builder import build_structure

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get("M6_INPUT", ROOT / "data/acceptance/m3"))
IDS = (
    "4b9558d83f77f8cb07351168a081674e4e21513080d003be8e160fc69ef98a14",
    "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33",
)


def key(page, block):
    return f"/pages/{page - 1}/blocks/{block}"


class StructureTest(unittest.TestCase):
    source = SOURCE
    filename = "normalized/document.json"

    @classmethod
    def setUpClass(cls):
        cls.docs = []
        cls.reviews = []
        for digest in IDS:
            path = cls.source / digest / cls.filename
            if not path.is_file():
                raise unittest.SkipTest(f"Missing input {path}")
            raw = path.read_bytes()
            doc = Document.model_validate_json(raw)
            with TemporaryDirectory(dir=ROOT / "data") as out:
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "src.step1_ingest.processing.structure_builder",
                        str(path),
                        "--output-dir",
                        out,
                    ],
                    cwd=ROOT,
                    check=True,
                )
                result = Document.model_validate_json(
                    (Path(out) / "structured.json").read_bytes()
                )
                cls.reviews.append(
                    json.loads((Path(out) / "structure_review.json").read_bytes())
                )
            cls.docs.append((raw, doc, result))

    def test_round_trip(self):
        counts = []
        for raw, doc, result in self.docs:
            built = build_structure(doc)
            self.assertIsNot(built, doc)
            self.assertEqual(doc, Document.model_validate_json(raw))
            self.assertEqual(result, built)
            self.assertEqual(build_structure(result), result)
            self.assertEqual(doc.continuations, result.continuations)
            for section in doc.sections:
                self.assertTrue(
                    any(
                        s.evidence == section.evidence and s.title == section.title
                        for s in result.sections
                    )
                )
            counts.append((result.page_count, sum(len(p.blocks) for p in result.pages)))
            for before, after in zip(doc.pages, result.pages, strict=True):
                restored = after.model_copy(deep=True)
                for b in restored.blocks:
                    if "possible_neighbor" in b.quality_flags:
                        b.quality_flags.remove("possible_neighbor")
                self.assertEqual(before, restored)
        self.assertEqual(counts, [(4, 93), (13, 324)])

    def test_sections_and_captions(self):
        for (_, doc, result), review in zip(self.docs, self.reviews, strict=True):
            self.assertEqual(review["document_sha256"], doc.document_sha256)
            self.assertEqual(review["result_sha256"], doc.result_sha256)
            nodes = {s["block"]: s for s in review["sections"]}
            self.assertEqual(len(nodes), len(result.sections))
            for s in nodes.values():
                if s["parent"]:
                    parent = nodes[s["parent"]]
                    self.assertEqual(parent["region"], s["region"])
                    self.assertEqual(parent["level"] + 1, s["level"])
            evidence = {
                key(p.physical_page, b.evidence.block_idx) + f.evidence.subpath
                for p in doc.pages
                for b in p.blocks
                for f in b.fragments
                if f.type.endswith("_caption")
            }
            self.assertEqual({c["evidence"] for c in review["captions"]}, evidence)
        self.assertEqual([len(r["captions"]) for r in self.reviews], [5, 3])
        for review, child, parent in (
            (self.reviews[0], key(3, 6), key(2, 21)),
            (self.reviews[1], key(6, 18), key(6, 14)),
        ):
            nodes = {s["block"]: s for s in review["sections"]}
            self.assertEqual(nodes[child]["parent"], parent)

    def test_article(self):
        review = self.reviews[0]
        edges = {c["current"]: c for c in review["continuations"]}
        self.assertEqual(edges[key(4, 3)]["status"], "conflict")
        for j in (3, 9):
            self.assertEqual(edges[key(4, j)]["previous"], key(3, 18))
        self.assertEqual(edges[key(4, 9)]["markers"], [key(3, 19), key(4, 8)])
        self.assertEqual(edges[key(4, 9)]["status"], "candidate")
        self.assertEqual(review["membership"][key(4, 17)]["section"], key(3, 15))
        self.assertNotEqual(review["membership"][key(4, 14)]["region"], "main")
        self.assertEqual(edges[key(2, 3)]["previous"], key(1, 23))
        self.assertIn("split_range", edges[key(3, 3)]["reasons"])
        for p, j in ((1, 17), (2, 12), (3, 9), (4, 17)):
            self.assertEqual(edges[key(p, j)]["kind"], "column")

    def test_standard(self):
        review = self.reviews[1]
        edges = {c["current"]: c for c in review["continuations"]}
        table = edges[key(6, 1)]
        self.assertEqual(table["previous"], key(5, 17))
        self.assertEqual(table["confidence"], "high")
        self.assertIn("consecutive_rows", table["reasons"])
        for p, j in ((6, 21), (7, 34), (10, 32)):
            self.assertEqual(edges[key(p + 1, 1)]["previous"], key(p, j))
            self.assertIn("open_text_boundary", edges[key(p + 1, 1)]["reasons"])
        for p in (12, 13):
            self.assertEqual(edges[key(p, 1)]["kind"], "list")
        self.assertEqual(review["membership"][key(13, 5)]["section"], key(12, 16))


class CleanedStructureTest(StructureTest):
    default = ROOT / "data/acceptance/m5"
    if not default.exists():
        default = ROOT / "data/acceptance/v2/m5"
    source = Path(os.environ.get("M6_CLEANED_INPUT", default))
    filename = "cleaned.json"
