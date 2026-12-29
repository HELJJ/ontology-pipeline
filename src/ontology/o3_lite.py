"""Bootstrap O3 from pinned offline evidence. No storage imports or publication."""

import os
import re
import stat
from datetime import datetime, timezone
from hashlib import sha256

from .o1_lite import load, read
from .o2 import freeze, scopes, time, verify
from .o2_bridge import binding_key, validate_config
from .o3 import (
    _generate,
    checked_anchors,
    clean,
    digest,
    guard_batch,
    question,
    require,
    search,
)
from .o3_boundary import validate_dependencies, validate_o4, verified_note
from .o3_discovery import discover, rows
from .o3_evidence import heading_text
from .o3_inventory import scope_reason


def immutable(path):
    guard_batch(str(path))
    st = path.lstat()
    require(
        path.absolute() == path.resolve()
        and stat.S_ISREG(st.st_mode)
        and st.st_nlink == 1
        and not st.st_mode & 0o222,
        "unsafe or mutable input",
    )
    if os.name == "posix":
        parent = path.parent.stat()
        require(
            st.st_uid == os.geteuid() == parent.st_uid
            and not st.st_mode & 0o077
            and not parent.st_mode & 0o077,
            "private input required",
        )


def evidence(folder, pin):
    for name in ("snapshot.json", "exclusions.jsonl"):
        immutable(folder / name)
    data = load(folder)
    require(
        data["snapshot_id"] == pin and data["schema"] == "o1-lite/1",
        "unpinned snapshot",
    )
    units = {}
    for uid, r in data["units"].items():
        doc = r["scope"]["document_sha256"]
        meta = data["documents"][doc]
        u = r["unit"]
        require(
            meta["currency"] == meta["authority"] == "unknown"
            and u["role"] != "normative_reference"
            and u["sources"]
            and len(u["sources"]) == len(r["blocks"]),
            "invalid pilot unit",
        )
        for s, block in zip(u["sources"], r["blocks"], strict=True):
            e = s["evidence"]
            lo, hi = s["span"]
            require(
                e["document_sha256"] == doc
                and e["result_sha256"] == meta["result_sha256"]
                and 0 <= lo <= hi <= len(u["source_text"])
                and s["physical_page"] == e["page_idx"] + 1
                and s["block"] == f"/pages/{e['page_idx']}/blocks/{e['block_idx']}"
                and e["bbox"] == block["bbox"],
                "foreign source block",
            )
        # Lite evidence does not contain every adjacent physical page. Never
        # infer continuity or a figure's meaning from the selected blocks.
        tables = [b for b in r["blocks"] if b["type"] == "table"]
        uncertain = len(tables) > 1 or any(t.get("continues_prev") for t in tables)
        boundaries = [
            b["block"]
            for a, b in zip(u["sources"], u["sources"][1:])
            if a["physical_page"] != b["physical_page"]
        ]
        units[uid] = {
            **r,
            **meta,
            "document_sha256": doc,
            "filename": meta["name"],
            "source_text": u["source_text"],
            "section": u["number"] or r["heading"],
            "cross_page_gaps": boundaries,
            "figure_links": [],
            "continuations": [
                {"verified": False, "reason": "physical_context_required"}
            ]
            if uncertain
            else [],
        }
    for doc, meta in data["documents"].items():
        require(
            sum(row["document_sha256"] == doc for row in units.values())
            == meta["ready"],
            "source count mismatch",
        )
    guard_batch(units)
    return data, units


def replay(data, review, candidate_file, registry_pin):
    for path in (review / "registry.json", review / "review.json", candidate_file):
        immutable(path)
    registry = read(review / "registry.json")
    require(digest(registry) == registry_pin, "registration mismatch")
    candidate = read(candidate_file)
    verify(candidate)
    check, _ = freeze(data, read(review / "review.json"), registry, candidate["cutoff"])
    require(
        check == candidate
        and candidate["sources"] == data["documents"]
        and candidate["unit_scopes"] == scopes(data),
        "candidate replay mismatch",
    )
    return candidate


