"""V1 PDF authority. The workbench transaction owns the cut and append log."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from src.step1_ingest.processing.quality_gate import decide, eligible_waiver_units
from src.storage.fs_utils import check, digest, encode, lines, read, sha
from src.storage.o1_repair import verify_run
from src.storage.revision import revision

from .o3 import guard_batch

POLICY = "o1.pdf.1"


def signature(value):
    return digest(encode(value))


def key(u):
    return tuple(
        (s["physical_page"], tuple(s["evidence"]["bbox"])) for s in u["sources"]
    )


def _reanchor(doc, history, meta, data):
    """Never convert a waiver or a whole-document decision into unit approvals."""
    prior = {}
    foreign = [e for e in history if e["run_id"] != meta["run_id"]]
    if not foreign:
        return prior
    check(
        all(
            e["action"] in ("review", "waiver", "revoke_waiver")
            and json.loads(e["event"])["command"].get("review") != "changes_requested"
            and e["run_id"] == meta.get("parent_run_id")
            for e in foreign
        ),
        "unresolved foreign edit, refusal or version",
    )
    old, base = verify_run(doc, meta["parent_run_id"])
    check(
        all(
            e["source_sha256"] == old["source_sha256"]
            and e["result_sha256"] == old["result_sha256"]
            and e["structured_sha256"] == old["files"]["parsed/structured_content.json"]
            for e in foreign
        ),
        "prior binding",
    )
    revision(
        foreign, old, doc / "runs" / old["run_id"] / "parsed/structured_content.json"
    )
    units = base["units"]["units"]
    scope = base["report"]["gate"]["purposes"]["cq"]["scope"]
    old_ids = set(eligible_waiver_units(units, scope))
    for u in units:
        if u["id"] not in old_ids:
            continue
        (v,) = [n for n in data["units"]["units"] if key(n) == key(u)]
        check(v["id"] not in prior, "split or merge")
        prior[v["id"]] = {
            "old_unit": u["id"],
            "old_run": old["run_id"],
            "old_result": old["result_sha256"],
            "events": [e["seq"] for e in foreign],
            "old_text": signature(u["source_text"]),
            "anchors": signature(key(u)),
            "comparison": "ordered page and unique bbox",
        }
    return prior


def active(db, s, r):
    row = db.execute(
        "SELECT result_sha256 FROM active_results WHERE document_id=?", (s,)
    ).fetchone()
    check(row and row[0] == r, "inactive result")


def check_identity(manifest, data):
    def normalized(text):
        return re.sub(r"[\s/—–-]", "", text)

    units = data["units"]["units"]
    cover = [
        normalized(u["source_text"])
        for u in units
        if u["sources"][0]["physical_page"] == 1
    ]
    code = normalized(manifest["code"])
    check(
        code
        and code.endswith(manifest["edition"])
        and code in cover
        and normalized(manifest["title"]) in cover
        and not manifest.get("superseded_by"),
        "cover identity or edition",
    )
    blocks = [
        (v["evidence"]["page_idx"], v["evidence"]["block_idx"])
        for u in units
        for v in u["sources"]
        if v["type"] not in {"page_number", "header", "footer"}
    ]
    check(
        blocks == sorted(set(blocks))
        and [u["order"] for u in units] == list(range(len(units))),
        "reading order",
    )


def capture(db, doc):
    guard_batch(doc.name)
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
        not state.key and not state.overlay,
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
    prior = _reanchor(doc, history, meta, data)
    cut = {
        "policy": POLICY,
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
    return {"cut": cut, "approved": approved, "prior": prior, "data": data}


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS o1_events(
        source TEXT NOT NULL,seq INTEGER NOT NULL,event TEXT NOT NULL,
        PRIMARY KEY(source,seq))""")
    for op in ("UPDATE", "DELETE"):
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
            and e["action"] in ("confirm", "reject", "revoke", "reanchor", "identity"),
            "broken review log",
        )
        events.append(e)
    return events


def caption_only(unit):
    text = unit["source_text"].strip()
    return bool(text) and all(
        re.fullmatch(r"图\s*\d+\s+.+", part.strip()) for part in text.splitlines()
    )


