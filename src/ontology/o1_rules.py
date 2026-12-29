"""Portable, deterministic O1 policy replay. No live store access."""

import hashlib
import json
import re
from collections import defaultdict

from src.step1_ingest.processing.quality_gate import decide, eligible_waiver_units

from .o3 import require

POLICY = "o1.pdf.3"


def signature(value):
    return hashlib.sha256(
        (
            json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        ).encode()
    ).hexdigest()


def key(u):
    return tuple(
        (s["physical_page"], tuple(s["evidence"]["bbox"])) for s in u["sources"]
    )


def caption_only(unit):
    text = unit["source_text"].strip()
    return bool(text) and all(
        re.fullmatch(r"图\s*\d+\s+.+", part.strip()) for part in text.splitlines()
    )


def block(raw, path):
    i, j = map(int, re.fullmatch(r"/pages/(\d+)/blocks/(\d+)", path).groups())
    return raw["pages"][i]["blocks"][j]


def anchors(unit, raw, middle):
    result = []
    for s in unit["sources"]:
        e = s["evidence"]
        i, j = e["page_idx"], e["block_idx"]
        b = block(raw, s["block"])
        require(
            s["block"] == f"/pages/{i}/blocks/{j}"
            and i + 1 == s["physical_page"]
            and b["bbox"] == e["bbox"],
            "raw anchor mismatch",
        )
        (m,) = [m for m in middle["pages"][i]["blocks"] if m["bbox"] == e["bbox"]]
        require(m["index"] == e["index"], "ambiguous middle anchor")
        result.append(
            {
                "path": s["block"],
                "bbox": e["bbox"],
                "page": i + 1,
                "index": e["index"],
                "raw": signature(b),
                "middle": signature(m),
            }
        )
    return result


def relations(artifact, raw, middle):
    units = artifact["units"]

    def target(u):
        return {
            "unit": u["id"],
            "order": u["order"],
            "role": u["role"],
            "text": u["source_text"],
            "locations": anchors(u, raw, middle),
        }

    refs = [u for u in units if u["role"] == "normative_reference"]
    standards = {}

    def compact(t):
        return re.sub(r"\s+", "", t)

    for u in refs:
        m = re.match(r"((?:JTG|JGJ)[A-Z/]*\d+(?:/\d+)?)", compact(u["source_text"]))
        if m:
            standards[m[1]] = u
    figures = {}
    for u in units:
        if u["role"] == "image":
            m = re.match(r"图\s*(\d+)", u["source_text"])
            if m:
                require(m[1] not in figures, "duplicate figure")
                figures[m[1]] = u
    result = {}
    for u in units:
        if u["status"] != "ready" or u in refs or caption_only(u):
            continue
        text = u["source_text"]
        ns = re.findall(r"见图\s*(\d+)", text)
        codes = sorted(
            set(re.findall(r"(?:JTG|JGJ)[A-Z/]*\d+(?:/\d+)?", compact(text)))
        )
        appendix = sorted(set(re.findall(r"附录\s*([A-Z])", text)))
        items = []
        kind = None
        if ns:
            kind = "figure"
            items = [figures[n] for n in ns]
        if re.match(r"7\.2\.3\b", text) and any(caption_only(v) for v in units):
            kind = "figure_relation"
            items = units[u["order"] + 1 : u["order"] + 4]
            require(
                len(items) == 3
                and [x["role"] for x in items[:2]] == ["image", "image"]
                and all(
                    re.search(r"图\s*" + n, items[2]["source_text"]) for n in ("4", "5")
                )
                and all(
                    re.search(r"(?<!\d)" + str(k) + r"[-－]", items[1]["source_text"])
                    for k in range(1, 12)
                ),
                "missing figure legend",
            )
        if codes or appendix:
            require(codes and refs and not kind, "unresolved standard")
            kind = "external"
            items = [refs[0], *[standards[c] for c in codes]]
        if kind:
            result[u["id"]] = {
                "kind": kind,
                "source": target(u),
                "targets": [target(v) for v in items],
                "standards": codes,
                "appendices": appendix,
            }
    return result


def needs_decision(units):
    return {
        u["id"]
        for u in units
        if u["role"] == "table" and re.search(r"表\s*10(?!\d)", u["source_text"])
    }


