"""Exercise real, physically independent copies. Never submit to the frozen store."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.storage.fs_utils import BACKUP, DATA, ROOT, encode, lines, read, sha
from src.storage.publication import snapshot
from src.storage.review_projector import anchor
from src.storage.store import JsonlBackend


class RevisionChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=DATA, prefix=".overlay-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "trial"
        self.backup = Path(tmp.name) / "backup"
        self.api = JsonlBackend(self.root, self.backup)
        self.keys = {
            x["number"]: x["doc_id"]
            for x in lines(ROOT / "indexes/document_registry.jsonl")
        }

    def copy(self, n):
        key = self.keys[n]
        shutil.copytree(ROOT / "docs" / key, self.root / "docs" / key)
        shutil.copytree(BACKUP / key, self.backup / key)

    def append(self, n, block=None, review=None, value=True, old=False):
        key = self.keys[n]
        doc = self.api.doc(key)
        log = doc / "reviews.jsonl"
        backup = self.backup / key / "reviews.jsonl"
        previous = log.read_bytes()
        self.assertEqual(previous, backup.read_bytes())
        seq = 1 + max(
            (
                e["seq"]
                for p in (self.root / "docs").glob("*/reviews.jsonl")
                for e in lines(p)
            ),
            default=0,
        )
        rid = self.api.get_current(key)["run_id"]
        meta = self.api.get_run(key, rid)
        version = max(
            (e["version"] for e in lines(log) if e["run_id"] == rid), default=0
        )
        path = doc / "runs" / rid / "parsed/structured_content.json"
        s, r = meta["source_sha256"], meta["result_sha256"]
        action = "patch" if block else "review"
        cmd = dict(
            actor="offline-test",
            reason="isolated replay",
            result_sha256=r,
            base_version=version,
        )
        bindings = []
        before = []
        if block:
            edit = dict(block_id=block, field="excluded", value=value)
            bindings = [anchor(block, read(path)["pages"])]
            cmd["edits"] = [edit]
            before = [dict(edit, value=old)]
        else:
            cmd["review"] = review
        inner = dict(
            action=action,
            command=cmd,
            before=before,
            at=datetime.now(timezone.utc).isoformat(),
            job_id=None,
            version=version + 1,
        )
        event = dict(
            action=action,
            event=json.dumps(inner),
            version=version + 1,
            batch=s + ":" + r,
            seq=seq,
            bindings=bindings,
            structured_sha256=sha(path),
            run_id=rid,
            source_sha256=s,
            result_sha256=r,
        )
        inodes = [p.stat().st_ino for p in (log, backup)]
        try:
            self.api.append_review(key, event, expected_version=version)
        except ValueError:
            self.assertEqual(previous, log.read_bytes())
            self.assertEqual(previous, backup.read_bytes())
            raise
        self.assertEqual(inodes, [p.stat().st_ino for p in (log, backup)])
        self.assertEqual(log.read_bytes(), previous + encode(event))
        self.assertEqual(backup.read_bytes(), log.read_bytes())
        return event

    def entries(self, n):
        snap = snapshot(self.root)

        def rows(name):
            return [
                x
                for x in map(json.loads, snap[name + ".jsonl"].splitlines())
                if x["number"] == n
            ]

        return rows("chunk_manifest"), rows("ontology_manifest")

    def restart(self):
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "from pathlib import Path; import sys; from src.storage.store import JsonlBackend; JsonlBackend(*map(Path,sys.argv[1:])).rebuild_indexes()",
                str(self.root),
                str(self.backup),
            ],
            check=True,
            timeout=300,
        )

    def test_degraded_and_docx(self):
        for n in ("10", "docx-proc"):
            self.copy(n)
            self.api.rebuild_indexes()
            chunks, onto = self.entries(n)
            self.assertTrue(chunks and not onto)
            self.assertTrue(all(c["tier"] == "rag_degraded" for c in chunks))
            block = chunks[0]["units"][0]["sources"][0]["block"]
            self.append(n, block)
            self.restart()
            self.assertEqual(self.entries(n), ([], []))
            self.assertTrue(self.api.project_review(self.keys[n])["needs_recompute"])
            print(n, block, len(chunks), "-> 0 degraded; 0 ontology", flush=True)

    def test_degraded_pdf_verified_recovery(self):
        n = "10"
        key = self.keys[n]
        self.copy(n)
        self.api.rebuild_indexes()
        initial, _ = self.entries(n)
        block = initial[0]["units"][0]["sources"][0]["block"]
        patch = self.append(n, block)
        self.api.rebuild_indexes()
        self.assertEqual(self.entries(n), ([], []))
        receipt = self.api.recompute_review(key, expected_version=patch["version"])
        self.api.rebuild_indexes()
        self.assertEqual(self.entries(n), ([], []))
        self.append(n, review="approved")
        self.api.rebuild_indexes()
        chunks, ontology = self.entries(n)
        self.assertTrue(chunks)
        self.assertFalse(ontology)
        self.assertTrue(
            all(
                c["tier"] == "rag_degraded" and c["revision_key"] == receipt
                for c in chunks
            )
        )
        self.assertFalse(
            any(
                src["block"] == block
                for c in chunks
                for unit in c["units"]
                for src in unit["sources"]
            )
        )
        print(
            n, block, "degraded", len(initial), "-> 0 ->", len(chunks),
            "excluded references 0; ontology 0", flush=True,
        )

    def test_old_tables_resealed_for_current_log(self):
        from src.storage.publication import source_digest

        self.copy("14")
        self.api.rebuild_indexes()
        state = read(self.root / "publication.json")
        self.append("14", "/pages/2/blocks/3")
        old = next(self.root.glob(".withdrawn-*/indexes"))
        shutil.copytree(old, self.root / "indexes")
        state["source"] = source_digest(self.root)
        (self.root / "publication.json").write_bytes(encode(state))
        with self.assertRaisesRegex(ValueError, "review projection drift"):
            snapshot(self.root)

    def test_review_and_obsolete_receipt(self):
        self.copy("14")
        key = self.keys["14"]
        self.append("14", review="in_review")
        self.append("14", review="changes_requested")
        self.api.rebuild_indexes()
        self.assertEqual(self.entries("14"), ([], []))
        self.append("14", review="in_review")
        with self.assertRaises(ValueError):
            self.append("14", review="approved")
        block = "/pages/2/blocks/3"
        self.append("14", block)
        receipt = self.api.recompute_review(key, expected_version=10)
        p = self.api.doc(key) / "revisions" / (receipt + ".json")
        trusted = p.read_bytes()
        p.write_bytes(encode({"input_sha256": receipt, "verified": True}))
        with self.assertRaisesRegex(ValueError, "bundle mismatch"):
            self.api.rebuild_indexes()
        with self.assertRaises(ValueError):
            snapshot(self.root)
        p.write_bytes(trusted)
        self.append("14", block, value=False, old=True)
        with self.assertRaises(ValueError):
            self.append("14", review="approved")
        self.restart()
        self.assertEqual(self.entries("14"), ([], []))

    def test_full_exclusion_and_verified_recovery(self):
        shutil.copytree(ROOT, self.root)
        shutil.copytree(BACKUP, self.backup)
        n = "14"
        key = self.keys[n]
        block = "/pages/2/blocks/3"
        before = self.entries(n)
        self.assertEqual(tuple(map(len, before)), (49, 82))

        def references(entries):
            chunks, ontology = entries
            return (
                sum(
                    src["block"] == block
                    for c in chunks
                    for u in c["units"]
                    for src in u["sources"]
                ),
                sum(src["block"] == block for u in ontology for src in u["sources"]),
            )

        self.assertTrue(all(references(before)))
        event = self.append(n, block)
        self.assertEqual((event["seq"], event["version"]), (27, 7))
        with self.assertRaises(ValueError):
            snapshot(self.root)
        self.assertTrue(self.api.project_review(key)["needs_recheck"])
        with self.assertRaises(ValueError):
            self.append(n, review="approved")
        for build in (self.api.rebuild_indexes, self.restart):
            build()
            self.assertEqual(self.entries(n), ([], []))
            snap = snapshot(self.root)
            self.assertEqual(len(snap["chunk_manifest.jsonl"].splitlines()), 534)
            self.assertEqual(len(snap["ontology_manifest.jsonl"].splitlines()), 231)
            print(
                "seq 27",
                build.__name__,
                "14 RAG/ontology 0/0, remaining 534/231",
                flush=True,
            )
        receipt = self.api.recompute_review(key, expected_version=7)
        self.assertTrue(self.api.project_review(key)["needs_recheck"])
        self.assertFalse(self.api.project_review(key)["needs_recompute"])
        self.append(n, review="approved")
        self.restart()
        result = self.entries(n)
        self.assertTrue(all(result))
        self.assertEqual(references(result), (0, 0))
        self.assertEqual(len(result[1]), 81)
        self.assertTrue(
            all(
                row["revision_key"] == receipt and row["review_version"] == 8
                for group in result
                for row in group
            )
        )
        print(
            "approved",
            receipt,
            "14 RAG/ontology",
            tuple(map(len, result)),
            "excluded references",
            references(result),
            flush=True,
        )


if __name__ == "__main__":
    unittest.main()
