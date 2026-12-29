"""V1 PDF authority. The workbench transaction owns the cut and append log."""

import json
from datetime import datetime, timezone
from pathlib import Path

from src.step1_ingest.processing.quality_gate import decide
from src.storage.fs_utils import check, digest, encode, lines, read, sha
from src.storage.o1_repair import verify_run
from src.storage.revision import revision

from .o1_rules import (
    POLICY,
    check_event,
    check_identity,
    is_return,
    mapping,
    needs_decision,
    plan,
    project,
    relations,
    return_plan,
    signature,
    token,
)
from .o3 import guard_batch

__all__ = ["append", "capture", "install", "log", "project", "token"]


def source_proof(doc, meta, data, history):
    def raw(m):
        path = doc / "runs" / m["run_id"] / "parsed"
        return {
            "raw": read(path / "structured_content.json"),
            "middle": read(path / "middle_json.json"),
        }

    parent = None
    repairs = {}
    foreign = []
    for rid in sorted({e["run_id"] for e in history} - {meta["run_id"]}):
        events = [e for e in history if e["run_id"] == rid]
        old, base = verify_run(doc, rid)
        check(
            old["source_sha256"] == meta["source_sha256"]
            and all(
                e["action"] in ("review", "waiver", "revoke_waiver")
                and e["source_sha256"] == old["source_sha256"]
                and e["result_sha256"] == old["result_sha256"]
                and e["structured_sha256"]
                == old["files"]["parsed/structured_content.json"]
                for e in events
            ),
            "prior binding or unsupported edit",
        )
        revision(events, old, doc / "runs" / rid / "parsed/structured_content.json")
        record = {
            **raw(old),
            "meta": old,
            "artifact": base["units"],
            "structured": base["structured"],
            "report": base["report"],
        }
        if rid == meta.get("parent_run_id"):
            parent = record
            foreign = events
        else:
            check(
                old["kind"] == "repair"
                and old["parent_run_id"] == meta.get("parent_run_id")
                and any(is_return(e) for e in events),
                "unrelated repair history",
            )
            repairs[rid] = record
    evidence = raw(meta)
    prior = mapping(data, foreign, parent, **evidence)
    return (
        prior,
        {
            "meta": meta,
            "history": history,
            "parent": parent,
            "returned_runs": repairs,
            "repair_audit": read(
                doc / "runs" / meta["run_id"] / "parsed/_intermediate/audit.json"
            )
            if meta["kind"] == "repair"
            else None,
        },
        relations(data["units"], **evidence),
    )


def _reanchor(doc, history, meta, data):
    return source_proof(doc, meta, data, history)[0]


def active(db, s, r):
    row = db.execute(
        "SELECT result_sha256 FROM active_results WHERE document_id=?", (s,)
    ).fetchone()
    check(row and row[0] == r, "inactive result")


def capture(db, doc, registry=None, resolvers=None):
    guard_batch(doc.name)
    check(db.in_transaction, "unlocked authority")
    rid = read(doc / "current.json")["run_id"]
    manifest = read(doc / "manifest.json")
    check(
        not manifest.get("activation_hold")
        and manifest["code"]
        and manifest["edition"]
        and sha(doc / "reviews.jsonl") == manifest["reviews_sha256"],
        "identity or activation",
    )
    meta, data = verify_run(doc, rid)
    s, r = meta["source_sha256"], meta["result_sha256"]
    active(db, s, r)
    check_identity(manifest, data)
    selection = db.execute(
        "SELECT seq,result_sha256,base_result_sha256,base_version,actor,reason,created_at FROM activations WHERE document_id=? ORDER BY seq DESC LIMIT 1",
        (s,),
    ).fetchone()
    check(
        (
            selection
            and selection[1] == r
            and selection[4].strip()
            and selection[5].strip()
        )
        or (selection is None and meta["kind"] == "baseline"),
        "activation evidence",
    )
    row = db.execute(
        """SELECT c.archive_path,a.pdf_path,p.status,p.artifacts,p.checksum
      FROM candidates c JOIN assets a USING(document_id)
      LEFT JOIN preparations p USING(document_id,result_sha256)
      WHERE c.document_id=? AND c.result_sha256=?""",
        (s, r),
    ).fetchone()
    check(
        row and sha(Path(row[0]) / "result.zip") == r and sha(Path(row[1])) == s,
        "candidate mismatch",
    )
    if meta["kind"] == "repair" or row[2] is not None:
        check(
            row[2] == "ready"
            and digest(row[3]) == row[4]
            and json.loads(row[3]) == data,
            "preparation mismatch",
        )
    history = lines(doc / "reviews.jsonl")
    check(
        [(e["seq"], e["batch"], e["event"]) for e in history]
        == list(
            map(
                tuple,
                db.execute(
                    "SELECT seq,batch,event FROM events WHERE substr(batch,1,65)=? ORDER BY seq",
                    (s + ":",),
                ),
            )
        ),
        "review divergence",
    )
    state = revision(
        history, meta, doc / "runs" / rid / "parsed/structured_content.json"
    )
    check(
        (not state.key or any(is_return(e) and e["run_id"] == rid for e in history))
        and not state.overlay,
        "edited revision requires fresh verified run",
    )
    head = db.execute(
        "SELECT state FROM heads WHERE batch=?", (s + ":" + r,)
    ).fetchone()
    report = data["report"]
    gate = report["gate"]
    approved = False
    if head:
        check(
            all(
                e["action"] == "review"
                and e["structured_sha256"]
                == meta["files"]["parsed/structured_content.json"]
                for e in history
                if e["run_id"] == rid
            ),
            "unsupported current edit or waiver",
        )
        h = json.loads(head[0])
        sm = h["summary"]
        check(
            sm["id"] == s
            and sm["result_sha256"] == r
            and sm["review"] == state.status
            and sm["version"] == state.version == sm["gate_version"]
            and not h.get("overlay")
            and sm["gate"] == gate["purposes"]
            and sm["quality"] == report["status"]
            and not sm.get("waiver"),
            "stale head",
        )
        approved = state.status == "approved"
    else:
        check(state.version == 0, "missing head")
    check(
        gate["purposes"] == decide(data["units"]["units"], gate["groups"]), "gate drift"
    )
    prior, proof, deps = source_proof(doc, meta, data, history)
    proof.update(
        head=head[0] if head else None,
        registry=registry or {},
        resolvers=resolvers or [],
        heads=dict(
            db.execute(
                "SELECT batch,state FROM heads WHERE substr(batch,1,65)=?", (s + ":",)
            )
        ),
    )
    check(
        not (meta.get("ontology_only") and not meta.get("glyph_policy")),
        "obsolete repair",
    )

    cut = {
        "policy": POLICY,
        "proof": signature(proof),
        "doc_id": doc.name,
        "code": manifest["code"],
        "title": manifest["title"],
        "edition": manifest["edition"],
        "source": s,
        "result": r,
        "run": rid,
        "kind": meta["kind"],
        "version": state.version,
        "gate": signature(report),
        "gate_version": gate["version"],
        "structure": gate["document_digest"],
        "history": manifest["reviews_sha256"],
        "run_digest": signature(meta),
        "head": signature(head[0] if head else None),
        "activation": list(selection) if selection else None,
    }
    return {
        "cut": cut,
        "approved": approved and not state.key,
        "returns": return_plan(
            proof,
            data,
            read(doc / "runs" / rid / "parsed/structured_content.json"),
            read(doc / "runs" / rid / "parsed/middle_json.json"),
        ),
        "prior": prior,
        "data": data,
        "proof": proof,
        "dependencies": deps,
        "mandatory": needs_decision(data["units"]["units"]),
    }


