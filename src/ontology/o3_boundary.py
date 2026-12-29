"""Fail closed at the O1 workbench and frozen configuration boundaries."""

import hashlib
import json
import os
import re
import stat
from datetime import date
from pathlib import Path

from .o3 import clean, digest, guard_batch, require, span_check


def workbench(root, ledger=None):
    """Read-only preflight, including when storage.fs_utils cannot be imported."""
    root = Path(root)
    guard_batch(str(root))
    require(
        root.is_absolute() and root.resolve() == root, "unsafe or implicit data root"
    )
    base = root.parent
    issues = []

    def check(ok, reason):
        if not ok:
            issues.append(reason)

    check(
        root.is_absolute()
        and root.resolve() == root
        and root.name == "ontology-data"
        and base.name.startswith("workbench-"),
        "invalid_workbench_root",
    )
    check(
        os.getenv("ONTOLOGY_DATA_ROOT") == str(root)
        and os.getenv("WB_PHASE3_ROOT") == str(base),
        "unbound_workbench",
    )
    check(os.getenv("STORAGE_READ_MODE") == "v2", "strict_v2_required")
    marker = base / "phase3.json"
    mode = None
    if marker.is_file():
        mode = json.loads(marker.read_bytes())
    check(mode == "v2", "phase3_v2_missing")
    check(
        not (base / "stopped.json").exists() and not (root / "ledger.pending").exists(),
        "workbench_not_ready",
    )
    pub = root / "publication.json"
    state = json.loads(pub.read_bytes()) if pub.is_file() else {}
    check(
        state.get("status") == "ready" and state.get("review_schema") == 2,
        "publication_missing_or_incompatible",
    )
    p = (
        root / "operations/workbench.sqlite"
        if mode == "v2"
        else base / "wb/demo.sqlite"
    )
    check(p.is_file() and p.resolve() == p, "missing_O1_SQLite")
    if ledger is not None:
        check(Path(ledger) == p, "wrong_ledger")
    return {
        "root": str(root),
        "expected_ledger": str(p),
        "issues": issues,
        "publication_sha256": hashlib.sha256(pub.read_bytes()).hexdigest()
        if pub.is_file()
        else None,
    }


