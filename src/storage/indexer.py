"""Offline projection only. Read immutable documents, never the legacy tree."""

from .fs_utils import check, inventory, jsonl, lines, read, sha
from .jsonl_backend import validate
from .policy import check_policy
from .publication import publish
from .review_projector import stale
from .revision import materialize, revision


def indexes(root, *, only=None, pointer=None):
    registry = []
    queue = []
    chunks = []
    ontology = []
    for doc in sorted((root / "docs").iterdir(), key=lambda p: p.name):
        if only is not None and doc.name != only:
            continue
        manifest = read(doc / "manifest.json")
        cur = pointer or read(doc / "current.json")
        check(doc.name == manifest["doc_id"] and cur["run_id"] in manifest["runs"], doc)
        run = doc / "runs" / cur["run_id"]
        check(run.parent == doc / "runs" and run.name == cur["run_id"], run)
        meta = read(run / "run.json")
        check(
            meta["doc_id"] == doc.name
            and meta["run_id"] == run.name
            and meta["status"] == "verified"
            and sha(run / "run.json") == manifest["runs"][run.name],
            doc,
        )
        files = inventory(run)
        files.pop("run.json")
        check(files == meta["files"] and (run / "crops").is_dir(), run)
        s = meta["source_sha256"]
        r = meta["result_sha256"]
        check(
            any(
                o["source_sha256"] == s and o["is_primary"]
                for o in manifest["originals"]
            ),
            doc,
        )
        check(read(run / "parsed/_archive/record.json")["sha256"] == s, doc)
        check(
            sha(run / "parsed/_archive/result.zip") == r
            and sha(
                doc / "original" / (s + (".docx" if meta["kind"] == "docx" else ".pdf"))
            )
            == s,
            doc,
        )
        reviews = doc / "reviews.jsonl"
        check(sha(reviews) == manifest["reviews_sha256"], reviews)
        mismatch = stale(lines(reviews), meta, run / "parsed/structured_content.json")
        identity = {
            "doc_id": doc.name,
            "run_id": run.name,
            "source_sha256": s,
            "result_sha256": r,
            "number": meta["number"],
            "needs_recheck": mismatch,
            "source_format": "ooxml_docx" if meta["kind"] == "docx" else "pdf",
        }
        check(
            (run / "quality/m7_report.json").is_file()
            and (run / "parsed/middle_json.json").is_file(),
            doc,
        )
        report = read(run / "quality/gate.json")
        artifact = read(
            run
            / (
                "parsed/_intermediate/m6"
                if meta["kind"] == "baseline"
                else "parsed/_intermediate"
            )
            / "semantic_units.json"
        )
        cs = lines(run / "chunks.jsonl")
        check(lines(run / "units.jsonl") == artifact["units"], run)
        decision = validate(meta, report, artifact, cs)
        if meta.get("ontology_only"):
            from .o1_repair import verify_run

            check(
                meta["kind"] == "repair" and not cs and meta["decision"] == "block",
                "ontology-only repair cannot supply RAG",
            )
            verify_run(doc, run.name)
            decision = "block"
        else:
            check_policy(doc, run, manifest, meta, artifact, report, cs)
        state = revision(lines(reviews), meta, run / "parsed/structured_content.json")
        derived = materialize(doc, meta, state)
        # Already-quarantined runs with no output retain their frozen registry
        # representation. A held run can never contribute to either manifest.
        if (
            manifest.get("activation_hold")
            or state.held
            or (state.key and derived is None)
            or (mismatch and (decision == "pass" or meta.get("incremental")))
        ):
            if cs or decision == "pass":
                identity.update(needs_recheck=True, review_version=state.version)
                decision = "block"
            cs = []
        elif derived is not None:
            report = derived["artifacts"]["report"]
            cs = derived["chunks"]
            decision = report["gate"]["purposes"]["rag"]["decision"]
            identity.update(review_version=state.version, revision_key=state.key)
        registry.append(
            dict(
                **identity,
                originals=manifest["originals"],
                decision=decision,
                chunks=len(cs),
            )
        )
        cq = report["gate"]["purposes"]["cq"]
        eligible = (
            decision == "pass"
            and cq["decision"] == "pass"
            and not mismatch
            and meta["kind"] == "baseline"
        )
        if not eligible:
            queue.append(
                dict(
                    **identity,
                    decision=decision,
                    cq="block"
                    if decision == "block" and "review_version" in identity
                    else cq["decision"],
                )
            )
        for c in cs:
            tier = "strict_pass" if c["decision"] == "pass" else "rag_degraded"
            chunks.append({**c, **identity, "tier": tier})
            if eligible and tier == "strict_pass":
                for u in c["units"]:
                    if u["id"] in cq["released"] and u["status"] == "ready":
                        ontology.append(
                            dict(
                                **identity,
                                tier=tier,
                                unit_id=u["id"],
                                sources=u["sources"],
                                chunk_id=c["chunk_id"],
                            )
                        )
    check(only is None or len(registry) == 1, only)
    return {
        k + ".jsonl": jsonl(v)
        for k, v in {
            "document_registry": registry,
            "quarantine_queue": queue,
            "chunk_manifest": chunks,
            "ontology_manifest": ontology,
        }.items()
    }


def rebuild(root):
    publish(root)
