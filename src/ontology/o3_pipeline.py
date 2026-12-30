"""O3.4-6. Candidates only, no review or publication authority."""

import re
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp
from typing import Literal

import httpx
from pydantic import model_validator

from .o1_lite import write
from .o2 import resolve_id
from .o2_values import normalize
from .o3 import clean, digest, guard_batch, require
from .o3_discovery import coverage
from .o3_model import CQ, MODEL, PIN, VERSION, Strict, extract, features, ready
from .o3_repair import HISTORY, repair
from .o3_search import Search, clusters
from .o3_verify import anchor, check, condition_status, dependencies, plain


class Manifest(Strict):
    schema_version: Literal["o3/1"]
    state: Literal["draft", "isolated"]
    config_set_version: str | None
    candidate_id: str
    snapshot_id: str
    o2_digest: str
    model: str
    prompt_version: str
    generated: int
    program_passed: int
    human_approved: Literal[0]
    published: Literal[0]
    blocked: int
    failed_batches: int
    files: dict[str, str]
    reserve_state: Literal["not_provided", "provided"]
    reserve_count: int
    reserve_sha256: str
    history_sha256: str | None


class Candidate(CQ):
    cq_id: str
    config_set_version: str | None
    doc_role: Literal["standard", "case", "procedure"]
    split: Literal["modeling", "isolated"]
    provenance: dict
    verbatim_quotes: list[dict]
    dependency_checks: list[dict]
    elem_bindings: list[dict]
    normalized_quantity: dict | None
    condition_key_preview: list | None
    conflict_flag: bool = False
    condition_state: Literal["declared", "unknown", "unverified_empty", "explicit_none"]
    review_status: Literal[
        "pending_review", "blocked", "rejected_hallucination", "fuzzy_needs_review"
    ]
    issues: list[str]

    @model_validator(mode="after")
    def invariant(self):
        require(
            self.review_status == disposition(self.issues, self.verbatim_quotes),
            "invalid disposition",
        )
        require(
            self.condition_state == condition_status(self, self.verbatim_quotes),
            "condition state mismatch",
        )
        if self.condition_state in {"unverified_empty", "unknown"}:
            require(
                self.condition_key_preview is None and self.issues,
                "unconfirmed conditions",
            )
        return self


def disposition(issues, quotes):
    for a in quotes:
        if a["match"] in {"hallucination", "fuzzy"}:
            require(
                0 <= a["similarity"] <= 1
                and (a["similarity"] >= 0.92) == (a["match"] == "fuzzy"),
                "invalid similarity disposition",
            )
        else:
            require(
                a["match"] in {"exact", "normalized"} and "span" in a,
                "invalid quote status",
            )
    kinds = {a["match"] for a in quotes}
    if "hallucination" in kinds or "hallucination" in issues:
        return "rejected_hallucination"
    if "fuzzy" in kinds or "fuzzy" in issues:
        return "fuzzy_needs_review"
    return "blocked" if issues else "pending_review"


def bind(q, uid, c, quotes=()):
    d = c["dictionaries"].get(c["unit_scopes"][uid], {})
    bindings = []
    issues = []

    def lookup(kind, token, parent=None):
        choices = {
            resolve_id(c, row["elem_id"])
            for label, row in d.get(kind, {}).items()
            if token
            and clean(label) == clean(token)
            and (kind != "value" or (parent and row["parent_dimension_id"] == parent))
        }
        value = next(iter(choices)) if len(choices) == 1 else None
        bindings.append(
            {
                "kind": kind,
                "token": token,
                "elem_id": value,
                "candidates": sorted(choices),
            }
        )
        if not value:
            issues.append("ambiguous" if choices else "unbound_" + kind)
        return value

    obj = lookup("object", q.object)
    keyed = q.cq_type in ("rule", "limit")
    metric = lookup("metric", q.metric) if keyed or q.metric else None
    role = lookup("role", q.role) if keyed or q.role else None
    state = condition_status(q, quotes)
    if state in ("unknown", "unverified_empty"):
        issues.append(
            "unknown_conditions" if state == "unknown" else "unverified_empty"
        )
    pairs = []
    for dim, v in (q.conditions or {}).items():
        parent = lookup("dimension", dim)
        pairs.append((parent, lookup("value", v, parent)))
    limits = [
        (k, lookup("qualifier", t))
        for k, values in [("scope", q.qualifiers), ("exception", q.exceptions)]
        for t in values
    ]
    key = (
        [obj, metric, role, sorted(pairs), sorted(limits)]
        if keyed and not issues
        else None
    )
    return bindings, key, issues


