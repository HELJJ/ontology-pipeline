"""Portable O1 wire format. No connection to a ledger on the consumer."""

import hashlib
import json
import os
import re
import stat
from pathlib import Path

from .o3 import guard_batch, require

SCHEMA = "o1.pdf.1"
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


def build(doc, ctx, projection, publisher):
    cut = ctx["cut"]
    require(projection["units"] and ctx["approved"], "empty strict ontology set")
    parsed = doc / "runs" / cut["run"] / "parsed"
    files = {
        k + ".jsonl": b"".join(encode(row) for row in projection[k])
        for k in ("units", "exclusions", "decisions")
    }
    files.update(
        {
            "original.pdf": (doc / "original" / (cut["source"] + ".pdf")).read_bytes(),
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
    )
    manifest = {
        "schema": SCHEMA,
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
    guard_batch(cut["doc_id"])
    report = decode(files["gate.json"])
    gate = report["gate"]
    cq = gate["purposes"]["cq"]
    raw = decode(files["raw.json"])["pages"]
    middle = decode(files["middle_json.json"])["pages"]
    structured = decode(files["structured.json"])
    audit = decode(files["audit.json"])
    artifact = decode(files["semantic.json"])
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
    rows = {
        k: [decode(line) for line in files[k + ".jsonl"].splitlines(keepends=True)]
        for k in ("units", "exclusions", "decisions")
    }
    require(
        rows["units"] and m["counts"] == {k: len(v) for k, v in rows.items()},
        "count mismatch",
    )
    events = rows["decisions"]
    latest = {}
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
        if e["cut"] == cut:
            prev = latest.get(e["unit"], {})
            require(
                e["supersedes"] == prev.get("seq")
                and e["action"]
                in ("identity", "reanchor", "confirm", "reject", "revoke"),
                "broken supersession",
            )
            if e["action"] == "confirm" and e["prior"]:
                require(
                    prev.get("action") == "reanchor" and prev["prior"] == e["prior"],
                    "unresolved prior",
                )
            latest[e["unit"]] = e
    require(
        latest.get("document", {}).get("action") == "identity"
        and m["token"] == sha(encode([cut, len(events), events[-1]])),
        "stale review cut",
    )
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
            and event["action"] == "confirm"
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
        and m["token"] == record["token"],
        "wrong publication",
    )
    result = validate(files)
    require(_read(directory, names) == files and pin() == record, "publication changed")
    return result
