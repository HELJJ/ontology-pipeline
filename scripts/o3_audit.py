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
    clean,
    guard_batch,
    question,
    require,
    search,
    span_check,
    table_audit,
)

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
            history = dict(run=run, status=meta["status"])
    return dict(
        filename=doc["filename"],
        source=s,
        current=row["result_sha256"],
        o2_result=r,
        currency=doc["currency"],
        o2_m7=doc["m7_status"],
        current_run=rid,
        history=history,
        m6_units=len(units),
        registry=row["decision"],
        recheck=row["needs_recheck"],
        cq_gate=cq["decision"],
        reasons=cq["reasons"],
        manifest_units=len(strict),
        version_match=r == row["result_sha256"],
    ), pages


def diagnostic(root, archive):
    docs, bindings, evidence = package(archive)
    indexes = root / "indexes"
    registry = lines(indexes / "document_registry.jsonl")
    manifest = lines(indexes / "ontology_manifest.jsonl")
    guard_batch([registry, manifest])
    states, pages, sources = [], {}, {}
    for doc in docs:
        s = doc["document_sha256"]
        state, pages[s] = inspect_doc(root, doc, registry, manifest)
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
        reason = None
        if not all(k in checks for k in b["evidence_ids"]):
            reason = "unverified_block"
        elif clean(raw) not in clean(checks[main["id"]]["content"]):
            reason = "unverified_block_text"
        if reason:
            misses.append(dict(binding=b["id"], reason=reason))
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
            misses.append(dict(binding=b["id"], reason=str(exc)))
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

    seed = {d["document_sha256"]: dict(source_text=title(d["filename"])) for d in docs}
    other = {
        r["source_sha256"]: dict(source_text=title(r["doc_id"]))
        for r in registry
        if r["source_sha256"] not in seed
    }
    traces = []
    for b in bindings:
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
                    expanded_titles=len(other),
                    **search([title(code)], seed, other, None),
                )
            )
    tables = {}
    for key, e in by_id.items():
        if e["unit_kind"] == "table":
            spans = [d["span"] for d in drafts if key == d["evidence_ids"][0]]
            tables[key] = dict(
                cells=table_audit(e["source_text"], spans), review_notes=True
            )
    require(
        registry == lines(indexes / "document_registry.jsonl")
        and manifest == lines(indexes / "ontology_manifest.jsonl"),
        "changed indexes",
    )
    require(
        all(
            s["version_match"] is False
            and s["manifest_units"] == 0
            and s["cq_gate"] == "review"
            for s in states
        ),
        "four-source baseline changed; reassess admission",
    )
    return dict(
        status="blocked",
        config_set_version=None,
        o2="v0.8 draft",
        blockers=[
            "no_frozen_dictionary_or_config_set",
            "no_O1_approved_release",
            "current_results_differ",
            "no_strict_seed_units",
        ],
        publication_present=(root / "publication.json").is_file(),
        sources=states,
        evidence_count=len(by_id),
        located_blocks=len(checks),
        binding_count=len(bindings),
        drafts=drafts,
        rejected=misses,
        audit_uncovered=sorted(by_id.keys() - used),
        references=traces,
        table_audit=tables,
        evidence=by_id,
        physical_blocks=checks,
        modeling_cqs=[],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "archive", "out"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    require(
        not args.out.resolve().is_relative_to(args.root.resolve().parent),
        "write outside shared data",
    )
    report = diagnostic(args.root, args.archive)
    with args.out.open("x", encoding="utf8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print({k: len(v) if isinstance(v, (dict, list)) else v for k, v in report.items()})


if __name__ == "__main__":
    main()