def frozen_input(directory, approved_digest):
    """One owner-private, read-only file. Never walk sibling directories or open other files."""
    directory = Path(directory)
    guard_batch(str(directory))
    require(
        directory.is_absolute()
        and directory.resolve() == directory
        and directory.name == "modeling"
        and hasattr(os, "O_NOFOLLOW"),
        "isolated modeling path required",
    )
    d = directory.stat()
    require(
        d.st_uid == os.geteuid() and not d.st_mode & 0o077,
        "owner-private directory required",
    )
    with os.fdopen(
        os.open(directory / "o3.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),
        "rb",
    ) as f:
        st = os.fstat(f.fileno())
        require(
            d.st_uid == st.st_uid == os.geteuid()
            and not d.st_mode & 0o077
            and stat.S_ISREG(st.st_mode)
            and st.st_nlink == 1
            and not st.st_mode & 0o277,
            "unsafe snapshot permissions",
        )
        raw = f.read()
    require(hashlib.sha256(raw).hexdigest() == approved_digest, "snapshot not approved")
    config = json.loads(raw)
    guard_batch(config)
    require(digest(config) == approved_digest, "noncanonical snapshot")
    return config


def verified_note(unit, dep):
    idx, field, j = dep["annotation"]
    require(
        field in ("notes", "footnotes")
        and type(idx) is type(j) is int
        and idx >= 0
        and j >= 0,
        "invalid note address",
    )
    note = unit["blocks"][idx][field][j]
    text = note["content"] if isinstance(note, dict) else note
    span_check(text, dep["span"], dep["quote"])
    return [unit["unit"]["sources"][idx]]


def validate_dependencies(b, source, units, deps):
    """Typed, versioned claims. A free-floating occurrence never verifies a reference."""
    require(
        not any(
            not g["verified"]
            for row in [source, *[units[d["unit_id"]] for d in deps]]
            for g in row.get("continuations", [])
        ),
        "unverified continuation",
    )

    def bound(kind, value):
        require(isinstance(value, str) and value.strip(), "missing dependency value")
        matches = [
            d
            for d in deps
            if d["kind"] == kind
            and d["value"] == value
            and clean(value) in clean(d["quote"])
        ]
        require(matches, f"missing {kind} evidence")
        return matches

    for dep in deps:
        row = units[dep["unit_id"]]
        require(
            dep["document_sha256"] == row["document_sha256"]
            and dep["result_sha256"] == row["result_sha256"],
            "stale dependency",
        )
        require(
            dep["kind"]
            in (
                "reference",
                "currency",
                "scope",
                "condition",
                "exception",
                "inspection",
                "qualifier",
                "context",
            ),
            "unknown dependency",
        )
        if dep["kind"] not in ("reference", "currency"):
            require(
                row["document_sha256"] == source["document_sha256"], "foreign context"
            )
    scope = b.get("scope")
    require(
        scope or b.get("scope_status") == "not_applicable", "missing scope evidence"
    )
    if scope:
        raw = scope["raw"] if isinstance(scope, dict) else scope
        bound("scope", raw)
        if "scope_from" in b:
            origin = units[b["scope_from"]]
            require(
                origin["unit"]["number"] == "1"
                and origin["unit"]["role"] == "body"
                and origin["document_sha256"] == source["document_sha256"]
                and origin["result_sha256"] == source["result_sha256"]
                and origin["source_text"].startswith("本文件适用于")
                and origin["source_text"].removeprefix("本文件").rstrip("。") == raw,
                "not a document applicability clause",
            )
        require(raw in b["qualifiers"], "scope missing from key")
        if isinstance(scope, dict):
            require(
                set(scope.get("exception", [])) <= set(b["exception"]),
                "missing scope exception",
            )
    if b.get("condition"):
        bound("condition", b["condition"])
    for dim, value in b["conditions"]:
        require(
            any(d.get("dimension") == dim for d in bound("condition", value)),
            "wrong dimension",
        )
    for value in b["qualifiers"]:
        if value not in b["exception"] and not (scope and value == raw):
            bound("qualifier", value)
    for exc in b["exception"]:
        bound("exception", exc)
    from .o3_evidence import INTRO, heading_text
    from .o3_evidence import references as extract

    require(heading_text(source), "unverified heading")
    require(not INTRO.search(b["raw"]), "introduction alone cannot answer a list")
    require(not re.search(r"——[^。；\n]+[：:]\s*$", b["raw"]), "trailing list heading")
    references, local = extract(b["raw"])
    for target in local:
        if target.startswith("图"):
            links = [
                x for x in source["figure_links"] if clean(x["value"]) == clean(target)
            ]
            require(
                len(links) == 1 and links[0]["resolution"] == "located_caption_only",
                "unverified figure locator",
            )
            # Lookup establishes provenance only. No formal diagram-derived claim.
            raise ValueError("figure meaning not established by a caption")
        require(
            any(
                d["kind"] == "context"
                and d["unit_id"] != b["unit_id"]
                and re.match(re.escape(clean(target)) + r"(?![\d.])", clean(d["quote"]))
                and target.startswith("表")
                and "<table" in d["quote"]
                and "</table>" in d["quote"]
                for d in deps
            ),
            "missing internal reference body",
        )
    if b.get("reference"):
        references.append(b["reference"])
    if re.search(r"附录\s*[A-Z]", b["raw"]):
        require(
            any(
                d["kind"] == "reference"
                and d["value"] in d["quote"]
                and units[d["unit_id"]]["document_sha256"] != source["document_sha256"]
                and units[d["unit_id"]].get("standard_code") == d["value"]
                and re.search(r"附录\s*[A-Z]", b["raw"])[0] in d["quote"]
                for d in deps
            ),
            "missing appendix evidence",
        )
    for item in b["inspection"]:
        if isinstance(item, str):
            bound("inspection", item)
        else:
            require(item.get("raw"), "inspection needs raw evidence")
            bound("inspection", item["raw"])
            references.extend(extract(item["raw"])[0])
            if item.get("reference"):
                ref = item["reference"]
                references.append(ref["code"] if isinstance(ref, dict) else ref)
    for ref in references:
        require(bool(ref), "empty reference")
        require(
            any(
                units[d["unit_id"]]["document_sha256"] != source["document_sha256"]
                and units[d["unit_id"]].get("standard_code") == ref
                and units[d["unit_id"]]["unit"]["role"] in ("clause", "table", "body")
                and d.get("reference_body")
                and d["reference_body"] in d["quote"]
                and clean(d["reference_body"]) != clean(ref)
                for d in bound("reference", ref)
            ),
            "missing referenced standard",
        )
    if source["currency"] != "unknown":
        proof = source["currency_evidence"]
        as_of = date.fromisoformat(source["currency_as_of"])
        require(as_of <= date.today(), "future currency determination")

        def corroborated(d):
            code = clean(source["standard_code"])
            status = "现行" if source["currency"] == "current" else "已被替代"
            clause = clean(d["quote"])
            return (
                re.search(
                    re.escape(code) + r"(?:的)?(?:状态|效力)?[：:为]?" + status, clause
                )
                and not re.search("非现行|未被替代|尚未|拟替代|是否|待核|废止", clause)
                and ("已被替代" if status == "现行" else "现行") not in clause
            )

        require(
            proof
            in [
                d["unit_id"]
                for d in deps
                if d["kind"] == "currency"
                and d["subject_sha256"] == source["document_sha256"]
                and d["subject_result"] == source["result_sha256"]
                and d["value"] == source["currency"]
                and corroborated(d)
                and d["valid_from"] in d["quote"]
                and d["valid_until"] in d["quote"]
                and date.fromisoformat(d["valid_from"])
                <= as_of
                <= date.fromisoformat(d["valid_until"])
            ],
            "unverified currency",
        )


def validate_o4(bundle, version, approved_digest, *, config=None):
    from .o2_bridge import binding_key, validate_config
    from .o3 import checked_anchors, question

    guard_batch(bundle)
    require(
        bundle["dataset"] == "modeling"
        and bundle["status"] == "draft"
        and version
        and bundle["config_set_version"] == version
        and bundle["config_digest"] == approved_digest,
        "wrong O4 contract",
    )
    seen = set()
    require(
        bundle["cqs"]
        and config
        and digest(config) == approved_digest
        and config["config_set_version"] == version
        and config["review_status"] == "frozen",
        "no consumable O4 set or frozen config",
    )
    validate_config(config)
    bindings = {x["id"]: x for x in config["bindings"]}
    require(len(bindings) == len(config["bindings"]), "ambiguous binding ID")
    keys = set()
    questions = set()
    for q in bundle["cqs"]:
        require(
            q["status"] == "draft"
            and q["config_set_version"] == version
            and q["question_type"]
            and q["expected_answer"]["verbatim"]
            and q["dependencies"]
            and len(q["condition_key"]) == 5
            and q["cq_id"] not in seen
            and q["evidence"]["anchors"]
            and set(q["evidence"]["unit_ids"]) <= bundle["units"].keys(),
            "invalid O4 draft",
        )
        evidence = q["evidence"]
        unit = bundle["units"][evidence["unit_ids"][0]]
        b = bindings[q["binding_id"]]
        require(
            q["cq_id"] == digest([version, b["id"], b["unit_id"], b["span"]])
            and evidence["unit_ids"]
            == [b["unit_id"], *[d["unit_id"] for d in b["dependencies"]]]
            and b["span"] == evidence["span"]
            and b["status"] == "approved"
            and b["source_version"] == unit["result_sha256"]
            and b["document_sha256"] == unit["document_sha256"]
            and digest(binding_key(config, b, unit)) == digest(q["condition_key"])
            and all(q[k] == v for k, v in question(b, unit, b["raw"]).items())
            and [
                {
                    k: v
                    for k, v in d.items()
                    if k not in ("verified_anchors", "search_trace")
                }
                for d in evidence["dependencies"]
            ]
            == b["dependencies"],
            "O4 binding drift",
        )
        validate_dependencies(b, unit, bundle["units"], evidence["dependencies"])
        require(
            evidence["anchors"]
            == checked_anchors(
                unit, evidence["span"], q["expected_answer"]["verbatim"]
            ),
            "O4 evidence mismatch",
        )
        for dep in evidence["dependencies"]:
            row = bundle["units"][dep["unit_id"]]
            checked = (
                verified_note(row, dep)
                if "annotation" in dep
                else checked_anchors(row, dep["span"], dep["quote"])
            )
            require(checked == dep["verified_anchors"], "O4 dependency mismatch")
        key = digest(q["condition_key"])
        require(
            key not in keys and clean(q["question"]) not in questions,
            "unresolved collision",
        )
        keys.add(key)
        questions.add(clean(q["question"]))
        seen.add(q["cq_id"])
    require(
        not seen.intersection(x["cq_id"] for x in bundle["adjudication"]),
        "pending question leaked",
    )
    return bundle["cqs"]