def _has_unit(text, token):
    """Match a whole, case-sensitive unit within one answer or anchored quote."""
    # Preserve spaces inside the token. NFKC maps ㎜ to mm and superscripts to digits.
    text = unicodedata.normalize("NFKC", text)
    symbol = re.escape(unicodedata.normalize("NFKC", token))
    # Permit adjacent numbers on the left and Chinese prose on either side.
    # Exclude prefixes, powers, products and quotients, even with spaced operators.
    edge = r"[A-Za-z_μΩ°%/⁄∕·⋅×*^]"
    for match in re.finditer(symbol, text):
        before = text[: match.start()].rstrip()
        after = text[match.end() :].lstrip()
        if re.search(edge + r"$", before) or re.match(edge + r"|\d|[−+-]\s*\d", after):
            continue
        return True
    return False


def quantity(q, uid, c, quotes):
    """Only apply reviewed comparison and unit rules in the active scope."""
    scope = c["unit_scopes"][uid]
    answer = clean(q.expected_answer)
    anchored = [a["quote"] for a in quotes if "span" in a]
    support = clean(" ".join(anchored))

    def local(part):
        return [
            x
            for x in c["approved"][part]
            if digest(x["scope"]) == scope and clean(x["token"]) in answer
        ]

    rules = local("value_normalization")
    units = [
        x
        for x in c["approved"]["unit_rules"]
        if digest(x["scope"]) == scope and _has_unit(q.expected_answer, x["token"])
    ]
    require(len(rules) == len(units) == 1, "unknown_quantity_rule")
    rule, unit = rules[0], units[0]
    marker = clean(rule["token"])
    require(
        marker in support and any(_has_unit(t, unit["token"]) for t in anchored),
        "unsupported unit or operator",
    )
    if rule["operator"] == "asymmetric":
        values = marker.split(",")
    else:
        pattern = r"[+-]?\d+(?:\.\d+)?"
        values = re.findall(pattern, answer)
    require(all(v in support for v in values), "unsupported quantity")
    return normalize(rule, unit, unit["dimension"], values)


def collisions(items):
    groups = defaultdict(list)
    for row in items:
        if row["condition_key_preview"] is not None:
            groups[digest(row["condition_key_preview"])].append(row)
    queue = []
    for key, group in groups.items():
        if len(group) < 2:
            continue
        for row in group:
            for other in group:
                if row is other:
                    continue
                if row["provenance"]["document"] == other["provenance"]["document"]:
                    reason = "same_document_collision"
                elif (
                    row.get("normalized_quantity") or clean(row["expected_answer"]),
                    row["modality"],
                ) != (
                    other.get("normalized_quantity") or clean(other["expected_answer"]),
                    other["modality"],
                ):
                    reason = "cross_document_conflict"
                    row["conflict_flag"] = True
                else:
                    reason = "parallel_evidence"
                if reason not in row["issues"]:
                    row["issues"].append(reason)
                row["review_status"] = (
                    disposition(row["issues"], row["verbatim_quotes"])
                    if "verbatim_quotes" in row
                    else "blocked"
                )
        queue.append(
            {
                "reason": "condition_collision",
                "key": key,
                "members": [q["cq_id"] for q in group],
            }
        )
    return queue


