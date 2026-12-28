"""Independent, closed-world citation rules for the five reviewed clauses only."""

from collections import Counter, defaultdict
from functools import cache

from .builder import LOCKED_5_CQS, SamodBatch1Bundle
from .models import ProvenanceRef, elem_iri, make_id
from .source_lock import BRANCH_IDS, ENTITIES, PROPERTIES, SOURCES

CQ_IDS = {code: cq for _, code, cq, *_ in LOCKED_5_CQS}


def citation(code, start, end):
    ev = SOURCES[code]
    return ProvenanceRef(
        evidence_id=ev.id,
        standard_code=ev.standard_code,
        unit_id=ev.unit_id,
        clause_no=ev.clause_no,
        section_path=ev.section_path,
        physical_page=ev.locator.physical_page,
        block_path=ev.locator.block_path,
        bbox=ev.locator.bbox,
        span=(start, end),
        quote_excerpt=ev.source_text[start:end],
    )


class Clause:
    """Each node owns a physical span. Edges name the role supplying their citation."""

    def __init__(self, code):
        self.code = code
        self.nodes = {}
        self.facts = {}
        self.branches = {}
        self.values = {}
        self.targets = {}
        ev = SOURCES[code]
        self.node(
            "clause",
            f"{ev.standard_code} §{ev.clause_no}",
            0,
            len(ev.source_text),
            standardCode=ev.standard_code,
            clauseNo=ev.clause_no,
        )

    def node(self, role, label, start, end, **values):
        eid = ENTITIES[label][0]
        ref = citation(self.code, start, end)
        self.nodes[role] = (eid, ref)
        self.values[role] = values
        for pred, value in values.items():
            pid, xsd = PROPERTIES[pred]
            self.facts["datatype", eid, pid, None, value, xsd] = ref

    def edge(self, subject, predicate, target, *, cite=None):
        self.targets[subject, predicate] = target
        sid = self.nodes[subject][0]
        oid = self.nodes[target][0]
        self.facts["object", sid, PROPERTIES[predicate][0], oid, None, None] = (
            self.nodes[cite or target][1]
        )

    def requirement(
        self, label, start, end, level, raw, polarity="positive", branch=1, **values
    ):
        role = "req" if branch == 1 else "special"
        self.node(
            role,
            label,
            start,
            end,
            modalityLevel=level,
            modalityRaw=raw,
            polarity=polarity,
            **values,
        )
        self.edge("clause", "prescribes", role)
        self.branches[branch] = self.nodes[role]

    def matches_branch(self, cn, branch):
        req = "req" if branch == 1 else "special"
        role = self.targets.get((req, "hasOperatingCondition"))
        cond = self.values.get(role, {})
        values = self.values[req]
        target = next(
            self.targets[req, p]
            for p in ("appliesToEquipment", "recommendsEquipment", "constrainsProcess")
            if (req, p) in self.targets
        )
        if (
            cn.target_subject_elem_id != self.nodes[target][0]
            or cn.target_parameter_elem_id != self.nodes.get("parameter", (None,))[0]
            or cn.priority_over_node_ids
            != ((BRANCH_IDS[self.code, 1],) if branch != 1 else ())
            or cn.condition_kind != cond.get("conditionKind", "unconditional")
            or cn.condition_raw != cond.get("conditionRaw", "无附加条件")
            or cn.condition_logic_status != cond.get("conditionLogicStatus", "NONE")
            or cn.modality_level != values["modalityLevel"]
            or cn.modality_raw != values["modalityRaw"]
            or cn.polarity != values["polarity"]
        ):
            return False
        limit = self.values.get(self.targets.get((req, "hasQuantityLimit")))
        if not limit:
            return cn.limit_spec is None
        ls = cn.limit_spec
        return (
            ls is not None
            and ls.comparator == limit["comparator"]
            and ls.kind == ("range_closed" if "minValue" in limit else "upper_bound")
            and ls.comparator_raw == limit["comparatorRaw"]
            and ls.raw_text == limit["valueRaw"]
            and ls.unit == limit["unit"]
            and ls.numeric_value == limit.get("numericValue")
            and ls.min_value == limit.get("minValue")
            and ls.max_value == limit.get("maxValue")
        )


