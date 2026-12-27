"""Isolated O2 draft export. S2 owns validation and human review import."""

import csv
import io
import json
from collections import Counter
from datetime import datetime, timezone

from ..support.ir import JsonlRepository
from ..support.ir.config_store import atomic, encode
from ..support.ir.tabular_review import export_review, import_review
from .archive import read_archive
from .boundary import boundary, select
from .o1_lite_contract import Lite, survey
from .rules_drafter import draft_rules, route
from .skeleton_drafter import draft_skeleton


def write_rows(path, rows):
    atomic(
        path,
        b"".join((json.dumps(r, ensure_ascii=False) + "\n").encode() for r in rows),
    )


def evidence_sheet(out, records, trace, rows):
    """One filterable row per unit. The full source remains in S2."""
    by_unit = {e.unit_id: e for e in records}
    targets = {}
    for item in trace:
        targets.setdefault(item["unit_id"], []).append(item["label"])
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        [
            "单元",
            "章节",
            "位置",
            "选入",
            "功能区",
            "路由",
            "事实口径",
            "表格复核",
            "类或关系线索",
            "证据",
            "原文节选",
        ]
    )
    for r in rows:
        e = by_unit[r["unit_id"]]
        loc = e.locator.block_path if e.parser == "mineru" else e.locator.self_ref
        writer.writerow(
            [
                e.unit_id,
                " / ".join(e.section_path),
                loc,
                r["selection"],
                ",".join(r["zones"]),
                ",".join(r["rules"]),
                e.fact_status,
                r["needs_review"],
                "、".join(targets.get(e.unit_id, [])),
                e.id,
                "原文 " + e.quote[:200],
            ]
        )
    atomic(out / "evidence_index.csv", stream.getvalue().encode("utf-8-sig"))


def run(cache, out, version="v0.1", when=None):
    if out.exists():
        raise FileExistsError("use a fresh isolated directory")
    records, stats = read_archive(cache)
    lite = Lite.model_validate_json(
        survey(records, stats, when or datetime.now(timezone.utc)).model_dump_json()
    )
    brief = json.loads((cache / "project_brief.json").read_bytes())
    scope = boundary(lite, brief, version)
    selected = list(select(scope, lite, records))
    sk, trace = draft_skeleton(scope, lite, selected)
    rules = draft_rules(sk, lite)
    rows = []
    for e, s, reason in selected:
        kind = lite.document_types[e.document_sha256].document_type
        ids = route(rules, kind, e, s) if reason != "excluded" else []
        rows.append(
            {
                "document_sha256": e.document_sha256,
                "unit_id": e.unit_id,
                "evidence_id": e.id,
                "section_id": s.section_id,
                "section_path": s.section_path,
                "zones": s.zones,
                "selection": reason,
                "rules": ids,
                "fact_status": e.fact_status,
                "needs_review": bool(
                    e.table_context
                    and (e.table_context.no_th_only_td or e.table_context.is_continued)
                ),
            }
        )
    coverage = {}
    for d in scope.documents.drafting:
        k = d.document_sha256
        group = [r for r in rows if r["document_sha256"] == k]
        counts = Counter(i for r in group for i in r["rules"])
        coverage[k] = {
            "filename": d.filename,
            "units": len(group),
            "selection": dict(Counter(r["selection"] for r in group)),
            "routed": sum(bool(r["rules"]) for r in group),
            "mixed": sum(len(r["rules"]) == 2 for r in group),
            "rules": {i: counts[i] for i in rules.routing_order},
            "tables_to_review": sum(r["needs_review"] for r in group),
            "sections": len(lite.sections_and_zones[k]),
            "m7": d.m7_status,
            "eligibility": d.release_eligibility,
        }
    review_counts = {
        i: {
            k[:8]: {
                "units": c["rules"][i],
                "sections": len(
                    {
                        r["section_id"]
                        for r in rows
                        if r["document_sha256"] == k and i in r["rules"]
                    }
                ),
                "table_risks": c["tables_to_review"] if i == "R3_table" else 0,
            }
            for k, c in coverage.items()
        }
        for i in rules.routing_order
    }
    out.mkdir(parents=True, exist_ok=False)
    repo = JsonlRepository(out)
    repo.put_evidences(records)
    repo.commit_reviews((), (scope, sk, rules))
    atomic(out / "o1_lite.trial.json", encode(lite.model_dump(mode="json")))
    atomic(out / "coverage.json", encode(coverage))
    write_rows(out / "routes.jsonl", rows)
    write_rows(out / "grounding.jsonl", trace)
    evidence_sheet(out, records, trace, rows)
    exports = {
        fmt: export_review(repo, fmt=fmt, coverage=review_counts)
        .relative_to(out)
        .as_posix()
        for fmt in ("xlsx", "csv")
    }
    atomic(
        out / "index.json",
        encode(
            {
                "status": lite.status,
                "generated_at": lite.generated_at.isoformat(),
                "read_documents": list(coverage),
                "corpus_digest": lite.corpus_digest,
                "o1_lite_digest": scope.o1_lite_digest,
                "configs": repo.configs.current(),
                "exports": exports,
                "release_blockers": [
                    "unfrozen_input",
                    "expert_review_pending",
                    "trial_only_sources",
                    "no_holdout",
                ],
            }
        ),
    )
    return coverage


def apply_human_review(root, path):
    return import_review(JsonlRepository(root), path)
