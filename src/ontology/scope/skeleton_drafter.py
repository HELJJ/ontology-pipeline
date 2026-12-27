"""Project-specific abstraction hypotheses. No instance or subclass assertions."""

from collections import Counter, defaultdict

from ..support.ir.base import identifier
from ..support.ir.config_store import Skeleton, encode
from .candidates import candidates
from .usage import grade

LAYERS = {
    "工程实体": "设备 材料 构件",
    "施工与检测": "工序 检验",
    "量值与约束": "要求 指标",
    "质量与溯源": "质量偏差 依据",
}
DISTINCTIONS = {
    "构件": "未安装的钢筋、未成型的拌合物和临时机具",
    "设备": "名称中包含的工序、缺陷、材料及厂商型号",
    "材料": "已安装钢筋、成型衬砌及其养护状态",
    "工序": "独立检验活动和被操作对象",
    "检验": "单独的方法名和频次数字，方法仅作为检验活动的属性",
    "指标": "具体限值、单位和抽样数量",
    "要求": "案例转述、参考配置及未核的外部原文",
    "质量偏差": "已发生事故事件、监测仪名称和阴性合格条件",
    "依据": "标准现行性推断和无编号的泛称",
}


def draft_skeleton(scope, lite, selected, bindings, proposals):
    mentions, links = candidates(selected, lite, bindings, proposals)
    groups = defaultdict(list)
    for role, word, e, basis, context in mentions:
        groups[role].append((word, e, basis, context))
    classes, relations, trace = [], [], []
    ids = {}

    for role, group in sorted(groups.items()):
        ids[role] = identifier("sk-cls", scope.project_slug, role)
        layer = next(k for k, v in LAYERS.items() if role in v.split())
        counts = Counter((word, e.unit_id) for word, e, _, _ in group)
        terms = Counter(w for w, _ in counts)
        examples = sorted(
            terms, key=lambda w: (-terms[w], -lite.corpus_tf.get(w, 0), len(w), w)
        )
        if role == "要求":
            examples = [w for w in examples if len(w) > 8 and "应" in w] or examples
        if role == "检验":
            examples = sorted({ctx["metric"] + "检查" for _, _, _, ctx in group})
        sample = "、".join(w[:18] + ("…" if len(w) > 18 else "") for w in examples[:3])
        bases = "、".join(sorted({basis for _, _, basis, _ in group}))
        label = role + ("活动" if role == "检验" else "") + "（" + sample + "）"

        include = f"按{bases}中的{role}角色归并，例有{sample}"
        headers = sorted({ctx["header"] for _, _, _, ctx in group if "header" in ctx})
        if headers:
            include += "。候选列为" + "、".join(headers)
        if role == "检验":
            include += "，按对象、阶段和抽样计划区分活动"
        if role == "质量偏差":
            include += "，问题列只表示潜在风险，案例另按事件隔离"
        if role == "要求":
            include += "，以对象、工况、动作或限值、检验方案和条表定位共同界定"
        if role == "构件":
            include += "，仅含成型或安装后的状态"
        if role == "材料":
            include += "，限拌合、浇筑或安装时的投入物"
        overlap = sorted(
            {
                word + "（" + other + "）"
                for other, items in groups.items()
                if other != role
                for word, _, _, _ in items
                if word in terms
            }
        )
        exclude = DISTINCTIONS[role]
        if overlap:
            exclude += "。同词另作以下角色时区分处理：" + "、".join(overlap[:4])
        classes.append(
            {
                "id": ids[role],
                "label": label,
                "definition": scope.domain.theme + "中，" + include + "。",
                "inclusion_criteria": include,
                "exclusion_criteria": exclude,
                "corpus_grounding": {
                    "supporting_term_count": len(terms),
                    "supporting_header_count": len(
                        {
                            e.id
                            for _, e, b, _ in group
                            if e.table_context
                            and ("列" in b or b == "表头" or "同行" in b)
                        }
                    ),
                    "supporting_doc_shas": sorted(
                        {e.document_sha256 for _, e, _, _ in group}
                    ),
                },
            }
        )
        seen = set()
        for word, e, basis, context in group:
            key = (word, e.id, basis)
            if key in seen:
                continue
            seen.add(key)
            trace.append(
                dict(
                    source_grade=grade(e),
                    target=ids[role],
                    label=label,
                    role=role,
                    layer=layer,
                    unit_id=e.unit_id,
                    evidence_id=e.id,
                    anchors=[word],
                    basis=basis,
                    **context,
                )
            )
    grouped = defaultdict(list)
    for a, verb, b, x, y, e, basis, ctx in links:
        grouped[a, verb, b].append((x, y, e, basis, ctx))
    for (a, verb, b), group in sorted(grouped.items()):
        rid = identifier("sk-rel", ids[a], verb, ids[b])
        basis = "、".join(sorted({g[3] for g in group}))
        restriction = (
            "仅作线索，缺少核心依据，禁止单独采信。"
            if all(grade(g[2]) != "core" for g in group)
            else "仅核心来源的原句可支撑相应候选，其他来源不得扩大适用范围。"
        )
        relations.append(
            {
                "id": rid,
                "label": verb,
                "domain_class_ids": [ids[a]],
                "range_class_ids": [ids[b]],
                "definition": f"{a} → {b}。由{basis}提议“{verb}”，仅限对应证据范围。"
                + restriction,
            }
        )
        for x, y, e, why, ctx in group:
            trace.append(
                dict(
                    source_grade=grade(e),
                    target=rid,
                    label=verb,
                    unit_id=e.unit_id,
                    evidence_id=e.id,
                    domain_anchors=[x],
                    range_anchors=[y],
                    basis=why,
                    fact_status=e.fact_status,
                    status="candidate_pending_review",
                    **ctx,
                )
            )
    sk = Skeleton.model_validate_json(
        encode(
            {
                "version": scope.version,
                "review_status": "draft",
                "scope_version": scope.version,
                "scope_digest": scope.config_digest,
                "o1_lite_digest": scope.o1_lite_digest,
                "constraints": {
                    "min_top_classes": 8,
                    "max_top_classes": 10,
                    "forbid_misc_catchall_class": True,
                    "subclasses_deferred_to": "O6",
                },
                "top_classes": classes,
                "backbone_relations": relations,
                "unclassified_policy": {
                    "enabled": True,
                    "route_to": "unclassified.jsonl",
                    "min_mount_confidence": 0.70,
                    "review_trigger_min_frequency": 3,
                },
            }
        )
    )
    return sk, trace