def check_plan(plan, units):
    guard_batch(plan)
    require(plan["status"] == "pending" and plan["id"].strip(), "proposal required")
    source = units[plan["unit_id"]]
    require(
        source["scope"]["role"] == "standard"
        and not scope_reason(source)
        and source["result_sha256"] == plan["source_version"]
        and source["document_sha256"] == plan["document_sha256"],
        "foreign proposal",
    )
    checked_anchors(source, plan["span"], plan["raw"])
    if source["unit"]["role"] == "table" and "quantity" in plan:
        validate_inspection(plan, source)
    require(
        not source["cross_page_gaps"]
        and set(plan["exception"]) <= set(plan["qualifiers"])
        and (not plan.get("condition") or plan["conditions"]),
        "missing applicability or continuity",
    )
    for dep in plan["dependencies"]:
        row = units[dep["unit_id"]]
        require(
            row["scope"]["role"] == "standard"
            and heading_text(row)
            and not row["cross_page_gaps"],
            "unverified context",
        )
        if "annotation" in dep:
            verified_note(row, dep)
        else:
            checked_anchors(row, dep["span"], dep["quote"])
        require(
            dep["terms"]
            and all(
                t.strip() and clean(t) in clean(dep["quote"]) for t in dep["terms"]
            ),
            "invalid search terms",
        )
    validate_dependencies(plan, source, units, plan["dependencies"])


def validate_inspection(plan, source):
    """Admit only the supported five-column numeric inspection layout."""
    text = source["source_text"]
    matrix = dict(rows(text))
    header = [x["text"] for x in matrix[0]]
    require(
        header == ["序号", "检查项目", "规定值或允许偏差", "检查频率", "检查方法"]
        and plan["value_role"] == header[2],
        "unsupported inspection layout",
    )
    require(
        re.fullmatch(r"<tr\b[^>]*>(?:(?!</tr>).)*</tr>", plan["raw"], re.DOTALL),
        "inspection row expected",
    )
    lo, hi = plan["span"]
    matched = [
        r
        for r in matrix.values()
        if len(r) == 5 and lo <= r[0]["span"][0] < r[-1]["span"][1] <= hi
    ]
    require(len(matched) == 1, "ambiguous inspection row")
    _, metric, value, freq, method = [x["text"] for x in matched[0]]
    q = plan["quantity"]
    require(
        metric == plan["parameter_or_action"] + "（" + q["unit"] + "）"
        and value == plan["value"]
        and plan["inspection"] == [freq, method]
        and (
            (
                q["operator"] == "±"
                and q["values"] == [value.removeprefix("±")]
                and value.startswith("±")
            )
            or (q["operator"] == value and q["values"] == value.split("，"))
        ),
        "inspection cell drift",
    )
    for cell in matched[0][3:]:
        require(
            any(
                d["kind"] == "inspection"
                and d["unit_id"] == plan["unit_id"]
                and d["span"] == cell["span"]
                for d in plan["dependencies"]
            ),
            "inspection citation drift",
        )


def identity(row):
    return digest({k: v for k, v in row.items() if k not in ("status", "review")})


