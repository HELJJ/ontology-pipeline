"""Read-only replay of the five archived sources. No synthetic business fixtures."""

import csv
import json
import os
import re
from datetime import datetime, timezone
from graphlib import CycleError
from hashlib import sha256
from pathlib import Path

import pytest
import yaml
from openpyxl import load_workbook

from src.ontology.support.compiler import DanglingUnapprovedDependencyError, compile_ttl
from src.ontology.support.ir import (
    EvidenceIntegrityError,
    JsonlRepository,
    ReviewRecord,
)
from src.ontology.support.ir.base import fingerprint, identifier
from src.ontology.support.ir.config_store import (
    ExtractionRules,
    Scope,
    Skeleton,
    encode,
)
from src.ontology.support.ir.models import (
    ClassElement,
    ClassPayload,
    Concept,
    Derivation,
    DoclingLocator,
    Evidence,
    GeneralStatement,
    PdfLocator,
    RequirementStatement,
    RequirementValue,
    TableContext,
    UnclassifiedItem,
)
from src.ontology.support.ir.tabular_review import export_review, import_review

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(
    os.getenv(
        "S2_PILOT", ROOT.parent / "pearlside/runs/evidence_pipeline/evidence_five"
    )
)
pytestmark = pytest.mark.skipif(
    not CACHE.exists(), reason="set S2_PILOT to archived evidence_five"
)


def read(name):
    return json.loads((CACHE / (name + ".json")).read_bytes())


def lines(name):
    return list(map(json.loads, (CACHE / (name + ".jsonl")).read_bytes().splitlines()))


def flatten(x):
    if isinstance(x, str):
        return x
    if isinstance(x, list):
        return "".join(map(flatten, x))
    return flatten(x.get("content", ""))


@pytest.fixture(scope="module")
def sources():
    docs = {d["doc"]: d for d in read("documents")}
    assert set(docs) == {"cc4aa4ac", "4e083948", "1b6a1e6d", "63b9166c", "05404d7e"}
    archives = {}
    for key, d in docs.items():
        if d["parser"] == "MinerU":
            archive = Path(d["archive"])
            raw = (archive / "result.zip").read_bytes()
            archives[key] = json.loads((archive / "raw/middle_json.json").read_bytes())[
                "pages"
            ]
        else:
            raw = (CACHE.parent / "raw" / (d["document_id"] + ".json")).read_bytes()
            archives[key] = {
                x["self_ref"]: x
                for x in json.loads(raw)["document"]["json_content"]["texts"]
            }
        assert sha256(raw).hexdigest() == d["result_sha256"]
    out = {}
    for u in lines("units"):
        key = u["doc"]
        d = docs[key]
        (ref,) = u["evidence"]
        text = u["text"]
        if "middle_json" in ref:
            page, block = map(int, re.findall(r"\d+", ref["middle_json"]))
            b = archives[key][page]["blocks"][block]
            assert flatten(b).strip() == text and b["bbox"] == ref["bbox"]
            loc = PdfLocator(
                physical_page=page + 1,
                page_idx=page,
                block_idx=block,
                block_path=ref["middle_json"],
                bbox=tuple(ref["bbox"]),
            )
            fact = "normative_source"
        else:
            node = archives[key][ref["docling"]]
            assert node["text"].strip() == text and node["prov"] == ref["prov"]
            loc = DoclingLocator(self_ref=ref["docling"], prov=tuple(ref["prov"]))
            fact = (
                "process_source"
                if d["genre"] == "工序说明"
                else "case_pending_verification"
            )
        table = None
        if u["unit_kind"] == "table":
            header = re.search(r"<tr.*?</tr>", text, re.DOTALL)
            if header:
                table = TableContext(
                    headers=(header[0],),
                    caption=text.split("<table")[0] or None,
                    is_continued="（续）" in text,
                    no_th_only_td="<th" not in text,
                )
        out[u["unit_id"]] = Evidence(
            document_sha256=d["document_id"],
            result_sha256=d["result_sha256"],
            parser=d["parser"].lower(),
            m7_status=d["M7"] or "UNCHECKED",
            release_version=d.get("version"),
            waiver_ref="O2 §7.1 trial_only" if d["M7"] == "FAILED" else None,
            unit_id=u["unit_id"],
            unit_kind=u["unit_kind"],
            section_path=tuple(u["section_path"]),
            locator=loc,
            source_text=text,
            quote=text,
            span=(0, len(text)),
            fact_status=fact,
            table_context=table,
        )
    assert len(out) == 842
    return out


