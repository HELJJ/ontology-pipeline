"""Read an existing workbench ledger. No Ledger constructor, migrations or PDF processing."""

import json
import sqlite3
from contextlib import closing, nullcontext
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from src.step1_ingest.path_b_rag.context import contexts
from src.step1_ingest.processing.quality_gate import eligible_waiver_units, fingerprint

from .contracts import Material, Release, Request, Revision, Unit


def require(condition, reason):
    if not condition:
        raise PermissionError(reason)


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def _baseline(row, root):
    if row["task_id"] is not None:
        blob = row["artifacts"]
        require(
            row["status"] == "ready"
            and blob
            and sha256(blob).hexdigest() == row["checksum"],
            "invalid preparation",
        )
        return json.loads(blob)
    # Registered trial candidates have no preparation row.
    base = root.parent.parent / "v2"
    return {
        name: json.loads((base / step / root.name / file).read_bytes())
        for name, step, file in (
            ("structured", "m6", "structured.json"),
            ("units", "m6", "semantic_units.json"),
            ("report", "m7", "quality_report.json"),
        )
    }


def _load(db, rev: Revision):
    doc, result = rev.document_sha256, rev.result_sha256
    batch = f"{doc}:{result}"
    row = db.execute(
        """
        SELECT a.pdf_path,a.pages,c.archive_path,c.task_id,h.state,p.status,p.artifacts,p.checksum
        FROM active_results r JOIN candidates c USING(document_id,result_sha256)
        JOIN assets a USING(document_id)
        JOIN heads h ON h.batch=?
        LEFT JOIN preparations p USING(document_id,result_sha256)
        WHERE r.document_id=? AND r.result_sha256=?
        """,
        (batch, doc, result),
    ).fetchone()
    require(row is not None, "inactive or unreviewed result")
    head = json.loads(row["state"])
    s = head["summary"]
    head_waiver = s.get("waiver")
    require(
        s["id"] == doc
        and s["result_sha256"] == result
        and s["review"] == "approved"
        and rev.version == s["version"] == s["gate_version"]
        and (s["quality"] in ("PASS", "WARNING") or head_waiver is not None),
        "stale or unapproved revision",
    )
    root = Path(row["archive_path"])
    require(
        digest(Path(row["pdf_path"])) == doc and digest(root / "result.zip") == result,
        "archive changed",
    )
    data = _baseline(row, root)
    # Approval and waiver advance both counters without rebuilding. Never cross a patch.
    events = [
        json.loads(r[0])
        for r in db.execute(
            "SELECT event FROM events WHERE batch=? ORDER BY seq", (batch,)
        )
    ]
    changes = [e for e in events if e["action"] != "recompute"]
    require(
        changes
        and [e["version"] for e in changes] == list(range(1, rev.version + 1))
        and all(
            e["command"]["result_sha256"] == result
            and e["command"]["base_version"]
            == e["version"] - int(e["action"] != "recompute")
            for e in events
        ),
        "missing approval",
    )
    review_state = None
    replayed_waiver = None
    succeeded_jobs = {}
    for e in events:
        act = e["action"]
        cmd = e["command"]
        if act == "patch":
            review_state = "in_review"
            replayed_waiver = None
        elif act == "recompute":
            job = db.execute(
                "SELECT job, artifacts FROM jobs WHERE batch=? AND id=?",
                (batch, e["job_id"]),
            ).fetchone()
            require(job is not None, "missing job")
            meta = json.loads(job[0])
            if meta["status"] == "succeeded":
                require(
                    job[1]
                    and meta["id"] == e["job_id"]
                    and meta["document_id"] == doc
                    and meta["version"] == e["version"] <= rev.version,
                    "job revision mismatch",
                )
                succeeded_jobs[e["job_id"]] = json.loads(job[1])
                replayed_waiver = None
        elif act == "review":
            review_state = cmd.get("review")
            if review_state == "approved" and replayed_waiver is not None:
                replayed_waiver = {
                    **replayed_waiver,
                    "version": e["version"],
                    "gate_version": e["version"],
                }
            else:
                replayed_waiver = None
        elif act == "waiver":
            require(
                cmd.get("confirmed") is True
                and isinstance(cmd.get("items"), list)
                and bool(cmd["items"])
                and isinstance(cmd.get("purposes"), list)
                and bool(cmd["purposes"]),
                "invalid waiver",
            )
            replayed_waiver = {
                "actor": cmd["actor"],
                "reason": cmd["reason"],
                "at": e["at"],
                "items": cmd["items"],
                "purposes": cmd["purposes"],
                "version": e["version"],
                "gate_version": e["version"],
                "result_sha256": cmd["result_sha256"],
            }
        elif act == "revoke_waiver":
            replayed_waiver = None
        else:
            raise PermissionError("missing approval")
    require(review_state == "approved", "missing approval")
    if head_waiver is not None:
        require(
            isinstance(head_waiver, dict)
            and replayed_waiver is not None
            and head_waiver.get("actor") == replayed_waiver["actor"]
            and head_waiver.get("reason") == replayed_waiver["reason"]
            and head_waiver.get("items") == replayed_waiver["items"]
            and head_waiver.get("purposes") == replayed_waiver["purposes"]
            and head_waiver.get("version") == replayed_waiver["version"] == rev.version
            and head_waiver.get("gate_version")
            == replayed_waiver["gate_version"]
            == rev.version
            and head_waiver.get("result_sha256")
            == replayed_waiver["result_sha256"]
            == result
            and isinstance(head_waiver.get("at"), str)
            and datetime.fromisoformat(head_waiver["at"].replace("Z", "+00:00"))
            == datetime.fromisoformat(replayed_waiver["at"].replace("Z", "+00:00")),
            "invalid waiver",
        )
    else:
        require(replayed_waiver is None, "invalid waiver")
    patch = max((e["version"] for e in changes if e["action"] == "patch"), default=0)
    for e in reversed(events):
        if e["version"] < patch:
            continue
        if e["action"] != "recompute":
            continue
        if e["job_id"] in succeeded_jobs:
            data = succeeded_jobs[e["job_id"]]
            require(data["overlay"] == head["overlay"], "overlay mismatch")
            break
    else:
        require(not patch and not head["overlay"], "missing recomputation")
    require(data.get("overlay", {}) == head["overlay"], "missing revision evidence")

    report, units, structured = data["report"], data["units"], data["structured"]
    gate = report["gate"]
    require(
        all(
            part["document_sha256"] == doc and part["result_sha256"] == result
            for part in (report, units, structured)
        )
        and report["pages"] == s["pages"] == row["pages"]
        and report["source_verified"] is True
        and report["status"] == s["quality"]
        and gate["version"] == units["version"] == "1.0"
        and gate["cleaner_mode"] == units["cleaner_mode"] == "v2"
        and gate["document_digest"] == fingerprint(structured)
        and gate["semantic_digest"] == fingerprint(units)
        and gate["purposes"] == s["gate"],
        "M6/M7 mismatch",
    )
    release = Release(
        **rev.model_dump(),
        semantic_digest=gate["semantic_digest"],
        report_digest=fingerprint(report),
        cleaner_mode=gate["cleaner_mode"],
    )
    allowed = {}
    for purpose in ("terms", "cq", "rag"):
        g = s["gate"][purpose]
        if s["quality"] in ("PASS", "WARNING") and g["decision"] == "pass":
            require(set(g["released"]) <= set(g["scope"]), "invalid purpose scope")
            for key in g["released"]:
                allowed.setdefault(key, []).append(purpose)
        elif head_waiver is not None and purpose in head_waiver["purposes"]:
            eligible = eligible_waiver_units(units["units"], set(g["scope"]))
            require(
                head_waiver.get("released", {}).get(purpose) == eligible,
                "waiver release mismatch",
            )
            for key in eligible:
                allowed.setdefault(key, []).append(purpose)
    materials = []
    info = contexts(units, structured, gate)
    for raw in units["units"]:
        if raw["id"] not in allowed:
            continue
        u = Unit.model_validate_json(json.dumps(raw))
        for source in u.sources:
            ev = source.evidence
            block = structured["pages"][ev.page_idx]["blocks"][ev.block_idx]
            require(
                ev.document_sha256 == doc
                and ev.result_sha256 == result
                and source.physical_page <= s["pages"]
                and ev.model_dump(mode="json") == block["evidence"],
                "block mismatch",
            )
        materials.append(
            Material(
                release=release,
                unit_id=u.id,
                unit=u,
                rag_context=info.get(u.id) if "rag" in allowed[u.id] else None,
                purposes=tuple(allowed.pop(u.id)),
            )
        )
    require(not allowed and materials, "missing released units")
    return materials


def read_release(
    ledger: Path, request: Request, *, _preview=False
) -> tuple[Material, ...]:
    from src.storage.runtime import mode, select

    # Never wait on an offline reindex while already holding a SQLite read lock.
    lock = nullcontext()
    if mode() != "legacy":
        from src.storage.fs_utils import LOCK

        lock = LOCK
    with (
        lock,
        closing(
            sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db,
    ):
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        materials = []
        for rev in request.documents:
            rows = [
                m
                for m in _load(db, rev)
                if set(request.stages).intersection(m.purposes)
            ]
            require(rows, "no release for requested use")
            materials.extend(rows)
        for purpose in ("terms", "cq"):
            if purpose in request.stages:
                require(
                    any(purpose in m.purposes for m in materials),
                    f"{purpose} not released",
                )
        return select(db, request, tuple(materials), preview=_preview)
