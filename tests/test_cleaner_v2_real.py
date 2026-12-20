"""M5 V2 acceptance on real M4 artifacts and optional benchmark ZIPs only."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from scripts.review_cleaner_samples import samples
from src.common.schemas import Document
from src.step1_ingest.processing.cleaner_v2 import restore, review_block
from src.step1_ingest.processing.quality_checker import check_quality
from src.step1_ingest.processing.structure_builder import build_structure
from src.step1_ingest.processing.text_cleaner import (
    _labels,
    clean_document,
    clean_with_log,
)

ROOT = Path(__file__).resolve().parents[1]
M3 = Path(os.environ.get("M5_INPUT_ROOT", ROOT / "data/acceptance/m3"))
SOURCES = sorted(M3.glob("*/normalized/document.json"))


@unittest.skipUnless(SOURCES, "Set M5_INPUT_ROOT to reviewed M3")
class V2Acceptance(unittest.TestCase):
    def test_reject_downstream_structure_as_cleaning_target(self):
        # Real M6 adds possible_neighbor to some M4 blocks. M5 must refuse
        # to use that changed structure even if the text would be editable.
        rejected = 0
        for path in SOURCES:
            original = Document.model_validate_json(path.read_bytes())
            downstream = build_structure(original.model_copy(deep=True))
            for page in downstream.pages:
                for target in page.blocks:
                    source = original.pages[page.page_idx].blocks[
                        target.evidence.block_idx
                    ]
                    if source.quality_flags == target.quality_flags:
                        continue
                    e = review_block(
                        source, (source.type, None, {}), _labels(source), target=target
                    )
                    self.assertEqual(e["fallback"], "structure")
                    self.assertEqual(e["cleaned_content"], source.content)
                    self.assertEqual(e["normalized_content"], source.content)
                    self.assertFalse(e["changes"] or e["normalized_changes"])
                    self.assertFalse(any(c["applied"] for c in e["suggestions"]))
                    rejected += 1
        self.assertGreater(rejected, 0)

    def test_full_round_trip_and_downstream(self):
        counts = Counter()
        for path in SOURCES:
            raw = path.read_bytes()
            doc = Document.model_validate_json(raw)
            cleaned, log = clean_with_log(doc, "v2")
            self.assertEqual(doc, Document.model_validate_json(raw))
            self.assertEqual(cleaned, clean_document(cleaned, "v2"))
            self.assertEqual(log["document_sha256"], doc.document_sha256)
            self.assertEqual(log["result_sha256"], doc.result_sha256)
            replay = cleaned.model_copy(deep=True)
            rows = log["entries"]
            counts["pages"] += doc.page_count
            for b, e in zip(
                (b for page in replay.pages for b in page.blocks), rows, strict=True
            ):
                counts["blocks"] += 1
                self.assertIsNone(e["fallback"])
                self.assertEqual(e["evidence"], b.evidence.model_dump(mode="json"))
                self.assertEqual(b.content, e["cleaned_content"])
                original = e["original_content"]
                self.assertTrue(0 <= e["role_confidence"] <= 1)
                for view, key in (
                    ("cleaned_content", "changes"),
                    ("normalized_content", "normalized_changes"),
                ):
                    result = e[view]
                    self.assertEqual(restore(result, e[key]), original)
                    self.assertEqual("".join(result.split()), "".join(original.split()))
                    if b.type != "text":
                        self.assertEqual(result, original)
                    for c in e[key]:
                        a, z = c["start"], c["end"]
                        self.assertTrue(c["applied"])
                        self.assertFalse(c["protected_by"])
                        self.assertEqual(original[a:z], c["before"])
                        self.assertTrue(c["before"].isspace())
                        self.assertEqual(
                            result[c["result_start"] : c["result_end"]], c["after"]
                        )
                        self.assertFalse(
                            any(
                                hit["start"] < z and hit["end"] > a
                                for hit in e["protections"]
                            )
                        )
                for c in e["suggestions"]:
                    self.assertFalse(c["applied"])
                    self.assertEqual(
                        b.content[c["result_start"] : c["result_end"]], c["before"]
                    )
                for f, loc in zip(b.formulas, e["formula_locations"], strict=True):
                    counts[f.kind] += 1
                    self.assertEqual(loc["fragment"], f.evidence.subpath)
                    self.assertEqual(
                        original[loc["start"] : loc["end"]], "$" + f.content + "$"
                    )
                    fragments = b.fragments
                    for n in f.evidence.subpath.split("/content/")[1:]:
                        part = fragments[int(n)]
                        fragments = part.children
                    source = part.content
                    if f.span:
                        self.assertEqual(loc["span"], f.span)
                        source = source[slice(*f.span)]
                    self.assertEqual(source, f.content)
                counts.update(c["rule"] for c in e["normalized_changes"])
                b.content = original
            self.assertEqual(replay, doc)
            structured = build_structure(cleaned)
            qc = check_quality(structured, path.parent.parent)
            self.assertTrue(qc["source_verified"])
            self.assertEqual(qc["status"], "WARNING")
            legacy = check_quality(
                build_structure(clean_document(doc)), path.parent.parent
            )

            def findings(report):
                return {
                    (
                        issue["code"],
                        tuple(
                            (x["page_idx"], x["block_idx"]) for x in issue["evidence"]
                        ),
                    )
                    for issue in report["issues"]
                }

            previous, now = findings(legacy), findings(qc)
            self.assertTrue(now <= previous)
            self.assertTrue(
                all(code == "decimal_spacing" for code, _ in previous - now)
            )
            text = "\n".join(e["cleaned_content"] for e in rows)
            if any(code == "decimal_spacing" for code, _ in previous):
                self.assertEqual(
                    sum(code == "decimal_spacing" for code, _ in previous), 12
                )
                self.assertEqual(len(previous - now), 9)
                self.assertEqual(len(structured.sections), 11)
                self.assertIn("工程地质条件复杂", text)
                self.assertIn("不小于 0.3 m / s", text)
                self.assertIn("6 000 户", text)
                self.assertTrue(any("6000 户" in e["normalized_content"] for e in rows))
                self.assertIn("132. 4. 10", text)
                self.assertIn("5. 1 超前", text)
                self.assertIn("关 键 词", text)
                self.assertTrue(
                    any(
                        "doi" in c["protected_by"]
                        for e in rows
                        for c in e["suggestions"]
                    )
                )
                self.assertEqual(
                    [
                        e["role_evidence"]["suggested_printed"]
                        for e in rows
                        if "suggested_printed" in e["role_evidence"]
                    ],
                    ["78", "84"],
                )
            else:
                self.assertEqual(len(structured.sections), 105)
                roles = {e["original_content"]: e["role"] for e in rows}
                self.assertEqual(roles["10"], "page_chain")
                self.assertEqual(roles["540"], "isolated_number")
                self.assertEqual(sum(e["role"] == "page_chain" for e in rows), 10)
                for token in (
                    "SAC/TC 88",
                    "GB/T 8419",
                    "85 dB(A)",
                    r"1.25 \, m/s^{2}",
                    r"2 \, mg/m^{3}",
                    r"\leqslant 1\ 500 \times 10^{-6}",
                    r"\leqslant 1\ 000 \times 10^{-6}",
                    "不可直接排放,还应经过净化处理",
                    "不小于250mm的钻机,最少应配备两名操作者",
                    "完全处于停机状态,启动开关无人能够触及时,才允许一个人",
                ):
                    self.assertIn(token, text)
                self.assertEqual(
                    re.findall(r"(\d+) \\, kW", text), ["50", "50", "200", "200"]
                )
                self.assertEqual(
                    re.findall(r"至少应配备 (\d+) 个灭火介质不少于 \$(\d+)", text),
                    [("1", "2"), ("1", "6"), ("2", "6")],
                )
        self.assertEqual(
            counts,
            Counter(
                pages=17,
                blocks=417,
                inline=20,
                table=22,
                decimal_spacing=18,
                cjk_spacing=7,
                thousands=2,
                horizontal_space=17,
            ),
        )

    def test_cli(self):
        for path in SOURCES:
            with tempfile.TemporaryDirectory() as tmp:
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "src.step1_ingest.processing.text_cleaner",
                        str(path),
                        "--output-dir",
                        tmp,
                        "--cleaner-mode",
                        "v2",
                    ],
                    check=True,
                    cwd=ROOT,
                )
                log = json.loads((Path(tmp) / "cleaning_log.json").read_bytes())
                self.assertEqual(log["cleaner_version"], "v2")
                self.assertEqual(
                    Document.model_validate_json(
                        (Path(tmp) / "cleaned.json").read_bytes()
                    ),
                    clean_document(
                        Document.model_validate_json(path.read_bytes()), "v2"
                    ),
                )


@unittest.skipUnless(
    os.environ.get("M5_BENCHMARK"), "Set M5_BENCHMARK to benchmark directory"
)
class ExtraLayouts(unittest.TestCase):
    def test_real_zip_blocks(self):
        base = Path(os.environ["M5_BENCHMARK"])
        seen = {path.parent.parent.name for path in SOURCES}
        annotations = 0
        for _, items in samples(base, seen):
            for b in items:
                e = review_block(b, (b.type, None, {}), _labels(b))
                self.assertIsNone(e["fallback"], b.evidence)
                self.assertEqual(len(e["formula_locations"]), len(b.formulas))
                annotations += sum(
                    f["surface"] != "content" for f in e["formula_locations"]
                )
                self.assertEqual(
                    restore(e["normalized_content"], e["normalized_changes"]), b.content
                )
        self.assertGreater(annotations, 0)
