"""Isolated O2 draft export. S2 owns validation and human review import."""

import csv
import io
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from ..support.ir import JsonlRepository
from ..support.ir.config_store import atomic, encode
from ..support.ir.tabular_review import export_review, import_review, snapshot
from . import notices, references
from .archive import PILOT, read_archive
from .bindings import preview
from .boundary import boundary, select, topics
from .candidates import boundary_proposals
from .modality_audit import audit_modalities
from .o1_lite_contract import MODAL, Lite, survey
from .rules_drafter import draft_rules, is_title, route
from .screening import screening, summarize
from .skeleton_drafter import DISTINCTIONS, LAYERS, draft_skeleton
from .usage import case_checks, grade, readings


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
            "需复核",
            "复核提醒",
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
                " / ".join(r["review_notices"]),
                "、".join(targets.get(e.unit_id, [])),
                e.id,
                "原文 " + e.quote[:200],
            ]
        )
    atomic(out / "evidence_index.csv", stream.getvalue().encode("utf-8-sig"))


def prior_differences(previous, repo, coverage):
    """Read independent decisions only. Never reuse them as current approvals."""
    old = JsonlRepository(previous)
    groups = snapshot(repo, "skeleton", coverage)["sheets"]
    digests = {row[0]: row[1] for group in groups.values() for row in group}
    for record in old.iter_reviews():
        digest = digests.get(record.target_id)
        yield {
            "review_id": record.review_id,
            "target_id": record.target_id,
            "prior_digest": record.target_content_digest,
            "current_digest": digest,
            "change": "removed"
            if digest is None
            else "unchanged"
            if digest == record.target_content_digest
            else "changed",
            "prior_decision": record.decision,
            "prior_edits": record.edits,
        }


