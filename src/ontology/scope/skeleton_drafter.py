"""Project-specific abstraction hypotheses. No instance or subclass assertions."""

import re
from collections import Counter

from ..support.ir.base import identifier
from ..support.ir.config_store import Skeleton, encode

# Layer, lexical evidence, scope of inclusion, disambiguation, naming pattern.
FACETS = {
    "part": (
        "工程实体",
        "衬砌|仰拱|拱墙|初期支护",
        "形成隧道结构的实体及构造部位",
        "组成材料、施工作业与临时机具",
        "隧道结构与{word}构件",
    ),
    "material": (
        "工程实体",
        "混凝土|钢筋|水泥|外加剂",
        "投入施工并构成实体的原材料和拌合物",
        "已成型结构、加工安装动作",
        "施工材料（含{word}）",
    ),
    "equipment": (
        "工程实体",
        "台车|机械设备|监测仪|机械手",
        "执行或辅助施工的设备、机具及主要功能部件",
        "设备配置数量、工序和厂商型号",
        "施工机械与设备（含{word}）",
    ),
    "work": (
        "施工与检测",
        "浇筑|养护|注浆|焊接|安装",
        "有工序先后关系的建造、加工与维护作业",
        "独立检验活动、作业对象与设备",
        "施工工序（含{word}）",
    ),
    "test": (
        "施工与检测",
        "检查方法|尺量|质量检测|检验",
        "为确认质量而进行的检查、测量及其方法",
        "频率数值、允许偏差和被测对象",
        "质量检验活动（含{word}）",
    ),
    "measure": (
        "量值与约束",
        "强度|厚度|间距|长度|允许偏差|数量",
        "可计量的技术特性、单位与取值范围",
        "给出约束的完整条款、测量操作",
        "技术参数与指标（含{word}）",
    ),
    "constraint": (
        "量值与约束",
        "不得|必须|严禁|不应|宜采用|应满足",
        "有规范来源且保留条件、例外和强弱词的要求",
        "案例转述、单个参数、工序说明",
        "规范要求",
    ),
    "risk": (
        "质量与溯源",
        "空洞|开裂|脱空|坍塌|裂缝|缺陷",
        "偏离质量目标的状态、损伤与事故风险",
        "预防动作、案例责任认定与正常工况",
        "质量缺陷与风险（含{word}）",
    ),
    "source": (
        "质量与溯源",
        r"JTG/T 3660|JTG F80/1|JGJ 107|规范|标准",
        "承载技术依据的标准、指南与可定位条文",
        "条文表达的要求和对现行性的推断",
        "标准与技术依据",
    ),
}
# Both endpoints must occur in one normative unit. Co-occurrence is a review lead only.
LINKS = [
    ("work", "使用设备", "equipment", "工序使用的机械或机具"),
    ("work", "使用材料", "material", "工序消耗或加工的材料"),
    ("work", "作用于", "part", "工序施工的结构部位"),
    ("test", "核查指标", "measure", "检查活动测定的技术特性"),
    ("constraint", "约束工序", "work", "条文对施工作业提出的要求"),
    ("constraint", "限定参数", "measure", "要求限定的指标或量值"),
    ("part", "可能出现", "risk", "结构部位可能出现的质量问题"),
    ("source", "规定", "constraint", "依据文件中明确记载的技术要求"),
]


def draft_skeleton(scope, lite, selected):
    classes, relations, trace = [], [], []
    ids, hits = {}, {}
    headers = {
        h.unit_id: " ".join(h.headers) for hs in lite.table_headers.values() for h in hs
    }
    terms = {
        t["unit_id"]: t["label"]
        for ws in lite.terms_and_keywords.values()
        for t in ws.terms
    }
    for key, (layer, pattern, include, exclude, name) in FACETS.items():
        matches = {}
        for e, s, reason in selected:
            if reason == "excluded" or (
                key == "constraint" and e.fact_status != "normative_source"
            ):
                continue
            words = re.findall(pattern, e.quote)
            if words:
                matches[e.unit_id] = (e, words)
        if not matches:
            continue
        hits[key] = matches
        frequencies = Counter(w for _, words in matches.values() for w in set(words))
        lead = min(
            frequencies, key=lambda w: (-frequencies[w], -lite.corpus_tf.get(w, 0), w)
        )
        label = name.format(word=lead)
        ids[key] = identifier("sk-cls", scope.project_slug, key)
        grounding = {
            "supporting_term_count": len(
                set(frequencies)
                | {
                    t
                    for uid, t in terms.items()
                    if uid in matches and re.search(pattern, t)
                }
            ),
            "supporting_header_count": sum(
                bool(re.search(pattern, t))
                for uid, t in headers.items()
                if uid in matches
            ),
            "supporting_doc_shas": sorted(
                {e.document_sha256 for e, _ in matches.values()}
            ),
        }
        classes.append(
            {
                "id": ids[key],
                "label": label,
                "definition": scope.domain.theme + "范围内，" + include + "。",
                "inclusion_criteria": include,
                "exclusion_criteria": exclude,
                "corpus_grounding": grounding,
            }
        )
        for e, words in matches.values():
            trace.append(
                {
                    "target": ids[key],
                    "layer": layer,
                    "label": label,
                    "unit_id": e.unit_id,
                    "evidence_id": e.id,
                    "anchors": sorted(set(words)),
                    "formal_term": bool(re.search(pattern, terms.get(e.unit_id, ""))),
                    "header": bool(re.search(pattern, headers.get(e.unit_id, ""))),
                }
            )
    for left, label, right, meaning in LINKS:
        common = sorted(hits.get(left, {}).keys() & hits.get(right, {}).keys())
        support = [
            uid
            for uid in common
            if hits[left][uid][0].fact_status == "normative_source"
        ]
        if not support:
            continue
        rid = identifier("sk-rel", ids[left], label, ids[right])
        relations.append(
            {
                "id": rid,
                "label": label,
                "domain_class_ids": [ids[left]],
                "range_class_ids": [ids[right]],
                "definition": meaning,
            }
        )
        for uid in support:
            e, words = hits[left][uid]
            trace.append(
                {
                    "target": rid,
                    "label": label,
                    "unit_id": uid,
                    "evidence_id": e.id,
                    "domain_anchors": sorted(set(words)),
                    "range_anchors": sorted(set(hits[right][uid][1])),
                    "basis": "同单元共现，方向与语义待审",
                }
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
