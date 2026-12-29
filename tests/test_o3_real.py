"""Opt-in tests. No fixture generation, prompts, model calls or review writes."""

import os
import unittest
from collections import Counter
from pathlib import Path

from scripts.o3_audit import diagnostic, package
from src.ontology.o3 import (
    build,
    checked_anchors,
    digest,
    generic,
    guard_batch,
    search,
    span_check,
)


@unittest.skipUnless(
    os.getenv("O3_ARCHIVE") and os.getenv("O3_DATA"), "needs real snapshot"
)
class RealAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.environ["O3_DATA"])
        cls.archive = Path(os.environ["O3_ARCHIVE"])
        cls.docs, cls.bindings, cls.evidence = package(cls.archive)
        cls.result = diagnostic(cls.root, cls.archive)

    def test_strict_denial(self):
        self.assertFalse(self.result["formal_attempted"])
        self.assertNotIn("cqs", self.result)
        self.assertIsNone(self.result["config_set_version"])
        for state in self.result["sources"]:
            self.assertEqual(state["manifest_units"], 0)
            self.assertEqual(state["cq_gate"], "review")
            self.assertFalse(state["version_match"])
        self.assertEqual(sum(s["m6_units"] for s in self.result["sources"]), 543)

    def test_no_implicit_config(self):
        with self.assertRaisesRegex(TypeError, "unapproved O2"):
            build(
                self.root / "ledger.json",
                self.docs[0],
                approved_digest=digest(self.docs[0]),
            )

    def test_binding_coordinates(self):
        self.assertEqual(len(self.result["historical_drafts"]), 100)
        self.assertEqual(len(self.result["evidence"]), 737)
        self.assertEqual(self.result["located_blocks"], 572)
        for q in self.result["historical_drafts"]:
            self.assertEqual(q["status"], "diagnostic_only")
            key = q["evidence_ids"][0]
            e = self.result["evidence"][key]
            self.assertEqual(
                e["source_text"][slice(*q["span"])], q["expected_answer"]["verbatim"]
            )
            self.assertEqual(q["expected_answer"]["currency"], "unknown")
            self.assertIsNone(q["dependencies"]["value_role"])
        a, b = self.bindings[:2]
        with self.assertRaises(ValueError):
            span_check(
                self.result["evidence"][a["evidence_ids"][0]]["source_text"],
                b["span"],
                b["raw"],
            )

    def test_tables_and_uncovered(self):
        tables = self.result["table_audit"]
        self.assertEqual(len(tables), 29)
        cells = [c for t in tables.values() for c in t["cells"]]
        self.assertTrue(any(c["cited"] for c in cells))
        self.assertTrue(any(not c["cited"] for c in cells))
        for key in tables:
            self.assertIn("notes", self.result["evidence"][key]["table_context"])
            self.assertIn("footnotes", self.result["physical_blocks"][key])
        self.assertTrue(
            any(self.result["physical_blocks"][k]["footnotes"] for k in tables)
        )
        self.assertEqual(len(self.result["audit_uncovered"]), 699)

    def test_aggregate_label_and_granularity_guard(self):
        for label in ("O9", "O９", "business_blind", "holdout", "盲测"):
            with self.assertRaises(ValueError):
                guard_batch([self.bindings, {label: self.docs}])
        with self.assertRaises(ValueError):
            generic("厂商型号实例")

    def test_reference_search(self):
        self.assertTrue(self.result["references"])
        for hit in self.result["references"]:
            self.assertEqual(hit["hop"], 2)
            self.assertEqual(hit["expanded_titles"], 3)
            self.assertEqual(hit["external_titles"], 0)
            self.assertFalse(hit["complete"])
            self.assertNotEqual(hit["status"], "not_found_in_corpus")
        # Exhaustiveness here is relative to the actual package, never the 230 corpus.
        pool = self.result["evidence"]
        seeds = {
            k: v
            for k, v in pool.items()
            if v["document_sha256"] == self.docs[0]["document_sha256"]
        }
        rest = {k: v for k, v in pool.items() if k not in seeds}
        term = self.bindings[-1]["raw"]
        self.assertEqual(search([term], seeds, rest, pool)["status"], "candidate")
        terms = [self.bindings[0]["raw"], term]
        self.assertEqual(
            search(terms, seeds, rest, pool)["status"], "not_found_in_corpus"
        )
        self.assertEqual(search(terms, seeds, {}, pool)["status"], "search_incomplete")

    def test_all_current_coordinates(self):
        units = self.result["current_units"]
        self.assertEqual(len(units), 279)
        self.assertEqual(
            [(s["ready"], s["spans"]) for s in self.result["sources"]],
            [(59, 76), (114, 359), (26, 26), (80, 80)],
        )
        self.assertEqual(sum(s["spans"] for s in self.result["sources"]), 541)
        self.assertEqual(
            Counter(self.result["historical_alignment"].values()),
            {"ready": 77, "review": 7, "ambiguous": 16},
        )
        for s in self.result["sources"]:
            self.assertEqual((s["current_events"], s["cq_released"]), (0, 0))
            self.assertIn("nonbaseline_format", s["blockers"])

    def test_discovery_without_history(self):
        from src.ontology.o3_discovery import discover

        units = self.result["current_units"]
        candidates = discover(units)
        self.assertEqual(candidates, self.result["current_candidates"])
        self.assertEqual(len({q["candidate_id"] for q in candidates}), len(candidates))
        self.assertEqual(
            [s["current_candidates"] for s in self.result["sources"]], [103, 118, 5, 36]
        )
        self.assertEqual(
            sum(s["ambiguous_questions"] for s in self.result["sources"]), 6
        )
        for q in candidates:
            ev = q["evidence"]
            u = units[ev["unit_id"]]
            self.assertEqual(u["result_sha256"], ev["result_sha256"])
            self.assertIn(
                q["status"],
                ("needs_o2_review", "ambiguous_question", "blocked_dependency"),
            )
            self.assertTrue(q["question_type"])
            self.assertEqual(
                checked_anchors(u, ev["span"], q["expected_answer"]["verbatim"]),
                ev["anchors"],
            )
            for dep in ev["context"]:
                self.assertEqual(
                    checked_anchors(u, dep["span"], dep["quote"]), dep["anchors"]
                )
            if q["question_type"] == "appendix_reference":
                self.assertTrue(
                    any(
                        c.get("role") == "caption" and "车道" in c["quote"]
                        for c in ev["context"]
                    )
                )
                self.assertEqual(q["fact_policy"], "informative_reference")
                self.assertIn("作业线", q["question"])
                self.assertNotIn("如何规定", q["question"])

    def test_standard_codes_and_product(self):
        refs = [x for x in self.bindings if x.get("reference")]
        self.assertEqual(len(refs), 3)
        for x in refs:
            generic(x["raw"])
        self.assertEqual(
            len({x["question"] for x in self.result["historical_drafts"]}), 100
        )
        # A standard beside an organization or equipment designation cannot exempt it.
        import re

        for pattern in (r"[\u4e00-\u9fff]+有限公司", r"\d+型\(柴、电\)"):
            names = [
                m for x in self.evidence for m in re.findall(pattern, x["source_text"])
            ]
            self.assertTrue(names)
            with self.assertRaises(ValueError):
                generic(refs[0]["reference"] + " " + names[0])
        for x in self.bindings:
            generic(x["raw"])

    def test_table_notes_and_columns(self):
        from src.ontology.o3_discovery import coverage

        tables = self.result["table_audit"]
        self.assertEqual(
            Counter(c["cited"] for t in tables.values() for c in t["cells"]),
            {True: 30, False: 1551},
        )
        annotations = [k for k, v in tables.items() if v["annotations"]]
        self.assertEqual(len(annotations), 2)
        for k in annotations:
            src = self.result["evidence"][k]
            block = self.result["physical_blocks"][k]
            meta = coverage(src["source_text"], [block], [], [(0, "footnotes", 0)])
            self.assertTrue(meta["annotations"][0]["cited"])
            self.assertTrue(meta["columns"])
            self.assertFalse(any(c["cited"] for c in meta["cells"]))
            text = meta["annotations"][0]["text"]
            self.assertIn(
                k,
                search([text], {}, {k: dict(src, blocks=[block])}, None)["candidates"],
            )

    def test_private_boundary(self):
        from src.ontology.o3_boundary import frozen_input, validate_o4

        with self.assertRaisesRegex(ValueError, "isolated modeling path"):
            frozen_input(self.archive.parent, digest(self.docs))
        with self.assertRaises(ValueError):
            validate_o4(self.result, None, None)
        self.assertTrue(
            {
                "invalid_workbench_root",
                "phase3_v2_missing",
                "missing_O1_SQLite",
                "publication_missing_or_incompatible",
            }
            <= set(self.result["workbench"]["issues"])
        )

    def test_private_input_links_and_digest(self):
        import hashlib
        import json
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from src.ontology.o3 import canonical
        from src.ontology.o3_boundary import frozen_input

        with TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            with ZipFile(self.archive) as z:
                raw = z.read("O2-v0.8/source/digests.json")
            material = canonical(json.loads(raw)).encode()
            original = root / "digests.json"
            original.write_bytes(material)
            original.chmod(0o400)
            directory = root / "modeling"
            directory.mkdir(mode=0o700)
            snap = directory / "o3.json"
            snap.symlink_to(original)
            checksum = hashlib.sha256(material).hexdigest()
            with self.assertRaises(OSError):
                frozen_input(directory, checksum)
            snap.unlink()
            os.link(original, snap)
            with self.assertRaisesRegex(ValueError, "permissions"):
                frozen_input(directory, checksum)
            snap.unlink()
            original.rename(snap)
            with self.assertRaisesRegex(ValueError, "snapshot not approved"):
                frozen_input(directory, hashlib.sha256(raw).hexdigest())
            # Real O2 metadata contains an evaluation label. Its digest alone
            # does not bypass the batch check. Do not follow any referenced file.
            with self.assertRaisesRegex(ValueError, "forbidden evaluation label"):
                frozen_input(directory, checksum)
            snap.unlink()
            snap.write_bytes(canonical(self.bindings).encode())
            snap.chmod(0o400)
            self.assertEqual(
                frozen_input(directory, digest(self.bindings)), self.bindings
            )

    def test_no_assumed_approvals(self):
        from src.ontology.o3 import validate_dictionary
        from src.ontology.o3_boundary import validate_dependencies

        with self.assertRaises(ValueError):
            validate_dictionary({})
        for b in self.bindings:
            with self.assertRaisesRegex(ValueError, "missing scope evidence"):
                validate_dependencies(b, self.docs[0], {}, [])

    @unittest.skipUnless(
        os.getenv("O3_PRIOR"), "requires the verified d4126e9 diagnostic hash"
    )
    def test_259_dispositions(self):
        from scripts.o3_regression import compare

        audit = compare(Path(os.environ["O3_PRIOR"]).read_bytes(), self.result)
        self.assertEqual(len(audit["changes"]), 259)
        self.assertEqual(len(audit["additional"]), 3)
        self.assertEqual(len(audit["prior_gaps"]), 42)
        self.assertTrue(
            all(g["disposition"] == "still_blocked" for g in audit["prior_gaps"])
        )
        self.assertEqual(len(audit["additional_gaps"]), 0)
        self.assertEqual(
            Counter(q["disposition"] for q in audit["changes"]),
            {"needs_o2_review": 226, "blocked_dependency": 27, "ambiguous_question": 6},
        )
        self.assertEqual(
            len({q["before"]["candidate_id"] for q in audit["changes"]}), 259
        )
        self.assertTrue(
            all(
                q["evidence"]["section_evidence"]
                for q in self.result["current_candidates"]
            )
        )

    def prior_order(self):
        if not os.getenv("O3_PRIOR"):
            self.skipTest("requires prior diagnostic for ordinal join")
        from scripts.o3_regression import compare

        return [None] + [
            x["after"]
            for x in compare(Path(os.environ["O3_PRIOR"]).read_bytes(), self.result)[
                "changes"
            ]
        ]

    def test_list_hierarchy(self):
        from src.ontology.o3 import clean

        qs = self.prior_order()
        lists = [
            133,
            135,
            138,
            142,
            143,
            147,
            150,
            152,
            155,
            156,
            161,
            164,
            166,
            172,
            174,
            175,
            178,
            180,
            183,
            184,
        ]
        self.assertEqual(
            [i for i, q in enumerate(qs) if q and q["question_type"] == "list"], lists
        )
        self.assertEqual(
            [len(qs[i]["evidence"]["items"]) for i in lists],
            [4, 3, 5, 5, 3, 4, 4, 2, 4, 6, 5, 4, 10, 3, 4, 5, 3, 3, 4, 3],
        )
        for i in lists:
            ev = qs[i]["evidence"]
            u = self.result["current_units"][ev["unit_id"]]
            self.assertEqual(u["unit"]["status"], "ready")
            self.assertEqual(ev["context"][0]["role"], "introduction")
            items = ev["items"]
            self.assertEqual(
                clean(qs[i]["expected_answer"]["verbatim"]),
                clean("".join(x["quote"] for x in items)),
            )
            for item in items:
                self.assertEqual(
                    checked_anchors(u, item["span"], item["quote"]), item["anchors"]
                )
                (anchor,) = item["anchors"]
                block = u["blocks"][u["unit"]["sources"].index(anchor)]
                self.assertIn(clean(item["quote"]), clean(block["content"]))
                if item["parent"] is not None:
                    self.assertEqual(items[item["parent"]]["role"], "subheading")
        self.assertEqual(
            sum(x["parent"] is not None for x in qs[166]["evidence"]["items"]), 3
        )
        for i in (138, 164, 174, 183):
            ev = qs[i]["evidence"]
            self.assertLess(
                ev["context"][0]["anchors"][0]["physical_page"],
                ev["anchors"][-1]["physical_page"],
            )
        self.assertNotIn("加工及安装要点", qs[160]["expected_answer"]["verbatim"])
        self.assertIn("雾化", qs[168]["evidence"]["siblings"][0]["quote"])
        self.assertIn("何时", qs[199]["question"])

    def test_current_references_and_limits(self):
        qs = self.prior_order()
        for i in (6, 7, 11, 44, 75, 98, 58, 59, 70, 71):
            q = qs[i]
            self.assertEqual(q["question_type"], "reference")
            self.assertTrue(q["evidence"]["references"])
            if i != 98:
                self.assertEqual(q["status"], "blocked_dependency")
                self.assertTrue(q["gaps"])
        (target,) = qs[98]["evidence"]["references"][0]["targets"]
        self.assertEqual(target["unit_id"], qs[100]["evidence"]["unit_id"])
        self.assertIn("</table>", target["quote"])
        for i in (58, 59, 70, 71):
            self.assertTrue(
                any(
                    c.get("role") == "reference_context"
                    for c in qs[i]["evidence"]["context"]
                )
            )
        for i in (49, 77, 81, 107, 139, 141, 144, 148, 149, 165, 168, 173, 185):
            q = qs[i]
            self.assertEqual(q["question_type"], "limit")
            self.assertTrue(q["evidence"]["quantities"])
        self.assertEqual(
            [x["quote"] for x in qs[174]["evidence"]["quantities"]],
            ["3 m/min", "0.3 m", "0.5 m", "5 s", "7 d"],
        )
        self.assertIn("一般情况", qs[141]["expected_answer"]["verbatim"])
        self.assertIn("洞口", qs[86]["expected_answer"]["verbatim"])

    def test_section_provenance(self):
        from src.ontology.o3_evidence import heading_text

        qs = self.prior_order()
        for i in (150, 151, 198, 202, *range(203, 239)):
            ev = qs[i]["evidence"]
            source = self.result["current_units"][ev["unit_id"]]
            self.assertTrue(heading_text(source))
            self.assertEqual(
                [x["block_path"] for x in ev["section_evidence"]],
                source["unit"]["section_path"],
            )
            self.assertTrue(
                all(
                    x["result_sha256"] == ev["result_sha256"]
                    for x in ev["section_evidence"]
                )
            )
        self.assertNotEqual(qs[198]["question"], qs[202]["question"])
        self.assertEqual(
            sum(
                x["reason"] == "unverified_section_path"
                for x in self.result["current_gaps"]
            ),
            4,
        )

    def test_ambiguous_table_preserves_all_sources(self):
        qs = self.prior_order()
        for indices in ((100, 102, 104), (101, 103, 105)):
            group = [qs[i] for i in indices]
            self.assertEqual(len({tuple(x["evidence"]["span"]) for x in group}), 3)
            self.assertEqual(len({x["question"] for x in group}), 1)
            self.assertEqual(len({x["expected_answer"]["verbatim"] for x in group}), 1)
            for x in group:
                self.assertTrue(x["same_answer"])
                self.assertEqual(x["status"], "ambiguous_question")
                self.assertEqual(x["adjudication_reason"], "shared_type_no_row_mapping")
                self.assertEqual(
                    set(x["other_candidates"]),
                    {q["candidate_id"] for q in group if q != x},
                )
                self.assertTrue(
                    any(
                        c.get("role") == "applicable_types" and "III型" in c["quote"]
                        for c in x["evidence"]["context"]
                    )
                )
        self.assertTrue(
            any(
                g["reason"] == "appendix_coverage_unverified"
                for g in self.result["current_gaps"]
            )
        )

    def test_numeric_clause_recall(self):
        src = self.docs[0]["document_sha256"]
        expect = {
            "6.2.10": (
                ["20 mm", "500 mm", "250 mm", "300 mm"],
                ["HRB400", "均为素混凝土时", "当拱墙衬砌为钢筋混凝土"],
            ),
            "7.2.1": (
                ["9 m", "12 m", "1200 m", "9 m"],
                ["一般", "黄土隧道", "平曲线半径"],
            ),
            "7.2.2": (["10 mm", "2.0 m"], ["厚度", "每块宽度"]),
            "7.2.10": (["1.0 m", "0.5 m"], ["两侧", "宜控制", "同一侧", "不大于"]),
        }
        found = set()
        for q in self.result["current_candidates"]:
            ev = q["evidence"]
            row = self.result["current_units"][ev["unit_id"]]
            number = row["unit"]["number"]
            if ev["document_sha256"] != src or number not in expect:
                continue
            found.add(number)
            values, conditions = expect[number]
            self.assertEqual(q["question_type"], "limit")
            self.assertEqual([x["quote"] for x in ev["quantities"]], values)
            self.assertEqual(q["expected_answer"]["verbatim"], row["source_text"])
            for text in conditions:
                self.assertIn(text, q["expected_answer"]["verbatim"])
            for part in ev["clauses"] + ev["quantities"]:
                self.assertEqual(
                    checked_anchors(row, part["span"], part["quote"]), part["anchors"]
                )
        self.assertEqual(found, set(expect))

    def test_caption_only_is_not_diagram_evidence(self):
        links = []
        for uid, row in self.result["ready_coverage"].items():
            for link in row["figure_links"]:
                links.append(link)
                (target,) = link["targets"]
                self.assertEqual(target["document_sha256"], row["document_sha256"])
                self.assertEqual(target["result_sha256"], row["result_sha256"])
                self.assertEqual(target["status"], "excluded")
                self.assertTrue(target["verified_caption"])
                self.assertTrue(target["caption_bbox"] and target["bbox"])
                self.assertEqual(link["resolution"], "located_not_admitted")
                self.assertIn(uid, target["cited_by"])
                self.assertEqual(
                    self.result["current_units"][uid]["source_text"][
                        slice(*link["span"])
                    ],
                    link["value"],
                )
        self.assertEqual(len(links), 12)
        self.assertEqual(
            sum(len(c["detached"]) for c in self.result["media_inventory"]), 2
        )
        questions = [
            q
            for q in self.result["current_candidates"]
            if any(t["kind"] == "figure" for t in q["evidence"]["references"])
        ]
        self.assertEqual(len(questions), 8)
        for q in questions:
            self.assertEqual(q["status"], "blocked_dependency")
            self.assertNotIn("referenced_text", q["expected_answer"])

    def test_continuations_always_reported(self):
        groups = [g for d in self.result["media_inventory"] for g in d["continuations"]]
        self.assertEqual({g["label"] for g in groups if g["verified"]}, {"表8", "表9"})
        blocked = {g["label"] for g in groups if not g["verified"]}
        self.assertEqual(blocked, {"表10", "表a.1", "表a.2", "表a.3", "表a.4"})
        self.assertEqual(
            {g["group"]["label"] for g in self.result["current_gaps"] if "group" in g},
            blocked,
        )
        touched = [
            q
            for q in self.result["current_candidates"]
            if "unverified_continuation" in q.get("gaps", [])
        ]
        self.assertEqual(len(touched), 12)
        for q in touched:
            self.assertEqual(q["status"], "blocked_dependency")
            (group,) = q["evidence"]["continuations"]
            self.assertEqual(group["parts"][-1]["status"], "review")
            self.assertEqual(group["parts"][0]["unit_id"], q["evidence"]["unit_id"])
            self.assertNotIn(
                group["parts"][-1]["unit_id"], self.result["current_units"]
            )

    def test_reverse_audit_is_total(self):
        coverage = self.result["ready_coverage"]
        self.assertEqual(set(coverage), set(self.result["current_units"]))
        self.assertEqual(sum(x["role"] == "clause" for x in coverage.values()), 110)
        self.assertEqual(sum(len(x["parts"]) for x in coverage.values()), 541)
        self.assertEqual(
            sum(len(c["media"]) for c in self.result["media_inventory"]), 43
        )
        for uid, audit in coverage.items():
            row = self.result["current_units"][uid]
            self.assertEqual(len(audit["parts"]), len(row["unit"]["sources"]))
            for p in audit["parts"]:
                self.assertNotEqual(bool(p["reason"]), bool(p["candidate_ids"]))
        self.assertEqual(
            {q["candidate_id"] for q in self.result["current_candidates"]},
            {cid for x in coverage.values() for cid in x["candidate_statuses"]},
        )

    def test_subitems_and_mixed_standard_limit(self):
        qs = self.result["current_candidates"]
        nested = [
            q
            for q in qs
            if any(x.get("role") == "subheading" for x in q["evidence"]["context"])
        ]
        self.assertEqual(len(nested), 6)
        (mixed,) = [q for q in qs if "JTG F90" in q["expected_answer"]["verbatim"]]
        self.assertEqual(mixed["status"], "blocked_dependency")
        self.assertEqual([x["quote"] for x in mixed["evidence"]["quantities"]], ["36V"])

    def test_imperatives_and_equipment_classification(self):
        from scripts.o3_regression import compare

        new = compare(Path(os.environ["O3_PRIOR"]).read_bytes(), self.result)[
            "additional"
        ]
        for q, path, quote in zip(
            new[:2],
            ["/pages/8/blocks/4", "/pages/11/blocks/14"],
            [
                "6.2.2 仰拱和底板施工前，清除底面虚渣、积水、淤泥等杂物。",
                "7.2.11 拆除预留洞室模板时防止混凝土损坏，预埋管线孔预留穿线铁丝，封堵端头。",
            ],
            strict=True,
        ):
            self.assertEqual(q["expected_answer"]["verbatim"], quote)
            self.assertEqual(q["evidence"]["anchors"][0]["block"], path)
            self.assertEqual(q["question_type"], "requirement")
        q = new[2]
        self.assertEqual(q["question_type"], "list")
        ev = q["evidence"]
        self.assertEqual(ev["context"][0]["anchors"][0]["block"], "/pages/8/blocks/5")
        self.assertIn("I型、II型、III型三类", q["expected_answer"]["classification"])
        for i, (part, key) in enumerate(
            zip(ev["items"], ["凿岩台车", "悬臂掘进机", "挖掘机"], strict=True), 6
        ):
            self.assertIn(key, part["quote"])
            self.assertIn("一般包括", part["quote"])
            self.assertIn("二次衬砌台车", part["quote"])
            self.assertEqual(part["anchors"][0]["block"], f"/pages/8/blocks/{i}")
        self.assertTrue(all(q["status"] == "needs_o2_review" for q in new))

    def test_time_dependency_and_unique_groups(self):
        from scripts.o3_regression import compare

        changes = compare(Path(os.environ["O3_PRIOR"]).read_bytes(), self.result)[
            "changes"
        ]
        self.assertEqual(
            [x["ordinal"] for x in changes if x["changed"]],
            [*range(26, 44), *range(83, 95)],
        )
        for c in changes:
            q = c["after"]
            self.assertEqual(c["before"]["status"], q["status"])
            if 26 <= c["ordinal"] <= 43:
                (lead,) = [
                    x
                    for x in q["evidence"]["context"]
                    if x.get("role") == "inspection_timing"
                ]
                self.assertEqual(lead["anchors"][0]["block"], "/pages/7/blocks/2")
                self.assertEqual(
                    lead["quote"],
                    "混凝土浇筑前对钢筋安装质量进行检测，衬砌钢筋实测项目见表3。",
                )
                self.assertEqual(
                    q["expected_answer"]["inspection_timing"],
                    "混凝土浇筑前对钢筋安装质量进行检测",
                )
            if 83 <= c["ordinal"] <= 94:
                (group,) = q["evidence"]["continuations"]
                self.assertEqual(
                    c["before"]["evidence"]["continuations"], [group, group]
                )
                self.assertEqual(len(group["parts"]), 2)
        for row in [
            *self.result["current_units"].values(),
            *(q["evidence"] for q in self.result["current_candidates"]),
        ]:
            groups = row.get("continuations", [])
            self.assertEqual(
                len(groups),
                len({tuple(p["block"] for p in g["parts"]) for g in groups}),
            )
