"""Offline regression checks against the authorized corpus and existing M2 outputs."""

import json
import tempfile
import unittest
from pathlib import Path

from src.step1_ingest.parser_client import ParseError, _validate, inspect

_SOURCE = Path(r"E:\ontology\知识库文档")
_LOCAL = Path(__file__).resolve().parents[1] / "data/parsed/mineru"


class MinerURealFiles(unittest.TestCase):
    def test_restricted(self):
        path = _SOURCE / "铁路隧道防排水材料 第2部分：止水带.pdf"
        if not path.is_file():
            self.skipTest("Restricted PDF not available")
        with self.assertRaisesRegex(ParseError, "BLOCKED: restricted"):
            inspect(path)

    def check_result(self, name, level, count):
        path = _SOURCE / name
        if not path.is_file():
            self.skipTest("Source PDF not available")
        doc = inspect(path)
        self.assertEqual(doc["preflight_level"], level)
        self.assertEqual(doc["page_count"], count)
        root = _LOCAL / doc["sha256"]
        if not root.is_dir():
            self.skipTest("Real MinerU output not available")
        record = json.loads((root / "record.json").read_bytes())
        self.assertEqual(record["parse_status"], "success")
        for key, value in doc.items():
            self.assertEqual(record[key], value)
        with tempfile.TemporaryDirectory(dir=_LOCAL) as tmp:
            folder = Path(tmp)
            (folder / "result.zip").write_bytes((root / "result.zip").read_bytes())
            _validate(folder, count)
            for file in ("markdown.md", "middle_json.json", "structured_content.json"):
                self.assertEqual(
                    (folder / file).read_bytes(), (root / file).read_bytes()
                )

    def test_pass(self):
        self.check_result(
            "超长隧洞钻爆法快速开挖施工关键技术研究_郭少军.pdf", "PASS", 4
        )

    def test_warning(self):
        self.check_result("GB+21009-2007矿用炮孔钻机.pdf", "WARNING", 13)