def append(db, ctx, actor, action, unit, reason, expected, old_unit=None):
    cut = ctx["cut"]
    events = log(db, cut["source"])
    check(
        db.in_transaction
        and expected == token(ctx, events)
        and actor.strip()
        and reason.strip(),
        "stale or empty decision",
    )
    check(
        action in ("confirm", "reject", "revoke", "reanchor", "identity"),
        "invalid action",
    )
    check(
        action in ("identity", "reject", "revoke")
        if unit == "document"
        else action != "identity",
        "identity target",
    )
    prior = ctx["prior"].get(unit)
    matching = [e for e in events if e["unit"] == unit and e["cut"] == cut]
    if action in ("confirm", "reanchor", "identity"):
        check(
            ctx["approved"]
            and ctx["data"]["report"]["gate"]["purposes"]["cq"]["decision"] == "pass",
            "review current passing revision first",
        )
    if unit != "document":
        (u,) = [u for u in ctx["data"]["units"]["units"] if u["id"] == unit]
        if action == "confirm":
            check(
                u["status"] == "ready"
                and not caption_only(u)
                and not u["review_reasons"]
                and unit in ctx["data"]["report"]["gate"]["purposes"]["cq"]["scope"],
                "unreviewable unit",
            )
            check(
                not prior
                or (
                    matching
                    and matching[-1]["action"] == "reanchor"
                    and matching[-1]["prior"] == prior
                ),
                "reanchor first",
            )
    if action == "reanchor":
        check(prior and old_unit == prior["old_unit"], "wrong prior")
    if action == "revoke":
        check(
            matching and matching[-1]["action"] in ("identity", "confirm", "reanchor"),
            "no effective decision",
        )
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
        "supersedes": matching[-1]["seq"] if matching else None,
    }
    db.execute(
        "INSERT INTO o1_events VALUES(?,?,?)",
        (cut["source"], event["seq"], encode(event).decode()),
    )
    return event


def token(ctx, events):
    return signature([ctx["cut"], len(events), events[-1] if events else None])


def project(ctx, events):
    data = ctx["data"]
    report = data["report"]
    cq = report["gate"]["purposes"]["cq"]
    units = data["units"]["units"]
    check(
        decide(units, report["gate"]["groups"]) == report["gate"]["purposes"],
        "gate mismatch",
    )
    effective = {}
    anchored = set()
    for e in events:
        if e["cut"] != ctx["cut"]:
            continue
        uid = e["unit"]
        if e["action"] == "reanchor":
            check(
                uid in ctx["prior"] and e["prior"] == ctx["prior"][uid],
                "reanchor mismatch",
            )
            anchored.add(uid)
        elif e["action"] in ("reject", "revoke"):
            anchored.discard(uid)
        effective[uid] = e
    reasons = []
    if report["status"] not in ("PASS", "WARNING") or cq["decision"] != "pass":
        reasons.append("document_gate")
    if not ctx["approved"]:
        reasons.append("document_review")
    if any(
        effective.get(uid, {}).get("action") not in ("confirm", "reject")
        for uid in ctx["prior"]
    ):
        reasons.append("incomplete_legacy_review")
    if effective.get("document", {}).get("action") != "identity":
        reasons.append("identity_and_reading_order")
    included = []
    excluded = []
    for u in units:
        uid = u["id"]
        why = list(reasons)
        if caption_only(u):
            why.append("unbound_figure_caption")
        if uid not in cq["released"]:
            why.append("not_released")
        if u["status"] != "ready" or u["review_reasons"]:
            why.append("unit_quality")
        if uid in ctx["prior"] and uid not in anchored:
            why.append("reanchor")
        event = effective.get(uid, {})
        if event.get("action") != "confirm":
            why.append(event.get("action", "pending"))
        if why:
            excluded.append(
                {
                    "unit": uid,
                    "order": u["order"],
                    "reasons": why,
                    "scope": u["section_path"],
                    "review": "scripts.o1 decide " + ctx["cut"]["source"] + " " + uid,
                }
            )
        else:
            included.append(
                {
                    "unit": u,
                    "decision": event["seq"],
                    "text_sha256": signature(u["source_text"]),
                    "context_sha256": signature(
                        [ctx["cut"]["structure"], u["section_path"], u["sources"]]
                    ),
                }
            )
    return {
        "units": included,
        "exclusions": excluded,
        "decisions": events,
        "token": token(ctx, events),
    }