def verify(job, model, c, units, version):
    index, (uid, n, q) = job
    r = units[uid]
    issues = []
    quotes = []

    def copy(payload):
        prior = getattr(model, "prior_copies", {}).get(digest(payload))
        if prior is not None:
            return prior
        return model.request(payload, True)

    for t in q.quotes:
        try:
            a = anchor(r, t, copy)
            quotes.append(a)
            if "span" not in a:
                issues.append(a["match"])
        except ValueError as exc:
            if str(exc) not in {
                "ambiguous quote",
                "copy_failed",
                "recopy_list_intro",
                "physical mismatch",
                "ambiguous DOCX paragraph",
                "gap between source spans",
                "unmapped span",
                "empty quote",
            }:
                raise
            issues.append(str(exc))
    deps = dependencies(q, r, units)
    if any(d["status"] != "ready" for d in deps):
        issues.append("upstream_blocked")
    try:
        check(q, r, quotes)
    except ValueError as exc:
        issues.append(str(exc))
    if "case escalation" in issues:
        deps.append(
            {
                "ref": "核对规范原文",
                "status": "upstream_blocked",
                "targets": [],
                "links": [],
            }
        )
        issues.append("upstream_blocked")
    bindings, key, missing = bind(q, uid, c, quotes)
    issues += missing
    value = None
    if q.cq_type == "limit":
        try:
            value = quantity(q, uid, c, quotes)
        except ValueError as exc:
            issues.append(str(exc))
    prov = {
        "unit_id": uid,
        "document": r["document_sha256"],
        "parse_version": r["result_sha256"],
        "heading": r["heading"],
        "stage": n,
    }
    return Candidate(
        **q.model_dump(),
        cq_id=digest([model.o2, prov, q.model_dump(), index]),
        config_set_version=version,
        doc_role=r["role"],
        split="modeling" if version else "isolated",
        provenance=prov,
        verbatim_quotes=quotes,
        dependency_checks=deps,
        elem_bindings=bindings,
        normalized_quantity=value,
        condition_key_preview=key,
        issues=sorted(set(issues)),
        condition_state=condition_status(q, quotes),
        review_status=disposition(issues, quotes),
    ).model_dump()


def union(spans):
    merged = []
    for lo, hi in sorted(spans):
        if merged and lo <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return merged


def audit(units, items, media):
    spans = defaultdict(list)
    for row in items:
        for a in row["verbatim_quotes"]:
            if "span" in a:
                spans[row["provenance"]["unit_id"]].append(a["span"])
    seen = set()
    report = {}
    total = hit = 0
    for uid, r in units.items():
        t = r["source_text"]
        f = features(r)
        ranges = union(spans.get(uid, []))
        sources = r["unit"]["sources"]
        covered = [
            s["block"]
            for s in sources
            if any(a < s["span"][1] and s["span"][0] < b for a, b in ranges)
        ]
        total += len(sources)
        hit += len(covered)
        table = coverage(t, r["blocks"], ranges) if f["table"] else None
        partial = any(
            not any(a <= s["span"][0] and b >= s["span"][1] for a, b in ranges)
            for s in sources
        ) or (
            table
            and (table["review_notes"] or any(not c["cited"] for c in table["cells"]))
        )
        if not ready(r) or None in r["locations"].values():
            status = "upstream_blocked"
        elif not partial:
            status = "covered"
        elif re.fullmatch(r"[\d.、\s]+|目录", t):
            status = "layout"
        elif clean(t) in seen:
            status = "duplicate"
        elif re.search("前言|参考文献", r["heading"]):
            status = "out_of_scope"
        elif f["table"] or f["number"] or f["strong"]:
            status = "suspected_miss"
        else:
            status = "business_review"
        seen.add(clean(t))
        report[uid] = {
            "features": f,
            "status": status,
            "hit": bool(ranges),
            "covered_blocks": covered,
            "table": table,
        }
    blocks = [b for d in media for b in d["media"] if b["unit_id"] in units]
    return {
        "units": report,
        "unit_hits": [len(spans), len(units)],
        "span_hits": [hit, total],
        "media_hits": [
            sum(b["block"] in report[b["unit_id"]]["covered_blocks"] for b in blocks),
            len(blocks),
        ],
        "media": media,
        "classification": Counter(v["status"] for v in report.values()),
    }


