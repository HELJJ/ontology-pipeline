"""O2 acceptance on the four actual archives. No approval or downstream calls."""

import csv as csv_reader
import json
import os
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pydantic import ValidationError

from src.ontology.scope.archive import PILOT
from src.ontology.scope.o1_lite_contract import DIMENSIONS, Lite
from src.ontology.scope.review_bridge import apply_human_review, run
from src.ontology.support.ir import JsonlRepository
from src.ontology.support.ir.base import fingerprint
from src.ontology.support.ir.config_store import ORDER

CACHE = Path(
    os.getenv(
        "O2_PILOT",
        Path(__file__).resolve().parents[2]
        / "pearlside/runs/evidence_pipeline/evidence_five",
    )
)
pytestmark = pytest.mark.skipif(not CACHE.exists(), reason="O2_PILOT archive absent")


def lines(path):
    return list(map(json.loads, path.read_bytes().splitlines()))


@pytest.fixture(scope="module")
def trial(tmp_path_factory):
    root = tmp_path_factory.mktemp("o2") / "isolated"
    run(CACHE, root)
    return JsonlRepository(root)


def test_contract_and_admission(trial):
    data = json.loads((trial.root / "o1_lite.trial.json").read_bytes())
    lite = Lite.model_validate_json(json.dumps(data))
    for key in DIMENSIONS:
        with pytest.raises(ValidationError):
            Lite.model_validate_json(
                json.dumps({k: v for k, v in data.items() if k != key})
            )
    scope = trial.current_config("scope")
    assert scope.o1_lite_digest == fingerprint(data)
    assert not scope.documents.holdout
    assert {x.document_sha256[:8] for x in scope.documents.drafting} == {
        "cc4aa4ac",
        "4e083948",
        "1b6a1e6d",
        "63b9166c",
    }
    assert {x.document_sha256 for x in scope.documents.drafting} == {
        x.document_sha256 for x in trial.iter_evidences()
    }
    for x in scope.documents.drafting:
        assert x.currency == "unknown"
        if x.m7_status != "WARNING":
            assert x.release_eligibility == "trial_only" and x.quality_risk_note
    db62 = PILOT[1]["document_id"]
    quality = lite.parse_quality[db62]
    assert quality.m7_status == "FAILED" and quality.empty_pages == [1, 34]
    assert "continued_table" in quality.gate_reasons["rag"]
    assert sum(len(w.terms) for w in lite.terms_and_keywords.values()) == 8
    assert lite.terms_and_keywords[db62].aliases
    assert lite.normative_references[db62].citations
    tables = [t for ts in lite.table_headers.values() for t in ts]
    assert len(tables) == 29 and all(t.no_th_only_td and t.needs_review for t in tables)
    assert sum(t.is_continued and bool(t.parent_id) for t in tables) == 7
    assert any(len(t.headers) == 2 for t in tables)


def test_routes(trial):
    rows = lines(trial.root / "routes.jsonl")
    assert len(rows) == 737 and sum(bool(x["rules"]) for x in rows) == 489
    by_id = {r["unit_id"]: r for r in rows}
    inspection = [r for r in rows if "5.5 质量检测" in r["section_path"]]
    assert inspection and all(r["selection"] == "guaranteed" for r in inspection)
    assert by_id["cc4aa4ac-069"]["rules"] == [ORDER[0]]
    assert by_id["cc4aa4ac-033"]["rules"] == [ORDER[1]]
    assert by_id["cc4aa4ac-057"]["rules"] == [ORDER[2]]
    assert by_id["4e083948-031"]["rules"] == [ORDER[1]]
    assert by_id["4e083948-287"]["rules"] == list(ORDER[1:3])
    for r in rows:
        if r["unit_id"].startswith(("63b9166c", "1b6a1e6d")):
            assert r["fact_status"] == (
                "case_pending_verification"
                if r["unit_id"].startswith("63")
                else "process_source"
            )
            assert r["rules"] in ([], [ORDER[3]])
        assert (not r["rules"]) == (r["selection"] == "excluded")


def test_trace(trial):
    sk = trial.current_config("skeleton")
    assert 8 <= len(sk.top_classes) <= 10
    records = {e.id: e for e in trial.iter_evidences()}
    trace = lines(trial.root / "grounding.jsonl")
    assert {t["target"] for t in trace} == {
        x.id for x in sk.top_classes + sk.backbone_relations
    }
    assert len({t["layer"] for t in trace if "layer" in t}) == 4
    for t in trace:
        e = records[t["evidence_id"]]
        assert e.unit_id == t["unit_id"]
        words = (
            t["anchors"] if "anchors" in t else t["domain_anchors"] + t["range_anchors"]
        )
        if "range_evidence_id" in t:
            parent = records[t["range_evidence_id"]]
            assert (
                parent.document_sha256 == e.document_sha256
                and parent.id in t["evidence_ids"]
            )
            assert all(w in parent.table_context.caption for w in t["range_anchors"])
            words = t["domain_anchors"]
        if "domain_evidence_id" in t:
            source = records[t["domain_evidence_id"]]
            assert (
                source.section_path == e.section_path
                and source.document_sha256 == e.document_sha256
            )
            assert all(w in source.quote for w in t["domain_anchors"])
            words = t["range_anchors"]
        assert words and all(w in e.quote for w in words)
    for cls in sk.top_classes:
        assert {
            records[t["evidence_id"]].document_sha256
            for t in trace
            if t["target"] == cls.id
        } == set(cls.corpus_grounding.supporting_doc_shas)


