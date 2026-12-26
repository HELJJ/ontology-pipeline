"""Offline M4 regression against the two M2 review packages, without fixtures."""

import json
import unittest
from collections import Counter
from pathlib import Path

from src.common.schemas import Document
from src.step1_ingest.parsers.pdf.normalizer import normalize

ROOT = Path(__file__).resolve().parents[1] / "data/acceptance/m3"
PAPER = "4b9558d83f77f8cb07351168a081674e4e21513080d003be8e160fc69ef98a14"
STANDARD = "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33"


class RealDocuments(unittest.TestCase):
    def check_package(self, name, counts, images, equations):
        root = ROOT / name
        if not (root / "raw").is_dir():
            self.skipTest(f"real M3 directory unavailable: {name}")
        # Live ZIPs change across jobs. M3 pins the independently checked GET.
        manifest = json.loads((root / "manifest.json").read_bytes())
        self.assertEqual(manifest["source"]["sha256"], name)
        digest = manifest["files"]["result.zip"]["sha256"]
        doc = normalize(root)
        self.assertEqual(Document.model_validate_json(doc.model_dump_json()), doc)
        self.assertEqual(doc.result_sha256, digest)
        self.assertEqual([len(p.blocks) for p in doc.pages], counts)
        middle, structured = [
            json.loads((root / "raw" / filename).read_bytes())["pages"]
            for filename in ("middle_json.json", "structured_content.json")
        ]
        types, formulas = Counter(), Counter()
        for i, page in enumerate(doc.pages):
            for j, block in enumerate(page.blocks):
                types[block.type] += 1
                original = middle[i]["blocks"][j]
                self.assertEqual(block.evidence.index, original["index"])
                self.assertEqual(block.evidence.bbox, tuple(original["bbox"]))
                self.assertEqual(block.content, structured[i]["blocks"][j]["content"])
                if block.type in {"image", "table"}:
                    self.assertTrue((root / "raw" / block.image_source).is_file())
                    self.assertTrue(block.captions)
                pending = list(block.fragments)
                while pending:
                    part = pending.pop()
                    pending.extend(part.children)
                    evidence = part.evidence
                    self.assertEqual((evidence.page_idx, evidence.block_idx), (i, j))
                    self.assertEqual(
                        (evidence.document_sha256, evidence.result_sha256),
                        (name, digest),
                    )
                    node = original
                    for token in evidence.subpath.split("/")[1:]:
                        node = node[int(token) if token.isdigit() else token]
                    self.assertEqual(node["type"], part.type)
                    if isinstance(node["content"], str):
                        self.assertEqual(node["content"], part.content)
                for formula in block.formulas:
                    formulas[formula.kind] += 1
                    if formula.span:
                        body = original["content"][
                            int(formula.evidence.subpath.split("/")[-1])
                        ]
                        self.assertEqual(
                            body["content"][slice(*formula.span)], formula.content
                        )
        self.assertEqual((types["table"], types["image"]), (3, images))
        self.assertEqual((formulas["inline"], formulas["table"]), equations)
        return doc

    def test_paper(self):
        doc = self.check_package(
            PAPER,
            [26, 25, 20, 22],
            2,
            (7, 16),
        )
        self.assertEqual(len(doc.continuations), 4)
        link = doc.continuations[-1]
        self.assertEqual(link.status, "conflict")
        self.assertEqual(link.previous, doc.pages[2].blocks[18].evidence)
        last = doc.pages[3].blocks
        self.assertEqual(link.current, last[3].evidence)
        self.assertEqual(link.markers, [last[8].evidence])
        self.assertTrue(doc.pages[2].blocks[18].content.endswith("围岩变"))
        self.assertTrue(last[3].content.startswith("村庄不搬迁"))
        self.assertTrue(last[9].content.startswith("形收敛监测"))
        table = doc.pages[1].blocks[10]
        self.assertEqual(table.evidence.index, table.fragments[1].evidence.index)
        self.assertIn('rowspan="2"', table.fragments[1].content)

    def test_standard(self):
        doc = self.check_package(
            STANDARD,
            [9, 12, 24, 36, 19, 23, 36, 31, 29, 34, 38, 19, 14],
            0,
            (13, 6),
        )
        (link,) = doc.continuations
        self.assertEqual(link.previous, doc.pages[4].blocks[17].evidence)
        self.assertEqual(link.current, doc.pages[5].blocks[1].evidence)
        self.assertEqual(link.status, "unverified")
        self.assertEqual(
            [c.text for c in doc.pages[11].printed_candidates], ["10", "540"]
        )
        self.assertFalse(doc.pages[12].printed_candidates)