def formal(sources):
    for t in lines("terms"):
        if not t["formal"]:
            continue
        key = t["unit_id"]
        doc, index = key.split("-")
        title = sources[key]
        definition = sources[f"{doc}-{int(index) + 1:03}"]
        assert (
            title.quote.startswith(t["term"])
            and title.section_path == definition.section_path
        )
        yield t["term"], title, definition


def test_replay(sources, tmp_path):
    repo = JsonlRepository(tmp_path)
    assert repo.put_evidences(sources.values()) == 842
    assert list(repo.iter_evidences()) == list(sources.values())
    for s in lines("statements"):
        if s.get("unit_id") and s.get("status") == "verified":
            assert sources[s["unit_id"]].quote[s["offset"] : s["end"]] == s["quote"]
    clause = sources["cc4aa4ac-057"]
    table = sources["cc4aa4ac-087"]
    inspection = sources["cc4aa4ac-069"]
    derivation = Derivation(module="S2 acceptance")
    req = RequirementStatement(
        rule_id="R2_normative_clause",
        subject="钢筋安装过程",
        action_requirement=clause.quote.split("应")[1],
        comparator="none",
        modality="required",
        modality_raw="应",
        evidence_ids=(clause.id,),
        derivation=derivation,
    )
    rows = [req]
    for parameter, raw, unit, word, level in [
        ("一次浇筑长度", "5.0", "m", "不宜", "discouraged"),
        ("混凝土出料口距浇筑面的垂直距离", "2.2", "m", "应", "required"),
    ]:
        assert parameter in table.quote and raw in table.quote
        rows.append(
            RequirementStatement(
                rule_id="R3_table",
                subject="混凝土浇筑",
                parameter=parameter,
                value=RequirementValue(raw_text=raw, scalar=float(raw)),
                unit=unit,
                unit_raw=unit,
                comparator="<=",
                modality=level,
                modality_raw=word,
                evidence_ids=(table.id,),
                derivation=derivation,
            )
        )
    rows.append(
        RequirementStatement(
            rule_id="R3_table",
            subject="混凝土浇筑",
            parameter="混凝土入模温度",
            value=RequirementValue(raw_text="5 ℃～32 ℃", min_value=5, max_value=32),
            unit="℃",
            comparator="range_closed",
            modality="unspecified",
            evidence_ids=(table.id,),
            derivation=derivation,
        )
    )
    _, parameter, raw, frequency, method = re.findall(
        "<td>(.*?)</td>", re.findall("<tr>(.*?)</tr>", inspection.quote)[1]
    )
    rows.append(
        RequirementStatement(
            rule_id="R3_table",
            subject=inspection.table_context.caption,
            parameter=parameter,
            comparator="tolerance",
            value=RequirementValue(
                raw_text=raw,
                nominal=0,
                plus_tol=float(raw[1:]),
                minus_tol=float(raw[1:]),
            ),
            unit="mm",
            inspection_method=method,
            inspection_frequency=frequency,
            modality="unspecified",
            evidence_ids=(inspection.id,),
            derivation=derivation,
        )
    )
    bad = rows[1].model_copy(update={"id": "", "evidence_ids": (clause.id,)})
    repo.put_statements(rows + [bad])
    saved = list(repo.iter_statements())
    assert (
        saved[0] == req
        and saved[4].inspection_method == method
        and saved[4].inspection_frequency == frequency
    )
    assert set(saved[-1].review_reasons) == {
        "number_not_in_quote",
        "modality_not_in_quote",
    }
    assert all("ambiguous_table_header" in r.review_reasons for r in saved[1:5])
    path = tmp_path / "ir/statements.jsonl"
    before = path.read_bytes()
    for refs in ((), (req.id,)):
        with pytest.raises(EvidenceIntegrityError):
            repo.put_statements(
                [req.model_copy(update={"id": "", "evidence_ids": refs})]
            )
    with pytest.raises(ValueError):
        repo.put_statements([req, req])
    assert before == path.read_bytes()