def preflight(data, units, candidate, plans):
    """Evidence and unresolved dependencies only. This emits no questions."""
    guard_batch(plans)
    require(len({p["id"] for p in plans}) == len(plans), "duplicate plan")
    missing = {}
    found = {identity(r) for part in candidate["approved"].values() for r in part}
    for plan in plans:
        check_plan(plan, units)
        wanted = plan["requires"]
        absent = sorted(set(wanted) - found)
        if not absent:
            try:
                binding_key({"o2_candidate": candidate}, plan, units[plan["unit_id"]])
            except (ValueError, KeyError) as exc:
                absent.append(str(exc))
        if absent:
            missing[plan["id"]] = absent
    # Only standards can supply normative questions. Explicit expansion into
    # procedure or case evidence is not authorized by this admission.
    docs = sorted(
        {
            doc
            for p in plans
            for doc in (
                p["document_sha256"],
                *[x["document_sha256"] for x in p["dependencies"]],
            )
        }
        or {
            r["scope"]["document_sha256"]
            for r in candidate["approved"]["terms"]
            if r["scope"]["role"] == "standard"
        }
    )
    target = {
        "dataset": "modeling",
        "purpose": "o3-draft",
        "snapshot_id": data["snapshot_id"],
        "candidate_id": candidate["candidate_id"],
        "registry_digest": digest(candidate["registry"]),
        "documents": docs,
        "plans_digest": digest(plans),
        "review_scope": [
            "O1_cq_admission",
            "O2_registration",
            "applicability_and_exceptions",
            "table_notes_and_boundaries",
        ],
    }
    issues = []
    if not candidate["dictionaries"]:
        issues.append("no_approved_o2_terms")
    if not eligible(units, candidate, docs)[0] or (
        plans and len(missing) == len(plans)
    ):
        issues.append("no_supported_scope")
    return {"target": target, "issues": issues, "missing": missing}


def approval(path, pin, target, earliest):
    """The approval digest must be supplied independently by the human reviewer."""
    immutable(path)
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == pin, "approval digest mismatch")
    record = read(path)
    guard_batch(record)
    require(
        path.read_bytes() == raw
        and record["target"] == target
        and record["status"] == "approved"
        and record["reviewer"].strip()
        and earliest <= time(record["at"]) <= datetime.now(timezone.utc),
        "unapproved registration",
    )
    return record


def eligible(units, candidate, docs):
    allowed = {
        uid: r
        for uid, r in units.items()
        if r["document_sha256"] in docs and r["scope"]["role"] == "standard"
    }
    seeds = {
        uid: r
        for uid, r in allowed.items()
        if candidate["unit_scopes"][uid] in candidate["dictionaries"]
        and not scope_reason(r)
        and not r["continuations"]
        and not r["cross_page_gaps"]
    }
    return seeds, {k: v for k, v in allowed.items() if k not in seeds}