def test_export_and_replay_protection(trial):
    meta = json.loads((trial.root / "index.json").read_bytes())
    xlsx = trial.root / meta["exports"]["xlsx"]
    csv = trial.root / meta["exports"]["csv"]
    book = load_workbook(xlsx, read_only=True)
    assert len(book.sheetnames) == 4 and set(book.sheetnames) == {
        p.stem for p in csv.glob("*.csv")
    }
    for name in book.sheetnames:
        sheet = book[name].values
        decision = next(sheet).index("decision")
        targets = [r for r in sheet if r[0]]
        with (csv / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
            exported = list(csv_reader.reader(f))[1:]
        assert [list(r[:2]) for r in targets] == [r[:2] for r in exported]
        assert all(not r[decision] and not r[-2] for r in targets + exported)
    book.close()
    for path in (xlsx, csv):
        with pytest.raises(ValueError, match="unresolved decision"):
            apply_human_review(trial.root, path)
    with pytest.raises(FileExistsError):
        run(CACHE, trial.root)
    assert not list(trial.iter_reviews())
    assert all(
        trial.current_config(k).review_status == "draft" for k in meta["configs"]
    )


def test_replay_digests(trial, tmp_path):
    replay = tmp_path / "fresh"
    run(CACHE, replay, when=trial.current_config("scope").created_at)
    for name in (
        "coverage.json",
        "consistency.json",
        "case_checks.jsonl",
        "o1_lite.trial.json",
        "configs/current/manifest.json",
        "routes.jsonl",
        "grounding.jsonl",
        "bindings.jsonl",
        "boundary_proposals.jsonl",
        "evidence_index.csv",
        "review_evidence.csv",
        "screening.jsonl",
        "screening_summary.json",
        "modality_summary.json",
        "modality_audit.jsonl",
        "reference_audit.jsonl",
        "reference_summary.json",
        "review_notices.jsonl",
    ):
        assert (trial.root / name).read_bytes() == (replay / name).read_bytes()
    for path in (trial.root / "configs/versions").rglob("*.yaml"):
        assert path.read_bytes() == (replay / path.relative_to(trial.root)).read_bytes()
    for fmt in ("xlsx", "csv"):

        def directory(root, fmt=fmt):
            path = root / json.loads((root / "index.json").read_bytes())["exports"][fmt]
            return path if path.is_dir() else path.parent

        assert (directory(trial.root) / "batch.json").read_bytes() == (
            directory(replay) / "batch.json"
        ).read_bytes()


def test_scope_definition_topic_and_disabled_rule(trial):
    rows = {x["unit_id"]: x for x in lines(trial.root / "routes.jsonl")}
    a, b = "cc4aa4ac-", "4e083948-"
    assert rows[a + "032"]["statement_status"] == "none"
    assert rows[a + "033"]["definition"]["evidence_ids"] == [
        rows[a + i]["evidence_id"] for i in ("033", "034")
    ]
    assert (
        rows[a + "033"]["definition_owner"] and not rows[a + "034"]["definition_owner"]
    )
    for n in ("089", "100", "105", "129", "142", "348"):
        assert not rows[b + n]["rules"]
    for n in ("118", "125"):
        assert rows[b + n]["rules"] == [ORDER[0]]
    assert all(rows[a + n]["statement_status"] == "none" for n in ("105", "106"))
    assert rows[b + "287"]["alias"] and not rows[b + "287"]["definition"]
    assert rows[b + "287"]["list_evidence_ids"][:3] == [
        rows[b + n]["evidence_id"] for n in ("288", "289", "290")
    ]
    assert rows[b + "425"]["statement_status"] == "reference_only"
    assert rows[b + "288"]["scope"]["exception"] == ["除盾构和TBM外"]
    assert "新建、改扩建" in rows[a + "069"]["scope"]["raw"]
    assert rows["63b9166c-073"]["statement_status"] == "case_pending_verification"
    cfg = trial.current_config("extraction_rules")
    for idx in range(4):
        data = cfg.model_dump(mode="json")
        data["rules"][idx]["enabled"] = False
        with pytest.raises(ValidationError, match="enabled"):
            type(cfg).model_validate_json(json.dumps(data))


def test_bound_values(trial):
    from collections import defaultdict

    group = defaultdict(list)
    bindings = lines(trial.root / "bindings.jsonl")
    assert len({b["id"] for b in bindings}) == len(bindings)
    evidence = {r.id: r for r in trial.iter_evidences()}
    for b in bindings:
        source = evidence[b["evidence_ids"][0]]
        assert source.quote[slice(*b["span"])] == b["raw"]
        assert all(
            evidence[i].document_sha256 == source.document_sha256
            for i in b["evidence_ids"]
        )
        assert b["scope"]["evidence_id"] in b["evidence_ids"]
        if source.unit_id.startswith("cc4"):
            group[int(b["unit_id"][-3:])].append(b)
    general, special = group[101]
    assert (
        special["priority_over"] == [general["id"]]
        and special["value"] == "9"
        and "1200" in special["condition"]
    )
    assert [(x["condition"], x["value"], x["modality"]) for x in group[113]] == [
        ("", None, "应"),
        ("两侧", "1.0", "宜"),
        ("同一侧", "0.5", None),
    ]
    assert group[76][0]["modality"] is None and group[76][0]["review"]
    assert [(x["subject"], x["reference"]) for x in group[56] if "reference" in x] == [
        ("焊缝长度、厚度、宽度等", "JTG/T 3660"),
        ("机械连接", "JGJ 107"),
    ]
    assert len(group[69]) == 6
    protection = group[69][-1]
    assert protection["value"] == "+10，-5" and protection["unit"] == "mm"
    p = protection["inspection"][0]
    assert p["stage"] == "混凝土浇筑前" and p["alternatives"] == [
        "钻孔法",
        "钢筋保护层测定仪",
    ]
    assert p["sampling"] == ["每模衬砌不少于两个断面", "每个断面不少于5点"]
    count = group[69][1]
    assert (
        count["value"] == "符合设计" and count["inspection"][0]["frequency"] == "全部"
    )
    joint = [x for x in group[126] if x["joint"] == "AND"]
    assert [x["value"] for x in joint] == ["设计厚度", "0.5倍设计厚度"]
    for j in joint:
        assert [
            (p["stage"], p["method"], p.get("condition"), p.get("minimum_lines"))
            for p in j["inspection"]
        ] == [
            ("立模后", "尺量", None, None),
            ("混凝土浇筑后", "地质雷达", "双车道", 3),
            ("混凝土浇筑后", "地质雷达", "三车道、四车道", 5),
        ]
    assert next(x for x in group[126] if "无空洞" in x["raw"])["polarity"] == "absence"
    assert [x["value"] for x in group[119] if x["parameter_or_action"] == "养护"] == [
        "7",
        "14",
        "14",
    ]
    assert (
        "裂缝" in group[122][0]["prevention_target"] and not group[122][0]["condition"]
    )


def test_relation_directions(trial):
    sk = trial.current_config("skeleton")
    cls = {c.id: c.label.split("（")[0] for c in sk.top_classes}
    pairs = {
        r.label: (cls[r.domain_class_ids[0]], cls[r.range_class_ids[0]])
        for r in sk.backbone_relations
    }
    assert pairs["使用设备"] == ("工序", "设备") and pairs["适用设备"] == (
        "要求",
        "设备",
    )
    assert pairs["检测对象"] == ("检验活动", "构件") and pairs["核查指标"] == (
        "检验活动",
        "指标",
    )
    assert pairs["规定"] == ("依据", "要求") and pairs["转引"] == ("要求", "依据")
    assert pairs["预防"] == pairs["处置"] == ("工序", "质量偏差")
    links = [r for r in lines(trial.root / "grounding.jsonl") if "range_anchors" in r]
    assert not any(
        r["unit_id"] in ("4e083948-037", "4e083948-125", "cc4aa4ac-043", "63b9166c-073")
        for r in links
    )
    assert not any(
        r["unit_id"] == "cc4aa4ac-126" and r["label"] == "可能出现" for r in links
    )
    assert {
        r["range_anchors"][0]
        for r in links
        if r["label"] == "导致"
        and "养护时长不足" in r["domain_anchors"][0]
        and r["case_id"].startswith("案例4")
    } == {"混凝土收缩开裂", "强度不足"}
    assert any(r["label"] == "前置于" and len(r["evidence_ids"]) == 7 for r in links)
    assert any(
        r["label"] == "处置" and r["domain_anchors"] == ["充填注浆"] for r in links
    )
    assert not any(
        r["label"] == "限定参数" and "不得重新" in r["domain_anchors"][0] for r in links
    )


def test_archive_io_allowlist(monkeypatch):
    from src.ontology.scope.archive import read_archive

    old = Path.open
    seen = []

    def guarded(path, *args, **kwargs):
        if path.name != "locations.json":
            assert path.name == "result.zip" or path.parent.name == "raw"
            assert any(
                d["document_id"] in path.parts or path.stem == d["document_id"]
                for d in PILOT
            )
            seen.append(str(path))
        return old(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    audit = []
    read_archive(CACHE, audit)
    assert len(seen) == 4 and seen == [a["path"] for a in audit]
    assert [a["sha256"] for a in audit] == [d["result_sha256"] for d in PILOT]


def test_disposable_import_and_diff(tmp_path):
    # Temporary S2 transaction only. No decisions in the delivery.
    root = tmp_path / "test-only"
    run(CACHE, root)
    repo = JsonlRepository(root)
    index = json.loads((root / "index.json").read_bytes())
    path = root / index["exports"]["xlsx"]
    book = load_workbook(path)
    for sheet in book:
        names = [c.value for c in sheet[1]]
        for row in list(sheet.rows)[1:]:
            if not row[0].value:
                continue
            row[names.index("decision")].value = "approved"
            row[names.index("reviewer")].value = "pytest-only"
        if sheet.title == "top_classes":
            sheet.cell(2, names.index("decision") + 1).value = "edited"
            sheet.cell(2, names.index("edited_definition") + 1).value = "pytest-only"
    book.save(path)
    book.close()
    with pytest.raises(ValueError, match="no core evidence"):
        apply_human_review(root, path)
    assert not list(repo.iter_reviews())
    book = load_workbook(path)
    blocked = json.loads((root / "consistency.json").read_bytes())[
        "blocked_without_core"
    ]
    for sheet in book:
        names = [c.value for c in sheet[1]]
        for row in list(sheet.rows)[1:]:
            if row[0].value in blocked:
                row[names.index("decision")].value = "rejected"
    book.save(path)
    book.close()
    apply_human_review(root, path)
    before = list(repo.iter_reviews())
    assert (
        before
        and repo.current_config("skeleton").top_classes[0].definition == "pytest-only"
    )
    versions = {p: p.read_bytes() for p in (root / "configs/versions").rglob("*.yaml")}
    with pytest.raises(ValueError, match="stale"):
        apply_human_review(root, root / index["exports"]["csv"])
    fresh = tmp_path / "redraft"
    run(CACHE, fresh, version="v0.8", previous=root)
    diff = lines(fresh / "prior_reviews.jsonl")
    assert len(diff) == len(before) and any(
        r["prior_decision"] == "edited" for r in diff
    )
    assert list(repo.iter_reviews()) == before and all(
        p.read_bytes() == blob for p, blob in versions.items()
    )
    assert not list(JsonlRepository(fresh).iter_reviews())


def test_delivery_invariants(trial):
    meta = json.loads((trial.root / "index.json").read_bytes())
    assert set(meta["release_blockers"]) == {
        "unfrozen_input",
        "trial_only_sources",
        "expert_review_pending",
        "no_holdout",
    }
    assert not meta["preview"]["complete_extraction"]
    assert (
        meta["corpus_digest"]
        == "38e311d5bcc5e9cd8d452d39145cc1e50355814ca53261a7baf2b888c4379f1b"
    )
    bindings = lines(trial.root / "bindings.jsonl")
    routes = {r["unit_id"]: r for r in lines(trial.root / "routes.jsonl")}
    rules = {r.id: r for r in trial.current_config("extraction_rules").rules}
    for b in bindings:
        row = routes[b["unit_id"]]
        assert b["id"] in row["binding_ids"]
        assert set(rules[row["rules"][0]].required_slots) <= b.keys()
        assert row["statement_status"] == "normative_source"
        if b["unit_id"] == "cc4aa4ac-119" and b["item"] == 6:
            assert b["logical_row"] == "3" and b["column"] == 3
        if b["unit_id"] == "4e083948-289" and b["parameter_or_action"] == "长度":
            assert b["verification"] == "reference_only"
    assert all(
        r["selection"] == "guaranteed"
        for u, r in routes.items()
        if u in {"cc4aa4ac-067", "cc4aa4ac-068", "cc4aa4ac-069"}
    )


@pytest.mark.parametrize("fresh", [True, False])
def test_disk_lite_redraft(trial, fresh):
    from src.ontology.scope import review_bridge as bridge

    lite = Lite.model_validate_json((trial.root / "o1_lite.trial.json").read_bytes())
    if fresh:
        raw, stats = bridge.read_archive(CACHE, [])
        memory = bridge.survey(raw, stats, lite.generated_at)
        assert memory == lite
        lite = memory
    brief = json.loads(Path(bridge.__file__).with_name("brief.json").read_bytes())
    scope = bridge.boundary(lite, brief, trial.current_config("scope").version)
    records = list(trial.iter_evidences())
    selected = list(bridge.select(scope, lite, records))
    _, bindings = bridge.preview(selected, lite)
    proposals = list(bridge.boundary_proposals(selected, lite))
    sk, trace = bridge.draft_skeleton(scope, lite, selected, bindings, proposals)
    rules = bridge.draft_rules(sk, lite)
    for cfg in (scope, sk, rules):
        assert cfg.config_digest == trial.current_config(cfg.config_kind).config_digest
    refs = [
        r
        for doc in PILOT
        for r in lite.normative_references[doc["document_id"]].candidates
    ]
    routes = lines(trial.root / "routes.jsonl")
    screen = list(bridge.screening(records, routes, bindings, trace))
    checks, summary = bridge.audit_modalities(records, screen, lite, bridge.MODAL)
    assert json.loads(json.dumps(summary)) == json.loads(
        (trial.root / "modality_summary.json").read_bytes()
    )
    for name, rows in (
        ("reference_audit", refs),
        ("screening", screen),
        ("modality_audit", json.loads(json.dumps(checks))),
        ("bindings", bindings),
        ("grounding", trace),
        ("boundary_proposals", proposals),
    ):
        assert rows == lines(trial.root / (name + ".jsonl"))


def test_equipment_recall_and_lists(trial):
    rows = {r["unit_id"]: r for r in lines(trial.root / "routes.jsonl")}

    def guide(n):
        return rows[f"4e083948-{n:03}"]

    for n in (62, 63, 64):
        assert guide(n)["selection"] == "guaranteed" and guide(n)["rules"] == [ORDER[2]]
    for n in (75, 76, 77, 113, 118, 351, 352, 363, 403):
        assert (
            guide(n)["use"] == "interface_context_only"
            and guide(n)["statement_status"] == "reference_only"
        )
    assert guide(287)["list_evidence_ids"] == [
        guide(n)["evidence_id"] for n in range(288, 299)
    ]
    for n in (269, 300, 327):
        assert guide(n)["statement_status"] == "none" and guide(n)["rules"] == [
            ORDER[3]
        ]
    lite = Lite.model_validate_json((trial.root / "o1_lite.trial.json").read_bytes())
    signals = lite.condition_exception_signals[guide(298)["document_sha256"]]
    assert guide(298)["unit_id"] not in signals["modality"]["可"]
    assert any(
        "不可控" in signal and guide(298)["unit_id"] in ids
        for signal, ids in signals["condition"].items()
    )
    terms = lite.condition_exception_signals[rows["cc4aa4ac-119"]["document_sha256"]][
        "condition"
    ]
    assert not any(
        "，" in signal for signal, ids in terms.items() if "cc4aa4ac-119" in ids
    )


def test_all_inspection_plans(trial):
    from collections import Counter

    trace = lines(trial.root / "grounding.jsonl")
    groups = Counter()
    for b in lines(trial.root / "bindings.jsonl"):
        for plan in b["inspection"]:
            groups[b["id"], plan["row"], plan.get("condition")] += 1
            if (
                b["unit_id"] in {"cc4aa4ac-093", "cc4aa4ac-095"}
                and b["parameter_or_action"] == "混凝土强度"
            ):
                assert plan["method"] is plan["frequency"] is None
                assert (
                    plan["reference"]["code"] == "JTG F80/1"
                    and plan["reference"]["raw_cells"][-1] == "附录D检查"
                )
            elif b["parameter_or_action"] == "衬砌背后密实状况":
                assert (
                    plan["locations"] == ["拱墙", "两拱腰", "边墙脚"]
                    and plan["frequency"] is None
                )
                assert "ambiguous_method_separator" in b["review"]
            else:
                assert (
                    plan["method"]
                    and plan["frequency"]
                    and "JTG" not in plan["frequency"]
                )
            if b["unit_id"] == "cc4aa4ac-127":
                assert all(
                    any(
                        t.get("binding_id") == b["id"]
                        and t["label"] == label
                        and t["range_evidence_id"] == b["subject_evidence_id"]
                        for t in trace
                    )
                    for label in ("适用构件", "检测对象")
                )
                assert "mm" not in b["value"]
    assert groups.total() == 25
    for label in ("检测对象", "核查指标", "绑定检验"):
        assert (
            Counter(
                (t["binding_id"], t["plan"]["row"], t["plan"].get("condition"))
                for t in trace
                if t["label"] == label
            )
            == groups
        )


def test_extended_examples(trial):
    bindings = lines(trial.root / "bindings.jsonl")

    def at(uid):
        return [b for b in bindings if b["unit_id"] == uid]

    assert {b["subject"] for b in at("4e083948-062")} == {
        "自行式液压二衬台车",
        "二衬养生台车",
        "自行式仰拱栈桥",
    }
    assert len(at("4e083948-063")) == 3
    (v,) = at("4e083948-064")
    assert (v["subject"], v["value"], v["comparator"], v["unit"]) == (
        "自行式液压二衬台车",
        "36",
        "≤",
        "V",
    )
    assert (
        at("cc4aa4ac-063")[0]["value"] == "50"
        and "1000" in at("cc4aa4ac-063")[0]["condition"]
    )
    assert {"2.0", "450×450"} <= {b["value"] for b in at("cc4aa4ac-087")}
    assert {"+10～0", "±50"} <= {b["value"] for b in at("cc4aa4ac-118")}
    t = at("cc4aa4ac-119")
    assert [(b["value"], b["time_origin"]) for b in t if b["unit"] == "h"] == [
        ("1", "拌和后的混凝土"),
        ("2", "拌和后的混凝土"),
    ]
    assert any(
        b.get("prerequisite", {}).get("logic") == "AND"
        and b["prerequisite"]["state"] == "未出浓浆"
        for b in t
    )
    assert any(
        b["unit"] == "MPa"
        and b["condition"] == "不承受荷载"
        and b["prerequisite"]["logic"] == "OR"
        for b in t
    )
    assert any(
        b["value"] == "±20" and b["object_detail"] == "施工缝、变形缝"
        for b in at("cc4aa4ac-126")
    )
    assert [b["value"] for b in at("4e083948-338")] == ["3", "0.3～0.5", "5", "7"]
    assert any(
        b["parameter_or_action"] == "预留注浆孔" and "不可控" in b["condition"]
        for b in at("4e083948-298")
    )
    assert any(
        b["modality"] == "可" and b["condition"] == "有条件的"
        for b in at("4e083948-122")
    )


def test_review_join(trial):
    import csv

    with (trial.root / "review_evidence.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        rows = list(csv.DictReader(stream))
    sk = trial.current_config("skeleton")
    assert {r["target_id"] for r in rows} == set(ORDER) | {
        c.id for c in sk.top_classes + sk.backbone_relations
    } | {d["document_id"] for d in PILOT}
    assert all(
        r["quote_preview"] and r["section_path"] and r["evidence_ids"] for r in rows
    )


def test_obligation_permission_and_locations(trial):
    bindings = lines(trial.root / "bindings.jsonl")
    trace = lines(trial.root / "grounding.jsonl")
    check, use = [b for b in bindings if b["unit_id"] == "4e083948-293"]
    assert (check["parameter_or_action"], check["modality"], check["condition"]) == (
        "验收",
        "应",
        "",
    )
    assert (use["parameter_or_action"], use["modality"], use["condition"]) == (
        "使用",
        "后方可",
        "合格",
    )
    assert (
        use["polarity"] == "conditional_permission"
        and use["prerequisite"]["action"] == "验收"
    )
    for b in (check, use):
        assert {
            tuple(t["range_anchors"])
            for t in trace
            if t.get("binding_id") == b["id"] and t["label"] in ("适用材料", "适用设备")
        } == {("台车",)}
        assert b["objects"][0]["role"] == "pending"
    permissions = [b for b in bindings if b["polarity"] == "conditional_permission"]
    assert len(permissions) == 4 and all(
        b["modality"].startswith("后") and b["prerequisite"] for b in permissions
    )
    assert {b["condition"] for b in permissions if b["unit_id"] == "cc4aa4ac-087"} == {
        "强度达到5 MPa",
        "强度达到设计强度的100 %",
    }
    assert (
        next(b for b in permissions if b["unit_id"] == "cc4aa4ac-119")["prerequisite"][
            "modality"
        ]
        == "应"
    )
    locations = {b["location"]: b for b in bindings if b.get("location")}
    assert set(locations) == {"边界轮廓线", "台车模板处", "每层工作窗处"}
    assert locations["台车模板处"]["subject"] == "注浆孔"
    assert all("object_role_unresolved" in b["review"] for b in locations.values())
    for t in trace:
        if t["label"] in ("适用设备", "使用设备") or t.get("role") == "设备":
            assert set(t.get("range_anchors", t.get("anchors", []))).isdisjoint(
                locations
            )
    (signed,) = [b for b in bindings if "ambiguous_signed_limit" in b["review"]]
    assert signed["value"] == "±50" and signed["comparator"] is None


def test_navigation_and_nested_lists(trial):
    rows = {r["unit_id"]: r for r in lines(trial.root / "routes.jsonl")}
    for n in (62, 65, 86, 89, 92, 94, 117, 121, 125):
        r = rows[f"cc4aa4ac-{n:03}"]
        assert r["rules"] == [ORDER[3]] and r["statement_status"] == "none"
        assert r["table_evidence_ids"] == [rows[f"cc4aa4ac-{n + 1:03}"]["evidence_id"]]
    assert rows["cc4aa4ac-068"]["rules"] == [ORDER[2]]
    assert rows["cc4aa4ac-068"]["table_evidence_ids"] == [
        rows["cc4aa4ac-069"]["evidence_id"]
    ]
    for n in (34, 45, 50, 52, 54):
        assert rows[f"1b6a1e6d-{n:03}"]["statement_status"] == "none"
    for root, heading, last in ((287, 292, 298), (316, 319, 322)):
        (group,) = rows[f"4e083948-{root}"]["list_groups"]
        assert group["evidence_id"] == rows[f"4e083948-{heading}"]["evidence_id"]
        assert group["children"] == [
            rows[f"4e083948-{i}"]["evidence_id"] for i in range(heading + 1, last + 1)
        ]
    for n in (309, 330, 385):
        r = rows[f"4e083948-{n}"]
        assert r["list_evidence_ids"] and r["statement_status"] == "none"


def test_all_unit_screen(trial):
    from src.ontology.scope.screening import summarize

    screen = lines(trial.root / "screening.jsonl")
    evidence = {e.id: e for e in trial.iter_evidences()}
    assert len(screen) == len(evidence) == 737 and {
        r["evidence_id"] for r in screen
    } == set(evidence)
    summary = json.loads((trial.root / "screening_summary.json").read_bytes())
    assert summarize(screen) == summary
    assert summary["checks"]["permission"]["matches"] == 11
    for r in screen:
        e = evidence[r["evidence_id"]]
        for category in r["hits"].values():
            assert all(
                e.quote[slice(*m["span"])] == m["raw"] for m in category["matches"]
            )
    lite = Lite.model_validate_json((trial.root / "o1_lite.trial.json").read_bytes())
    for uid in (
        "cc4aa4ac-026",
        "4e083948-022",
        "4e083948-053",
        "4e083948-156",
        "4e083948-406",
        "1b6a1e6d-060",
    ):
        assert all(
            uid not in g["modality"].get("应", [])
            for g in lite.condition_exception_signals.values()
        )
    assert all(
        "当及时" not in g["condition"]
        for g in lite.condition_exception_signals.values()
    )


def test_review_export_distinct_plans(trial):
    import csv

    meta = json.loads((trial.root / "index.json").read_bytes())
    workbook = load_workbook(trial.root / meta["exports"]["xlsx"], read_only=True)
    targets = set()
    for sheet in workbook:
        with (trial.root / meta["exports"]["csv"] / (sheet.title + ".csv")).open(
            encoding="utf-8-sig", newline=""
        ) as stream:
            csv_rows = [r for r in csv.reader(stream) if r and r[0]]
        assert csv_rows == [
            [str(c or "") for c in row] for row in sheet.values if row[0]
        ]
        assert all(not row[csv_rows[0].index("decision")] for row in csv_rows[1:])
        targets.update(r[0] for r in csv_rows[1:])
    workbook.close()
    with (trial.root / meta["review_evidence"]).open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        rows = list(csv.DictReader(stream))
    assert len({tuple(r.values()) for r in rows}) == len(rows)
    assert {r["target_id"] for r in rows} == targets
    plans = {
        (b["id"], str(n)): p
        for b in lines(trial.root / "bindings.jsonl")
        for n, p in enumerate(b["inspection"], 1)
    }
    ids = {e.id for e in trial.iter_evidences()}
    assert all(set(r["evidence_ids"].split(",")) <= ids for r in rows)
    for key in ("检测对象", "核查指标", "绑定检验", ORDER[0]):
        subset = [
            r
            for r in rows
            if (r["label"] == key or r["target_id"] == key) and r["plan_no"]
        ]
        assert len(subset) == len(plans) == 25
        assert {
            (r["binding_id"], r["plan_no"]): json.loads(r["plan"]) for r in subset
        } == plans
    uses = [r for r in rows if r["unit_id"] == "4e083948-293" and r["action"] == "使用"]
    assert uses and all(r["modality"] == "后方可" for r in uses)


def test_preview_does_not_depend_on_unit_numbers(trial):
    from src.ontology.scope import review_bridge as bridge

    lite = Lite.model_validate_json((trial.root / "o1_lite.trial.json").read_bytes())
    records = [
        e.model_copy(
            update={"unit_id": e.unit_id[:-3] + f"{999 - int(e.unit_id[-3:]):03d}"}
        )
        for e in trial.iter_evidences()
    ]
    stats = {
        k: {"image": q.image, "equation": q.equation}
        for k, q in lite.parse_quality.items()
    }
    changed = bridge.survey(records, stats, lite.generated_at)
    brief = json.loads(Path(bridge.__file__).with_name("brief.json").read_bytes())
    scope = bridge.boundary(changed, brief, trial.current_config("scope").version)
    selected = list(bridge.select(scope, changed, records))
    _, new = bridge.preview(selected, changed)

    def semantic(rows):
        return [
            {
                k: v
                for k, v in r.items()
                if k not in {"id", "unit_id", "priority_over", "joint_group"}
            }
            for r in rows
        ]

    assert semantic(new) == semantic(lines(trial.root / "bindings.jsonl"))


def test_literal_modality_census(trial):
    from collections import Counter

    data = lines(trial.root / "modality_audit.jsonl")
    summary = json.loads((trial.root / "modality_summary.json").read_bytes())
    records = {e.unit_id: e for e in trial.iter_evidences()}
    ying = {
        (uid, i)
        for uid, e in records.items()
        for i, c in enumerate(e.quote)
        if c == "应"
    }
    assert len(ying) == 373
    assert Counter(
        (r["unit_id"], r["span"][0]) for r in data if r["anchor"] == "应"
    ) == Counter(ying)
    assert summary["ying"]["units"] == 248
    assert summary["ying"]["reading"] == {
        "单用": 311,
        "待审": 1,
        "否定": 37,
        "复合": 4,
        "词内": 20,
    }
    assert summary["overall"]["after_check"] == {"一致": len(data)}
    assert summary["overall"]["before_check"] == {
        "误计": 4,
        "漏计": 4,
        "错词": 1,
        "一致": len(data) - 9,
    }
    assert {
        doc[:8]: (g["anchors"], g["after"].get("应", 0))
        for doc, g in summary["ying_by_document"].items()
    } == {
        "cc4aa4ac": (59, 46),
        "4e083948": (277, 239),
        "1b6a1e6d": (3, 0),
        "63b9166c": (34, 27),
    }
    assert {
        (u, start, b, a) for u, (start, _), b, a in summary["changes"] if a == "应"
    } == {
        ("cc4aa4ac-123", 459, None, "应"),
        ("4e083948-313", 10, None, "应"),
        ("4e083948-208", 12, None, "应"),
    }
    assert {(u, b, a) for u, _, b, a in summary["changes"] if a != "应"} == {
        ("4e083948-048", "宜", None),
        ("4e083948-096", "宜", None),
        ("4e083948-254", "宜", None),
        ("63b9166c-063", "不得", None),
        ("63b9166c-047", "应", "应当"),
        ("4e083948-149", None, "禁止"),
    }
    assert Counter(u for u, _, _ in summary["pending"]) == {
        "4e083948-393": 1,
        "4e083948-397": 2,
    }
    for r in data:
        e = records[r["unit_id"]]
        assert e.id == r["evidence_id"] and e.quote[slice(*r["span"])] == r["anchor"]
    screen = {r["unit_id"]: r for r in lines(trial.root / "screening.jsonl")}
    for uid, n in [
        ("cc4aa4ac-123", 5),
        ("4e083948-313", 4),
        ("4e083948-208", 1),
        ("1b6a1e6d-001", 0),
        ("1b6a1e6d-035", 0),
        ("63b9166c-053", 0),
    ]:
        assert screen[uid]["modality_signals"].count("应") == n


def test_secondary_review_leads(trial):
    screen = {r["unit_id"]: r for r in lines(trial.root / "screening.jsonl")}
    for n, condition in [(279, "若有松动"), (122, "有条件的"), (337, "台车作业行走时")]:
        r = screen[f"4e083948-{n}"]
        assert condition in r["condition_signals"]
        assert (condition in r["stage_signals"]) == (n == 337)
    locations = screen["4e083948-297"]["hits"]["location"]["matches"]
    assert [(m["span"], m["handling"]) for m in locations] == [
        ([7, 8], "location_separated"),
        ([53, 55], "review_context"),
    ]
    routes = {r["unit_id"]: r for r in lines(trial.root / "routes.jsonl")}
    for uid in ["cc4aa4ac-031", "4e083948-028"]:
        assert (
            routes[uid]["terminology_intro"]
            and routes[uid]["statement_status"] == "none"
        )


def test_reference_inventory(trial):
    import re
    from collections import Counter

    records = {e.unit_id: e for e in trial.iter_evidences()}
    refs = lines(trial.root / "reference_audit.jsonl")
    summary = json.loads((trial.root / "reference_summary.json").read_bytes())
    assert summary["units"] == len(records) == 737
    assert summary["other_collections"] == "unknown"
    assert len(refs) == 52 and len(summary["missing_from_corpus"]) == 12
    assert Counter(r["status"] for r in refs) == {
        "self": 9,
        "excluded": 7,
        "unknown": 5,
        "missing": 31,
    }
    # A broader literal prefix sweep, without the production grammar or title linker.
    starts = {
        (uid, m.start())
        for uid, e in records.items()
        for m in re.finditer(r"DB|JTG|JGJ|GB/|TB(?= )|Q/CR|(?<=/)J ", e.quote)
    }
    assert starts == {
        (r["source_unit_id"], r["span"][0])
        for r in refs
        if r["kind"] not in {"title_only", "nonstandard_document"}
    }
    for r in refs:
        e = records[r["source_unit_id"]]
        assert e.quote[slice(*r["span"])] == r["raw"]
        assert (
            e.locator.model_dump(mode="json") == r["locator"]
            and r["evidence_id"] == e.id
        )
        assert r["fact_status"] == e.fact_status and r["reason"]
        if r["ref_title"]:
            assert r["ref_title"] in records[r["title_source_unit_id"]].quote
        if r["status"] == "missing":
            assert (
                r["in_corpus"] is False
                and r["canonical"] in summary["missing_from_corpus"]
            )
        elif r["status"] == "self":
            assert r["in_corpus"] is True and r["canonical"] in summary["inventory"]
        else:
            assert r["in_corpus"] is None
    assert {r["source_unit_id"] for r in refs if r["status"] == "unknown"} == {
        "cc4aa4ac-129",
        "cc4aa4ac-130",
        "cc4aa4ac-131",
        "63b9166c-020",
        "63b9166c-046",
    }
    by_unit = {r["source_unit_id"]: r for r in refs}
    assert by_unit["cc4aa4ac-002"]["kind"] == "fragment"
    assert (
        by_unit["4e083948-440"]["canonical"]
        == by_unit["4e083948-002"]["canonical"]
        == "DB62/T4970-2024"
    )
    assert by_unit["4e083948-047"]["title_source_unit_id"] == "4e083948-023"
    assert by_unit["cc4aa4ac-132"]["canonical"] == "Q/CR9604-2015"
    data = json.loads((trial.root / "o1_lite.trial.json").read_bytes())
    groups = data["normative_references"]
    external = [r for g in groups.values() for r in g["citations"]]
    assert len(external) == 31 and all(r["ref_title"] for r in external)
    assert {r["source_unit_id"] for r in external if r["zone"] == "normative_refs"} == {
        *(f"cc4aa4ac-{n:03}" for n in range(27, 30)),
        *(f"4e083948-{n:03}" for n in range(23, 27)),
    }
    assert not any("DB" in k for g in groups.values() for k in g["missing_from_corpus"])
    b = PILOT[1]["document_id"]
    assert groups[b]["missing_from_corpus"].count("JGJ46") == 1
    signals = data["condition_exception_signals"][b]
    assert signals["condition"]["如有偏差"] == ["4e083948-143"]
    for k in ["速凝剂管路堵塞时", "松开连接螺母时"]:
        assert signals["condition"][k] == ["4e083948-216"]
    assert "4e083948-020" in signals["exception"]["除盾构和TBM外"]
    groups[b]["missing_from_corpus"].append("DB62/T4970-2024")
    with pytest.raises(ValidationError):
        Lite.model_validate_json(json.dumps(data))


def test_review_delivery(trial):
    from collections import defaultdict

    notices = lines(trial.root / "review_notices.jsonl")
    messages = defaultdict(list)
    candidates = defaultdict(list)
    for r in lines(trial.root / "reference_audit.jsonl"):
        candidates[r["source_unit_id"]].append(r)
    for n in notices:
        messages[n["unit_id"]].append(n["message"])
    assert len(notices) == len({n["message"] for n in notices}) == 121
    assert {n["unit_id"] for n in notices if n["category"] == "表结构待核"} == {
        e.unit_id for e in trial.iter_evidences() if e.table_context
    }
    assert {
        (n["unit_id"], tuple(n["span"]), n["reason"])
        for n in notices
        if n["category"] == "上下文待核"
    } == {
        (s["unit_id"], tuple(m["span"]), name)
        for s in lines(trial.root / "screening.jsonl")
        for name, g in s["hits"].items()
        for m in g["matches"]
        if m["handling"] == "review_context"
    }
    pending = {
        (n["unit_id"], tuple(n["span"]))
        for n in notices
        if n["category"] == "强弱词待审"
    }
    assert pending == {
        ("4e083948-393", (10, 11)),
        ("4e083948-397", (2, 3)),
        ("4e083948-397", (19, 20)),
    }
    assert {
        (n["unit_id"], tuple(n["span"])) for n in notices if n["category"] == "引用待核"
    } == {
        (u, tuple(r["span"]))
        for u, items in candidates.items()
        for r in items
        if r["status"] == "unknown"
    }
    assert {n["binding_id"] for n in notices if n["binding_id"]} == {
        b["id"] for b in lines(trial.root / "bindings.jsonl") if b["review"]
    }
    routes = lines(trial.root / "routes.jsonl")
    for row, s in zip(routes, lines(trial.root / "screening.jsonl"), strict=True):
        uid = row["unit_id"]
        assert row["needs_review"] == bool(messages[uid])
        assert row["review_notices"] == messages[uid] and set(messages[uid]) <= set(
            s["review"]
        )
        if uid in {"4e083948-393", "4e083948-397"}:
            assert (
                row["statement_status"] == "reference_only" and not row["binding_ids"]
            )
    with (trial.root / "review_evidence.csv").open(
        encoding="utf-8-sig", newline=""
    ) as f:
        evidence = list(csv_reader.DictReader(f))
    targets = defaultdict(set)
    for row in evidence:
        uid = row["unit_id"]
        targets[row["target_id"]].add(uid)
        assert json.loads(row["unit_notices"] or "[]") == messages[uid]
        assert all(m in row["review"] for m in messages[uid])
        assert json.loads(row["reference_candidates"] or "[]") == candidates[uid]
    # Independently reconstruct primary target links. Never follow auxiliary evidence IDs.
    expected = defaultdict(set)
    for r in routes:
        for target in [r["document_sha256"], *r["rules"]]:
            expected[target].add(r["unit_id"])
    for t in lines(trial.root / "grounding.jsonl"):
        expected[t["target"]].add(t["unit_id"])
    assert targets == expected
    assert set().union(*targets.values()) == {r["unit_id"] for r in routes}
    index = json.loads((trial.root / "index.json").read_bytes())
    book = load_workbook(trial.root / index["exports"]["xlsx"], read_only=True)
    checked = set()
    snapshot = json.loads(
        (trial.root / index["exports"]["csv"] / "batch.json").read_bytes()
    )
    assert snapshot == json.loads(
        ((trial.root / index["exports"]["xlsx"]).parent / "batch.json").read_bytes()
    )
    assert set(book.sheetnames) == set(snapshot["sheets"])
    for name in book.sheetnames:
        with (trial.root / index["exports"]["csv"] / (name + ".csv")).open(
            encoding="utf-8-sig", newline=""
        ) as f:
            exported = list(csv_reader.reader(f))
        assert [
            [v or "" for v in row] for row in book[name].values if row[0]
        ] == exported
        col = exported[0].index("[只读]details")
        assert [row[: col + 1] for row in exported[1:]] == snapshot["sheets"][name]
        for row in exported[1:]:
            ids = targets[row[0]]
            checked.add(row[0])
            details = json.loads(row[col])
            assert fingerprint(details) == row[1]
            assert sorted(details.get("review_notices", [])) == sorted(
                m for uid in ids for m in messages[uid]
            )
            expected_refs = []
            for uid in ids:
                for r in candidates[uid]:
                    loc = r["locator"].get("block_path") or r["locator"]["self_ref"]
                    start, end = r["span"]
                    expected_refs.append(
                        f"{uid} {loc} [{start},{end}) {r['raw']} → {r['canonical']} {r['status']} {r['reason']}"
                    )
            assert sorted(details.get("reference_candidates", [])) == sorted(
                expected_refs
            )
            for field in ("review_notices", "reference_candidates"):
                assert details.get(field, []) == snapshot["coverage"][field].get(
                    row[0], []
                )
    for field in ("review_notices", "reference_candidates"):
        assert set(snapshot["coverage"][field]) <= checked
    book.close()
    assert set(targets) == checked and len(checked) == 37


def test_legacy_lite_shape_preserves_fingerprint(trial):
    data = json.loads((trial.root / "o1_lite.trial.json").read_bytes())
    for group in data["normative_references"].values():
        group.pop("candidates")
        group.pop("corpus_scope")
    old = Lite.model_validate_json(json.dumps(data))
    assert fingerprint(old.model_dump(mode="json")) == fingerprint(data)
    next(iter(data["normative_references"].values())).update(
        corpus_scope="four_pinned_archives_only",
        candidates=[],
        citations=[],
        missing_from_corpus=[],
    )
    with pytest.raises(ValidationError, match="mixed reference"):
        Lite.model_validate_json(json.dumps(data))


def test_rule_coverage_from_archived_html(trial):
    """No product risk flag, table parser, coverage helper or notice as the oracle."""
    import re
    from collections import Counter

    records = {e.unit_id: e for e in trial.iter_evidences()}
    routes = {r["unit_id"]: r for r in lines(trial.root / "routes.jsonl")}
    assert records.keys() == routes.keys()
    risks = {
        uid
        for uid, e in records.items()
        if re.search(r"<table\b", e.source_text, re.IGNORECASE)
        and (
            not re.search(r"<th\b", e.source_text, re.IGNORECASE)
            or "（续）" in e.source_text
        )
    }
    assert len(risks) == 29
    appendix = {uid for uid in risks if records[uid].source_text.startswith("表A.")}
    assert appendix == {
        f"4e083948-{i}" for i in (425, 427, 428, 430, 433, 435, 436, 438)
    }
    for uid in appendix:
        row = routes[uid]
        assert (
            row["selection"] == "context"
            and row["statement_status"] == "reference_only"
        )
        assert row["rules"] == ["R4_open_fallback"]
    assert len([uid for uid in risks if not routes[uid]["rules"]]) == 5
    index = json.loads((trial.root / "index.json").read_bytes())
    batch = json.loads(
        (trial.root / index["exports"]["csv"] / "batch.json").read_bytes()
    )
    rules = {
        r[0]: json.loads(r[8]) for r in batch["sheets"]["extraction_rules_preview"]
    }
    coverage = json.loads((trial.root / "coverage.json").read_bytes())
    assert set(coverage) == {e.document_sha256 for e in records.values()}
    for key, doc in coverage.items():
        units = {uid for uid, e in records.items() if e.document_sha256 == key}
        assert doc["units"] == len(units)
        assert doc["selection"] == Counter(routes[uid]["selection"] for uid in units)
        assert doc["routed"] == sum(bool(routes[uid]["rules"]) for uid in units)
        assert doc["mixed"] == sum(len(routes[uid]["rules"]) > 1 for uid in units)
        assert doc["sections"] == len({records[uid].section_path for uid in units})
        assert doc["tables_to_review"] == len(risks & units)
        for rule, details in rules.items():
            selected = {uid for uid in units if rule in routes[uid]["rules"]}
            expected = selected & risks
            assert doc["rules"][rule] == len(selected)
            assert details["coverage"] == batch["coverage"][rule]
            assert details["coverage"][key[:8]] == {
                "units": len(selected),
                "sections": len({records[uid].section_path for uid in selected}),
                "table_risks": len(expected),
            }
            listed = [
                msg.split()[0]
                for msg in details.get("review_notices", [])
                if " 表结构待核 " in msg and msg.split()[0] in units
            ]
            assert sorted(listed) == sorted(expected)
    assert rules["R4_open_fallback"]["coverage"]["4e083948"] == {
        "units": 176,
        "sections": 57,
        "table_risks": 8,
    }


def test_repaired_outline_and_local_readings(trial):
    routes = {r["unit_id"]: r for r in lines(trial.root / "routes.jsonl")}
    evidence = {e.unit_id: e for e in trial.iter_evidences()}

    def guide(n):
        return routes[f"4e083948-{n:03}"]

    for start, end, num in [(114, 118, 7), (119, 125, 8), (126, 129, 9)]:
        e = evidence[guide(start)["unit_id"]]
        assert e.unit_kind == "heading" and e.quote.startswith(f"6.3.{num} ")
        assert all(
            guide(n)["section_path"][-1] == e.quote for n in range(start, end + 1)
        )
        assert evidence[guide(end)["unit_id"]].quote.startswith(f"表{num - 1} ")
    assert guide(129)["rules"] == []
    assert "焊接缝焊接" in evidence[guide(116)["unit_id"]].quote
    assert guide(292)["section_path"] == guide(298)["section_path"]
    screen = {r["unit_id"]: r for r in lines(trial.root / "screening.jsonl")}
    for n, trigger, action in [
        (187, "钢拱架安装基底高程不足时", "采用混凝土垫块铺垫"),
        (214, "需要增、减风量和速凝剂用量时", "应及时通知喷射机操作人员"),
        (283, "汽车通过仰拱栈桥时", "栈桥下方施工人员应躲避"),
        (284, "车辆通过栈桥时", "速度不得大于5 km/h"),
    ]:
        row = guide(n)
        (reading,) = row["local_readings"]
        assert trigger in screen[row["unit_id"]]["condition_signals"]
        assert (reading["condition"], reading["action"]) == (trigger, action)
        assert row["rules"] == [ORDER[3 if n < 250 else 2]]
    assert guide(187)["local_readings"][0]["modality"] is None
    assert guide(214)["local_readings"][0]["stage"] == "在喷射过程中"
    assert guide(284)["local_readings"][0]["limit"] == ["≤", "5", "km/h"]
    assert [m["permission"] for m in guide(397)["local_readings"]] == [False, False]
    assert "应，及时" in guide(393)["local_readings"][0]["raw"]
    for row in routes.values():
        for item in row["local_readings"]:
            assert evidence[row["unit_id"]].quote[slice(*item["span"])] == item["raw"]


def test_source_restrictions_and_conflicts(trial):
    report = json.loads((trial.root / "consistency.json").read_bytes())
    assert set(report["blocked_without_core"].values()) == {
        "前置于",
        "导致",
        "伴随",
        "具备",
    }
    assert len(report["support"]) == 37
    assert {
        frozenset(b["unit_id"] for b in rows)
        for rows in report["conflicts_pending"].values()
    } == {
        frozenset(["cc4aa4ac-119", "cc4aa4ac-122", "4e083948-333", "4e083948-338"]),
        frozenset(["4e083948-291", "4e083948-298"]),
    }
    trace = lines(trial.root / "grounding.jsonl")
    (anchor,) = [
        r for r in trace if r["label"] == "使用材料" and r["source_grade"] == "core"
    ]
    assert (
        anchor["raw"] == "超挖部分可采用同等级混凝土填充"
        and anchor["condition"] == "超挖部分"
    )
    assert not any(
        r["label"] == "适用构件" and "截面积" in str(r["range_anchors"]) for r in trace
    )
    checks = {r["unit_id"]: r for r in lines(trial.root / "case_checks.jsonl")}
    assert checks["63b9166c-070"]["currency_pending"]
    assert checks["63b9166c-070"]["date_unit"] == "63b9166c-056"
    assert len(checks["63b9166c-046"]["checks"]) == 2
    assert len(checks["63b9166c-020"]["checks"]) == 1


def test_consistency_negative_controls(trial):
    from src.ontology.scope.consistency import reconcile

    root = trial.root
    index = json.loads((root / "index.json").read_bytes())
    counts = json.loads((root / index["exports"]["csv"] / "batch.json").read_bytes())[
        "coverage"
    ]
    coverage = json.loads((root / "coverage.json").read_bytes())
    routes = lines(root / "routes.jsonl")
    trace = lines(root / "grounding.jsonl")

    def check():
        reconcile(
            root,
            list(trial.iter_evidences()),
            routes,
            trace,
            trial.current_config("skeleton"),
            counts,
            lines(root / "bindings.jsonl"),
            coverage,
        )

    check()
    counts["R3_table"]["4e083948"]["sections"] = 1
    with pytest.raises(ValueError, match="rule statistics"):
        check()
    counts["R3_table"]["4e083948"]["sections"] = 3
    missing = trace.pop()
    with pytest.raises(ValueError, match="evidence links"):
        check()
    trace.append(missing)
    next(r for r in routes if r["source_grade"] == "risk_cq_only")["rules"] = [
        "R2_normative_clause"
    ]
    with pytest.raises(ValueError, match="restricted evidence"):
        check()
