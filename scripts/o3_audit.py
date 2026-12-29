"""Four-source read-only diagnostic. Cannot issue a modeling bundle."""

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path

import yaml

from src.ontology.o3 import (
    block_at,
    checked_anchors,
    clean,
    generic,
    guard_batch,
    question,
    require,
    search,
    span_check,
)
from src.ontology.o3_boundary import workbench
from src.ontology.o3_discovery import coverage, discover
from src.ontology.o3_evidence import chapter
from src.ontology.o3_inventory import annotate, reverse_audit

PACKAGE = "a46083b0568369bc8292e4f83b17c94dcc5bcaed3f70e95a9b175491341e05e6"


def read(path):
    return json.loads(path.read_bytes())


def lines(path):
    return list(map(json.loads, path.read_bytes().splitlines()))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package(path):
    require(sha(path) == PACKAGE, "not the pinned four-source O2 package")
    with zipfile.ZipFile(path) as z:

        def load(name):
            return z.read("O2-v0.8/source/" + name)

        configs = [
            yaml.safe_load(load(name))
            for name in (
                "scope_v0.8_4da192f8.yaml",
                "skeleton_v0.8_9c3a4971.yaml",
                "extraction_rules_v0.8_ec3b6e4d.yaml",
            )
        ]
        require(
            all(
                c["version"] == "v0.8" and c["review_status"] == "draft"
                for c in configs
            ),
            "unexpected review state",
        )
        docs = configs[0]["documents"]["drafting"]
        bindings, evidence = [
            list(map(json.loads, load(name).splitlines()))
            for name in ("bindings.jsonl", "evidence.jsonl")
        ]
    guard_batch([docs, bindings, evidence])
    return docs, bindings, evidence


