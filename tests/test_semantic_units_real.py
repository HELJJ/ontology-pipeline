"""Offline end-to-end assertions against the two reviewed PDFs only."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.review_semantic_samples import physical_samples
from scripts.run_step1_parse import SAMPLES
from src.common.schemas import Document
from src.step1_ingest.processing.quality_checker import check_quality
from src.step1_ingest.processing.semantic_units import build_semantic_units, read_units
from src.step1_ingest.processing.structure_builder import build_structure, ref
from src.step1_ingest.processing.text_cleaner import clean_document

ROOT = Path(__file__).resolve().parents[1]
M3 = Path(os.environ.get("M5_INPUT_ROOT", ROOT / "data/acceptance/m3"))
DOCS = [M3 / key for _, key, _, _ in SAMPLES]
BENCHMARK = Path(os.environ.get("M5_BENCHMARK", ROOT / "data/benchmark"))


def key(page, index):
    return f"/pages/{page - 1}/blocks/{index}"


def refs(unit):
    return [s["block"] for s in unit["sources"]]


def at(units, *positions):
    required = {key(*p) for p in positions}
    (match,) = [u for u in units if required.issubset(refs(u))]
    return match["text"]


@unittest.skipUnless(
    all((d / "normalized/document.json").exists() for d in DOCS),
    "real M4 PDFs required",
)
class SemanticReading(unittest.TestCase):
    def test_same_source_wrong_cleaner_report(self):
        root = DOCS[0]
        raw = Document.model_validate_json(
            (root / "normalized/document.json").read_bytes()
        )
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            v2 = build_structure(clean_document(raw, "v2"))
            (folder / "structured.json").write_text(
                v2.model_dump_json(), encoding="utf8"
            )
            (folder / "semantic_units.json").write_text(
                json.dumps(build_semantic_units(v2)), encoding="utf8"
            )
            report = folder / "quality_report.json"
            qc = check_quality(build_structure(clean_document(raw, "legacy")), root)
            report.write_text(json.dumps(qc), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "findings"):
                read_units(folder, report, "rag", doc_dir=root)

    def test_cli_both_modes(self):
        for root, verify in zip(DOCS, (self.paper, self.standard), strict=True):
            raw = Document.model_validate_json(
                (root / "normalized/document.json").read_bytes()
            )
            ids = None
            for mode in ("legacy", "v2"):
                with (
                    self.subTest(doc=root.name, mode=mode),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    folder = Path(tmp)
                    doc = clean_document(raw, mode)
                    path = folder / "cleaned.json"
                    path.write_text(doc.model_dump_json(), encoding="utf8")
                    cmd = [
                        sys.executable,
                        "-m",
                        "src.step1_ingest.processing.structure_builder",
                        str(path),
                        "--output-dir",
                        tmp,
                    ]
                    subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True)
                    artifact = folder / "semantic_units.json"
                    first = artifact.read_bytes()
                    subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True)
                    self.assertEqual(first, artifact.read_bytes())
                    data = json.loads(first)
                    self.assertEqual(build_semantic_units(doc), data)
                    self.assertEqual(
                        doc, Document.model_validate_json(path.read_bytes())
                    )
                    units = data["units"]
                    new = [u["id"] for u in units]
                    self.assertEqual(len(new), len(set(new)))
                    if ids is not None:
                        self.assertEqual(ids, new)
                    ids = new
                    self.assertEqual(
                        [u["order"] for u in units], list(range(len(units)))
                    )
                    self.evidence(raw, units)
                    built = Document.model_validate_json(
                        (folder / "structured.json").read_bytes()
                    )
                    qc = check_quality(built, root)
                    self.assertTrue(qc["source_verified"])
                    report = folder / "quality_report.json"
                    report.write_text(json.dumps(qc), encoding="utf8")
                    views = {
                        name: read_units(folder, report, name, doc_dir=root)
                        for name in ("rag", "cq", "terms")
                    }
                    for view in views.values():
                        self.assertTrue(
                            all(
                                u["status"] == "ready" and not u["review_reasons"]
                                for u in view
                            )
                        )
                    verify(data, **views)
                    other = next(d for d in DOCS if d != root)
                    wrong = check_quality(
                        Document.model_validate_json(
                            (other / "normalized/document.json").read_bytes()
                        ),
                        other,
                    )
                    report.write_text(json.dumps(wrong), encoding="utf8")
                    with self.assertRaises(ValueError):
                        read_units(folder, report, "rag", doc_dir=root)

    def evidence(self, raw, units):
        sources = [s for u in units for s in u["sources"]]
        original = {ref(b.evidence): b for p in raw.pages for b in p.blocks}
        self.assertCountEqual([s["block"] for s in sources], list(original))
        self.assertEqual(
            sum(len(s["formulas"]) for s in sources), 23 if raw.page_count == 4 else 19
        )
        for u in units:
            for s in u["sources"]:
                b = original[s["block"]]
                self.assertEqual(s["evidence"], b.evidence.model_dump(mode="json"))
                self.assertEqual(s["physical_page"], b.evidence.page_idx + 1)
                self.assertEqual(
                    s["formulas"], [f.model_dump(mode="json") for f in b.formulas]
                )
                start, end = s["span"]
                self.assertTrue(0 <= start <= end <= len(u["source_text"]))
                if u["status"] == "ready" and b.type == "text":
                    self.assertEqual(
                        "".join(u["source_text"][start:end].split()),
                        "".join(b.content.split()),
                    )

    def paper(self, data, rag, cq, terms):
        self.assertFalse(terms)
        self.assertEqual(rag, cq)
        self.assertEqual(
            [p["printed"] for p in data["pages"]], [None, "77", "78", "84"]
        )
        neighbors = {key(4, j) for j in [3, 4, 5, 6, 7, 11, 12, 13, 14, 15, 16]}
        self.assertEqual(
            {r for u in data["units"] if u["role"] == "neighbor" for r in refs(u)},
            neighbors,
        )
        visible = {r for u in rag for r in refs(u)}
        self.assertFalse(visible & (neighbors | {key(3, 19), key(4, 8)}))
        self.assertNotRegex(
            "\n".join(u["text"] for u in rag), r"村庄|束堤|上接第|下转第"
        )
        self.assertEqual(sum(e["decision"] == "join" for e in data["relations"]), 7)
        self.assertTrue(
            any(
                e["previous"] == key(3, 18)
                and e["current"] == key(4, 3)
                and e["decision"] == "review"
                for e in data["relations"]
            )
        )
        for a, b, text in [
            ((1, 16), (1, 17), "施工支洞，支洞一般"),
            ((1, 23), (2, 3), "与投标阶段"),
            ((2, 11), (2, 12), "AVH.160.132.4.10"),
            ((2, 24), (3, 3), "增加深孔 100～200 m"),
            ((3, 8), (3, 9), "掘进的关键"),
            ((3, 18), (4, 9), "施工期围岩变形收敛监测"),
            ((4, 10), (4, 17), "关键技术和工程实践"),
        ]:
            self.assertIn(text, at(rag, a, b))
        for t in ["82 m²", "43 m²", "94.95～113.53 m²", "51.76～59.81 m²"]:
            self.assertIn(t, at(rag, (1, 15)))
        self.assertIn("165 m [1 - 2]", at(rag, (1, 18)))
        self.assertIn("不小于 0.3 m/s", at(rag, (2, 5)))
        table = at(rag, (3, 10))
        self.assertIn("Q5 类围岩最大循环进尺为 1.0 m", table)
        self.assertIn("Q4</td><td>1.5", table)

    def standard(self, data, rag, cq, terms):
        self.assertEqual(
            [p["printed"] for p in data["pages"]],
            [None, "I", *map(str, range(1, 11)), None],
        )
        self.assertEqual([u["number"] for u in terms], [f"3.{i}" for i in range(1, 10)])
        self.assertEqual(
            [len(u["term"]["names"]) for u in terms], [1, 1, 1, 2, 2, 2, 1, 1, 1]
        )
        self.assertTrue(
            all(
                u["term"]["definition"].endswith("。") and u["section"] == refs(u)[0]
                for u in terms
            )
        )
        self.assertIn(
            "标准的、常用的工作状态", at(terms, (4, 32), (4, 33), (4, 34), (5, 1))
        )
        self.assertIn("ISO 7096:1982", at(rag, (3, 22), (4, 1)))
        self.assertEqual(sum(e["decision"] == "join" for e in data["relations"]), 7)
        self.assertEqual([u for u in rag if u["role"] != "normative_reference"], cq)
        self.assertIn(
            "关闭门窗、开动空气调节与净化装置时，司机室内的噪声不应超过 85 dB(A)，噪声应按 GB/T 13325 的规定进行检测",
            at(cq, (6, 21), (7, 1)),
        )
        self.assertIn("行车制动器。制动系统", at(cq, (7, 34), (8, 1)))
        self.assertIn("只允许操作者通过人为的启动来进行", at(cq, (10, 32), (11, 1)))
        self.assertIn("标牌所示内容；\n——委托修理", at(cq, (11, 37), (12, 1)))
        self.assertIn("安装说明;\n——故障诊断", at(cq, (12, 16), (13, 1), (13, 5)))
        table = at(cq, (5, 17), (6, 1))
        self.assertEqual(table.count("序号"), 1)
        self.assertEqual(
            re.findall(r"<tr><td>(\d+)</td>", table), list(map(str, range(1, 26)))
        )
        fire = at(cq, (9, 13)).replace("$", "").replace(r"\,", "").replace(" ", "")
        for condition, count, mass in [
            ("不大于50kW", 1, 2),
            ("大于50kW，小于200kW", 1, 6),
            ("不小于200kW", 2, 6),
        ]:
            self.assertIn(
                f"额定功率{condition}的钻机，至少应配备{count}个灭火介质不少于{mass}kg的灭火器",
                fire,
            )
        exhaust = at(cq, (9, 26), (9, 27))
        self.assertNotIn("露天", exhaust)
        for t in [
            "井下作业的内燃钻机",
            "并不可直接排放,还应经过净化处理",
            "CO</td><td> $NO_{x}$",
            r"\leqslant 1\ 500 \times 10^{-6}$ </td><td> $\leqslant 1\ 000 \times 10^{-6}",
            "其中 $NO$ 含量占90%以上",
        ]:
            self.assertIn(t, exhaust)
        self.assertIn("直径不小于250mm的钻机,最少应配备两名操作者", at(cq, (12, 15)))
        exception = at(cq, (13, 7), (13, 8), (13, 12))
        self.assertIn("必须有两个对安全条例完全熟悉的人", exception)
        self.assertIn(
            "只有当钻机完全处于停机状态,启动开关无人能够触及时,才允许一个人独自",
            exception,
        )

    @unittest.skipUnless(
        (BENCHMARK / "inventory.json").exists() and (M3.parent / "m1.json").exists(),
        "real benchmark and M1 required",
    )
    def test_physical_benchmark(self):
        counts = []
        for name, doc in physical_samples(BENCHMARK, M3.parent):
            counts.append((doc.page_count, sum(len(p.blocks) for p in doc.pages)))
            for mode in ("legacy", "v2"):
                units = build_semantic_units(clean_document(doc, mode))["units"]
                self.assertCountEqual(
                    [r for u in units for r in refs(u)],
                    [ref(b.evidence) for p in doc.pages for b in p.blocks],
                )
                ready = [u for u in units if u["status"] == "ready"]
                if name.startswith("S02"):
                    self.assertFalse(
                        any(
                            s["physical_page"] == 6 for u in ready for s in u["sources"]
                        )
                    )
                    self.assertIn(
                        "为了将比较判断",
                        at(
                            [
                                u
                                for u in units
                                if "missing_section_parent" in u["review_reasons"]
                            ],
                            (2, 9),
                            (2, 10),
                        ),
                    )
                    self.assertIn("防排水形式判定标准", at(ready, (5, 10), (5, 11)))
                if name.startswith("S04"):
                    self.assertEqual(len([u for u in ready if u["role"] == "term"]), 3)
                    self.assertEqual(at(ready, (12, 18), (13, 1)).count("序号"), 1)
                if name.startswith("S05"):
                    self.assertIn("厚度计测量，保持时间", at(ready, (9, 11), (10, 1)))
                if name.startswith("S06"):
                    self.assertIn("枢纽段改扩建工程", at(ready, (5, 16), (6, 1)))
        self.assertEqual(counts, [(6, 137), (16, 163), (16, 185), (12, 107)])