def check_dependency(dep, receipt, registry):
    require(
        isinstance(receipt, dict)
        and receipt.get("digest") == signature(dep)
        and receipt.get("targets") == [t["unit"] for t in dep["targets"]],
        "missing or stale dependency evidence",
    )
    options = {
        "figure": {"bound"},
        "figure_relation": {"bound", "independent"},
        "external": {"edition_verified"},
    }
    require(receipt.get("finding") in options[dep["kind"]], "unresolved dependency")
    if dep["kind"] == "figure_relation":
        images = {t["unit"] for t in dep["targets"] if t["role"] == "image"}
        require(
            set(receipt.get("figures", {})) == {"4", "5"}
            and set(receipt["figures"].values()) == images
            and receipt.get("legend_for") in ("4", "5", "both")
            and receipt.get("basis", "").strip(),
            "figure attribution and legend evidence required",
        )
    if dep["kind"] == "external":
        require(
            set(receipt["references"]) == set(dep["standards"]), "missing reference"
        )
        for code, record in receipt["references"].items():
            require(
                record
                and registry.get(code) == record
                and all(
                    isinstance(record.get(k), str) and record[k].strip()
                    for k in ("edition", "effective_on", "approval", "locator")
                )
                and re.fullmatch("[a-f0-9]{64}", record["evidence_sha256"])
                and all(
                    record["appendices"].get(k, "").strip() for k in dep["appendices"]
                ),
                "untrusted edition or appendix",
            )


def mapping(data, history, old, raw, middle):
    if not old:
        require(not history, "missing prior run")
        return {}
    prior = {}
    artifact = old["artifact"]
    scope = old["report"]["gate"]["purposes"]["cq"]["scope"]
    eligible = set(eligible_waiver_units(artifact["units"], scope))
    by_key = defaultdict(list)
    for u in data["units"]["units"]:
        by_key[key(u)].append(u)

    def context(u, a, doc):
        # Compare all document scope, definitions, references, headings, neighboring
        # and same-chapter material. Retain full blocks, including table annotations.
        scope = u["section_path"][:1]
        related = [
            x
            for x in a["units"]
            if x["role"] in ("heading", "normative_reference", "term")
            or x["section_path"][:1] == scope
            or abs(x["order"] - u["order"]) <= 1
            or x.get("number") in ("1", "2", "3", "4")
            or re.search(
                r"除外|例外|适用范围|不适用|仅限|另有规定|前提|条件", x["source_text"]
            )
        ]
        return signature(
            [
                [
                    x["role"],
                    x["source_text"],
                    x["section_path"],
                    [block(doc, s["block"]) for s in x["sources"]],
                ]
                for x in related
            ]
        )

    for u in artifact["units"]:
        if u["id"] not in eligible:
            continue
        (v,) = by_key[key(u)]
        require(v["id"] not in prior, "split or merge")
        old_locs = anchors(u, old["raw"], old["middle"])
        current = anchors(v, raw, middle)
        old_context = context(u, artifact, old["raw"])
        new_context = context(v, data["units"], raw)
        prior[v["id"]] = {
            "old_context": old_context,
            "new_context": new_context,
            "old_unit": u["id"],
            "old_run": old["meta"]["run_id"],
            "old_result": old["meta"]["result_sha256"],
            "events": [e["seq"] for e in history],
            "old_text": signature(u["source_text"]),
            "anchors": signature(key(u)),
            "comparison": "unique ordered physical anchors",
            "old_locations": old_locs,
            "locations": current,
            "same_context": old_locs == current
            and u["source_text"] == v["source_text"]
            and u["role"] == v["role"]
            and u["section_path"] == v["section_path"]
            and old_context == new_context
            and sum(w["source_text"] == u["source_text"] for w in artifact["units"])
            == 1
            and sum(
                w["source_text"] == u["source_text"] for w in data["units"]["units"]
            )
            == 1,
        }
    return prior


