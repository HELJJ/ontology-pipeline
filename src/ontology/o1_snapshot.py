"""Portable O1 wire format. No connection to a ledger on the consumer."""

import hashlib
import json
import os
import re
import stat
from pathlib import Path

from .o1_rules import POLICY as SCHEMA
from .o3 import guard_batch, require

FILES = {
    "units.jsonl",
    "decisions.jsonl",
    "exclusions.jsonl",
    "original.pdf",
    "semantic.json",
    "structured.json",
    "middle_json.json",
    "gate.json",
    "raw.json",
    "audit.json",
    "authority.json",
}


def encode(x):
    return (
        json.dumps(
            x,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    ).encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def decode(b):
    x = json.loads(b)
    require(encode(x) == b, "duplicate keys or noncanonical JSON")
    return x


def _fingerprint(x):
    return hashlib.sha256(
        json.dumps(
            x, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def evidence_files(doc, ctx):
    cut = ctx["cut"]
    parsed = doc / "runs" / cut["run"] / "parsed"
    return {
        "original.pdf": (doc / "original" / (cut["source"] + ".pdf")).read_bytes(),
        "authority.json": encode(ctx["proof"]),
        "semantic.json": encode(ctx["data"]["units"]),
        "structured.json": encode(ctx["data"]["structured"]),
        "middle_json.json": encode(
            json.loads((parsed / "middle_json.json").read_bytes())
        ),
        "raw.json": encode(
            json.loads((parsed / "structured_content.json").read_bytes())
        ),
        "audit.json": encode(
            json.loads((parsed / "_intermediate/audit.json").read_bytes())
            if cut["kind"] == "repair"
            else None
        ),
        "gate.json": encode(ctx["data"]["report"]),
    }


def replay_inputs(files):
    """Shared sender/receiver wire decoding and M6 replay, including rejected CQ evidence."""
    from src.common.schemas import Document
    from src.step1_ingest.processing.quality_gate import analyze, project

    from .o1_rules import anchors

    raw = decode(files["raw.json"])
    middle = decode(files["middle_json.json"])
    proof = decode(files["authority.json"])
    data = {
        name: decode(files[file + ".json"])
        for name, file in (
            ("units", "semantic"),
            ("structured", "structured"),
            ("report", "gate"),
        )
    }
    artifact = project(
        *analyze(Document.model_validate(data["structured"])),
        checked_rows=proof["meta"].get("ontology_only", False),
    )
    artifact["cleaner_mode"] = "v2"
    require(artifact == data["units"], "semantic replay failed")
    released = data["report"]["gate"]["purposes"]["cq"]["released"]
    evidence = {
        u["id"]: anchors(u, raw, middle)
        for u in artifact["units"]
        if u["id"] in released
    }
    require(
        set(evidence) == set(released) and all(evidence.values()), "missing CQ anchors"
    )
    return proof, data, raw, middle, evidence


def build(doc, ctx, projection, publisher):
    cut = ctx["cut"]
    require(projection["units"] and ctx["approved"], "empty strict ontology set")
    files = {
        k + ".jsonl": b"".join(encode(row) for row in projection[k])
        for k in ("units", "exclusions", "decisions")
    }
    files.update(evidence_files(doc, ctx))
    manifest = {
        "schema": SCHEMA,
        "o1_head": [
            len(projection["decisions"]),
            sha(encode(projection["decisions"][-1])),
        ],
        "publisher": publisher,
        "cut": cut,
        "token": projection["token"],
        "files": {k: sha(v) for k, v in files.items()},
        "counts": {k: len(projection[k]) for k in ("units", "exclusions", "decisions")},
    }
    sid = sha(encode(manifest))
    files["manifest.json"] = encode(dict(manifest, snapshot_id=sid))
    validate(files)
    return sid, files


def validate_evidence(files, cut):
    guard_batch(cut["doc_id"])
    proof, data, raw_doc, middle_doc, _ = replay_inputs(files)
    report = data["report"]
    gate = report["gate"]
    cq = gate["purposes"]["cq"]
    raw = raw_doc["pages"]
    middle = middle_doc["pages"]
    structured = data["structured"]
    audit = decode(files["audit.json"])
    require(audit == proof["repair_audit"], "unbound repair audit")
    artifact = data["units"]
    units = {u["id"]: u for u in artifact["units"]}
    require(
        _fingerprint(artifact) == gate["semantic_digest"]
        and len(units) == len(artifact["units"])
        and artifact["document_sha256"] == cut["source"]
        and artifact["result_sha256"] == cut["result"],
        "semantic evidence mismatch",
    )
    require(
        cut["policy"] == SCHEMA
        and cut["kind"] in ("baseline", "repair")
        and cut["run"] == cut["kind"][0] + cut["result"][:12]
        and sha(files["original.pdf"])
        == cut["source"]
        == report["document_sha256"]
        == structured["document_sha256"]
        and cut["result"] == report["result_sha256"] == structured["result_sha256"]
        and sha(files["gate.json"]) == cut["gate"]
        and report["source_verified"] is True
        and cut["gate_version"] == gate["version"]
        and report["status"] in ("PASS", "WARNING")
        and cq["decision"] == "pass"
        and not cq["groups"]
        and cut["structure"] == gate["document_digest"] == _fingerprint(structured)
        and (
            (cut["kind"] == "baseline" and audit is None)
            or (
                cut["kind"] == "repair"
                and audit["source"] == cut["source"]
                and audit["derived"] == cut["result"]
            )
        ),
        "version or gate mismatch",
    )
    import pymupdf

    with pymupdf.open(stream=files["original.pdf"], filetype="pdf") as pdf:
        require(
            not pdf.needs_pass
            and not pdf.is_repaired
            and len(pdf)
            == report["pages"]
            == len(middle)
            == len(raw)
            == len(structured["pages"]),
            "invalid original",
        )
        for page in pdf:
            page.get_displaylist()
    ctx = replay_authority(cut, proof, data, raw_doc, middle_doc)
    return ctx, units, raw, middle, cq


def validate(files):
    require(set(files) == FILES | {"manifest.json"}, "unexpected snapshot layout")
    m = decode(files["manifest.json"])
    sid = m.pop("snapshot_id")
    require(
        sha(encode(m)) == sid
        and m["schema"] == SCHEMA
        and m["publisher"]
        and {k: sha(files[k]) for k in FILES} == m["files"],
        "manifest mismatch",
    )
    cut = m["cut"]
    ctx, units, raw, middle, cq = validate_evidence(files, cut)
    rows = {
        k: [decode(line) for line in files[k + ".jsonl"].splitlines(keepends=True)]
        for k in ("units", "exclusions", "decisions")
    }
    require(
        rows["units"] and m["counts"] == {k: len(v) for k, v in rows.items()},
        "count mismatch",
    )
    from .o1_rules import project

    events = rows["decisions"]
    previous = None
    for n, e in enumerate(events, 1):
        require(
            e["seq"] == n
            and e["previous"] == previous
            and e["cut"]["source"] == cut["source"]
            and e["actor"].strip()
            and e["reason"].strip()
            and e["purpose"] == "cq",
            "decision chain",
        )
        previous = sha(encode(e))
    require(events and m["o1_head"] == [len(events), previous], "stale O1 checkpoint")
    expected = project(ctx, events)
    require(
        ctx["approved"] and all(v["closed"] for v in expected["returns"].values()),
        "unresolved return",
    )
    require(
        expected["units"] == rows["units"]
        and expected["exclusions"] == rows["exclusions"]
        and m["token"] == expected["token"],
        "decision or dependency replay failed",
    )
    latest = {
        e["unit"]: e for e in events if e["cut"] == cut and e["action"] != "sample"
    }
    seen = set()
    for ex in rows["exclusions"]:
        require(
            ex["unit"] not in seen and ex["reasons"] and "text" not in ex,
            "invalid exclusion",
        )
        seen.add(ex["unit"])
    for item in rows["units"]:
        u = item["unit"]
        uid = u["id"]
        event = latest[uid]
        require(
            uid not in seen
            and u == units[uid]
            and uid in cq["released"]
            and uid in cq["scope"]
            and event["seq"] == item["decision"]
            and event["action"] in ("confirm", "inherit")
            and u["status"] == "ready"
            and not u["review_reasons"]
            and u["sources"]
            and item["text_sha256"] == sha(encode(u["source_text"]))
            and item["context_sha256"]
            == sha(encode([cut["structure"], u["section_path"], u["sources"]])),
            "inadmissible unit",
        )
        seen.add(uid)
        guard_batch(u["source_text"])
        for loc in u["sources"]:
            e = loc["evidence"]
            i, j = e["page_idx"], e["block_idx"]
            a, b = loc["span"]
            require(
                0 <= a < b <= len(u["source_text"])
                and 0 <= i < len(raw)
                and 0 <= j < len(raw[i]["blocks"])
                and e["document_sha256"] == cut["source"]
                and e["result_sha256"] == cut["result"]
                and loc["physical_page"] == i + 1
                and loc["block"] == f"/pages/{i}/blocks/{j}"
                and raw[i]["blocks"][j]["bbox"] == e["bbox"],
                "evidence mismatch",
            )
            (match,) = [x for x in middle[i]["blocks"] if x["bbox"] == e["bbox"]]
            require(match["index"] == e["index"], "ambiguous block")
    require(set(units) == seen and set(cq["scope"]) <= seen, "missing disposition")
    # Only return admissible units and the evidence they cite.
    for row in rows["units"]:

        def resolve(path):
            i, j = map(int, re.fullmatch(r"/pages/(\d+)/blocks/(\d+)", path).groups())
            return raw[i]["blocks"][j]

        # Excluded evidence stays in the controlled archive. Never copy
        # external or excluded body text into the modeling result.
        if row["dependencies"]:
            for target in row["dependencies"]["targets"]:
                target["text_sha256"] = sha(encode(target.pop("text")))
            row["receipt"] = {
                "digest": row["receipt"]["digest"],
                "finding": row["receipt"]["finding"],
            }
        row["chapter"] = [resolve(p) for p in row["unit"]["section_path"]]
        row["blocks"] = [resolve(loc["block"]) for loc in row["unit"]["sources"]]
    return {"snapshot_id": sid, "cut": cut, "units": rows["units"]}


def _read(directory, names, *, authority=False):
    """Read exactly one generation via pinned directories, without following links."""
    require(
        os.name == "posix" and directory.is_absolute() and ".." not in directory.parts,
        "POSIX receiver required",
    )
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    uid = 0 if authority else os.geteuid()
    fd = os.open("/", flags)
    try:
        for part in directory.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            st = os.fstat(fd)
            require(
                st.st_uid in (0, uid)
                and (
                    not st.st_mode & 0o022
                    or not authority
                    and st.st_uid == 0
                    and st.st_mode & stat.S_ISVTX
                ),
                "unsafe ancestor",
            )
        if not authority:
            require(
                st.st_uid == uid
                and not st.st_mode & 0o277
                and set(os.listdir(fd)) == names,
                "unsafe snapshot directory",
            )
        out = {}
        for name in names:
            require(
                re.fullmatch(r"[a-zA-Z0-9_.-]+", name) and name not in (".", ".."),
                "unsafe file name",
            )
            with os.fdopen(
                os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd),
                "rb",
            ) as stream:
                st = os.fstat(stream.fileno())
                require(
                    st.st_uid == uid
                    and stat.S_ISREG(st.st_mode)
                    and st.st_nlink == 1
                    and not st.st_mode & (0o222 if authority else 0o277),
                    "unsafe snapshot file",
                )
                out[name] = stream.read()
                require(
                    st
                    == os.fstat(stream.fileno())
                    == os.stat(name, dir_fd=fd, follow_symlinks=False),
                    "file changed",
                )
        return out
    finally:
        os.close(fd)


def consume(directory, source):
    """The administrator installs ONE current release pin per source out of band."""
    require(re.fullmatch("[0-9a-f]{64}", source), "source digest")
    directory = Path(directory)
    guard_batch(str(directory))

    def pin():
        name = source + ".json"
        return decode(
            _read(Path("/etc/ontology-pipeline/o1"), {name}, authority=True)[name]
        )

    record = pin()
    require(
        record["snapshot_id"] == directory.name and record["source"] == source,
        "unauthorized generation",
    )
    names = FILES | {"manifest.json"}
    files = _read(directory, names)
    require(
        sha(files["manifest.json"]) == record["manifest_sha256"], "untrusted manifest"
    )
    m = decode(files["manifest.json"])
    require(
        m["publisher"] == record["publisher"]
        and m["snapshot_id"] == directory.name
        and m["cut"]["source"] == source
        and m["cut"]["result"] == record["result"]
        and m["token"] == record["token"]
        and sha(encode(decode(files["authority.json"])["registry"]))
        == record["references_sha256"]
        and sha(encode(decode(files["authority.json"])["resolvers"]))
        == record["resolvers_sha256"]
        and record["o1_head"] == m["o1_head"],
        "wrong publication",
    )
    result = validate(files)
    require(_read(directory, names) == files and pin() == record, "publication changed")
    return result


def replay_authority(cut, proof, data, raw, middle):
    """Rebuild a review cut from the full history, never from the sender's mapping."""
    from src.common.schemas import Document
    from src.step1_ingest.processing.quality_gate import analyze, project

    from .o1_rules import (
        is_return,
        mapping,
        needs_decision,
        relations,
        return_plan,
        signature,
    )

    require(
        signature(proof) == cut["proof"]
        and signature(proof["meta"]) == cut["run_digest"],
        "unbound authority proof",
    )
    meta = proof["meta"]
    require(
        meta["source_sha256"] == cut["source"]
        and meta["result_sha256"] == cut["result"]
        and meta["run_id"] == cut["run"]
        and meta["doc_id"] == cut["doc_id"]
        and meta["kind"] == cut["kind"]
        and (
            not meta.get("ontology_only") or meta.get("glyph_policy") == "unique-pdf-v1"
        ),
        "candidate identity",
    )
    # Rebuild physical evidence on the same path even for an unactivated preflight.
    prior = proof["parent"]
    parent_events = [
        e for e in proof["history"] if e["run_id"] == meta.get("parent_run_id")
    ]
    rebuilt = {
        "prior": mapping(data, parent_events, prior, raw, middle),
        "dependencies": relations(data["units"], raw, middle),
        "returns": return_plan(proof, data, raw, middle),
    }
    if cut["kind"] == "repair":
        require(
            cut["activation"]
            and cut["activation"][1] == cut["result"]
            and all(cut["activation"][4:]),
            "activation missing",
        )
    from .o1_rules import check_identity

    check_identity(cut, data)
    history = proof["history"]
    require(
        sha(b"".join(encode(e) for e in history)) == cut["history"],
        "historical review drift",
    )
    prior = proof["parent"]
    repairs = proof["returned_runs"]
    require(
        set(repairs)
        == {
            e["run_id"]
            for e in history
            if e["run_id"] not in (meta["run_id"], meta.get("parent_run_id"))
        },
        "missing return evidence",
    )
    states = {}
    previous = 0
    foreign = []
    for e in history:
        body = json.loads(e["event"])
        command = body["command"]
        owner = meta
        if e["run_id"] != cut["run"]:
            if e["run_id"] == meta.get("parent_run_id"):
                require(prior, "missing parent")
                owner = prior["meta"]
                foreign.append(e)
            else:
                owner = repairs[e["run_id"]]["meta"]
                require(
                    owner["run_id"] == e["run_id"]
                    and owner["kind"] == "repair"
                    and owner["parent_run_id"] == meta.get("parent_run_id"),
                    "wrong repair",
                )
        batch = cut["source"] + ":" + owner["result_sha256"]
        version, status = states.get(batch, (0, "pending"))
        require(
            e["seq"] > previous
            and e["source_sha256"] == cut["source"] == owner["source_sha256"]
            and e["result_sha256"] == command["result_sha256"] == owner["result_sha256"]
            and e["structured_sha256"]
            == owner["files"]["parsed/structured_content.json"]
            and e["batch"] == batch
            and e["action"] == body["action"]
            and version + 1 == body["version"] == e["version"]
            and command["base_version"] == version
            and command["reason"].strip()
            and command["actor"].strip(),
            "invalid history",
        )
        if e["action"] == "review":
            require(
                command["review"]
                in (
                    ("approved", "changes_requested")
                    if status == "in_review"
                    else ("in_review",)
                ),
                "invalid review transition",
            )
            status = command["review"]
        else:
            require(
                owner != meta and e["action"] in ("waiver", "revoke_waiver"),
                "current waiver or edit",
            )
        states[batch] = (version + 1, status)
        previous = e["seq"]
    require(set(states) == set(proof["heads"]), "missing history or head")
    for batch, (version, status) in states.items():
        h = json.loads(proof["heads"][batch])
        sm = h["summary"]
        require(
            sm["id"] + ":" + sm["result_sha256"] == batch
            and sm["review"] == status
            and sm["version"] == version
            and not h.get("overlay"),
            "head state mismatch",
        )
    current = cut["source"] + ":" + cut["result"]
    require(
        states.get(current) == (cut["version"], "approved")
        and proof["head"] == proof["heads"][current]
        and signature(proof["head"]) == cut["head"],
        "unapproved cut",
    )
    sm = json.loads(proof["head"])["summary"]
    require(
        sm["gate_version"] == cut["version"]
        and sm["gate"] == data["report"]["gate"]["purposes"]
        and not sm.get("waiver")
        and sm["quality"] == data["report"]["status"],
        "head approval mismatch",
    )
    for rid, previous_run in repairs.items():
        require(
            any(e["run_id"] == rid and is_return(e) for e in history),
            "unrelated repair history",
        )
        old = previous_run["meta"]
        old_units = project(
            *analyze(Document.model_validate(previous_run["structured"])),
            checked_rows=old.get("ontology_only", False),
        )
        old_units["cleaner_mode"] = "v2"
        require(
            old_units == previous_run["artifact"]
            and old_units["document_sha256"] == cut["source"]
            and old_units["result_sha256"] == old["result_sha256"]
            and _fingerprint(old_units)
            == previous_run["report"]["gate"]["semantic_digest"]
            and _fingerprint(previous_run["structured"])
            == previous_run["report"]["gate"]["document_digest"]
            and decide_prior(previous_run),
            "returned artifact mismatch",
        )
    if prior:
        old = prior["meta"]
        old_units = project(*analyze(Document.model_validate(prior["structured"])))
        old_units["cleaner_mode"] = "v2"
        require(
            old_units == prior["artifact"]
            and prior["report"]["gate"]["document_digest"]
            == _fingerprint(prior["structured"]),
            "prior semantic replay failed",
        )
        require(
            foreign
            and old["run_id"] == meta["parent_run_id"]
            and old["result_sha256"] == prior["artifact"]["result_sha256"]
            and old["source_sha256"] == prior["artifact"]["document_sha256"]
            and _fingerprint(prior["artifact"])
            == prior["report"]["gate"]["semantic_digest"]
            and decide_prior(prior),
            "prior artifact mismatch",
        )
    return {
        "cut": cut,
        "proof": proof,
        "data": data,
        "approved": not any(
            is_return(e) and e["run_id"] == meta["run_id"] for e in history
        ),
        **rebuilt,
        "mandatory": needs_decision(data["units"]["units"]),
    }


def decide_prior(prior):
    from src.step1_ingest.processing.quality_gate import decide

    gate = prior["report"]["gate"]
    return gate["purposes"] == decide(prior["artifact"]["units"], gate["groups"])
