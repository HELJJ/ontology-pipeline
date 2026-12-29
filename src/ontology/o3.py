"""Offline O3. Only O1 v2 can supply modeling material. No network or review writes."""

import hashlib
import json
import os
import re
import unicodedata
from collections import defaultdict
from pathlib import Path


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def guard_batch(obj):
    """Reject before routing, retrieval, partial output or per-row recovery."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            guard_batch(k)
            guard_batch(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            guard_batch(v)
    elif isinstance(obj, str):
        token = re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", obj).casefold())
        require(
            not re.search(
                r"o0?9|blind|holdout|盲集|盲测|盲题|留出集|业务盲|测试集", token
            ),
            "forbidden evaluation label",
        )


def span_check(text, span, quote):
    a, b = span
    require(
        type(a) is type(b) is int
        and 0 <= a < b <= len(text)
        and text[a:b] == quote
        and quote.strip(),
        "unverified span",
    )
    return quote


def block_at(pages, loc):
    i, j = loc["page_idx"], loc["block_idx"]
    require(
        type(i) is type(j) is int
        and 0 <= i < len(pages)
        and pages[i]["page_idx"] == i
        and 0 <= j < len(pages[i]["blocks"])
        and loc["physical_page"] == i + 1
        and loc["block_path"] == f"/pages/{i}/blocks/{j}",
        "block mismatch",
    )
    block = pages[i]["blocks"][j]
    require(len(loc["bbox"]) == 4 and loc["bbox"] == block["bbox"], "bbox mismatch")
    return block


def clean(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s).casefold())


def generic(*values):
    for s in values:
        require(isinstance(s, str) and s.strip(), "empty entity")
        # Strip only recognized standard designations, never a whole sentence.
        entity = re.sub(
            r"(?<![a-z0-9])(?:JTG|JGJ|GB|TB|DB\d{2})"
            r"(?:\s*/\s*T)?\s*(?:[A-Z]\s*)?\d{2,6}(?:/\d+)?"
            r"(?:[-—]\d{4})?(?![a-z0-9])",
            "",
            unicodedata.normalize("NFKC", s),
            flags=re.IGNORECASE,
        )
        entity = re.sub(
            r"(?<![a-z0-9])(?:HRB|HPB)400(?![a-z0-9])", "", entity, flags=re.IGNORECASE
        )
        require(
            not re.search(
                r"厂商|厂家|制造商|品牌|型号|公司|集团|牌|机械厂|[a-z]+[-./]?\d|"
                r"\d+[-./]?[a-z]*型|®|™",
                clean(entity),
            ),
            "possible product instance",
        )


def condition_key(binding, dictionary):
    """The dictionary is frozen O2 input. No hashing surface forms into concept IDs."""

    def resolve(kind, token):
        row = dictionary[kind][token]
        require(
            row["kind"] == kind
            and row["status"] == "approved"
            and row["level"] == "concept"
            and row["elem_id"].strip(),
            "unapproved term",
        )
        generic(row["label"], token)
        return row["elem_id"]

    pairs = sorted(
        {
            (resolve("dimension", a), resolve("value", b))
            for a, b in binding["conditions"]
        }
    )
    limits = sorted({resolve("qualifier", q) for q in binding["qualifiers"]})
    return [
        resolve("object", binding["subject"]),
        resolve("metric", binding["parameter_or_action"]),
        resolve("role", binding["value_role"]),
        pairs,
        limits,
    ]


def validate_dictionary(dictionary):
    identities = {}
    labels = {}
    for kind, terms in dictionary.items():
        for term, row in terms.items():
            identity = (kind, clean(row["label"]))
            generic(term, row["label"])
            require(
                term.strip()
                and row["kind"] == kind
                and row["status"] == "approved"
                and row["level"] == "concept"
                and labels.setdefault(identity, row["elem_id"]) == row["elem_id"]
                and labels.setdefault((kind, clean(term)), row["elem_id"])
                == row["elem_id"]
                and row["elem_id"].strip()
                and identities.setdefault(row["elem_id"], identity) == identity,
                "ambiguous O2 identity",
            )
    require(
        {"object", "metric", "role", "qualifier", "dimension", "value"}
        <= dictionary.keys(),
        "incomplete O2 dictionary",
    )


def question(binding, source, quote):
    from .o3_evidence import references

    obj, metric = binding["subject"], binding["parameter_or_action"]
    generic(obj, metric)
    conditions = [f"{a}为{b}" for a, b in binding["conditions"]]
    for q in binding["qualifiers"]:
        if not any(q in item for item in conditions):
            conditions.append(q.removeprefix("本文件适用于").rstrip("。"))
    prefix = "，".join(conditions)
    if prefix:
        prefix = f"在以下适用范围和条件下（{prefix}），"
    role = binding["value_role"]
    generic(
        *binding["qualifiers"], *(v for pair in binding["conditions"] for v in pair)
    )
    if role is not None:
        generic(role)
    target = metric if metric.startswith(obj) else f"{obj}的{metric}"
    section = source["section"].rstrip("：:")
    kind = (
        "reference"
        if binding.get("reference") or any(references(quote))
        else "inspection"
        if binding["inspection"]
        else "prohibition"
        if re.search("严禁|不得|不应", quote)
        else "limit"
        if binding.get("value") is not None
        else "equipment"
        if binding.get("equipment_selection") or binding.get("subject_role") == "设备"
        else "requirement"
    )
    focus = next(
        (
            x
            for x in ("浇筑功能", "工作载荷", "工作窗", "温控系统", "距离感应系统")
            if x in quote and x not in target
        ),
        "",
    )
    if focus:
        target += f"在{focus}方面"
    return {
        "question_type": kind,
        "question": f"根据《{Path(source['filename']).stem}》{section}，{prefix}"
        f"{target}有何{role or ''}要求？依据在哪里，来源是否现行？",
        "expected_answer": {
            "verbatim": quote,
            "currency": source["currency"],
            "currency_evidence": source.get("currency_evidence"),
            "currency_as_of": source.get("currency_as_of"),
            "source": source["filename"],
            "section": source["section"],
        },
        "dependencies": {
            k: binding[k]
            for k in (
                "subject",
                "parameter_or_action",
                "value_role",
                "conditions",
                "qualifiers",
                "modality",
                "exception",
                "inspection",
            )
        },
    }


def collisions(cqs):
    groups = defaultdict(list)
    for cq in cqs:
        groups[canonical(cq["condition_key"])].append(cq)
    pending = []
    for group in groups.values():
        if len(group) > 1:
            for cq in group:
                cq["status"] = "pending_adjudication"
            pending.append(
                {
                    "cq_ids": [x["cq_id"] for x in group],
                    "conflict": len({x["expected_answer"]["verbatim"] for x in group})
                    > 1,
                    "evidence": [x["evidence"] for x in group],
                }
            )
    return pending


def search(terms, seeds, corpus, inventory, *, target=None):
    """Exhaustive local lexical search. Hits are candidates only."""
    require(
        isinstance(terms, (list, tuple)) and terms and all(t.strip() for t in terms),
        "empty query",
    )

    def fields(row):
        yield row["source_text"]
        for block in row.get("blocks", []):
            for field in ("content", "captions", "footnotes", "notes"):
                if field in block:
                    yield canonical(block[field])

    def hits(pool):
        return [
            uid
            for uid, row in pool.items()
            if all(any(clean(t) in clean(v) for v in fields(row)) for t in terms)
        ]

    first = hits(seeds)
    if first and (target is None or target in first):
        return {"hop": 1, "candidates": first, "scope": "seed_literal"}
    other = hits(corpus)
    complete = (
        bool(inventory)
        and not (set(corpus) & set(seeds))
        and set(corpus) | set(seeds) == set(inventory)
    )
    return {
        "hop": 2,
        "scope": "snapshot_literal",
        "fields": ["source_text", "content", "captions", "footnotes", "notes"],
        "seed_status": "not_in_seeds" if not first else "seed_candidates_only",
        "candidates": first + other,
        "complete": complete,
        "status": "candidate"
        if other or first
        else "not_found_in_corpus"
        if complete
        else "search_incomplete",
    }


def table_audit(text, spans):
    """Keep physical cell positions. Never infer coverage of adjacent or merged cells."""
    cells = []
    for i, row in enumerate(
        re.finditer(
            r"<tr\b[^>]*>([\s\S]*?)</tr>|^[ \t]*\|(.+)\|[ \t]*$",
            text,
            re.IGNORECASE | re.MULTILINE,
        )
    ):
        html = row[1] is not None
        group = 1 if html else 2
        pattern = r"<t[dh]\b[^>]*>.*?</t[dh]>" if html else r"(?:^|(?<=\|))[^|]*"
        for j, cell in enumerate(
            re.finditer(pattern, row[group], re.IGNORECASE | re.DOTALL)
        ):
            a, b = (row.start(group) + x for x in cell.span())
            if a < b:
                cells.append(
                    {
                        "row": i,
                        "cell": j,
                        "span": [a, b],
                        "cited": any(lo < b and hi > a for lo, hi in spans),
                    }
                )
    return cells


def _materialize(materials, store, sources):
    from .o3_evidence import chapter

    result = {}
    pages = {}
    for m in materials:
        require(
            "cq" in m.purposes and m.unit.status == "ready" and m.unit_id == m.unit.id,
            "not CQ material",
        )
        s, r = m.release.document_sha256, m.release.result_sha256
        doc = sources[s]
        require(
            doc["result_sha256"] == r
            and doc["version"] == m.release.version
            and (doc["currency"] == "unknown" or doc.get("currency_evidence"))
            and doc["currency"] in ("current", "superseded", "unknown"),
            "source version/status mismatch",
        )
        if s not in pages:
            key = store.resolve_doc_id(source_sha256=s)
            rid = store.get_current(key)["run_id"]
            meta = store.get_run(key, rid)
            require(
                meta["result_sha256"] == r
                and meta["source_sha256"] == s
                and meta["status"] == "verified"
                and any(
                    x["filename"] == doc["filename"] and x["source_sha256"] == s
                    for x in store.get_manifest(key)["originals"]
                ),
                "stale result",
            )
            name = "parsed/structured_content.json"
            raw = (store.doc(key) / "runs" / rid / name).read_bytes()
            require(
                hashlib.sha256(raw).hexdigest() == meta["files"][name], "changed blocks"
            )
            pages[s] = json.loads(raw)["pages"]
        blocks = []
        for src in m.unit.sources:
            ev = src.evidence
            require((ev.document_sha256, ev.result_sha256) == (s, r), "foreign source")
            block = block_at(
                pages[s],
                {
                    "page_idx": ev.page_idx,
                    "block_idx": ev.block_idx,
                    "block_path": src.block,
                    "physical_page": src.physical_page,
                    "bbox": list(ev.bbox),
                },
            )
            if block["type"] == "table":
                require(
                    block["content"]
                    and isinstance(block["footnotes"], list)
                    and isinstance(block["captions"], list),
                    "incomplete table",
                )
            blocks.append(block)
        require(m.unit_id not in result, "ambiguous unit")
        unit = m.unit.model_dump(mode="json")
        result[m.unit_id] = dict(
            **doc,
            document_sha256=s,
            section=m.unit.number or m.unit.section,
            source_text=m.unit.source_text,
            blocks=blocks,
            citation=m.citation.model_dump(mode="json"),
            unit=unit,
            **chapter(unit, pages[s], s, r),
        )
    from .o3_inventory import annotate

    for doc, physical in pages.items():
        scoped = {uid: r for uid, r in result.items() if r["document_sha256"] == doc}
        annotate(
            physical,
            [r["unit"] for r in scoped.values()],
            scoped,
            doc,
            sources[doc]["result_sha256"],
        )
    return result


def checked_anchors(source, span, quote):
    span_check(source["source_text"], span, quote)
    a, end = span
    anchors = [
        src
        for src in source["unit"]["sources"]
        if src["span"][0] < end and src["span"][1] > a
    ]
    cursor = a
    for lo, hi in sorted(src["span"] for src in anchors):
        # M6 joins adjacent blocks with a single newline. No arbitrary holes.
        require(
            lo <= cursor or (cursor > a and source["source_text"][cursor:lo] == "\n"),
            "gap between source spans",
        )
        cursor = max(cursor, hi)
    require(cursor >= end, "unmapped span")
    return anchors


def _generate(config, seeds, expanded, inventory):
    from .o2_bridge import binding_key
    from .o3_boundary import validate_dependencies, verified_note
    from .o3_discovery import coverage, discover

    cqs, pending, gaps, covered = [], [], [], set()
    version = config["config_set_version"]
    units = seeds | expanded
    for b in config["bindings"]:
        uid = b["unit_id"]
        source = seeds[uid]
        require(
            b["source_version"] == source["result_sha256"]
            and b["document_sha256"] == source["document_sha256"],
            "stale binding",
        )
        quote = b["raw"]
        anchors = checked_anchors(source, b["span"], quote)
        refs = [uid]
        deps = []
        for dep in b["dependencies"]:
            trace = search(
                dep["terms"], seeds, expanded, inventory, target=dep.get("unit_id")
            )
            if dep.get("unit_id") not in trace["candidates"]:
                gaps.append(
                    dict(
                        binding=b["id"],
                        unit_id=uid,
                        dependency=dep["kind"],
                        terms=dep["terms"],
                        **trace,
                    )
                )
                continue
            ref = dep["unit_id"]
            located = (
                verified_note(units[ref], dep)
                if "annotation" in dep
                else checked_anchors(units[ref], dep["span"], dep["quote"])
            )
            require(
                all(clean(t) in clean(dep["quote"]) for t in dep["terms"]),
                "dependency terms outside quote",
            )
            deps.append(dict(**dep, verified_anchors=located, search_trace=trace))
            refs.append(ref)
        if len(refs) != 1 + len(b["dependencies"]):
            continue
        try:
            require(
                b["status"] == "approved"
                and set(b["exception"]) <= set(b["qualifiers"]),
                "incomplete scope",
            )
            require(not b.get("scope") or b["qualifiers"], "unmapped scope")
            require(not b.get("condition") or b["conditions"], "unmapped condition")
            require(
                not b.get("reference") or any(ref != uid for ref in refs),
                "unresolved reference",
            )
            validate_dependencies(b, source, units, deps)
            key = binding_key(config, b, source)
            cq = question(b, source, quote)
        except (KeyError, ValueError) as exc:
            pending.append({"binding": b["id"], "reason": str(exc)})
            gaps.append({"binding": b["id"], "unit_id": uid, "reason": str(exc)})
            continue
        cq.update(
            binding_id=b["id"],
            cq_id=digest([version, b["id"], uid, b["span"]]),
            config_set_version=version,
            condition_key=key,
            status="draft",
            evidence={
                "unit_ids": refs,
                "span": b["span"],
                "anchors": anchors,
                "dependencies": deps,
            },
        )
        cqs.append(cq)
        covered.update(refs)
    require(len(cqs) == len({x["cq_id"] for x in cqs}), "duplicate CQ")
    clashes = collisions(cqs)
    groups = defaultdict(list)
    for q in cqs:
        groups[clean(q["question"])].append(q)
    for group in groups.values():
        if len(group) > 1:
            for q in group:
                q.update(status="pending_adjudication", duplicate_question=True)
    review = [q for q in cqs if q["status"] != "draft"]
    cqs = [q for q in cqs if q["status"] == "draft"]
    spans, notes = defaultdict(list), defaultdict(list)
    covered = set()
    for q in cqs:
        ev = q["evidence"]
        spans[ev["unit_ids"][0]].append(ev["span"])
        covered.update(ev["unit_ids"])
        for d in ev["dependencies"]:
            if "annotation" in d:
                notes[d["unit_id"]].append(tuple(d["annotation"]))
            else:
                spans[d["unit_id"]].append(d["span"])
    tables = {
        uid: coverage(row["source_text"], row["blocks"], spans[uid], notes[uid])
        for uid, row in units.items()
        if any(b["type"] == "table" for b in row["blocks"])
    }
    matrix = {
        uid: [q["cq_id"] for q in cqs if uid in q["evidence"]["unit_ids"]]
        for uid in seeds
    }
    return {
        "config_set_version": version,
        "status": "draft",
        "dataset": "modeling",
        "config_digest": digest(config),
        "coverage": matrix,
        "table_audit": tables,
        "collisions": clashes,
        "cqs": cqs,
        "adjudication": review,
        "pending": pending,
        "gaps": gaps,
        "discovery": discover(seeds, spans, gaps=gaps),
        "units": units,
        "uncovered": sorted(seeds.keys() - covered),
    }


def build(ledger: Path, config: Path, *, approved_digest: str, root=None):
    """Use an independently pinned, owner-private modeling snapshot and explicit v2 binding."""
    from .o3_boundary import frozen_input, validate_o4, workbench

    if isinstance(config, dict):
        guard_batch(config)
        raise TypeError("unapproved O2: private snapshot required")
    directory = config
    config = frozen_input(directory, approved_digest)
    root = Path(root or os.environ.get("ONTOLOGY_DATA_ROOT", ""))
    require(root.is_absolute(), "explicit workbench root required")
    binding = workbench(root, ledger)
    require(not binding["issues"], ",".join(binding["issues"]))
    require(
        digest(config) == approved_digest
        and config.get("dataset") == "modeling"
        and config.get("review_status") == "frozen",
        "unapproved O2",
    )
    version = config["config_set_version"]
    require(
        version.strip()
        and all(config["versions"][k] == version for k in ("O2", "O3", "O4")),
        "mixed configuration",
    )
    from .o2_bridge import validate_config

    validate_config(config)
    from src.storage.runtime import mode

    require(mode() == "v2", "strict v2 required")
    from src.storage.fs_utils import ROOT
    from src.storage.publication import snapshot
    from src.storage.store import JsonlBackend

    from .contracts import Request, Revision
    from .release import read_release

    require(ROOT == root, "storage module bound to different root")
    generation = snapshot(root)

    def index(name):
        return list(map(json.loads, generation[name + ".jsonl"].splitlines()))

    store = JsonlBackend()
    sources = config["sources"]
    seeds = set(config["seed_documents"])
    require(seeds and seeds <= sources.keys(), "missing seeds")
    request = Request(
        schema_version="1.0",
        target="cq",
        config_digest=approved_digest,
        documents=tuple(
            Revision(
                document_sha256=s,
                result_sha256=d["result_sha256"],
                version=d["version"],
            )
            for s, d in sources.items()
        ),
    )
    materials = read_release(ledger, request)
    units = _materialize(materials, store, sources)
    guard_batch(units)
    primary = {k: v for k, v in units.items() if v["document_sha256"] in seeds}
    rest = {k: v for k, v in units.items() if k not in primary}
    manifest = index("ontology_manifest")
    guard_batch(manifest)
    inventory = {row["unit_id"] for row in manifest}
    # A strict subset of the registry cannot support a whole-corpus absence claim.
    registry = index("document_registry")
    guard_batch(registry)
    guard_batch(index("quarantine_queue"))
    if (
        {d["source_sha256"] for d in registry} != sources.keys()
        or any(
            d["decision"] != "pass" or d["needs_recheck"] is not False for d in registry
        )
        or len(inventory) != len(manifest)
        or index("quarantine_queue")
    ):
        inventory = None
    bundle = _generate(config, primary, rest, inventory)
    require(
        mode() == "v2"
        and materials == read_release(ledger, request)
        and generation == snapshot(root)
        and binding == workbench(root, ledger)
        and config == frozen_input(directory, approved_digest)
        and digest(config) == approved_digest,
        "changed during O3",
    )
    validate_o4(bundle, version, approved_digest, config=config)
    return bundle
