"""Offline regression using M3 evidence from the stratified integration run."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from src.step1_ingest.parsers.pdf.normalizer import _check_text, normalize
from src.step1_ingest.storage.__main__ import document_links, verify_content

ROOT = Path(os.environ.get("M3_TRIAL_ROOT", "data/trial/m3"))
TITLE = "cb8d1006c887bce1e47e45ab427972864d25c7314ac4d0319371a89834690267"
LINKS = "8fdd3843b4fdc0c6445b2e87d44d1b0f07439f4160b2c2cfa38c1b9fe8f9b78a"
SCAN = "4e0839483c2a9df230ddf4dfcad362e7ee9e85ce66575b6a38ee4a401ce1e62a"


class TrialRendering(unittest.TestCase):
    @unittest.skipUnless((ROOT / SCAN).is_dir(), "Set M3_TRIAL_ROOT for scan PDF")
    def test_escaped_list_marker(self):
        item = normalize(ROOT / SCAN).pages[21].blocks[8]
        self.assertTrue(item.content.startswith(r"\- "))
        self.assertEqual(item.fragments[0].content, item.content[1:])
        with self.assertRaises(ValueError):
            _check_text("content", item.fragments, item.content[2:])

    @unittest.skipUnless((ROOT / TITLE).is_dir(), "Set M3_TRIAL_ROOT for title PDF")
    def test_title_escape_preserves_both_views(self):
        title = normalize(ROOT / TITLE).pages[0].blocks[4]
        self.assertTrue(title.content.startswith(r"\*"))
        self.assertEqual(title.fragments[0].content, title.content[1:])
        with self.assertRaises(ValueError):
            _check_text("content", title.fragments, title.content[2:])

    @unittest.skipUnless((ROOT / LINKS).is_dir(), "Set M3_TRIAL_ROOT for journal PDF")
    def test_footnote_and_references(self):
        root = ROOT / LINKS
        raw = root / "raw"
        doc = normalize(root)
        files = json.loads((root / "manifest.json").read_bytes())["files"]
        verify_content(raw, doc.page_count, files)
        tokens = list(document_links(raw))
        (mail,) = [t for t in tokens if "](mailto:" in t]
        self.assertTrue(any("%28" in t and "%29" in t for t in tokens))
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            for name in ("structured_content.json", "middle_json.json", "markdown.md"):
                (dst / name).write_bytes((raw / name).read_bytes())
            md = dst / "markdown.md"
            md.write_text(md.read_text("utf8").replace(mail, "!" + mail), "utf8")
            with self.assertRaisesRegex(ValueError, "Unmatched Markdown"):
                verify_content(dst, doc.page_count, files)
            middle = dst / "middle_json.json"
            middle.write_text(
                middle.read_text("utf8").replace("mailto:", "mailto:x"), "utf8"
            )
            with self.assertRaisesRegex(ValueError, "Email label mismatch"):
                list(document_links(dst))