@cache
def rules():
    """Half-open offsets in the archived blocks, independent of builder output and ordering."""
    hose = Clause("A112")
    hose.requirement(
        "软管口与浇筑面垂直距离上限要求（§7.2.9）", 17, 41, "recommended", "宜"
    )
    hose.node("process", "拱墙混凝土浇筑", 17, 41)
    hose.node("equipment", "输送管端部软管", 14, 16)
    hose.node("parameter", "软管口与浇筑面垂直距离", 17, 28)
    hose.node("hazard", "混凝土拌合物直接冲击防水板", 42, 57)
    hose.node("board", "防水板", 54, 57)
    hose.node(
        "condition",
        "拱墙衬砌软管浇筑常规条件",
        17,
        41,
        conditionKind="unconditional",
        conditionRaw="无附加条件",
        conditionLogicStatus="NONE",
        isQuarantinedException=False,
    )
    hose.node(
        "limit",
        "2.2 m 以内（<= 2.2 m）",
        33,
        41,
        comparator="<=",
        comparatorRaw="以内",
        numericValue=2.2,
        unit="m",
        valueRaw="2.2 m 以内",
    )
    hose.edge("req", "constrainsProcess", "process")
    hose.edge("req", "appliesToEquipment", "equipment", cite="clause")
    hose.edge("req", "constrainsParameter", "parameter")
    hose.edge("req", "hasOperatingCondition", "condition")
    hose.edge("req", "hasQuantityLimit", "limit")
    hose.edge("req", "protectsComponent", "board", cite="hazard")
    hose.edge("hazard", "endangersComponent", "board", cite="hazard")

    mix = Clause("A111")
    mix.requirement(
        "拱墙混凝土配合比同时加入掺和料与外加剂要求（§7.2.8）",
        6,
        35,
        "recommended",
        "宜",
        coAdditionSemantics="simultaneous_co_addition",
    )
    mix.node("process", "拱墙混凝土配合比设计", 6, 16)
    mix.edge("req", "constrainsProcess", "process")
    for name, start, end, example in (
        ("硅粉等掺和料", 21, 27, "硅粉等"),
        ("减水剂等外加剂", 28, 35, "减水剂等"),
    ):
        mix.node(name, name, start, end, representativeExampleRaw=example)
        mix.edge("req", "coRequiresMaterial", name)

    cart = Clause("A045")
    cart.requirement(
        "二次衬砌混凝土施工推荐采用整体衬砌台车要求（§4.4）",
        13,
        37,
        "recommended",
        "宜",
    )
    cart.node("process", "二次衬砌混凝土施工", 4, 13)
    cart.edge("req", "constrainsProcess", "process")
    cart.node("cart", "整体衬砌台车", 31, 37)
    cart.edge("req", "recommendsEquipment", "cart", cite="req")
    for name, start, end in (("全液压自动行走", 16, 23), ("满足分仓布料", 24, 30)):
        cart.node(name, name, start, end)
        cart.edge("cart", "hasCapability", name)

    length = Clause("A101")
    length.requirement(
        "拱墙衬砌模板台车一般工况长度要求（§7.2.1 分支 1）",
        6,
        29,
        "unspecified",
        "一般为",
    )
    length.requirement(
        "拱墙衬砌模板台车特殊工况长度边界（§7.2.1 分支 2·隔离待裁定）",
        30,
        65,
        "prohibited",
        "不应",
        "prohibition_isolated_pending",
        branch=2,
    )
    length.node("equipment", "拱墙衬砌模板台车", 6, 14)
    length.node("parameter", "拱墙衬砌模板台车的长度", 6, 17)
    length.node(
        "general",
        "一般工况（§7.2.1）",
        6,
        29,
        conditionKind="general",
        conditionRaw="一般",
        conditionLogicStatus="SINGLE",
        isQuarantinedException=False,
    )
    length.node(
        "range",
        "9 m～12 m（一般工况区间）",
        21,
        29,
        comparator="range_closed",
        comparatorRaw="～",
        minValue=9,
        maxValue=12,
        unit="m",
        valueRaw="9 m～12 m",
    )
    condition = "黄土隧道及平曲线半径小于 1200 m 的隧道"
    length.node(
        "isolated",
        condition + "（待裁定隔离边界）",
        30,
        53,
        conditionKind="special_isolated",
        conditionRaw=condition,
        conditionLogicStatus="AMBIGUOUS_PENDING",
        isQuarantinedException=True,
    )
    length.node(
        "ceiling",
        "不应大于 9 m（特殊工况隔离限值）",
        57,
        65,
        comparator="<=",
        comparatorRaw="不应大于",
        numericValue=9,
        unit="m",
        valueRaw="不应大于 9 m",
    )
    for req, cond, limit in (
        ("req", "general", "range"),
        ("special", "isolated", "ceiling"),
    ):
        length.edge(req, "appliesToEquipment", "equipment")
        length.edge(req, "constrainsParameter", "parameter")
        length.edge(req, "hasOperatingCondition", cond)
        length.edge(req, "hasQuantityLimit", limit)
    length.edge("special", "priorityOver", "req", cite="special")

    steel = Clause("A057")
    steel.requirement(
        "钢筋安装过程中应防止划伤、刺破、烧伤防水板约束（§5.2.5）",
        13,
        27,
        "required",
        "应",
        "preventive_mandatory",
    )
    steel.node("board", "防水板", 24, 27)
    steel.node("process", "钢筋安装", 6, 10)
    steel.edge("req", "constrainsProcess", "process")
    steel.edge("req", "protectsComponent", "board")
    for hazard, start in (("划伤", 16), ("刺破", 19), ("烧伤", 22)):
        steel.node(hazard, hazard, start, start + 2)
        steel.edge("req", "preventsHazard", hazard)
        steel.edge(hazard, "endangersComponent", "board", cite=hazard)
    return {c.code: c for c in (hose, mix, cart, length, steel)}


