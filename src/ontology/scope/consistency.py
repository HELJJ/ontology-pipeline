"""Reconcile immutable source rows, four review sheets and trial-only claims."""

import csv
import json
import re
from collections import Counter, defaultdict

from .usage import grade, readings


def conflicts(bindings):
    groups = defaultdict(list)
    for b in bindings:
        action = b["parameter_or_action"]
        if b["unit"] == "d" and re.search("养护|养生", action):
            groups["养护时长"].append((b, b["value"]))
        if m := re.fullmatch("(?:加装|配置|安装)(.+)", action):
            groups[b["subject"] + " / " + m[1]].append((b, b["modality"]))
    return {
        k: [
            {
                key: b.get(key)
                for key in (
                    "id",
                    "unit_id",
                    "raw",
                    "condition",
                    "prevention_target",
                    "section_path",
                    "modality",
                    "value",
                    "unit",
                )
            }
            for b, _ in pairs
        ]
        for k, pairs in groups.items()
        if len({v for _, v in pairs if v}) > 1
    }


def reconcile(root, records, routes, trace, sk, counts, bindings, coverage):
    by_id = {e.id: e for e in records}
    expected = Counter()
    support = defaultdict(set)
    risk = set()
    sections = defaultdict(set)
    for e, r in zip(records, routes, strict=True):
        if (
            e.id != r["evidence_id"]
            or e.unit_id != r["unit_id"]
            or e.section_path != tuple(r["section_path"])
            or grade(e) != r["source_grade"]
            or readings(e) != r["local_readings"]
        ):
            raise ValueError("source or scope mismatch")
        if grade(e) in {"risk_cq_only", "terms_process_only"} and (
            r["binding_ids"] or any(not k.startswith("R4_") for k in r["rules"])
        ):
            raise ValueError("restricted evidence escalated")
        if "<table" in e.quote and ("<th" not in e.quote or "（续）" in e.quote):
            risk.add(e.unit_id)
        for target in [e.document_sha256, *r["rules"]]:
            support[target].add(e.unit_id)
        sections[e.document_sha256].add(e.section_path)
        expected[e.document_sha256, e.unit_id] += 1
        for rule in r["rules"]:
            expected[rule, e.unit_id] += max(
                1,
                sum(
                    max(1, len(b["inspection"]))
                    for b in bindings
                    if b["unit_id"] == e.unit_id
                ),
            )
    for t in trace:
        e = by_id[t["evidence_id"]]
        if t["source_grade"] != grade(e) or t["unit_id"] != e.unit_id:
            raise ValueError("grounding source mismatch")
        for field, endpoint in [
            ("domain_anchors", "domain_evidence_id"),
            ("range_anchors", "range_evidence_id"),
        ]:
            endpoint_source = by_id[t.get(endpoint, e.id)]
            if any(word not in endpoint_source.quote for word in t.get(field, [])):
                raise ValueError("ungrounded relation endpoint")
        support[t["target"]].add(e.unit_id)
        expected[t["target"], e.unit_id] += 1
    sources = {e.unit_id: e for e in records}
    observed = Counter()
    with (root / "review_evidence.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        for row in csv.DictReader(stream):
            e = sources[row["unit_id"]]
            ids = row["evidence_ids"].split(",")
            if (
                ids[0] != e.id
                or any(by_id[i].document_sha256 != e.document_sha256 for i in ids)
                or row["source_grade"] != grade(e)
                or json.loads(row["local_readings"] or "[]") != readings(e)
            ):
                raise ValueError("review evidence mismatch")
            observed[row["target_id"], e.unit_id] += 1
    targets = (
        set(coverage)
        | {c.id for c in (*sk.top_classes, *sk.backbone_relations)}
        | {k for k in counts if k.startswith("R")}
    )
    if observed != expected or set(support) != targets:
        raise ValueError("missing or duplicate evidence links")
    for doc, stats in coverage.items():
        u = support[doc]
        group = [r for r in routes if r["document_sha256"] == doc]
        if (
            stats["routed"] != sum(bool(r["rules"]) for r in group)
            or stats["mixed"] != sum(len(r["rules"]) > 1 for r in group)
            or stats["selection"] != Counter(r["selection"] for r in group)
        ):
            raise ValueError("route statistics mismatch")
        if (len(u), len(sections[doc]), len(u & risk)) != (
            stats["units"],
            stats["sections"],
            stats["tables_to_review"],
        ):
            raise ValueError("document statistics mismatch")
        for rule, n in stats["rules"].items():
            selected = u & support[rule]
            if n != len(selected) or counts[rule][doc[:8]] != {
                "units": len(selected),
                "sections": len({sources[s].section_path for s in selected}),
                "table_risks": len(selected & risk),
            }:
                raise ValueError("rule statistics mismatch")
    grades = {
        k: dict(Counter(grade(sources[u]) for u in sorted(units)))
        for k, units in support.items()
    }
    blocked = {
        c.id: c.label
        for c in (*sk.top_classes, *sk.backbone_relations)
        if not grades[c.id].get("core")
    }
    return {
        "primary_units": len(records),
        "links": observed.total(),
        "support": grades,
        "blocked_without_core": blocked,
        "conflicts_pending": conflicts(bindings),
    }
