"""Offline M5 integration checks against the two reviewed M4 documents."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from src.common.schemas import Document
from src.step1_ingest.processing.text_cleaner import clean_document

ROOT = Path(__file__).resolve().parents[1]
INPUT = Path(
    os.environ.get("M5_INPUT_ROOT", ROOT.parent / "feat-raw-storage/data/outputs/m3-m4")
)


class CleanerRealTest(unittest.TestCase):
    def test_reviewed_documents(self):
        paths = sorted(INPUT.glob("*/normalized/document.json"))
        if not paths:
            self.skipTest("Set M5_INPUT_ROOT to the reviewed M3-M4 output directory")
        self.assertEqual(len(paths), 2)
        work = ROOT / "data/outputs/m5-tests"
        work.mkdir(parents=True, exist_ok=True)
        counts = Counter()
        for path in paths:
            with (
                self.subTest(source=path),
                tempfile.TemporaryDirectory(dir=work) as out,
            ):
                raw = path.read_bytes()
                doc = Document.model_validate_json(raw)
                self.assertEqual(doc.document_sha256, path.parent.parent.name)
                cleaned = clean_document(doc)
                self.assertEqual(doc, Document.model_validate_json(raw))
                self.assertIsNot(cleaned.pages[0].blocks[0], doc.pages[0].blocks[0])
                self.assertEqual(clean_document(cleaned), cleaned)
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "src.step1_ingest.processing.text_cleaner",
                        str(path),
                        "--output-dir",
                        out,
                    ],
                    cwd=ROOT,
                    check=True,
                )
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(
                    Document.model_validate_json(
                        (Path(out) / "cleaned.json").read_bytes()
                    ),
                    cleaned,
                )
                log = json.loads((Path(out) / "cleaning_log.json").read_bytes())
                self.assertEqual(log["document_sha256"], doc.document_sha256)
                self.assertEqual(log["result_sha256"], doc.result_sha256)
                replay = doc.model_copy(deep=True)
                seen = set()
                for item in log["entries"]:
                    e = item["evidence"]
                    key = e["page_idx"], e["block_idx"]
                    self.assertNotIn(key, seen)
                    seen.add(key)
                    block = replay.pages[key[0]].blocks[key[1]]
                    self.assertEqual(e, block.evidence.model_dump(mode="json"))
                    self.assertEqual(item["original_content"], block.content)
                    counts.update(item["labels"])
                    limit = len(block.content)
                    for change in reversed(item["changes"]):
                        a, b = change["start"], change["end"]
                        self.assertTrue(0 <= a < b <= limit)
                        limit = a
                        self.assertEqual(block.type, "text")
                        self.assertEqual(block.content[a:b], change["before"])
                        self.assertEqual(
                            (change["before"], change["after"]), ("  ", " ")
                        )
                        self.assertTrue(
                            block.content[a - 1] == "$" or block.content[b] == "$"
                        )
                        block.content = (
                            block.content[:a] + change["after"] + block.content[b:]
                        )
                        counts["edits"] += 1
                self.assertEqual(replay, cleaned)
                counts["pages"] += doc.page_count
                for page in doc.pages:
                    for i, block in enumerate(page.blocks):
                        counts["blocks"] += 1
                        counts["formulas"] += len(block.formulas)
                        after = cleaned.pages[page.page_idx].blocks[i].content
                        if block.type != "text":
                            self.assertEqual(block.content, after)
                        self.assertEqual(
                            len(block.content.splitlines()), len(after.splitlines())
                        )
                        self.assertEqual(block.content.split(), after.split())
                        for formula in block.formulas:
                            if formula.kind == "inline":
                                self.assertIn(f"${formula.content}$", after)
                        for pattern in (
                            r"\$[^$]+\$",
                            r"不应|不得|不小于|不大于|不允许|禁止|严禁",
                            r"\d+(?:\.\d+)?(?: *[～~—-] *\d+)? *[a-zA-Z℃°%]+",
                        ):
                            self.assertEqual(
                                re.findall(pattern, block.content),
                                re.findall(pattern, after),
                            )
        self.assertEqual(
            counts,
            Counter(
                pages=17,
                blocks=417,
                formulas=42,
                edits=17,
                header=23,
                footer=2,
                page_number=15,
                page_footnote=2,
                navigation_candidate=2,
                ambiguous_page_number=2,
                noise_candidate=2,
            ),
        )
