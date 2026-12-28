"""Negative and recovery tests using only copies of actual migrated records."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.storage.fs_utils import DATA, LEGACY, ROOT, encode, jsonl, lines, read, sha
from src.storage.indexer import indexes, rebuild
from src.storage.review_projector import project
from src.storage.store import JsonlBackend


class Safety(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=DATA, prefix=".negative-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "trial"
        self.backup = Path(tmp.name) / "backup"
        self.backend = JsonlBackend(self.root, self.backup)

    def copy(self, n):
        key = JsonlBackend().resolve_doc_id(legacy_index=n)
        d = self.root / "docs" / key
        shutil.copytree(ROOT / "docs" / key, d)
        backup = self.backup / key / "reviews.jsonl"
        backup.parent.mkdir(parents=True)
        shutil.copyfile(d / "reviews.jsonl", backup)
        return d, d / "runs" / read(d / "current.json")["run_id"]

    def test_heads_fail_each_derived_field(self):
        db = read(ROOT / "ledger.json")
        runs = {}
        for p in ROOT.glob("docs/*/runs/*/run.json"):
            m = read(p)
            runs[m["source_sha256"], m["result_sha256"]] = (
                m,
                (LEGACY / m["copies"]["parsed/_archive/record.json"]).parent,
            )
        self.assertEqual(len(project(db, runs)), 6)
        for field in [
            "gate",
            "quality",
            "issue_count",
            "printed",
            "issues",
            "released",
        ]:
            with self.subTest(field=field):
                row = next(h for h in db["heads"] if h["batch"].startswith("cc4aa4ac"))
                raw = row["state"]
                state = json.loads(raw)
                target = state if field in state else state["summary"]
                if field == "released":
                    target = target["waiver"]
                target[field] = None
                row["state"] = json.dumps(state)
                with self.assertRaisesRegex(ValueError, "derived head mismatch"):
                    project(db, runs)
                row["state"] = raw

    def test_reject_conflicts_before_append_and_replay_real_tail(self):
        doc, _ = self.copy(14)
        log = doc / "reviews.jsonl"
        backup = self.backup / doc.name / "reviews.jsonl"
        manifest = doc / "manifest.json"
        full = log.read_bytes()
        events = lines(log)

        def write_history(rows):
            log.write_bytes(jsonl(rows))
            backup.write_bytes(log.read_bytes())
            m = read(manifest)
            m["reviews_sha256"] = sha(log)
            manifest.write_bytes(encode(m))

        def snap():
            return [
                (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in (log, backup, manifest)
            ]

        old = snap()
        with self.assertRaises(ValueError):
            self.backend.append_review(
                doc.name, dict(events[-1], version=7), expected_version=6
            )
        self.assertEqual(old, snap())
        write_history(events[:-1])
        old = snap()
        valid = events[-1]
        bad = [
            dict(valid, seq=5),
            dict(valid, version=7),
            dict(valid, batch=""),
            dict(valid, action="patch"),
            dict(valid, bindings=[{}]),
        ]
        for key, value in [("base_version", 4), ("result_sha256", "0" * 64)]:
            inner = json.loads(valid["event"])
            inner["command"][key] = value
            bad.append(dict(valid, event=json.dumps(inner)))
        for bad_event in bad:
            with self.assertRaises(ValueError):
                self.backend.append_review(doc.name, bad_event, expected_version=5)
            self.assertEqual(old, snap())
        rebuild(self.root)
        self.backend.append_review(doc.name, valid, expected_version=5)
        self.assertEqual(full, log.read_bytes())
        self.assertEqual(full, backup.read_bytes())
        self.assertEqual(old[0][0], log.stat().st_ino)
        self.assertFalse((self.root / "indexes").exists())
        with self.assertRaises(ValueError):
            list(self.backend.iter_chunk_manifest())

    def test_reject_unbound_patch(self):
        doc, _ = self.copy(69)
        log = doc / "reviews.jsonl"
        backup = self.backup / doc.name / "reviews.jsonl"
        manifest = doc / "manifest.json"
        events = lines(log)
        tail = events.pop()
        log.write_bytes(jsonl(events))
        backup.write_bytes(log.read_bytes())
        meta = read(manifest)
        meta["reviews_sha256"] = sha(log)
        manifest.write_bytes(encode(meta))
        before = [sha(f) for f in (log, backup, manifest)]
        inner = json.loads(tail["event"])
        inner["before"] = []
        for bad in (dict(tail, bindings=[]), dict(tail, event=json.dumps(inner))):
            with self.assertRaises(ValueError):
                self.backend.append_review(doc.name, bad, expected_version=3)
            self.assertEqual(before, [sha(f) for f in (log, backup, manifest)])
        self.backend.append_review(doc.name, tail, expected_version=3)
        self.assertEqual(lines(log), events + [tail])
        self.assertEqual(sha(backup), sha(log))

    def test_policy_resealed_pdf_and_docx(self):
        for n in ("10", "docx-proc"):
            doc, run = self.copy(n)
            f = run / "chunks.jsonl"
            cs = lines(f)
            for field in ("policy_digest", "chunk_id"):
                with self.subTest(number=n, field=field):
                    f.write_bytes(jsonl([dict(cs[0], **{field: "0" * 64}), *cs[1:]]))
                    meta = read(run / "run.json")
                    meta["files"][f.name] = sha(f)
                    (run / "run.json").write_bytes(encode(meta))
                    manifest = read(doc / "manifest.json")
                    manifest["runs"][run.name] = sha(run / "run.json")
                    (doc / "manifest.json").write_bytes(encode(manifest))
                    with self.assertRaisesRegex(ValueError, "S4 selection"):
                        indexes(self.root, only=doc.name)

    def test_stale_generation_interrupted_publish_and_recovery(self):
        _, run = self.copy(14)
        rebuild(self.root)
        self.assertEqual(len(list(self.backend.iter_ontology_manifest())), 82)
        f = run / "parsed/structured_content.json"
        raw = f.read_bytes()
        x = read(f)
        x["pages"][0]["blocks"][0]["content"] = ""
        f.write_bytes(encode(x))
        with self.assertRaises(ValueError):
            list(self.backend.iter_ontology_manifest())
        with self.assertRaises(ValueError):
            rebuild(self.root)
        self.assertFalse((self.root / "indexes").exists())
        for fn in (
            self.backend.iter_document_registry,
            self.backend.iter_quarantine_queue,
            self.backend.iter_chunk_manifest,
            self.backend.iter_ontology_manifest,
        ):
            with self.assertRaises(ValueError):
                list(fn())
        f.write_bytes(raw)
        import src.storage.publication as pub

        original = pub.atomic

        def interrupt(path, content):
            if path.name == "chunk_manifest.jsonl":
                raise OSError("interrupted")
            original(path, content)

        with (
            patch.object(pub, "atomic", side_effect=interrupt),
            self.assertRaises(OSError),
        ):
            rebuild(self.root)
        self.assertFalse((self.root / "indexes").exists())
        with self.assertRaises(ValueError):
            list(self.backend.iter_document_registry())
        rebuild(self.root)
        self.assertEqual(len(list(self.backend.iter_ontology_manifest())), 82)
        (self.root / "indexes/chunk_manifest.jsonl").write_bytes(b"")
        with self.assertRaises(ValueError):
            list(self.backend.iter_ontology_manifest())

    def test_switch_withdraws_generation(self):
        doc, run = self.copy(41)
        rebuild(self.root)
        self.assertEqual(len(list(self.backend.iter_chunk_manifest())), 20)
        baseline = next(p.name for p in run.parent.iterdir() if p.name.startswith("b"))
        self.backend.set_current(
            doc.name, dict(run_id=baseline), expected_prev_run_id=run.name
        )
        self.assertFalse((self.root / "indexes").exists())
        with self.assertRaises(ValueError):
            list(self.backend.iter_chunk_manifest())
        rebuild(self.root)
        self.assertEqual(list(self.backend.iter_chunk_manifest()), [])


if __name__ == "__main__":
    unittest.main()