def elements(sources, version):
    patterns = read("cq_elements")
    cqs = read("cqs")["cqs"]
    assert {p["cq_id"] for p in patterns["patterns"]} <= {
        c["cq_id"] for c in cqs + patterns["business_questions"]
    }
    return [
        ClassElement(
            label=label,
            canonical_key=title.unit_id,
            definition=definition.quote,
            aliases=(title.quote[len(label) :].strip(),),
            cq_ids=tuple(b["cq"] for b in patterns["bindings"] if b["term"] == label),
            derivation=Derivation(module="S2 acceptance", skeleton_version=version),
            version="v0.1",
            payload=ClassPayload(skeleton_class_id=identifier("sk-cls", label)),
            evidence_ids=(title.id, definition.id),
        )
        for label, title, definition in formal(sources)
    ]


def review(row, decision, **edits):
    return ReviewRecord(
        target_type="ontology_element",
        target_id=row.id,
        target_content_digest=row.content_digest,
        reviewer="pytest",
        reviewed_at=datetime.now(timezone.utc),
        source_channel="cli",
        decision=decision,
        edits=edits,
    )


def test_compile(sources, tmp_path):
    repo = JsonlRepository(tmp_path)
    register(repo, sources)
    path = export_review(repo)
    book = load_workbook(path)
    for sheet in book:
        fields = [c.value for c in sheet[1]]
        for row in list(sheet.rows)[1:]:
            if row[0].value:
                row[fields.index("decision")].value = "approved"
                row[fields.index("reviewer")].value = "pytest"
    book.save(path)
    import_review(repo, path)
    sk = repo.current_config("skeleton")
    values = elements(sources, sk.version)
    assert len(values) == 8
    repo.put_evidences(sources.values())
    repo.put_elements(values)
    a, b, c, d = values[:4]
    for refs in ((), (a.id,)):
        with pytest.raises(EvidenceIntegrityError):
            repo.put_elements([a.model_copy(update={"evidence_ids": refs})])
    assert list(repo.iter_elements()) == values
    repo.append_reviews(
        [
            review(a, "approved"),
            review(b, "edited", label=b.aliases[0]),
            review(c, "rejected"),
        ]
    )
    ledger = tmp_path / "reviews/review_records.jsonl"
    saved = ledger.read_bytes()
    repo.put_elements(elements(sources, sk.version))
    assert saved == ledger.read_bytes()
    assert [r.review_status for r in repo.iter_elements()][:4] == [
        "approved",
        "edited",
        "rejected",
        "pending_review",
    ]

    def build(name, preview=False):
        return compile_ttl(
            repo,
            tmp_path,
            project_slug=CACHE.name,
            version=a.version,
            build_id=name,
            skeleton_digest=sk.config_digest,
            rules_digest=repo.current_config("extraction_rules").config_digest,
            include_draft_preview=preview,
        )

    output = build("formal")
    manifest = json.loads((output.parent / "compile_manifest.json").read_bytes())
    assert manifest["element_count"] == 2 and manifest["excluded_count"] == 6
    assert manifest["sha256"] == sha256(output.read_bytes()).hexdigest()
    blob = output.read_bytes()
    assert build("repeat").read_bytes() == blob
    text = blob.decode()
    assert (
        a.id in text
        and b.id in text
        and b.aliases[0] in text
        and "hasEvidence" in text
        and "bbox" not in text
        and "physical_page" not in text
    )
    assert all(x.id not in text for x in values[2:])
    preview = build("formal", True)
    assert (
        preview.parent.parent.name == "preview"
        and d.id in preview.read_text("utf8")
        and c.id not in preview.read_text("utf8")
        and "isDraftPreview" in preview.read_text("utf8")
        and output.read_bytes() == blob
    )
    changed = a.model_copy(update={"definition": a.label + a.definition})
    repo.put_elements([changed, *values[1:]])
    assert (
        next(repo.iter_elements()).review_status == "stale_review"
        and saved == ledger.read_bytes()
    )
    child = a.model_copy(
        update={"payload": a.payload.model_copy(update={"parent_ids": (c.id,)})}
    )
    repo.put_elements([child, *values[1:]])
    repo.append_reviews([review(child, "approved")])
    with pytest.raises(DanglingUnapprovedDependencyError):
        build("dangling")
    cycle = a.model_copy(
        update={"payload": a.payload.model_copy(update={"parent_ids": (a.id,)})}
    )
    repo.put_elements([cycle, *values[1:]])
    repo.append_reviews([review(cycle, "approved")])
    with pytest.raises(CycleError):
        build("cycle")
    repo.put_elements(values)
    repo.append_reviews([review(d, "approved")])
    with pytest.raises(EvidenceIntegrityError):
        build("trial")