def run(cache, out, version="v0.8", when=None, previous=None):
    if out.exists():
        raise FileExistsError("use a fresh isolated directory")
    if previous and (
        not (previous / "index.json").is_file()
        or previous.resolve() in out.resolve().parents
    ):
        raise ValueError("expected separate previous trial")
    audit = []
    records, stats = read_archive(cache, audit)
    lite = Lite.model_validate_json(
        survey(records, stats, when or datetime.now(timezone.utc)).model_dump_json()
    )
    if (
        lite.corpus_digest
        != "38e311d5bcc5e9cd8d452d39145cc1e50355814ca53261a7baf2b888c4379f1b"
    ):
        raise ValueError("pinned four-document evidence changed")
    brief = json.loads((Path(__file__).with_name("brief.json")).read_bytes())
    scope = boundary(lite, brief, version)
    selected = list(select(scope, lite, records))
    scopes, bindings = preview(selected, lite)
    proposals = list(boundary_proposals(selected, lite))
    sk, trace = draft_skeleton(scope, lite, selected, bindings, proposals)
    terms = {
        uid: t
        for w in lite.terms_and_keywords.values()
        for t in w.terms
        for uid in (t["unit_id"], t["definition_id"])
    }
    aliases = {
        a["unit_id"]: a for w in lite.terms_and_keywords.values() for a in w.aliases
    }
    by_unit = {e.unit_id: e for e in records}
    rules = draft_rules(sk, lite)
    rows = []
    example_ids = {}
    for b in bindings:
        example_ids.setdefault(b["unit_id"], []).append(b["id"])
    captions = {}
    for e, _, reason in selected:
        if (
            reason != "excluded"
            and e.table_context
            and not e.table_context.is_continued
        ) and (m := re.match(r"表\s*([A-Z]?\d+(?:\.\d+)*)", e.table_context.caption)):
            captions[e.document_sha256, m[1]] = e.id
    for i, ((e, s, reason), topic) in enumerate(zip(selected, topics(records))):
        kind = lite.document_types[e.document_sha256].document_type
        ids = route(rules, kind, e, s) if reason != "excluded" else []
        if topic in ("interface", "context") and reason == "context" and ids:
            ids = [rules.routing_order[-1]]
        term = terms.get(e.unit_id)
        terminology_intro = "terms_definitions" in s.zones and bool(
            re.fullmatch(r"下列术语和定义适用于本文件[。.]?", e.quote)
        )
        items = []
        groups = []
        intro = bool(re.fullmatch(r"[^，。；]+(?:要求|事项|要点)[:：]", e.quote))
        if ids and (intro or e.unit_id in aliases):
            for following in records[i + 1 :]:
                if (
                    following.document_sha256 != e.document_sha256
                    or following.section_path != e.section_path
                    or is_title(following)
                    or not re.match(r"^\s*[-—–－]+\s*\S", following.quote)
                ):
                    break
                if e.quote.startswith("——") and following.quote.startswith("——"):
                    break
                items.append(following.id)
                heading = re.search(
                    r"(?:^|[；。])[-—–－]+\s*([^。；，]+(?:要点|要求|事项))[:：]$",
                    following.quote,
                )
                if heading:
                    groups.append(
                        {
                            "heading": heading[1],
                            "evidence_id": following.id,
                            "children": [],
                        }
                    )
                elif (
                    groups
                    and not groups[-1].get("closed")
                    and re.match(r"^[-－]\s+", following.quote)
                ):
                    groups[-1]["children"].append(following.id)
                elif groups:
                    # End the nested list, while retaining siblings of the outer list.
                    groups[-1]["closed"] = True
        refs = [
            captions[e.document_sha256, n]
            for n in re.findall(r"见表\s*([A-Z]?\d+(?:\.\d+)*)", e.quote)
            if (e.document_sha256, n) in captions
        ]
        rows.append(
            {
                "document_sha256": e.document_sha256,
                "unit_id": e.unit_id,
                "evidence_id": e.id,
                "section_id": s.section_id,
                "section_path": s.section_path,
                "zones": s.zones,
                "selection": reason,
                "source_grade": grade(e),
                "local_readings": readings(e),
                "rules": ids,
                "fact_status": e.fact_status,
                "topic": topic,
                "use": "interface_context_only"
                if topic == "interface"
                else "reference_only"
                if topic == "reference"
                else None,
                "binding_ids": example_ids.get(e.unit_id, []),
                "statement_status": "none"
                if not ids or is_title(e) or intro or terminology_intro
                else "reference_only"
                if (ids == [rules.routing_order[-1]] or topic == "interface")
                and e.fact_status == "normative_source"
                else e.fact_status,
                "scope": scopes.get(e.document_sha256),
                "definition": dict(
                    term,
                    evidence_ids=[
                        by_unit[term[k]].id for k in ("unit_id", "definition_id")
                    ],
                )
                if term
                else None,
                "definition_owner": bool(term and term["unit_id"] == e.unit_id),
                "alias": aliases.get(e.unit_id),
                "table_evidence_ids": refs,
                "list_groups": groups,
                "list_intro": intro,
                "terminology_intro": terminology_intro,
                "list_evidence_ids": items,
                "case_id": e.section_path[0] if topic == "case" else None,
                "needs_review": bool(
                    e.table_context
                    and (e.table_context.no_th_only_td or e.table_context.is_continued)
                ),
            }
        )
    screen = list(screening(records, rows, bindings, trace))
    details, summary = audit_modalities(records, screen, lite, MODAL)
    candidates = [
        r
        for doc in PILOT
        for r in lite.normative_references[doc["document_id"]].candidates
    ]
    reminders = notices.attach(records, rows, screen, bindings, details, candidates)
    # General needs_review includes non-table reminders after attach.
    # A continuation is a distinct primary unit. Auxiliary references never count.
    risk_ids = {
        n["evidence_id"] for n in reminders if n["category"] == notices.TABLE_REVIEW
    }
    flagged = {
        (doc, h.unit_id)
        for doc, headers in lite.table_headers.items()
        for h in headers
        if h.needs_review
    }
    if risk_ids != {e.id for e in records if (e.document_sha256, e.unit_id) in flagged}:
        raise ValueError("table notices disagree with evidence")
    coverage = {}
    review_counts = {rule: {} for rule in rules.routing_order}
    for d in scope.documents.drafting:
        k = d.document_sha256
        group = [r for r in rows if r["document_sha256"] == k]
        for rule in rules.routing_order:
            routed = [r for r in group if rule in r["rules"]]
            ids = {r["evidence_id"] for r in routed}
            review_counts[rule][k[:8]] = {
                "units": len(ids),
                "sections": len({r["section_id"] for r in routed}),
                "table_risks": len(ids & risk_ids),
            }
        coverage[k] = {
            "filename": d.filename,
            "units": len(group),
            "selection": dict(Counter(r["selection"] for r in group)),
            "routed": sum(bool(r["rules"]) for r in group),
            "mixed": sum(len(r["rules"]) == 2 for r in group),
            "rules": {
                rule: counts[k[:8]]["units"] for rule, counts in review_counts.items()
            },
            "tables_to_review": len({r["evidence_id"] for r in group} & risk_ids),
            "sections": len(lite.sections_and_zones[k]),
            "m7": d.m7_status,
            "eligibility": d.release_eligibility,
        }
    screen = list(screening(records, rows, bindings, trace))
    out.mkdir(parents=True, exist_ok=False)
    write_rows(out / "case_checks.jsonl", list(case_checks(records)))
    write_rows(out / "reference_audit.jsonl", candidates)
    atomic(
        out / "reference_summary.json",
        encode(references.summary(candidates, len(records))),
    )
    write_rows(out / "review_notices.jsonl", reminders)
    repo = JsonlRepository(out)
    repo.put_evidences(records)
    repo.commit_reviews((), (scope, sk, rules))
    atomic(out / "o1_lite.trial.json", encode(lite.model_dump(mode="json")))
    atomic(out / "coverage.json", encode(coverage))
    atomic(
        out / "role_priors.json",
        encode(
            {
                "layers": LAYERS,
                "exclusions": DISTINCTIONS,
                "status": "manual_hypotheses",
            }
        ),
    )
    write_rows(out / "boundary_proposals.jsonl", proposals)
    write_rows(out / "bindings.jsonl", bindings)
    write_rows(out / "routes.jsonl", rows)
    write_rows(out / "grounding.jsonl", trace)
    evidence_sheet(out, records, trace, rows)
    review_counts.update(
        review_evidence(out, records, trace, rows, bindings, candidates)
    )
    from .consistency import reconcile

    check = reconcile(out, records, rows, trace, sk, review_counts, bindings, coverage)
    atomic(out / "consistency.json", encode(check))
    review_counts["source_check"] = check["support"]
    write_rows(out / "modality_audit.jsonl", details)
    atomic(out / "modality_summary.json", encode(summary))
    write_rows(out / "screening.jsonl", screen)
    atomic(out / "screening_summary.json", encode(summarize(screen)))
    if previous:
        write_rows(
            out / "prior_reviews.jsonl",
            prior_differences(previous, repo, review_counts),
        )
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
                "opened_archives": audit,
                "read_documents": [a["document_sha256"] for a in audit],
                "corpus_digest": lite.corpus_digest,
                "o1_lite_digest": scope.o1_lite_digest,
                "configs": repo.configs.current(),
                "exports": exports,
                "review_evidence": "review_evidence.csv",
                "case_checks": "case_checks.jsonl",
                "consistency": "consistency.json",
                "review_notices": "review_notices.jsonl",
                "reference_audit": "reference_audit.jsonl",
                "reference_summary": "reference_summary.json",
                "screening": "screening.jsonl",
                "modality_audit": "modality_audit.jsonl",
                "modality_summary": "modality_summary.json",
                "screening_summary": "screening_summary.json",
                "manual_priors": "role_priors.json",
                "preview": {
                    "example_count": len(bindings),
                    "units_with_examples": len(example_ids),
                    "complete_extraction": False,
                },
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
    index = json.loads((root / "index.json").read_bytes())
    if Path(path).resolve() not in {
        (root / value).resolve() for value in index["exports"].values()
    }:
        raise ValueError("unknown review export")
    return import_review(JsonlRepository(root), path)