@cache
def _fact_index():
    expected = {}
    identities = {}
    for code, clause in rules().items():
        for key, ref in clause.facts.items():
            expected[key] = (code, ref)
            _, subject, predicate, obj, value, xsd = key
            tail = (obj,) if obj else (str(value), xsd)
            identities[make_id("asrt", subject, predicate, *tail)] = key
    return expected, identities


def grounding_errors(bundle: SamodBatch1Bundle) -> dict[str, list[str]]:
    """Attribute by expected fact or subject, never by a potentially borrowed reference."""
    errors = defaultdict(list)
    sources = {e.id: e for e in bundle.evidences}
    if sources.keys() - {e.id for e in SOURCES.values()}:
        errors["batch"].append("unexpected_source")
    instances = {i.elem_id: i for i in bundle.instances}
    props = {
        p.elem_id: p for p in (*bundle.object_properties, *bundle.datatype_properties)
    }
    conditions = {c.node_id: c for c in bundle.condition_nodes}
    source_counts = Counter(e.id for e in bundle.evidences)
    instance_counts = Counter(i.elem_id for i in bundle.instances)
    branch_counts = Counter(c.node_id for c in bundle.condition_nodes)
    subjects = defaultdict(set)
    expected, identities = _fact_index()
    counts = Counter()
    for code, clause in rules().items():
        for eid, _ in clause.nodes.values():
            subjects[eid].add(code)

    for code, clause in rules().items():
        fail = errors[code].append
        ev = SOURCES[code]
        scope = SOURCES["A024"]
        for src in (ev, scope):
            if sources.get(src.id) != src or source_counts[src.id] != 1:
                fail(f"source:{src.id}")
        for eid, ref in clause.nodes.values():
            ins = instances.get(eid)
            if (
                not ins
                or ENTITIES.get(ins.label)
                != (eid, ins.instance_role, ins.class_elem_id)
                or ins.iri != elem_iri(eid)
                or instance_counts[eid] != 1
            ):
                fail(f"entity:{eid}")
                continue
            # Shared 防水板 has a distinct local citation in each of two clauses.
            allowed = {SOURCES[c].id for c in subjects[eid]}
            refs = [p for p in ins.provenance if p.evidence_id == ev.id]
            if (
                refs != [ref]
                or ins.evidence_ids.count(ev.id) != 1
                or set(ins.evidence_ids) - allowed
                or any(p.evidence_id not in allowed for p in ins.provenance)
            ):
                fail(f"entity_citation:{eid}")
        for branch, (eid, ref) in clause.branches.items():
            nid = BRANCH_IDS[code, branch]
            cn = conditions.get(nid)
            if (
                not cn
                or not clause.matches_branch(cn, branch)
                or cn.elem_id != eid
                or cn.branch != branch
                or cn.provenance != ref
                or cn.evidence_ids != (ev.id, scope.id)
                or cn.unit_id != ev.unit_id
                or cn.clause_no != ev.clause_no
                or cn.cq_id != (CQ_IDS[code] if branch == 1 else None)
                or cn.is_quarantined_exception != (branch != 1)
                or branch_counts[nid] != 1
                or getattr(instances.get(eid), "condition_node_id", None) != nid
            ):
                fail(f"branch:{nid}")
        queries = [q for q in bundle.query_skeletons if q.unit_code == code]
        ref = clause.branches[1][1]
        if len(queries) != 1:
            fail(f"skeleton_count:{len(queries)}")
        else:
            q = queries[0]
            if (
                q.cq_id != CQ_IDS[code]
                or q.question != bundle.o3_registry[CQ_IDS[code]]["question"]
                or q.provenance != ref
                or q.expected_answer != ref.quote_excerpt
                or q.clause_no != ev.clause_no
                or Counter(q.intermediate_node_ids)
                != Counter(BRANCH_IDS[code, b] for b in clause.branches)
            ):
                fail(f"skeleton_citation:{q.cq_id}")

    for a in bundle.assertions:
        key = (
            a.kind,
            a.subject_elem_id,
            a.predicate_elem_id,
            a.object_elem_id,
            a.literal_value,
            a.xsd_datatype,
        )
        # A retained identity can pinpoint a transplanted subject even if that
        # creates an exact duplicate of a different CQ's fact. It never proves support.
        original = identities.get(a.assertion_id)
        if original is not None and original != key:
            errors[expected[original][0]].append(f"changed_fact:{a.assertion_id}")
            continue
        if key not in expected:
            for code in subjects.get(a.subject_elem_id, {"batch"}):
                errors[code].append(f"unexpected_fact:{a.assertion_id}")
            continue
        code, ref = expected[key]
        if original is None:
            errors[code].append(f"noncanonical_assertion_id:{a.assertion_id}")
        counts[key] += 1
        p = props.get(a.predicate_elem_id)
        if (
            not p
            or PROPERTIES.get(p.english_label) != (p.elem_id, a.xsd_datatype)
            or p.iri != elem_iri(p.elem_id)
            or getattr(p, "xsd_datatype", None) != a.xsd_datatype
            or (a.xsd_datatype == "xsd:boolean" and type(a.literal_value) is not bool)
            or a.provenance != ref
            or a.evidence_ids != (ref.evidence_id,)
        ):
            errors[code].append(
                f"fact_binding:{a.assertion_id}:{ref.evidence_id}:{ref.span}"
            )
    for key, (code, _) in expected.items():
        if counts[key] != 1:
            errors[code].append(f"fact_count:{counts[key]}:{key}")
    for c in bundle.condition_nodes:
        if c.node_id not in BRANCH_IDS.values():
            for code in subjects.get(c.elem_id, {"batch"}):
                errors[code].append(f"unexpected_branch:{c.node_id}")
    for i in bundle.instances:
        if i.elem_id not in subjects:
            errors["batch"].append(f"unexpected_entity:{i.elem_id}")
    for elem in (
        *bundle.classes,
        *bundle.object_properties,
        *bundle.datatype_properties,
    ):
        if not set(elem.evidence_ids) <= sources.keys():
            errors["batch"].append(f"tbox_missing_ev:{elem.elem_id}")
    return {code: issues for code, issues in errors.items() if issues}
