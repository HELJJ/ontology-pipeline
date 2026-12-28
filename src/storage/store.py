"""Offline access to an owned store. Writers serialize with the migration CLI."""

from .fs_utils import (
    BACKUP,
    LEGACY,
    LOCK,
    ROOT,
    atomic,
    check,
    encode,
    guard,
    lines,
    read,
    sha,
)
from .indexer import indexes, rebuild
from .publication import consume, invalidate
from .review_projector import append_history, stale, validate_append
from .revision import materialize, revision


class JsonlBackend:
    def __init__(self, root=ROOT, backup=BACKUP):
        self.root = root.resolve()
        self.backup = backup.resolve()
        for p in (self.root, self.backup):
            check(not p.is_relative_to(LEGACY.parent), p)

    def doc(self, key):
        p = self.root / "docs" / key
        check(
            p.name == key and p.resolve() == p and p.parent == self.root / "docs", key
        )
        return p

    def get_manifest(self, doc_id):
        m = read(self.doc(doc_id) / "manifest.json")
        check(m["doc_id"] == doc_id, doc_id)
        return m

    def resolve_doc_id(self, *, source_sha256=None, legacy_index=None):
        check(
            (source_sha256 is None) != (legacy_index is None), "specify one identifier"
        )
        for p in sorted((self.root / "docs").iterdir()):
            for o in self.get_manifest(p.name)["originals"]:
                if o["source_sha256"] == source_sha256 or o["number"] == str(
                    legacy_index
                ):
                    return p.name
        return None

    def get_original_path(self, doc_id, source_sha256):
        check(
            any(
                o["source_sha256"] == source_sha256
                for o in self.get_manifest(doc_id)["originals"]
            ),
            doc_id,
        )
        (p,) = (self.doc(doc_id) / "original").glob(source_sha256 + ".*")
        check(sha(p) == source_sha256, p)
        return p

    def get_run(self, doc_id, run_id):
        runs = self.get_manifest(doc_id)["runs"]
        p = self.doc(doc_id) / "runs" / run_id / "run.json"
        check(run_id in runs and p.parent.name == run_id and sha(p) == runs[run_id], p)
        return read(p)

    def list_runs(self, doc_id):
        return [self.get_run(doc_id, r) for r in self.get_manifest(doc_id)["runs"]]

    def get_current(self, doc_id):
        return read(self.doc(doc_id) / "current.json")

    def set_current(self, doc_id, pointer, *, expected_prev_run_id):
        with LOCK:
            guard()
            p = self.doc(doc_id) / "current.json"
            check(
                (read(p)["run_id"] if p.exists() else None) == expected_prev_run_id,
                "pointer conflict",
            )
            check(set(pointer) == {"run_id"}, pointer)
            indexes(self.root, only=doc_id, pointer=pointer)
            if pointer != dict(run_id=expected_prev_run_id):
                invalidate(self.root)
                atomic(p, encode(pointer))
            return pointer

    def iter_reviews(self, doc_id):
        p = self.doc(doc_id) / "reviews.jsonl"
        check(sha(p) == self.get_manifest(doc_id)["reviews_sha256"], p)
        yield from lines(p)

    def project_review(self, doc_id, run_id=None):
        rid = run_id or self.get_current(doc_id)["run_id"]
        meta = self.get_run(doc_id, rid)
        events = list(self.iter_reviews(doc_id))
        p = self.doc(doc_id) / "runs" / rid / "parsed/structured_content.json"
        state = revision(events, meta, p)
        pending = (
            state.key is not None and materialize(self.doc(doc_id), meta, state) is None
        )
        return dict(
            needs_recheck=stale(events, meta, p) or state.held or pending,
            needs_recompute=pending,
            review=state.status,
            version=state.version,
            events=events,
        )

    def recompute_review(self, doc_id, *, expected_version):
        with LOCK:
            guard()
            doc = self.doc(doc_id)
            rid = self.get_current(doc_id)["run_id"]
            meta = self.get_run(doc_id, rid)
            events = list(self.iter_reviews(doc_id))
            backup = self.backup / doc_id / "reviews.jsonl"
            check(
                backup.read_bytes() == (doc / "reviews.jsonl").read_bytes(),
                "backup drift",
            )
            structured = doc / "runs" / rid / "parsed/structured_content.json"
            state = revision(events, meta, structured)
            check(
                state.key
                and state.version == expected_version
                and not state.foreign_change,
                "revision conflict",
            )
            invalidate(self.root)
            materialize(doc, meta, state, create=True)
            return state.key

    def append_review(self, doc_id, event, *, expected_version):
        with LOCK:
            check(
                not (self.root.parent / "phase3.json").exists(),
                "use the bound workbench",
            )
            guard()
            events = list(self.iter_reviews(doc_id))
            rid = self.get_current(doc_id)["run_id"]
            meta = self.get_run(doc_id, rid)
            p = self.doc(doc_id)
            structured = p / "runs" / rid / "parsed/structured_content.json"
            check(
                sha(structured) == meta["files"]["parsed/structured_content.json"],
                "structured drift",
            )
            previous = [
                row
                for other in (self.root / "docs").iterdir()
                for row in self.iter_reviews(other.name)
            ]
            try:
                verified = False
                if event.get("action") == "review":
                    state = revision(events, meta, structured)
                    verified = materialize(p, meta, state) is not None
                validate_append(
                    event,
                    meta,
                    events,
                    previous,
                    expected_version,
                    structured,
                    verified=verified,
                )
            except (KeyError, TypeError, IndexError, AttributeError) as error:
                raise ValueError("malformed event") from error
            backup = self.backup / doc_id / "reviews.jsonl"
            check(
                not backup.is_symlink()
                and (
                    not backup.exists()
                    or backup.read_bytes() == (p / "reviews.jsonl").read_bytes()
                ),
                "backup drift",
            )
            invalidate(self.root)
            history = events + [event]
            append_history(self.backup / doc_id / "reviews.jsonl", history)
            append_history(p / "reviews.jsonl", history)
            m = self.get_manifest(doc_id)
            m["reviews_sha256"] = sha(p / "reviews.jsonl")
            atomic(p / "manifest.json", encode(m))
            return event

    def rebuild_indexes(self):
        with LOCK:
            guard()
            rebuild(self.root)

    def iter_document_registry(self):
        yield from consume(self.root, "document_registry.jsonl")

    def iter_quarantine_queue(self):
        yield from consume(self.root, "quarantine_queue.jsonl")

    def iter_chunk_manifest(self):
        yield from consume(self.root, "chunk_manifest.jsonl")

    def iter_ontology_manifest(self):
        yield from consume(self.root, "ontology_manifest.jsonl")