def rule_spec():
    spec = next((ROOT / "docs/specs").glob("O2*.md")).read_text("utf8")
    return yaml.safe_load(spec.split("### 5.3")[1].split("```yaml")[1].split("```")[0])[
        "rules"
    ]


def register(repo, sources):
    # The pilot predates O1-Lite. Bind this disposable replay to the actual cache
    # digest. Never export its term-level worksheet as an expert-built ontology.
    spec = next((ROOT / "docs/specs").glob("O2*.md")).read_text("utf8")
    scope, sk, rules = [
        yaml.safe_load(part.split("```")[0]) for part in spec.split("```yaml")[1:4]
    ]
    brief = read("project_brief")
    domain = read("domain_scope")["cc4aa4ac"]
    scope["domain"].update(
        {k: brief[k] for k in ("theme", "application", "granularity")},
        in_scope=[r["path"][-1] for r in domain["included_sections"]],
        out_of_scope=[r["path"][-1] for r in domain["excluded_sections"]],
    )
    scope["section_policy"]["exclude_title_patterns"] = []
    scope.update(
        project_slug=CACHE.name,
        o1_lite_digest=fingerprint(lines("units")),
        created_at=datetime.fromtimestamp(
            (CACHE / "units.jsonl").stat().st_mtime, timezone.utc
        ).isoformat(),
        documents={"drafting": [], "holdout": [], "excluded": []},
    )
    for d in read("documents"):
        role = "holdout" if d["doc"] == "05404d7e" else "drafting"
        doc = {
            "document_sha256": d["document_id"],
            "result_sha256": d["result_sha256"],
            "filename": d["name"],
            "document_type": {
                "地方标准": "standard_local",
                "技术指南": "technical_guide",
                "工序说明": "process_doc",
                "案例汇编": "case_collection",
            }[d["genre"]],
            "standard_code": d.get("standard"),
            "currency": d["currency"],
            "parser": d["parser"].lower(),
            "m7_status": d["M7"] or "UNCHECKED",
            "release_eligibility": "formal_eligible"
            if d["M7"] == "WARNING"
            else "trial_only",
            "quality_risk_note": str(d.get("gate", "UNCHECKED")),
        }
        doc["holdout_purpose" if role == "holdout" else "selection_reason"] = (
            "O2 §7.1 " + d["genre"]
        )
        scope["documents"][role].append(doc)
    scope = Scope.model_validate_json(encode(scope))
    sk.update(
        scope_digest=scope.config_digest,
        o1_lite_digest=scope.o1_lite_digest,
        top_classes=[],
        backbone_relations=[],
    )
    for label, title, definition in formal(sources):
        sk["top_classes"].append(
            {
                "id": identifier("sk-cls", label),
                "label": label,
                "definition": definition.quote,
                "english_label": title.quote[len(label) :].strip(),
                "inclusion_criteria": title.quote,
                "exclusion_criteria": scope.domain.out_of_scope[0],
                "corpus_grounding": {
                    "supporting_doc_shas": [title.document_sha256],
                    "supporting_term_count": 1,
                    "supporting_header_count": 0,
                },
            }
        )
    equipment = next(c for c in sk["top_classes"] if c["label"] == "整机外购设备")
    machine = next(c for c in sk["top_classes"] if c["label"] == "湿喷机械手")
    assert (
        "包含" in equipment["definition"]
        and machine["label"] in equipment["definition"]
    )
    sk["backbone_relations"].append(
        {
            "id": identifier("sk-rel", "包含"),
            "label": "包含",
            "domain_class_ids": [equipment["id"]],
            "range_class_ids": [machine["id"]],
            "definition": equipment["definition"],
        }
    )
    sk = Skeleton.model_validate_json(encode(sk))
    rules.update(skeleton_digest=sk.config_digest)
    rules = ExtractionRules.model_validate_json(encode(rules))
    for cfg in (scope, sk, rules):
        assert repo.save_config(cfg.config_kind, cfg.version, cfg) == cfg.config_digest
        assert repo.current_config(cfg.config_kind) == cfg
    return sk