def install(db):
    db.execute("CREATE TABLE IF NOT EXISTS o1_managed(source TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS o1_events(
        source TEXT NOT NULL,seq INTEGER NOT NULL,event TEXT NOT NULL,
        PRIMARY KEY(source,seq))""")
    for op in ("UPDATE", "DELETE"):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS retain_managed_{op} BEFORE {op} ON o1_managed
                       BEGIN SELECT RAISE(ABORT,'append only'); END""")
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS retain_o1_{op} BEFORE {op} ON o1_events
                       BEGIN SELECT RAISE(ABORT,'append only'); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS sequence_o1 BEFORE INSERT ON o1_events
       WHEN NEW.seq != (SELECT coalesce(max(seq),0)+1 FROM o1_events WHERE source=NEW.source)
       BEGIN SELECT RAISE(ABORT,'append only'); END""")


def log(db, source):
    events = []
    for seq, raw in db.execute(
        "SELECT seq,event FROM o1_events WHERE source=? ORDER BY seq", (source,)
    ):
        e = json.loads(raw)
        check(
            encode(e).decode() == raw
            and seq == len(events) + 1 == e["seq"]
            and e["cut"]["source"] == source
            and e["previous"] == (signature(events[-1]) if events else None)
            and e["actor"].strip()
            and e["reason"].strip()
            and e["purpose"] == "cq"
            and e["action"]
            in (
                "confirm",
                "reject",
                "revoke",
                "reanchor",
                "identity",
                "inherit",
                "sample",
                "resolve",
            ),
            "broken review log",
        )
        events.append(e)
    return events


def append(
    db, ctx, actor, action, unit, reason, expected, old_unit=None, evidence=None
):
    cut = ctx["cut"]
    events = log(db, cut["source"])
    check(
        db.in_transaction
        and expected == token(ctx, events)
        and actor.strip()
        and reason.strip(),
        "stale or empty decision",
    )
    prior = ctx["prior"].get(unit)
    matching = [
        e
        for e in events
        if e["unit"] == unit and e["cut"] == cut and e["action"] != "sample"
    ]
    if action == "reanchor":
        check(prior and old_unit == prior["old_unit"], "wrong prior")
    if action == "inherit":
        evidence = plan(ctx, events)[0].get(unit)
        check(evidence, "no ordinary approval to inherit")
    event = {
        "seq": len(events) + 1,
        "previous": signature(events[-1]) if events else None,
        "actor": actor,
        "reason": reason,
        "at": datetime.now(timezone.utc).isoformat(),
        "cut": cut,
        "unit": unit,
        "purpose": "cq",
        "action": action,
        "prior": prior,
        "evidence": evidence,
        "supersedes": matching[-1]["seq"] if matching else None,
    }
    check_event(ctx, events, event)
    db.execute(
        "INSERT INTO o1_events VALUES(?,?,?)",
        (cut["source"], event["seq"], encode(event).decode()),
    )
    return event