def inspect_doc(root, doc, registry, manifest):
    s, r = doc["document_sha256"], doc["result_sha256"]
    (row,) = [x for x in registry if x["source_sha256"] == s]
    base = root / "docs" / row["doc_id"]
    require(base.resolve().parent == (root / "docs").resolve(), "unsafe path")
    require(
        sha(base / "original" / (s + Path(doc["filename"]).suffix)) == s,
        "original mismatch",
    )
    rid = read(base / "current.json")["run_id"]
    require(rid == row["run_id"] and Path(rid).name == rid, "current mismatch")
    current = base / "runs" / rid
    meta = read(current / "run.json")
    require(
        sha(current / "run.json") == read(base / "manifest.json")["runs"][rid]
        and meta["status"] == "verified"
        and meta["source_sha256"] == s
        and meta["result_sha256"] == row["result_sha256"],
        "unverified run",
    )
    for name in ("quality/gate.json", "units.jsonl"):
        require(sha(current / name) == meta["files"][name], "run artifact mismatch")
    report = read(current / "quality/gate.json")
    require(
        report["document_sha256"] == s
        and report["result_sha256"] == row["result_sha256"],
        "gate mismatch",
    )
    units = lines(current / "units.jsonl")
    require(
        units
        == read(
            current
            / "parsed/_intermediate"
            / ("m6" if meta["kind"] == "baseline" else "")
            / "semantic_units.json"
        )["units"],
        "M6 mismatch",
    )
    name = "parsed/structured_content.json"
    require(sha(current / name) == meta["files"][name], "current blocks changed")
    active = read(current / name)["pages"]
    active_kind = meta["kind"]
    reviews = base / "reviews.jsonl"
    require(
        sha(reviews) == read(base / "manifest.json")["reviews_sha256"],
        "changed reviews",
    )
    batches = sum(x["result_sha256"] == row["result_sha256"] for x in lines(reviews))
    ready = {}
    count = 0
    for u in units:
        if u["status"] != "ready":
            continue
        unit = dict(
            unit=u,
            source_text=u["source_text"],
            filename=doc["filename"],
            document_sha256=s,
            result_sha256=row["result_sha256"],
            **chapter(u, active, s, row["result_sha256"]),
            blocks=[],
        )
        for src in u["sources"]:
            ev = src["evidence"]
            require(
                ev["document_sha256"] == s
                and ev["result_sha256"] == row["result_sha256"],
                "foreign coordinate",
            )
            unit["blocks"].append(
                block_at(
                    active,
                    dict(
                        ev, physical_page=src["physical_page"], block_path=src["block"]
                    ),
                )
            )
            raw = u["source_text"][slice(*src["span"])]
            if raw.strip():
                checked_anchors(unit, src["span"], raw)
                count += 1
        require(u["id"] not in ready, "duplicate M6 unit")
        ready[u["id"]] = unit
    inventory = annotate(active, units, ready, s, row["result_sha256"])
    guard_batch([ready, inventory])
    cq = report["gate"]["purposes"]["cq"]
    strict = [x for x in manifest if x["source_sha256"] == s]
    pages = None
    history = None
    for run, expected in read(base / "manifest.json")["runs"].items():
        p = base / "runs" / run
        require(
            Path(run).name == run and sha(p / "run.json") == expected, "run mismatch"
        )
        meta = read(p / "run.json")
        if meta["result_sha256"] == r and meta["source_sha256"] == s:
            name = "parsed/structured_content.json"
            require(sha(p / name) == meta["files"][name], "historical blocks changed")
            pages = read(p / name)["pages"]
            history = {"run": run, "status": meta["status"]}
    return (
        {
            "filename": doc["filename"],
            "source": s,
            "current": row["result_sha256"],
            "o2_result": r,
            "currency": doc["currency"],
            "o2_m7": doc["m7_status"],
            "current_run": rid,
            "history": history,
            "m6_units": len(units),
            "ready": len(ready),
            "spans": count,
            "kind": active_kind,
            "cq_released": len(cq["released"]),
            "current_events": batches,
            "registry": row["decision"],
            "recheck": row["needs_recheck"],
            "cq_gate": cq["decision"],
            "reasons": cq["reasons"],
            "manifest_units": len(strict),
            "version_match": r == row["result_sha256"],
        },
        pages,
        ready,
        units,
        inventory,
    )