@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
def test_tables(tmp_path, sources, fmt):
    repo = JsonlRepository(tmp_path)
    sk = register(repo, sources)
    frozen = repo.load_config("scope", sk.scope_version)
    data = frozen.model_dump(mode="json")
    clash = dict(data["documents"]["drafting"][0])
    clash["holdout_purpose"] = clash.pop("selection_reason")
    data["documents"]["holdout"].append(clash)
    with pytest.raises(ValueError, match="overlapping"):
        Scope.model_validate_json(encode(data))
    with pytest.raises(ValueError, match="immutable"):
        repo.save_config(
            "skeleton", sk.version, sk.model_copy(update={"review_status": "approved"})
        )
    path = export_review(repo, fmt=fmt)

    def fill(decision, corrupt=False):
        if fmt == "xlsx":
            book = load_workbook(path)
        for name in (
            "scope_documents",
            "top_classes",
            "backbone_relations",
            "extraction_rules_preview",
        ):
            if fmt == "xlsx":
                grid = list(map(list, book[name].values))
            else:
                file = path / (name + ".csv")
                with file.open(encoding="utf-8-sig", newline="") as f:
                    grid = list(csv.reader(f))
            for i, row in enumerate(grid[1:], 2):
                if not any(row):
                    continue
                row[grid[0].index("decision")] = "approved"
                row[grid[0].index("reviewer")] = "pytest"
                if name == "top_classes" and i == 2:
                    row[0] = sk.top_classes[int(corrupt)].id
                    row[grid[0].index("decision")] = decision
                    if decision == "edited":
                        row[grid[0].index("edited_definition")] = (
                            sk.top_classes[0].label + sk.top_classes[0].definition
                        )
                if fmt == "xlsx":
                    for j, value in enumerate(row, 1):
                        book[name].cell(i, j).value = value
            if fmt == "csv":
                with file.open("w", encoding="utf-8-sig", newline="") as f:
                    csv.writer(f).writerows(grid)
        if fmt == "xlsx":
            book.save(path)

    fill("approved", True)
    with pytest.raises(ValueError, match="top_classes:2"):
        import_review(repo, path)
    fill("rejected")
    with pytest.raises(ValueError, match="8–10"):
        import_review(repo, path)
    assert not list(repo.iter_reviews()) and repo.current_config("skeleton") == sk
    fill("edited")
    assert import_review(repo, path) == 18
    assert repo.load_config("skeleton", sk.version) == sk
    current = repo.current_config("skeleton")
    assert (
        current.version == "v0.2"
        and current.top_classes[0].definition != sk.top_classes[0].definition
    )
    assert (
        current.scope_digest == repo.current_config("scope").config_digest
        and current.config_digest
        == repo.current_config("extraction_rules").skeleton_digest
    )
    assert len(list(repo.iter_reviews())) == 18
    assert list((tmp_path / "reviews/imports").iterdir())
    with pytest.raises(ValueError):
        import_review(repo, path)