def start(data, units, candidate, plans, registration, pin, *, transcript=None):
    report = preflight(data, units, candidate, plans)
    require(not report["issues"], ",".join(report["issues"]))
    delegated = any(
        "transcription" in r["review"]
        for rows in candidate["approved"].values()
        for r in rows
    )
    if transcript is not None:
        from .o2_transcript import validate

        require(
            delegated and not registration and not pin and not report["missing"],
            "invalid delegated scope",
        )
        validate(transcript, candidate, plans)
        pin = digest(transcript)
        registered_at = transcript["recorded_at"]
        report["target"]["review_scope"] = [
            "two_measurements",
            "chapter_scope",
            "inspection_timing",
        ]
        report["target"]["plan_ids"] = [p["id"] for p in plans]
    else:
        require(not delegated, "transcription evidence required")
        admission = approval(
            registration, pin, report["target"], time(candidate["cutoff"])
        )
        registered_at = admission["at"]
    seeds, expanded = eligible(units, candidate, report["target"]["documents"])
    if delegated:
        permitted = {p["unit_id"] for p in plans} | {p["scope_from"] for p in plans}
        seeds = {uid: r for uid, r in seeds.items() if uid in permitted}
        expanded = {uid: r for uid, r in expanded.items() if uid in permitted}
    require(seeds, "no eligible O3 sources")
    gaps = []
    drafts = []
    for plan in plans:
        if plan["id"] in report["missing"]:
            continue
        source = seeds[plan["unit_id"]]
        for dep in plan["dependencies"]:
            trace = search(
                dep["terms"],
                seeds,
                expanded,
                None,
                target=dep["unit_id"],
            )
            require(dep["unit_id"] in trace["candidates"], "unregistered dependency")
        key = binding_key({"o2_candidate": candidate}, plan, source)
        proposal = {
            "binding": plan,
            "condition_key": key,
            **question(plan, source, plan["raw"]),
        }
        if delegated:
            # The earlier pending plan used an empty list for additional conditions.
            # No negative assertion about exceptions was made in the conversation.
            proposal["binding"] = {
                **plan,
                "condition_state": "unknown",
                "exception_state": "unknown",
                "review_note": "对话确认仅覆盖本行允许偏差、区间端点、第1章范围及检测时机。请另审题目、其他工况、例外、表注和检查程序。",
            }
            key[3] = None
            proposal["status"] = "pending"
            proposal["unresolved"] = [
                "additional_conditions",
                "exceptions",
                "table_notes",
                "inspection_procedure",
                "cq_review",
            ]
            proposal["anchors"] = checked_anchors(source, plan["span"], plan["raw"])
            proposal["expected_answer"]["deviation_mm"] = plan["quantity"]["normalized"]
            (caption,) = [
                d["quote"]
                for d in plan["dependencies"]
                if d["kind"] == "context" and d["value"] == plan["subject"]
            ]
            table = re.match(r"表\s*(\d+)", caption)
            require(table, "missing table caption")
            proposal["question"] = (
                f"根据《{source['filename'].split('_', 1)[-1]}》第{source['section']}节表{table[1]}，"
                f"在第1章适用范围内，{transcript['source']['timing']}检测{plan['subject']}时，"
                f"{plan['parameter_or_action']}的允许偏差是多少毫米？上下限是否包含在内？"
            )
        drafts.append(proposal)
    result = {
        "schema": "o3-lite-draft/1",
        "registration": pin,
        "registered_at": registered_at,
        "target": report["target"],
        "status": "pending",
        "proposals": drafts,
        "missing": report["missing"],
        "discovery": [] if delegated else discover(seeds, gaps=gaps),
        "gaps": gaps,
    }
    if delegated:
        result["transcription"] = {
            "mode": transcript["mode"],
            "independently_signed": False,
            "source": transcript["source"]["reference"],
            "lock_authorized": False,
        }
    guard_batch(result)
    return result


def lock(draft, units, candidate, decision, pin, o4):
    """Replayed draft plus independently approved binding decisions and O4 revision."""
    require(
        "transcription" not in draft, "conversation draft cannot authorize group lock"
    )
    record = approval(
        decision,
        pin,
        {
            "purpose": "group-lock",
            "draft_digest": digest(draft),
            "registration": draft["registration"],
        },
        time(draft["registered_at"]),
    )
    version = record["config_set_version"]
    guard_batch(o4)
    require(
        version.strip()
        and record["o4_digest"] == digest(o4)
        and record["bindings"]
        and o4["dataset"] == "modeling"
        and o4["config_set_version"] == version
        and o4["o2_candidate_id"] == candidate["candidate_id"]
        and o4["draft_digest"] == digest(draft),
        "group version and O4 review required",
    )
    proposals = {x["binding"]["id"]: x["binding"] for x in draft["proposals"]}
    for b in record["bindings"]:
        require(
            b["status"] == "approved"
            and {**b, "status": "pending"} == proposals[b["id"]],
            "unreviewed binding",
        )
    config = {
        "dataset": "modeling",
        "review_status": "frozen",
        "approval_digest": pin,
        "config_set_version": version,
        "versions": dict.fromkeys(("O2", "O3", "O4"), version),
        "o4_digest": record["o4_digest"],
        "bindings": record["bindings"],
        "sources": candidate["sources"],
        "seed_documents": draft["target"]["documents"],
        "o2_candidate": candidate,
        "o2_candidate_id": candidate["candidate_id"],
        "o1_snapshot_id": candidate["snapshot_id"],
        "registration": draft["registration"],
    }
    validate_config(config)
    seeds, expanded = eligible(units, candidate, config["seed_documents"])
    bundle = _generate(config, seeds, expanded, None)
    require(
        len(bundle["cqs"]) == len(record["bindings"]), "unresolved group dependencies"
    )
    validate_o4(bundle, version, digest(config), config=config)
    return config, bundle