def candidate(ctx, uid, events):
    """Only explicit ordinary confirmation on the latest old cut, never a waiver or inherited approval."""
    p = ctx["prior"].get(uid)
    if (
        not ctx["approved"]
        or ctx.get("returns")
        or not p
        or not p["same_context"]
        or uid in ctx.get("dependencies", {})
        or uid in ctx.get("mandatory", [])
    ):
        return None
    old = ctx["proof"]["parent"]
    old_cq = old["report"]["gate"]["purposes"]["cq"]
    if ctx["data"]["report"]["gate"]["purposes"]["cq"]["decision"] != "pass":
        return None
    if old_cq["decision"] != "pass" or p["old_unit"] not in old_cq["released"]:
        return None
    history = [e for e in ctx["proof"]["history"] if e["run_id"] == p["old_run"]]
    if not history or any(e["action"] != "review" for e in history):
        return None
    if json.loads(history[-1]["event"])["command"]["review"] != "approved":
        return None
    latest = [e for e in events if e["unit"] == p["old_unit"]]
    if not latest:
        return None
    event = latest[-1]
    oc = event["cut"]
    if (
        event["action"] != "confirm"
        or event["prior"]
        or event.get("evidence")
        or oc["result"] != p["old_result"]
        or oc["run"] != p["old_run"]
        or oc["version"] != history[-1]["version"]
        or oc["gate"] != signature(old["report"])
        or oc["history"]
        != hashlib.sha256(
            b"".join(
                (
                    json.dumps(
                        h, sort_keys=True, ensure_ascii=False, separators=(",", ":")
                    )
                    + "\n"
                ).encode()
                for h in history
            )
        ).hexdigest()
        or any(
            oc[k] != ctx["cut"][k]
            for k in ("source", "code", "title", "edition", "policy", "doc_id")
        )
    ):
        return None
    identities = [e for e in events if e["cut"] == oc and e["unit"] == "document"]
    if not identities or identities[-1]["action"] != "identity":
        return None
    if (
        signature(old["meta"]) != oc["run_digest"]
        or signature(ctx["proof"]["heads"].get(oc["source"] + ":" + oc["result"]))
        != oc["head"]
    ):
        return None
    if any(
        e["unit"] == uid
        or (
            e["seq"] > event["seq"]
            and e["unit"] == "document"
            and e["action"] in ("reject", "revoke")
        )
        for e in events
    ):
        return None
    return {
        "event": event["seq"],
        "digest": signature(event),
        "policy": POLICY,
        "from": oc,
        "to": ctx["cut"],
        "mapping": p,
    }


def plan(ctx, events):
    effective = {
        e["unit"]: e
        for e in events
        if e["cut"] == ctx["cut"] and e["action"] != "sample"
    }
    pending = {}
    sampled = defaultdict(list)
    for u in ctx["data"]["units"]["units"]:
        uid = u["id"]
        if (
            uid not in ctx["prior"]
            or caption_only(u)
            or uid not in ctx["data"]["report"]["gate"]["purposes"]["cq"]["released"]
        ):
            continue
        e = effective.get(uid, {})
        if e.get("action") == "inherit":
            sampled[u["role"]].append(uid)
        elif not e:
            evidence = candidate(ctx, uid, events)
            if evidence:
                pending[uid] = evidence
    return pending, {
        role: min(ids, key=lambda x: signature([ctx["cut"], x]))
        for role, ids in sampled.items()
    }


def token(ctx, events):
    return signature([ctx["cut"], len(events), events[-1] if events else None])


def project(ctx, events):
    data = ctx["data"]
    report = data["report"]
    cq = report["gate"]["purposes"]["cq"]
    units = data["units"]["units"]
    require(
        decide(units, report["gate"]["groups"]) == report["gate"]["purposes"],
        "gate mismatch",
    )
    effective = {}
    anchored = set()
    pending, samples = plan(ctx, events)
    passed = set()
    failed = set()
    roles = {u["id"]: u["role"] for u in units}
    for index, e in enumerate(events):
        if e["cut"] != ctx["cut"]:
            continue
        uid = e["unit"]
        check_event(ctx, events[:index], e)
        if e["action"] == "sample":
            if e["evidence"] == "fail":
                failed.add(roles[uid])
            else:
                passed.add(uid)
            continue
        if e["action"] in ("reanchor", "inherit"):
            require(
                uid in ctx["prior"] and e["prior"] == ctx["prior"][uid],
                "reanchor mismatch",
            )
            anchored.add(uid)
        elif e["action"] in ("reject", "revoke"):
            anchored.discard(uid)
        effective[uid] = e
    reasons = []
    returns = {}
    for ref, item in ctx.get("returns", {}).items():
        digest = resolution(ctx, events)
        receipt = {"mapping": signature(item), "decisions": digest}
        last = effective.get(ref, {})
        closed = (
            not item["block"]
            and digest
            and last.get("action") == "resolve"
            and last.get("evidence") == receipt
        )
        returns[ref] = {"plan": item, "receipt": receipt, "closed": bool(closed)}
        if not closed:
            reasons.append("unresolved_" + ref)
    # Recheck the source of each surviving inheritance against later cuts too.
    # A revoke on the old unit must never leave a usable inherited decision.
    for uid, inherited in effective.items():
        if inherited["action"] != "inherit":
            continue
        old_uid = ctx["prior"][uid]["old_unit"]
        if any(
            e["seq"] > inherited["seq"]
            and (
                e["unit"] == old_uid
                or (
                    e["unit"] in ("document", uid)
                    and e["action"] in ("reject", "revoke")
                )
            )
            for e in events
        ):
            reasons.append("inheritance_superseded")
            break
    if any(
        effective.get(uid, {}).get("action") not in ("confirm", "reject")
        for uid in ctx.get("mandatory", set())
    ):
        reasons.append("missing_separate_table_decision")
    if report["status"] not in ("PASS", "WARNING") or cq["decision"] != "pass":
        reasons.append("document_gate")
    if failed and any(
        roles[uid] in failed for uid, e in effective.items() if e["action"] == "inherit"
    ):
        reasons.append("stratum_recheck_required")
    if any(sample not in passed for sample in samples.values()):
        reasons.append("sampling_incomplete")
    if not ctx["approved"]:
        reasons.append("document_review")
    if any(
        effective.get(uid, {}).get("action") not in ("confirm", "reject", "inherit")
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
        if uid in ctx.get("dependencies", {}) and event.get("action") != "confirm":
            why.append("unresolved_dependency")
        if event.get("action") == "inherit":
            if roles[uid] in failed:
                why.append("stratum_suspended")
            if samples[roles[uid]] not in passed:
                why.append("sample_required")
        elif event.get("action") != "confirm":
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
                    "dependencies": ctx.get("dependencies", {}).get(uid),
                    "receipt": event["evidence"],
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
        "returns": returns,
        "token": token(ctx, events),
        "inheritance": pending,
        "samples": samples,
        "suspended": sorted(failed),
    }