def diagnostic(root, archive):
    guard_batch([str(root), str(archive)])
    docs, bindings, evidence = package(archive)
    indexes = root / "indexes"
    allowed = {d["document_sha256"] for d in docs}

    def scoped(name):
        # Inspect only source identities from the common index. Never build
        # a retrieval pool from documents outside the four-source scope.
        selected = []
        with (indexes / name).open("rb") as stream:
            for line in stream:
                if any(s.encode() in line for s in allowed):
                    row = json.loads(line)
                    if row["source_sha256"] in allowed:
                        selected.append(row)
        return selected

    registry = scoped("document_registry.jsonl")
    manifest = scoped("ontology_manifest.jsonl")
    current = {}
    media = []
    binding_alignment = {}
    environment = workbench(root)
    guard_batch([registry, manifest])
    states, pages, sources = [], {}, {}
    for doc in docs:
        s = doc["document_sha256"]
        state, pages[s], ready, units, catalog = inspect_doc(
            root, doc, registry, manifest
        )
        media.append(catalog)
        require(not current.keys() & ready.keys(), "ambiguous current unit")
        current.update(ready)
        old = [b for b in bindings if b["document_sha256"] == s]
        state["historical_bindings"] = len(old)
        state["historical_evidence"] = sum(x["document_sha256"] == s for x in evidence)
        for b in old:
            hits = [u for u in units if b["raw"] in u["source_text"]]
            status = "missing" if not hits else "ambiguous"
            if len(hits) == 1 and hits[0]["source_text"].count(b["raw"]) == 1:
                u = hits[0]
                lo = u["source_text"].index(b["raw"])
                checked_anchors(
                    {"unit": u, "source_text": u["source_text"]},
                    [lo, lo + len(b["raw"])],
                    b["raw"],
                )
                status = u["status"]
            binding_alignment[b["id"]] = status
        state["blockers"] = [
            key
            for key, blocked in {
                "wrong_result": not state["version_match"],
                "needs_recheck": state["recheck"],
                "nonbaseline_format": state["kind"] != "baseline",
                "registry": state["registry"] != "pass",
                "cq": state["cq_gate"] != "pass" or not state["cq_released"],
                "no_current_review": not state["current_events"],
                "no_manifest": not state["manifest_units"],
            }.items()
            if blocked
        ]
        states.append(state)
        sources[s] = doc
    by_id = {x["id"]: x for x in evidence}
    require(len(by_id) == len(evidence), "duplicate evidence")
    checks = {}
    for e in evidence:
        s = e["document_sha256"]
        require(e["result_sha256"] == sources[s]["result_sha256"], "wrong O2 release")
        span_check(e["source_text"], e["span"], e["quote"])
        if pages[s] is None:
            continue
        try:
            block = block_at(pages[s], e["locator"])
        except (KeyError, ValueError):
            continue
        checks[e["id"]] = block

    drafts, misses, used = [], [], set()
    for b in bindings:
        refs = [by_id[k] for k in b["evidence_ids"]]
        (main,) = [x for x in refs if x["unit_id"] == b["unit_id"]]
        require(
            all(
                x["document_sha256"] == b["document_sha256"]
                and x["result_sha256"] == b["source_version"]
                for x in refs
            ),
            "foreign dependency",
        )
        raw = span_check(main["source_text"], b["span"], b["raw"])
        scope = b["scope"]
        require(
            scope["evidence_id"] in b["evidence_ids"]
            and scope["raw"] in by_id[scope["evidence_id"]]["source_text"],
            "scope mismatch",
        )
        require(
            clean(scope["raw"]) in clean(checks[scope["evidence_id"]]["content"]),
            "scope block mismatch",
        )
        generic(b["subject"], b["parameter_or_action"])
        reason = None
        if not all(k in checks for k in b["evidence_ids"]):
            reason = "unverified_block"
        elif clean(raw) not in clean(checks[main["id"]]["content"]):
            reason = "unverified_block_text"
        if reason:
            misses.append({"binding": b["id"], "reason": reason})
            continue
        doc = sources[b["document_sha256"]]
        # No O2 normalizer or role IDs in v0.8. Do not invent any.
        candidate = dict(
            b,
            conditions=[],
            value_role=None,
            qualifiers=[scope["raw"], *b["exception"]],
        )
        if b["condition"]:
            candidate["qualifiers"].append(b["condition"])
        try:
            q = question(
                candidate, dict(doc, section="/".join(main["section_path"])), raw
            )
        except ValueError as exc:
            misses.append({"binding": b["id"], "reason": str(exc)})
            continue
        q["dependencies"].update(
            value_role=None, condition=b["condition"], conditions=None, scope=scope
        )
        drafts.append(
            dict(
                binding=b["id"],
                span=b["span"],
                evidence_ids=b["evidence_ids"],
                status="diagnostic_only",
                **q,
            )
        )
        used.update(b["evidence_ids"])

    # A citation in a paragraph is not the referenced standard. Search by
    # bibliographic identity, keeping metadata hits separate from evidence.
    def title(value):
        return re.sub(r"[\W_]+", "", value).casefold()

    titles = {d["document_sha256"]: {"source_text": title(d["filename"])} for d in docs}
    traces = []
    for b in bindings:
        seed = {b["document_sha256"]: titles[b["document_sha256"]]}
        other = {s: v for s, v in titles.items() if s not in seed}
        for code in sorted(
            set(
                re.findall(
                    r"(?:JTG|JGJ|GB|DB\d+)\s*[/A-Z]*\s*\d+(?:/\d+)?",
                    b["raw"] + " " + str(b["inspection"]),
                )
            )
        ):
            traces.append(
                dict(
                    binding=b["id"],
                    code=code,
                    external_titles=0,
                    query_field="authorized_filename",
                    expanded_titles=len(other),
                    **search([title(code)], seed, other, None),
                )
            )
    tables = {}
    for key, e in by_id.items():
        if e["unit_kind"] == "table":
            spans = [d["span"] for d in drafts if key == d["evidence_ids"][0]]
            tables[key] = coverage(
                e["source_text"],
                [dict(checks[key], notes=e["table_context"]["notes"])],
                spans,
            )
    require(
        registry == scoped("document_registry.jsonl")
        and manifest == scoped("ontology_manifest.jsonl"),
        "changed indexes",
    )
    for state in states:
        (row,) = [r for r in registry if r["source_sha256"] == state["source"]]
        base = root / "docs" / row["doc_id"]
        require(
            read(base / "current.json")["run_id"] == state["current_run"]
            and sha(base / "reviews.jsonl")
            == read(base / "manifest.json")["reviews_sha256"],
            "current source changed",
        )
    gaps = []
    proposals = discover(current, gaps=gaps)
    reverse = reverse_audit(current, proposals)
    for catalog in media:
        for group in catalog["continuations"]:
            if not group["verified"] and not any(
                p["unit_id"] in current for p in group["parts"]
            ):
                gaps.append(
                    {
                        "unit_id": group["parts"][0]["unit_id"],
                        "reason": "unverified_continuation",
                        "group": group,
                    }
                )
    for state in states:
        group = [
            x for x in proposals if x["evidence"]["document_sha256"] == state["source"]
        ]
        state["current_candidates"] = len(group)
        state["candidate_units"] = len({x["evidence"]["unit_id"] for x in group})
        state["ambiguous_questions"] = sum(
            x["status"] == "ambiguous_question" for x in group
        )
    current_tables = {}
    for uid, row in current.items():
        if row["unit"]["role"] == "table":
            spans = []
            for x in proposals:
                ev = x["evidence"]
                if ev["unit_id"] == uid:
                    spans.extend([ev["span"], *[c["span"] for c in ev["context"]]])
            current_tables[uid] = coverage(row["source_text"], row["blocks"], spans)
    return {
        "status": "blocked",
        "dataset": "diagnostic_only",
        "config_set_version": None,
        "o2": "v0.8 draft",
        "workbench": environment,
        "blockers": environment["issues"]
        + ["draft_O2_missing_frozen_configuration"]
        + sorted({b for state in states for b in state["blockers"]}),
        "current_candidates": proposals,
        "current_gaps": gaps,
        "media_inventory": media,
        "ready_coverage": reverse,
        "current_units": current,
        "current_tables": current_tables,
        "historical_alignment": binding_alignment,
        "publication_present": (root / "publication.json").is_file(),
        "sources": states,
        "evidence_count": len(by_id),
        "located_blocks": len(checks),
        "binding_count": len(bindings),
        "historical_drafts": drafts,
        "rejected": misses,
        "audit_uncovered": sorted(by_id.keys() - used),
        "references": traces,
        "table_audit": tables,
        "evidence": by_id,
        "physical_blocks": checks,
        "formal_attempted": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "archive", "out"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    require(
        not args.out.resolve().is_relative_to(args.root.resolve().parent),
        "write outside shared data",
    )
    guard_batch([str(args.out), str(args.archive), str(args.root)])
    require(
        args.out.resolve().parent == Path.cwd().resolve()
        and not Path.cwd().stat().st_mode & 0o077,
        "owner-private diagnostic directory required",
    )
    report = diagnostic(args.root, args.archive)
    with args.out.open("x", encoding="utf8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print({k: len(v) if isinstance(v, (dict, list)) else v for k, v in report.items()})


if __name__ == "__main__":
    main()