def gaps_for(items, units, folder):
    gaps = []
    for row in items:
        for dep in row["dependency_checks"]:
            if dep["status"] != "ready":
                gaps.append(
                    {
                        "cq_id": row["cq_id"],
                        "status": "upstream_blocked",
                        "query": dep["ref"] + " " + row["question"],
                    }
                )
        if re.search("信息不足|未说明|未明确|缺少|无法确定", row["expected_answer"]):
            gaps.append(
                {
                    "cq_id": row["cq_id"],
                    "status": "insufficient",
                    "query": row["question"],
                }
            )
            row["issues"].append("insufficient")
            row["review_status"] = (
                disposition(row["issues"], row["verbatim_quotes"])
                if "verbatim_quotes" in row
                else "blocked"
            )
    for k, r in units.items():
        if not ready(r) or None in r["locations"].values():
            gaps.append(
                {
                    "unit_id": k,
                    "status": "upstream_blocked",
                    "query": r["heading"] + " " + r["source_text"][:100],
                }
            )
    if gaps:
        try:
            search = Search(folder)
        except (httpx.HTTPError, OSError):
            search = None
        results = {}
        for gap in gaps:
            text = gap["query"]
            if text not in results:
                try:
                    results[text] = (
                        search.query(text)
                        if search
                        else {"status": "search_incomplete"}
                    )
                except (httpx.HTTPError, OSError):
                    results[text] = {"status": "search_incomplete"}
                    search = None
            gap["hop2"] = results[text]
            if gap["status"] == "insufficient":
                gap["status"] = results[text]["status"]
    return gaps


def segregate(rows, held):
    guard_batch(rows)
    require(all(row["split"] in ("modeling", "isolated") for row in rows), "bad split")
    require(all(q["split"] == "blind_test" for q in held), "invalid holdout")
    for field in ("question", "cq_id"):
        require(
            not {digest(plain(q[field])) for q in rows}
            & {digest(plain(q[field])) for q in held},
            "evaluation overlap",
        )

    def evidence_hashes(group):
        return {
            digest(plain(a["quote"]))
            for row in group
            for a in [
                *row.get("verbatim_quotes", []),
                *({"quote": t} for t in row.get("quotes", [])),
            ]
            if plain(a["quote"])
        }

    require(
        not evidence_hashes(rows) & evidence_hashes(held), "evaluation evidence overlap"
    )
    require(
        all(
            plain(q["question"])
            and q["cq_id"]
            and q.get("verbatim_quotes")
            and evidence_hashes([q])
            for q in held
        ),
        "incomplete evaluation row",
    )


def save(out, private, held, manifest, files):
    require(
        not out.exists()
        and not private.exists()
        and out.resolve() == out.absolute()
        and private.resolve() == private.absolute()
        and out != private
        and out not in private.parents
        and private not in out.parents,
        "overlapping output",
    )
    private.mkdir(mode=0o700)
    write(private / "cq_blind_test.jsonl", held, lines=True)
    manifest.update(
        reserve_count=len(held),
        reserve_state="provided" if held else "not_provided",
        reserve_sha256=sha256(
            (private / "cq_blind_test.jsonl").read_bytes()
        ).hexdigest(),
    )
    private.chmod(0o500)
    tmp = Path(mkdtemp(dir=out.parent))
    for name, data in files.items():
        write(tmp / name, data, lines=name.endswith(".jsonl"))
    manifest["files"] = {
        p.name: sha256(p.read_bytes()).hexdigest() for p in tmp.iterdir()
    }
    if "schema_version" in manifest:
        Manifest.model_validate(manifest)
    write(tmp / "o3_manifest.json", manifest)
    tmp.chmod(0o500)
    tmp.rename(out)


def run(model, c, units, media, version, out, private, held, history=None):
    require(not history or not version, "historical input cannot enter modeling")
    proposals, errors = (
        repair(model, units, c, history) if history else extract(model, units, c)
    )
    return _validate_run(
        model, c, units, media, version, out, private, held, history, proposals, errors
    )