def check_event(ctx, events, event):
    uid = event["unit"]
    action = event["action"]
    current = [e for e in events if e["cut"] == ctx["cut"]]
    prior = ctx["prior"].get(uid)
    latest = next(
        (e for e in reversed(current) if e["unit"] == uid and e["action"] != "sample"),
        {},
    )
    require(
        event["prior"] == prior and event["supersedes"] == latest.get("seq"),
        "wrong supersession",
    )
    require(
        action
        in (
            "identity",
            "confirm",
            "reject",
            "revoke",
            "reanchor",
            "inherit",
            "sample",
            "resolve",
        ),
        "bad decision",
    )
    if action not in ("reject", "revoke"):
        require(
            ctx["approved"]
            and ctx["data"]["report"]["gate"]["purposes"]["cq"]["decision"] == "pass",
            "review current passing revision first",
        )
    if action == "revoke":
        require(latest and latest["action"] != "revoke", "no effective decision")
    if uid.startswith("return:"):
        item = ctx["returns"][uid]
        if action == "revoke":
            return
        digest = resolution(ctx, events)
        actors = {
            json.loads(e["event"])["command"]["actor"] for e in ctx["proof"]["history"]
        }
        actors.update(
            e["actor"] for e in current if not e["unit"].startswith("return:")
        )
        require(
            action == "resolve"
            and not item["block"]
            and digest
            and event["actor"] in ctx["proof"]["resolvers"]
            and event["actor"] not in actors
            and event["evidence"] == {"mapping": signature(item), "decisions": digest},
            "incomplete or unauthorized return resolution",
        )
        return
    require(action != "resolve", "resolution requires a return")
    if uid == "document":
        require(action in ("identity", "reject", "revoke"), "document only")
        return
    (u,) = [u for u in ctx["data"]["units"]["units"] if u["id"] == uid]
    require(action != "identity", "identity target")
    if action == "reanchor":
        require(prior, "missing prior")
    if action in ("confirm", "inherit"):
        require(
            not caption_only(u)
            and u["status"] == "ready"
            and not u["review_reasons"]
            and uid in ctx["data"]["report"]["gate"]["purposes"]["cq"]["released"],
            "not released or unbound caption",
        )
        dep = ctx.get("dependencies", {}).get(uid)
        if dep:
            check_dependency(dep, event.get("evidence"), ctx["proof"]["registry"])
        elif action == "confirm":
            require(event["evidence"] is None, "unrelated evidence")
        if action == "confirm" and prior:
            require(latest.get("action") == "reanchor", "reanchor first")
        if action == "inherit":
            require(
                event["evidence"] and event["evidence"] == candidate(ctx, uid, events),
                "not inheritable",
            )
            require(
                not any(e["action"] == "sample" for e in current),
                "sampling already started",
            )
    if action == "sample":
        pending, samples = plan(ctx, events)
        require(
            not pending
            and samples.get(u["role"]) == uid
            and latest.get("action") == "inherit"
            and latest["actor"] != event["actor"]
            and event["evidence"] in ("pass", "fail"),
            "invalid sample",
        )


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
    require(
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
    require(
        blocks == sorted(set(blocks))
        and [u["order"] for u in units] == list(range(len(units))),
        "reading order",
    )


def is_return(e):
    return (
        e["action"] == "review"
        and json.loads(e["event"])["command"]["review"] == "changes_requested"
    )


def repair_map(old, data, raw, middle, audit):
    """Index the full old scope, including units split/merged across a repair."""
    by_anchor = defaultdict(list)
    for u in data["units"]["units"]:
        for k in key(u):
            by_anchor[k].append(u)
    result = []
    for u in old["artifact"]["units"]:
        targets = {}
        gaps = []
        edits = []
        for k in key(u):
            matches = by_anchor[k]
            # The verified cover OCR correction changes both the heading and its box.
            # Require the exact recorded edit and physical block, never fuzzy matching.
            if (
                not matches
                and k[0] == 1
                and u["role"] == "heading"
                and len(key(u)) == 1
            ):
                for edit in audit["edits"]:
                    if len(edit) != 6 or edit[0] != 1 or edit[2] != u["source_text"]:
                        continue
                    path = f"/pages/0/blocks/{edit[1]}"
                    candidates = by_anchor[(1, tuple(edit[5]))]
                    if (
                        len(candidates) == 1
                        and candidates[0]["role"] == "heading"
                        and candidates[0]["source_text"] == edit[3]
                        and u["sources"][0]["block"]
                        == path
                        == candidates[0]["sources"][0]["block"]
                    ):
                        matches = candidates
                        edits.append(edit)
            if len(matches) != 1 or len(edits) > 1:
                gaps.append([k[0], list(k[1])])
            else:
                targets[matches[0]["id"]] = matches[0]
        result.append(
            {
                "old": u["id"],
                "order": u["order"],
                "old_text": signature(u["source_text"]),
                "old_locations": anchors(u, old["raw"], old["middle"]),
                "gaps": gaps,
                "cover_edits": edits,
                "targets": [
                    {
                        "unit": v["id"],
                        "order": v["order"],
                        "text": signature(v["source_text"]),
                        "locations": anchors(v, raw, middle),
                    }
                    for v in targets.values()
                ],
            }
        )
    return result


def later_review(meta, previous, history):
    if (
        previous["run_id"] == meta["run_id"]
        or previous["result_sha256"] == meta["result_sha256"]
    ):
        return "same_run", None
    later = [
        r
        for r in history
        if r["run_id"] == meta["run_id"] and r["seq"] > previous["seq"]
    ]
    if (
        len(later) >= 2
        and all(r["action"] == "review" for r in later[-2:])
        and [json.loads(r["event"])["command"]["review"] for r in later[-2:]]
        == ["in_review", "approved"]
    ):
        return None, [r["seq"] for r in later[-2:]]
    return "new_review_required", None


def return_plan(proof, data, raw, middle):
    """Only a distinct verified repair with a later whole-document review can resolve a return."""
    meta = proof["meta"]
    history = proof["history"]
    plans = {}
    for e in history:
        if not is_return(e):
            continue
        rid = e["run_id"]
        item = {
            "event": e,
            "target_run": meta["run_id"],
            "target_result": meta["result_sha256"],
            "block": "same_run",
        }
        plans["return:" + str(e["seq"])] = item
        block, review = later_review(meta, e, history)
        if block == "same_run":
            continue
        old = (
            proof["parent"]
            if rid == meta.get("parent_run_id")
            else proof["returned_runs"][rid]
        )
        require(
            meta["kind"] == "repair"
            and old["meta"]["run_id"] == rid
            and old["meta"]["source_sha256"] == meta["source_sha256"]
            and old["meta"]["result_sha256"] == e["result_sha256"],
            "unbound return",
        )
        audit = proof["repair_audit"]
        require(
            audit["source"] == meta["source_sha256"]
            and audit["derived"] == meta["result_sha256"],
            "repair audit binding",
        )
        mapping_rows = repair_map(old, data, raw, middle, audit)
        item.update(
            mapping=mapping_rows,
            old_run_digest=signature(old["meta"]),
            block="incomplete_map",
        )
        if not mapping_rows or any(r["gaps"] or not r["targets"] for r in mapping_rows):
            continue
        item.update(block=block, review=review)
    return plans


def resolution(ctx, events):
    current = [
        e
        for e in events
        if e["cut"] == ctx["cut"] and not e["unit"].startswith("return:")
    ]
    latest = {e["unit"]: e for e in current}
    if not ctx["approved"] or latest.get("document", {}).get("action") != "identity":
        return None
    required = (
        set(ctx["data"]["report"]["gate"]["purposes"]["cq"]["released"])
        | set(ctx["prior"])
        | ctx["mandatory"]
    )
    if any(
        latest.get(uid, {}).get("action") not in ("confirm", "reject")
        for uid in required
    ):
        return None
    return signature([ctx["cut"], current])
