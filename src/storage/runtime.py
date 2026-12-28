"""The workbench owns transactions. JSONL is a replayable projection, never a second command sink."""

import json
import logging
import os

from src.step1_ingest.path_b_rag.manifest_index import ManifestIndex


def mode():
    value = os.getenv("STORAGE_READ_MODE", "legacy")
    if value not in ("legacy", "dual_verify", "v2"):
        raise ValueError("invalid STORAGE_READ_MODE")
    return value


_index = ManifestIndex()


def search(query, field="text"):
    from .store import JsonlBackend

    if mode() == "legacy":
        raise ValueError("manifest search disabled")
    return _index.search(JsonlBackend(), query, field)


def projection(db, request, materials, *, preview=False):
    """Intersect approved SQLite revisions with strict published unit and block identities."""
    from .fs_utils import LOCK, check
    from .generation import generation as snapshot
    from .store import JsonlBackend

    store = JsonlBackend()
    with LOCK:
        generation = snapshot(store.root, ledger=db)
        rows = [
            json.loads(b) for b in generation["ontology_manifest.jsonl"].splitlines()
        ]
        chunks = {
            c["chunk_id"]: c
            for c in map(json.loads, generation["chunk_manifest.jsonl"].splitlines())
        }
        visible = {
            row["doc_id"]
            for row in map(
                json.loads, generation["document_registry.jsonl"].splitlines()
            )
        }
        approved = {}
        for rev in request.documents:
            s, r = rev.document_sha256, rev.result_sha256
            key = store.resolve_doc_id(source_sha256=s)
            check(key and key in visible, "missing or quarantined original")
            batch = s + ":" + r
            log = [
                (e["seq"], e["event"])
                for e in store.iter_reviews(key)
                if e["batch"] == batch
            ]
            check(
                log
                and log
                == [
                    tuple(row)
                    for row in db.execute(
                        "SELECT seq,event FROM events WHERE batch=? ORDER BY seq",
                        (batch,),
                    )
                ],
                "unprojected review",
            )
            if preview:
                continue
            current = store.get_current(key)["run_id"]
            state = store.project_review(key)
            check(
                not state["needs_recheck"]
                and state["review"] == "approved"
                and state["version"] == rev.version,
                "not approved for publication",
            )
            for row in rows:
                if (
                    row["doc_id"],
                    row["run_id"],
                    row["source_sha256"],
                    row["result_sha256"],
                ) != (key, current, s, r):
                    continue
                c = chunks[row["chunk_id"]]
                check(
                    not row["needs_recheck"]
                    and row["tier"] == c["tier"] == "strict_pass"
                    and row["source_format"] == "pdf"
                    and c["run_id"] == current
                    and c["doc_id"] == key,
                    "manifest mismatch",
                )
                (unit,) = (u for u in c["units"] if u["id"] == row["unit_id"])
                check(
                    unit["status"] == "ready" and unit["sources"] == row["sources"],
                    "location mismatch",
                )
                approved[s, unit["id"]] = unit
        if preview:
            # Only the immutable, read-only SAMOD experiment has a preview route.
            check(
                len(request.documents) == 1
                and rev.version == 5
                and rev.document_sha256
                == "cc4aa4ac5046f7225314e9d6d65b7c16b2e4bb31057dd08fa4204b924551b79d"
                and rev.result_sha256
                == "18b563eceed509142688858bf57a894a5bfedf07e0c6d70eee6b4e17f0a2aba3"
                and request.config_digest
                == "82ef7b7ba864d30bb557e986240ae5fb716e30a5f5d0bb157fe58e8d986e0cb2",
                "unrecognized preview",
            )
            return materials
        result = []
        for m in materials:
            unit = approved.get((m.release.document_sha256, m.unit_id))
            if unit is not None:
                check(m.unit.model_dump(mode="json") == unit, "reviewed unit mismatch")
                result.append(m)
        check(
            {m.release.document_sha256 for m in result}
            == {r.document_sha256 for r in request.documents},
            "empty strict release",
        )
        for purpose in ("terms", "cq"):
            check(
                purpose not in request.stages
                or any(purpose in m.purposes for m in result),
                "missing purpose",
            )
        return tuple(result)


def select(db, request, materials, *, preview=False):
    if mode() == "legacy":
        return materials
    try:
        selected = projection(db, request, materials, preview=preview)
    except (ValueError, OSError, KeyError) as exc:
        if mode() == "v2":
            raise PermissionError("manifest release unavailable") from exc
        logging.getLogger(__name__).warning("dual_verify ontology mismatch: %s", exc)
        return materials
    if mode() == "dual_verify":
        if selected != materials:
            logging.getLogger(__name__).warning(
                "dual_verify ontology scope %s -> %s", len(materials), len(selected)
            )
        return materials
    return selected