def test_concept_batch(tmp_path, sources):
    repo = JsonlRepository(tmp_path)
    sk = register(repo, sources)
    repo.put_evidences(sources.values())
    title, definition = sources["cc4aa4ac-033"], sources["cc4aa4ac-034"]
    deriv = Derivation(module="S2 acceptance", skeleton_version=sk.version)
    item = sk.top_classes[0]
    statement = GeneralStatement(
        kind="definition",
        rule_id="R1_terminology",
        subject=item.label,
        predicate=title.section_path[0],
        object=definition.quote,
        derivation=deriv,
        evidence_ids=(title.id, definition.id),
    )
    s = next(r for r in lines("statements") if r.get("statement_id") == "S0015")
    process = GeneralStatement(
        kind="process",
        rule_id="R4_open_fallback",
        subject=s["subject"],
        predicate=s["predicate"],
        object=s["object"],
        derivation=deriv,
        evidence_ids=(sources[s["unit_id"]].id,),
    )
    repo.put_statements([statement, process])
    concept = Concept(
        canonical_label=item.label,
        definition=item.definition,
        concept_kind="class_candidate",
        skeleton_anchor_id=item.id,
        mount_confidence=1.0,
        evidence_ids=statement.evidence_ids,
        statement_ids=(statement.id,),
        derivation=deriv,
    )
    pending = UnclassifiedItem(
        candidate_kind="class_candidate",
        surface_label=s["subject"],
        context_summary=s["quote"],
        evidence_ids=process.evidence_ids,
        statement_ids=(process.id,),
        unclassified_reason="no_matching_top_class",
        frequency=1,
        source_doc_count=1,
    )
    repo.put_concepts([concept])
    repo.put_unclassified([pending])
    path = export_review(repo, "concepts")
    book = load_workbook(path)
    for ws in book:
        fields = [c.value for c in ws[1]]
        ws.cell(2, fields.index("reviewer") + 1).value = "pytest"
        ws.cell(2, fields.index("decision") + 1).value = (
            "edited" if ws.title == "concepts" else "deferred"
        )
        if ws.title == "concepts":
            ws.cell(2, fields.index("edited_aliases") + 1).value = item.english_label
    book.save(path)
    assert import_review(repo, path) == 2
    assert repo.review_status("concept", concept) == "edited"
    assert repo.review_status("unclassified", pending) == "pending_review"
    assert repo.latest_review("concept", concept.id).edits["aliases"] == [
        item.english_label
    ]
    assert list(repo.iter_concepts()) == [concept]
    assert repo.review_view("concept", concept)[1]["aliases"] == [item.english_label]


def test_property_restriction(tmp_path, sources):
    from src.ontology.support.ir.models import (
        AxiomElement,
        AxiomPayload,
        DatatypePropertyElement,
        DatatypePropertyPayload,
        ObjectPropertyElement,
        ObjectPropertyPayload,
    )

    repo = JsonlRepository(tmp_path)
    ev = sources["cc4aa4ac-066"]
    repo.put_evidences([ev])
    s = next(r for r in lines("statements") if r.get("statement_id") == "S0022")
    assert s["quote"] in ev.quote and "每平米垫块数量宜不少于4块" in s["quote"]

    def fields(label):
        assert label in ev.quote
        return {
            "label": label,
            "canonical_key": label,
            "definition": s["quote"],
            "version": "v0.1",
            "evidence_ids": (ev.id,),
            "derivation": Derivation(module="S2 acceptance", skeleton_version="v0.1"),
        }

    def candidate(label):
        return ClassElement(
            **fields(label),
            payload=ClassPayload(skeleton_class_id=identifier("sk-cls", label)),
        )

    layer, block = candidate(s["subject"]), candidate("垫块")
    prop = ObjectPropertyElement(
        **fields("采用"),
        payload=ObjectPropertyPayload(domain_ids=(layer.id,), range_ids=(block.id,)),
    )
    data = DatatypePropertyElement(
        **fields("数量"),
        payload=DatatypePropertyPayload(
            domain_ids=(block.id,), xsd_datatype="xsd:integer", unit_hint="块"
        ),
    )
    # Only preview this conditional recommendation. It is not a universal OWL rule.
    ax = AxiomElement(
        **fields("每平米垫块数量宜不少于4块"),
        payload=AxiomPayload(
            axiom_kind="subclass_restriction",
            subject_id=layer.id,
            on_property_id=prop.id,
            min_cardinality=int(re.search("不少于(\\d+)块", s["quote"])[1]),
        ),
    )
    repo.put_elements([layer, block, prop, data, ax])
    ttl = compile_ttl(
        repo,
        tmp_path,
        project_slug=CACHE.name,
        version=layer.version,
        build_id=ev.id,
        skeleton_digest=fingerprint([layer.id, block.id]),
        rules_digest=fingerprint(rule_spec()),
        include_draft_preview=True,
    ).read_text("utf8")
    for term in (
        "ObjectProperty",
        "DatatypeProperty",
        "Restriction",
        "onProperty",
        "minCardinality",
        "nonNegativeInteger",
    ):
        assert term in ttl