def review_evidence(out, records, trace, routes, bindings, candidates):
    """Join the four immutable review sheets by target_id, including routing counterexamples."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        [
            "target_id",
            "basis",
            "unit_id",
            "section_path",
            "evidence_ids",
            "binding_id",
            "quote_preview",
            "review",
            "unit_notices",
            "reference_candidates",
            "context",
            "label",
            "anchors",
            "domain",
            "range",
            "subject",
            "action",
            "modality",
            "polarity",
            "condition",
            "location",
            "prerequisite",
            "plan_no",
            "row",
            "stage",
            "lane_condition",
            "method",
            "frequency",
            "locations",
            "plan",
            "range_evidence_id",
            "reference",
            "list_groups",
            "object_role",
            "objects",
            "process_context",
            "time_origin",
            "prevention_target",
            "comparison",
            "value",
            "unit",
            "source_grade",
            "local_readings",
        ]
    )
    evidence = {e.id: e for e in records}
    examples = {b["id"]: b for b in bindings}

    pending = {r["unit_id"]: r["review_notices"] for r in routes}
    by_target = {}
    target_refs = {}
    by_unit = {}
    for candidate in candidates:
        by_unit.setdefault(candidate["source_unit_id"], []).append(candidate)

    def add(target, basis, e, ids, raw="", key="", detail=None):
        for candidate in by_unit.get(e.unit_id, []):
            start, end = candidate["span"]
            loc = e.locator.block_path if e.parser == "mineru" else e.locator.self_ref
            item = f"{e.unit_id} {loc} [{start},{end}) {candidate['raw']} → {candidate['canonical']} {candidate['status']} {candidate['reason']}"
            target_refs.setdefault(target, {})[item] = None
        messages = pending[e.unit_id]
        if messages:
            by_target.setdefault(target, {}).update(dict.fromkeys(messages))
        detail = detail or {}
        plan = detail.get("plan", {})

        def structured(value):
            return (
                json.dumps(value, ensure_ascii=False, sort_keys=True) if value else ""
            )

        def literal(value):
            if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
                return "'" + value
            return value

        b = examples.get(key, {})
        writer.writerow(
            [
                target,
                basis,
                e.unit_id,
                " / ".join(e.section_path),
                ",".join(dict.fromkeys([e.id, *ids])),
                key,
                "原文 " + (raw or b.get("raw") or e.quote)[:500],
                "、".join([*b.get("review", []), *messages]),
                structured(messages),
                structured(by_unit.get(e.unit_id)),
                "依据 "
                + (
                    b.get("context_raw")
                    or b.get("time_origin")
                    or b.get("prevention_target")
                    or b.get("subject_full")
                    or b.get("subject")
                    or ""
                ),
                detail.get("label"),
                "、".join(detail.get("anchors", [])),
                "、".join(detail.get("domain_anchors", [])),
                "、".join(detail.get("range_anchors", [])),
                b.get("subject"),
                b.get("parameter_or_action"),
                b.get("modality"),
                b.get("polarity"),
                b.get("condition"),
                b.get("location"),
                structured(b.get("prerequisite")),
                detail.get("plan_no"),
                plan.get("row", b.get("row")),
                plan.get("stage"),
                plan.get("condition"),
                plan.get("method"),
                plan.get("frequency"),
                "、".join(plan.get("locations", [])),
                structured(plan),
                detail.get("range_evidence_id"),
                structured(plan.get("reference")),
                structured(detail.get("list_groups")),
                b.get("subject_role"),
                structured(b.get("objects")),
                b.get("process_context"),
                b.get("time_origin"),
                b.get("prevention_target"),
                literal(b.get("comparator")),
                literal(b.get("value")),
                b.get("unit"),
                grade(e),
                structured(readings(e)),
            ]
        )

    for t in trace:
        e = evidence[t["evidence_id"]]
        add(
            t["target"],
            t["basis"],
            e,
            t.get("evidence_ids", []),
            t.get("raw") or " / ".join(t.get("anchors", [])),
            t.get("binding_id", ""),
            detail=t,
        )
    for row in routes:
        e = evidence[row["evidence_id"]]
        add(e.document_sha256, row["selection"], e, [])
        for rule in row["rules"]:
            ids = (
                row["table_evidence_ids"]
                + row["list_evidence_ids"]
                + (row.get("definition") or {}).get("evidence_ids", [])
            )
            for key in row["binding_ids"] or [""]:
                b = examples.get(key, {})
                for number, plan in enumerate(b.get("inspection") or [{}], 1):
                    add(
                        rule,
                        row["statement_status"],
                        e,
                        ids + b.get("evidence_ids", []),
                        key=key,
                        detail={
                            "plan": plan,
                            "plan_no": number if plan else None,
                            "list_groups": row["list_groups"],
                        },
                    )
    atomic(out / "review_evidence.csv", stream.getvalue().encode("utf-8-sig"))
    return {
        "review_notices": {k: list(v) for k, v in by_target.items()},
        "reference_candidates": {k: list(v) for k, v in target_refs.items()},
    }