def _validate_run(
    model, c, units, media, version, out, private, held, history, proposals, errors
):
    require(not history or not version, "historical input cannot enter modeling")
    require(model.o2 == digest(c), "wrong validation dictionary")
    with ThreadPoolExecutor(4) as pool:
        items = list(
            pool.map(
                lambda job: verify(job, model, c, units, version), enumerate(proposals)
            )
        )
    segregate(items, held)
    for error in errors:
        if "proposal" in error:
            segregate(
                [
                    dict(
                        error["proposal"],
                        split="isolated",
                        cq_id=digest(error["proposal"]),
                    )
                ],
                held,
            )
    active = [q for q in items if q["review_status"] != "rejected_hallucination"]
    queue = collisions(active)
    try:
        queue.extend(clusters(active, model.cache))
    except (httpx.HTTPError, OSError):
        queue.append({"reason": "embedding_unavailable"})
        for row in items:
            row["issues"].append("embedding_unavailable")
            row["review_status"] = (
                disposition(row["issues"], row["verbatim_quotes"])
                if "verbatim_quotes" in row
                else "blocked"
            )
    gaps = gaps_for(active, units, model.cache)
    stats = audit(units, items, media)
    for uid, row in stats["units"].items():
        if row["status"] in ("business_review", "suspected_miss"):
            queue.append({"unit_id": uid, "reason": row["status"]})
    passed = [q for q in items if not q["issues"]]
    queue.extend(
        {"reason": q["review_status"], "candidate": q} for q in active if q["issues"]
    )
    rejected = [q for q in items if q["review_status"] == "rejected_hallucination"]
    program = audit(units, passed, media)
    for name, data in [("generated_coverage", stats), ("program_coverage", program)]:
        stats[name] = {
            k: data[k]
            for k in ("unit_hits", "span_hits", "media_hits", "classification")
        }
    stats["dispositions"] = Counter(row["review_status"] for row in items)
    stats["history_recopy_hits"] = sum(
        digest({"text": units[uid]["source_text"], "error": quote})
        in getattr(model, "prior_copies", {})
        for uid, n, q in proposals
        for quote in q.quotes
    )
    stats["history_candidates"] = getattr(model, "prior_count", 0)
    stats["search_status"] = Counter(g["hop2"]["status"] for g in gaps)
    stats["program_unit_hits"] = len({q["provenance"]["unit_id"] for q in passed})
    stats["recopy_calls"] = (
        sum(e["stage"] == "copy" for e in model.calls) + stats["history_recopy_hits"]
    )
    stats["cache_hit_rate"] = sum(e["hit"] for e in model.calls) / max(
        len(model.calls), 1
    )
    responses = [r for e in model.calls for r in e["responses"]]
    stats.update(
        calls=sorted(model.calls, key=lambda e: e["key"]),
        usage={
            k: sum(r[k] or 0 for r in responses) for k in ("input", "cached", "output")
        },
        cache_hits=sum(e["hit"] for e in model.calls),
        passes=Counter(q["provenance"]["stage"] for q in items),
        matches=Counter(a["match"] for q in items for a in q["verbatim_quotes"]),
        types=Counter(q["cq_type"] for q in items),
        reasons=Counter(x for q in items for x in q["issues"]),
        documents=Counter(q["provenance"]["document"] for q in items),
    )
    usage = stats["usage"]
    peak = (
        usage["cached"] * 0.30
        + (usage["input"] - usage["cached"]) * 9
        + usage["output"] * 27
    ) / 1e6
    stats["cost_cny_range"] = [peak / 2, peak]
    manifest = {
        "schema_version": "o3/1",
        "history_sha256": HISTORY if history else None,
        "state": "draft" if version else "isolated",
        "config_set_version": version,
        "candidate_id": c["candidate_id"],
        "snapshot_id": PIN,
        "o2_digest": model.o2,
        "model": MODEL,
        "prompt_version": VERSION,
        "generated": len(items) + sum("proposal" in e for e in errors),
        "program_passed": len(passed),
        "human_approved": 0,
        "published": 0,
        "blocked": len(items) - len(passed) + sum("proposal" in e for e in errors),
        "failed_batches": sum("proposal" not in e for e in errors),
    }
    files = {
        "cq_modeling.jsonl": passed if version else [],
        "cq_adjudication_queue.jsonl": queue,
        "cq_gaps.jsonl": gaps,
        "o3_coverage_audit.json": stats,
        "failures.jsonl": errors,
        "cq_rejected.jsonl": rejected,
    }
    if not version:
        files["isolated_candidates.jsonl"] = items
    guard_batch(files)
    save(out, private, held, manifest, files)
    return manifest
