"""M7 gate regression against real archived PDFs and physical MinerU outputs."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.review_gate_samples import APPROVED, BATCH
from scripts.review_semantic_samples import physical_samples
from scripts.run_step1_parse import CORPUS, OUT, SAMPLES, load, publish, verified_digest
from src.common.schemas import Document
from src.step1_ingest.parser_client import _validate
from src.step1_ingest.processing.quality_checker import check_quality
from src.step1_ingest.processing.quality_gate import LEVEL, check_gate, inspect_units
from src.step1_ingest.processing.semantic_units import project, read_units
from src.step1_ingest.processing.structure_builder import analyze
from src.step1_ingest.processing.text_cleaner import clean_with_log

BENCHMARK = Path(os.environ.get("M5_BENCHMARK", "data/benchmark"))
PAPER, STANDARD = [s[1] for s in SAMPLES]


class QualityGate(unittest.TestCase):
    def audit(self, gate, counts):
        raw, groups = gate["raw"], gate["groups"]
        self.assertEqual((len(raw), len(groups)), counts)
        self.assertEqual((gate["raw_count"], gate["group_count"]), counts)
        self.assertCountEqual(
            [i for g in groups for i in g["members"]], range(len(raw))
        )
        for g in groups:
            items = [raw[i] for i in g["members"]]
            self.assertEqual(g["risk"], max((i["risk"] for i in items), key=LEVEL.get))
            for item in items:
                self.assertEqual(g["anchor"], item["anchor"])
                for k in ("locations", "unit_ids", "purposes"):
                    for value in item[k]:
                        self.assertIn(value, g[k])

    @unittest.skipUnless(
        all(
            (out / "m6" / key / "semantic_units.json").exists()
            for out in (OUT, OUT / "v2")
            for key in (PAPER, STANDARD)
        ),
        "Both real offline runs required",
    )
    def test_modes_and_boundaries(self):
        for out, other, mode in ((OUT, OUT / "v2", "legacy"), (OUT / "v2", OUT, "v2")):
            for key in (PAPER, STANDARD):
                folder = out / "m6" / key
                data = load(folder / "semantic_units.json")
                if "cleaner_mode" not in data:
                    self.skipTest("Regenerate M6 with mode marker")
                path = out / "m7" / key / "quality_report.json"
                report = load(path)
                g = report["gate"]
                self.assertEqual(g["cleaner_mode"], mode)
                self.assertEqual(
                    [i["detail"] for i in g["raw"] if i["module"] == "M7"],
                    report["issues"],
                )
                self.audit(
                    g,
                    ((42 if mode == "legacy" else 43), 25)
                    if key == PAPER
                    else (19, 12),
                )
                self.assertEqual(g["risk_counts"], {"low": g["group_count"]})
                self.assertEqual(
                    g["checked_units"]["condition_negation"], 20 if key == PAPER else 79
                )
                self.assertEqual(
                    g["checked_units"]["quantity_unit"], 33 if key == PAPER else 108
                )
                boundaries = {
                    tuple(i["anchor"]): i
                    for i in g["groups"]
                    if i["family"] == "boundary"
                }
                if key == PAPER:
                    keywords = [
                        u
                        for u in data["units"]
                        if u["text"].replace(" ", "").startswith("关键词")
                    ]
                    self.assertEqual(len(keywords), 1)
                    self.assertIn("独头掘进", keywords[0]["text"])
                    self.assertEqual(keywords[0]["role"], "metadata")
                    self.assertFalse(g["purposes"]["terms"]["scope"])
                    self.assertEqual(
                        g["purposes"]["terms"]["reasons"], ["no_ready_units"]
                    )
                    # Same previous block, two distinct targets and outcomes.
                    for target in (3, 9):
                        self.assertIn(
                            ("/pages/2/blocks/18", f"/pages/3/blocks/{target}"),
                            boundaries,
                        )
                    self.assertEqual(
                        sum(i["family"] == "printed_jump" for i in g["groups"]), 2
                    )
                else:
                    table = boundaries["/pages/4/blocks/17", "/pages/5/blocks/1"]
                    self.assertEqual(
                        {g["raw"][i]["code"] for i in table["members"]},
                        {"continued_table", "continuation_unverified", "table"},
                    )
                for name, n in zip(
                    ("terms", "rag", "cq"),
                    (0, 35, 35) if key == PAPER else (9, 114, 82),
                    strict=True,
                ):
                    decision = g["purposes"][name]
                    self.assertEqual(decision["decision"], "pass" if n else "block")
                    self.assertEqual(len(decision["released"]), n)
                    self.assertEqual(
                        decision["released"],
                        [u["id"] for u in read_units(folder, path, name)],
                    )
                with self.assertRaises(ValueError):
                    read_units(folder, other / "m7" / key / path.name, "rag")
                doc = Document.model_validate_json(
                    (folder / "structured.json").read_bytes()
                )
                for root, artifact in (
                    (None, data),
                    (OUT / "m3" / key, None),
                    (
                        OUT / "m3" / key,
                        load(other / "m6" / key / "semantic_units.json"),
                    ),
                ):
                    denied = check_gate(doc, root, artifact, mode)["gate"]
                    self.assertTrue(
                        all(
                            v["decision"] == "block" and not v["released"]
                            for v in denied["purposes"].values()
                        )
                    )

    @unittest.skipUnless(
        (OUT / "m6" / PAPER / "structured.json").exists(), "Real M6 required"
    )
    def test_cli_terms(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.step1_ingest.processing.quality_checker",
                    OUT / "m6" / PAPER / "structured.json",
                    "--doc-dir",
                    OUT / "m3" / PAPER,
                    "--purpose",
                    "terms",
                    "--output-dir",
                    tmp,
                ],
                check=False,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            gate = load(Path(tmp) / "quality_report.json")["gate"]
            self.assertEqual(gate["purposes"]["terms"]["decision"], "block")
            self.assertEqual(gate["purposes"]["rag"]["decision"], "pass")

    @unittest.skipUnless(
        (BENCHMARK / "inventory.json").exists() and (OUT / "m1.json").exists(),
        "Real benchmark required",
    )
    def test_physical_packages(self):
        counts = []
        for name, original in physical_samples(BENCHMARK, OUT):
            for mode in ("legacy", "v2"):
                clean, log = clean_with_log(original, mode)
                doc, review = analyze(clean)
                data = project(doc, review)
                gate = inspect_units(
                    doc, data, check_quality(doc), original, log, review=review
                )
                expected = {
                    "S02": (75 if mode == "legacy" else 76, 34),
                    "S04": (15, 6),
                    "S05": (20, 10),
                    "S06": (13, 5),
                }[name[:3]]
                self.audit(gate, expected)
                self.assertTrue(
                    all(
                        v["decision"] == "block" and "source_unchecked" in v["reasons"]
                        for v in gate["purposes"].values()
                    )
                )
                self.assertGreater(gate["risk_counts"]["medium"], 0)
                if name.startswith("S04"):
                    cover = data["units"][:2]
                    self.assertEqual(
                        [u["text"] for u in cover], ["ICS 93.060 CCS P 21", "**DB61**"]
                    )
                    for u in cover:
                        self.assertEqual(
                            (u["role"], u["status"]), ("metadata", "excluded")
                        )
                        self.assertNotIn(u["id"], gate["purposes"]["rag"]["scope"])
                    self.assertNotIn(
                        "section_parent", gate["purposes"]["rag"]["reasons"]
                    )
                    self.assertEqual(
                        sum(
                            u["role"] == "term" and u["status"] == "ready"
                            for u in data["units"]
                        ),
                        3,
                    )
                if name.startswith("S02"):
                    self.assertEqual(
                        sum(
                            g["family"] == "missing_section_parent"
                            for g in gate["groups"]
                        ),
                        4,
                    )
                    self.assertIn("unpaired_resume", gate["purposes"]["rag"]["reasons"])
                counts.append(gate["group_count"])
        self.assertEqual(counts, [34, 34, 6, 6, 10, 10, 5, 5])

    @unittest.skipUnless(
        (BATCH / "m3" / APPROVED["S04"][0] / "original.pdf").exists(),
        "Archived local standard required",
    )
    def test_empty_page_needs_original_and_cli_review(self):
        key = APPROVED["S04"][0]
        root = BATCH / "m3" / key
        digest = load(BATCH / f"{key}.receipt.json")["output"]["sha256sum"]
        with tempfile.TemporaryDirectory() as tmp:
            publish(BATCH / "m2" / key, Path(tmp), digest)
            for out in (BATCH, BATCH / "v2"):
                m6 = out / "m6" / key
                doc = Document.model_validate_json(
                    (m6 / "structured.json").read_bytes()
                )
                data = load(m6 / "semantic_units.json")
                denied = check_gate(doc, Path(tmp) / key, data)
                self.assertTrue(denied["source_verified"])
                self.assertEqual(denied["status"], "FAILED")
                self.assertIn(
                    "empty_page", denied["gate"]["purposes"]["terms"]["reasons"]
                )
                for purpose, expected in (("terms", 0), ("rag", 2), ("cq", 2)):
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "src.step1_ingest.processing.quality_checker",
                            m6 / "structured.json",
                            "--doc-dir",
                            root,
                            "--purpose",
                            purpose,
                            "--output-dir",
                            tmp,
                        ],
                        check=False,
                        capture_output=True,
                    )
                    self.assertEqual(result.returncode, expected, result.stderr)
                    path = Path(tmp) / "quality_report.json"
                    gate = load(path)["gate"]
                    self.assertEqual(gate["risk_counts"], {"low": 3, "medium": 2})
                    self.assertEqual(gate["purposes"]["rag"]["reasons"], ["boundary"])
                    released = read_units(m6, path, purpose)
                    if purpose == "terms":
                        self.assertEqual(
                            [u["term"]["names"][0].split()[0] for u in released],
                            ["二次衬砌", "带模注浆", "无骨架台车"],
                        )
                        self.assertIn("初凝之前", released[1]["term"]["definition"])
                    else:
                        self.assertEqual(released, [])

    @unittest.skipUnless(
        (BATCH / "summary.json").exists(), "Real serial expansion required"
    )
    def test_expansion_replay(self):
        summary = load(BATCH / "summary.json")
        for name, (key, pages) in APPROVED.items():
            m2 = BATCH / "m2" / key
            root = BATCH / "m3" / key
            receipt = load(BATCH / f"{key}.receipt.json")
            original = CORPUS / receipt["task"]["files"][0]["file_name"]
            digest = verified_digest(original, m2, False, receipt_root=BATCH)
            self.assertEqual(publish(m2, BATCH / "m3", digest)["status"], "unchanged")
            with tempfile.TemporaryDirectory() as tmp:
                shutil.copyfile(m2 / "result.zip", Path(tmp) / "result.zip")
                _validate(Path(tmp), pages)
                for file in (
                    "middle_json.json",
                    "structured_content.json",
                    "markdown.md",
                ):
                    self.assertEqual(
                        (Path(tmp) / file).read_bytes(), (m2 / file).read_bytes()
                    )
            for out, item in zip((BATCH, BATCH / "v2"), summary[name], strict=True):
                m6 = out / "m6" / key
                report = load(out / "m7" / key / "quality_report.json")
                doc = Document.model_validate_json(
                    (m6 / "structured.json").read_bytes()
                )
                artifact = load(m6 / "semantic_units.json")
                self.assertEqual(doc.result_sha256, digest)
                self.assertTrue(report["source_verified"])
                self.assertEqual(report, check_gate(doc, root, artifact))
                gate = report["gate"]
                counts, decisions = {
                    "S02": (
                        (68 if out == BATCH else 69, 27),
                        ("block", "block", "block"),
                    ),
                    "S04": ((14, 5), ("pass", "review", "review")),
                    "S05": ((18, 8), ("block", "block", "block")),
                    "S06": ((12, 4), ("block", "review", "review")),
                }[name]
                self.audit(gate, counts)
                self.assertEqual(
                    tuple(
                        gate["purposes"][p]["decision"] for p in ("terms", "rag", "cq")
                    ),
                    decisions,
                )
                self.assertEqual(item["rag_exit"], 2 if decisions[1] == "review" else 1)
                if name == "S02":
                    equations = [
                        b for p in doc.pages for b in p.blocks if b.type == "equation"
                    ]
                    self.assertEqual(len(equations), 6)
                    self.assertTrue(
                        all(
                            b.formulas[0].evidence == b.evidence
                            and b.formulas[0].content == b.content
                            for b in equations
                        )
                    )
                    failures = [
                        i for i in report["issues"] if i["severity"] == "FAILED"
                    ]
                    self.assertEqual(len(failures), 6)
                    for i in failures:
                        (e,) = i["evidence"]
                        self.assertEqual(
                            doc.pages[e["page_idx"]].blocks[e["block_idx"]].type,
                            "footer",
                        )
                if name == "S05":
                    self.assertEqual(
                        [p.physical_page for p in doc.pages if not p.blocks], [2, 4, 15]
                    )
                    self.assertIn("empty_page", gate["purposes"]["rag"]["reasons"])
                if name == "S06":
                    self.assertEqual(
                        sum(b.type == "chart" for p in doc.pages for b in p.blocks), 2
                    )
                    self.assertIn(
                        "missing_section_parent", gate["purposes"]["cq"]["reasons"]
                    )
