"""Clause-local review examples. Preserve raw qualifiers and never borrow the next number."""

import re

# Physical subject, object role, indicator. Limit grammar is shared across sentences and cells.
INDICATORS = {
    "照明电压": ("台车", "设备"),
    "移动速度": ("养生台车", "设备"),
    "喷头距二衬混凝土表面": ("喷头", "设备"),
    "持续喷水时间": ("喷水", "工序"),
    "喷淋养生时间": ("喷淋养生", "工序"),
    "振捣窗纵横向间距": ("振捣窗", "设备"),
    "振捣窗": ("振捣窗", "设备"),
    "窗口尺寸": ("工作窗", "设备"),
    "入模温度": ("混凝土", "材料"),
    "入模坍落度": ("混凝土", "材料"),
    "垂直距离": ("混凝土出料口", "设备"),
    "振捣时间": ("振捣器", "设备"),
    "台车拱顶高程": ("台车", "设备"),
    "纵向偏离": ("中埋式止水带", "构件"),
    "边墙脚平面位置及高程": ("边墙脚", "构件"),
    "错开距离": ("施工缝", "构件"),
    "单片宽度": ("堵头板", "设备"),
    "厚度": ("堵头板", "设备"),
    "宽度": ("工作平台", "设备"),
}
LIMIT = re.compile(
    "(?P<metric>" + "|".join(sorted(INDICATORS, key=len, reverse=True)) + ")"
    r"(?P<modal>不宜|不得|不应|宜|应)?(?P<op>控制在|不小于|不大于|不少于|超过|小于|大于|为|≥|≤)"
    r"\s*(?P<value>[+±]?\d+(?:\.\d+)?)\s*(?P<unit>m/min|mm|cm|m|V|d|s|℃)"
    r"(?:\s*(?P<join>[～~×])\s*(?P<end>[+-]?[\d.]+)\s*(?P=unit))?(?:范围内)?"
)
OPS = {
    "不小于": "≥",
    "不少于": "≥",
    "不大于": "≤",
    "大于": ">",
    "超过": ">",
    "小于": "<",
    "控制在": "控制在",
    "为": "=",
}


def measurements(text):
    for m in LIMIT.finditer(text):
        key = m["metric"]
        subject, role = INDICATORS[key]
        # Resolve within this sentence/subitem only.
        start = max(text.rfind(ch, 0, m.start()) for ch in "。；") + 1
        context = text[start : re.search("[。；]|$", text[m.end() :]).start() + m.end()]
        if subject not in context:
            continue
        op = OPS.get(m["op"], m["op"])
        if m["modal"] in ("不宜", "不得", "不应"):
            op = {">": "≤", "<": "≥"}.get(op, op)
        if m[0].endswith("范围内"):
            op = "≤"
        value = m["value"]
        if m["join"]:
            value += m["join"] + m["end"]
            if m["join"] != "×":
                op = "range"
        record = {
            "raw": m[0],
            "subject": subject,
            "subject_role": role,
            "parameter_or_action": key,
            "comparator": op,
            "value": value,
            "unit": m["unit"],
            "modality": m["modal"],
            "context_raw": context,
            "metric": True,
        }
        if key == "照明电压":
            record["applicable_objects"] = lining_equipment(context)
            if record["applicable_objects"]:
                record["subject"] = record["applicable_objects"][0]
        if key == "持续喷水时间" and "同一断面位置" in context:
            record["condition"] = "同一断面位置"
        if key == "入模坍落度":
            record["position_choices"] = re.findall(r"[^，；]+取[低高]值", context)
        yield m.start(), record


def lining_equipment(text):
    return re.findall(
        r"(?:自行式液压|自行式)?(?:二次衬砌|二衬)(?:养生)?台车|自行式仰拱栈桥", text
    )


def actions(text):
    yield from equipment_clauses(text)
    for m in re.finditer(
        r"(?P<subject>[^。；，]+?)(?P<condition>施工前)(?P<modal>应|宜)进行(?P<action>台车拼装)",
        text,
    ):
        for subject in lining_equipment(m["subject"]):
            yield {
                "raw": m[0],
                "subject": subject,
                "subject_role": "设备",
                "condition": m["condition"],
                "parameter_or_action": m["action"],
                "modality": m["modal"],
            }
    for m in re.finditer(
        r"(?P<subject>(?:二次衬砌|二衬)台车|台车顶模|模板)(?P<modal>应|宜)(?P<action>满足[^，。；]*净空需求|表面光滑、接缝严密|设置醒目的[^，。；]+|加装[^，。；]+?监测仪|配置[^，。；]+?监测仪|预留注浆孔)",
        text,
    ):
        prefix = text[: m.start()]
        cond = re.search(r"(因[^。；，]+无法[^。；，]+的，|[^。；，]+完成后)$", prefix)
        yield {
            "raw": (cond[0] if cond else "") + m[0],
            "subject": m["subject"],
            "subject_role": "设备",
            "condition": cond[0].rstrip("，") if cond else "",
            "parameter_or_action": m["action"],
            "modality": m["modal"],
        }
    for m in re.finditer(
        r"(?P<subject>[^，；。]+?的搭接)(?P<modal>应|宜)采用(?P<action>[^。；，]+或[^。；，]+)",
        text,
    ):
        yield {
            "raw": m[0],
            "subject": re.sub(r"^\d+(?:\.\d+)+\s*", "", m["subject"]),
            "subject_role": "工序",
            "parameter_or_action": "搭接",
            "alternatives": m["action"].split("或"),
            "modality": m["modal"],
        }
    for m in re.finditer(
        r"(?P<subject>[^，；。]+?出浆压力)达到(?P<value>[\d.]+)\s*(?P<unit>MPa)(?P<state>未[^，]+)，(?P<modal>应|宜)(?P<action>更换[^，。；]+)",
        text,
    ):
        yield {
            "raw": m[0],
            "location": m["subject"].removesuffix("出浆压力"),
            "subject": m["action"].removeprefix("更换").removesuffix("注浆"),
            "subject_role": "pending",
            "process": "注浆",
            "parameter_or_action": m["action"],
            "condition": m[0].split("，")[0],
            "modality": m["modal"],
            "prerequisite": {
                "logic": "AND",
                "pressure": m["value"],
                "unit": m["unit"],
                "state": m["state"],
            },
        }
    for m in re.finditer(
        r"(?P<cond>在任一截面（[^）]+）内)，(?P<metric>[^，。；]+?截面积)(?P<modal>不宜|不得)超过(?P<base>[^，；。]+?的)(?P<value>[\d.]+)\s*%",
        text,
    ):
        yield {
            "raw": m[0],
            "subject": m["metric"].removesuffix("截面积"),
            "subject_role": "pending",
            "condition": m["cond"],
            "parameter_or_action": "截面积",
            "modality": m["modal"],
            "value": m["value"],
            "unit": "%",
            "comparator": "≤",
            "relative_to": m["base"].rstrip("的"),
            "metric": True,
        }


def equipment_clauses(text):
    """Treat subordinate functions and prohibitions independently from equipment selection."""
    for m in re.finditer(
        r"(台车|模板)(宜|应)采用不小于\s*([\d.]+)\s*(mm|cm)厚的([^，；。]+)", text
    ):
        yield {
            "raw": m[0],
            "subject": m[1],
            "subject_role": "设备",
            "parameter_or_action": "厚",
            "modality": m[2],
            "comparator": "≥",
            "value": m[3],
            "unit": m[4],
            "object_detail": m[5],
            "metric": True,
        }
    yield from gated_actions(text)
    for m in re.finditer(
        r"(台车)，具备([^，；。]+?)等信息化功能(?:，(有条件的)(可)增加([^，；。]+?)功能)?",
        text,
    ):
        for feature in m[2].split("、"):
            yield {
                "raw": m[0].split("，有条件")[0],
                "subject": m[1],
                "subject_role": "设备",
                "parameter_or_action": feature,
            }
        if m[5]:
            yield {
                "raw": m[0],
                "subject": m[1],
                "subject_role": "设备",
                "parameter_or_action": m[5],
                "condition": m[3],
                "modality": m[4],
            }
    for m in re.finditer(r"(应|宜)采用([^，；。]+模板)，具备([^，；。]+)功能", text):
        if "台车" in text[: m.start()].rsplit("；", 1)[-1]:
            yield {
                "raw": m[0],
                "subject": "台车",
                "subject_role": "设备",
                "parameter_or_action": "采用" + m[2],
                "modality": m[1],
            }
            yield {
                "raw": m[0],
                "subject": "台车",
                "subject_role": "设备",
                "parameter_or_action": m[3],
            }
    for m in re.finditer(
        r"(混凝土浇筑)(宜|应)采用[^，；。]+及([^，；。]+模板)(整幅一次浇筑成形)，(不得)([^，。；]+浇筑)",
        text,
    ):
        yield {
            "raw": m[0].split("，")[0],
            "subject": m[3],
            "subject_role": "设备",
            "equipment_selection": True,
            "parameter_or_action": m[1],
            "modality": m[2],
            "process_context": m[4],
        }
        yield {
            "raw": m[0].split("，")[1],
            "subject": m[1],
            "subject_role": "工序",
            "parameter_or_action": m[6],
            "modality": m[5],
            "polarity": "prohibition",
        }
    for m in re.finditer(
        r"(施工|收面)(宜|应)?采用([^，。；]*?(?:振捣棒|振捣梁))", text
    ):
        yield {
            "raw": m[0],
            "subject": m[3],
            "subject_role": "设备",
            "parameter_or_action": m[1],
            "equipment_selection": True,
            "modality": m[2],
        }


def gated_actions(text):
    """One obligation and a distinct permission, sharing an explicit object list."""
    for m in re.finditer(
        r"(?:^|[。；，])\s*[-—]*\s*(?P<objects>[^，；。应宜]+?)(?P<must>应当|必须|应|宜)(?:进行|开展)?(?P<check>验收|检测|检验|检查)[，,]\s*(?P<gate>(?:验收|检测|检验|检查)?合格)(?P<permission>后方可|后才可|后允许)(?P<use>[^，。；]+)",
        text,
    ):
        subject = m["objects"]
        targets = []
        for noun in re.split("与|以及|和|及", subject):
            role = (
                "材料"
                if noun.endswith("材料") and "、" not in noun
                else "设备"
                if noun.endswith(("设备", "台车", "机具"))
                else "pending"
            )
            targets.append({"noun": noun, "role": role})
        span = text[m.start("objects") : m.end()]
        base = {"subject": subject, "objects": targets, "context_raw": span}
        yield dict(
            base,
            raw=text[m.start("objects") : m.end("check")],
            parameter_or_action=m["check"],
            modality=m["must"],
        )
        yield dict(
            base,
            raw=text[m.start("gate") : m.end()],
            parameter_or_action=m["use"],
            modality=m["permission"],
            condition=m["gate"],
            polarity="conditional_permission",
            prerequisite={"action": m["check"], "result": m["gate"]},
        )
    # Distinct load thresholds can share the concrete description, never the number.
    for m in re.finditer(r"(?P<object>[^，；。]+?混凝土)强度达到", text):
        segment = re.split(r"[；。]", text[m.start() :], maxsplit=1)[0]
        for step in re.finditer(
            r"强度达到(?P<value>[^，。；后]+)(?P<permission>后(?:方可)?允许)(?P<use>[^。；，]+)",
            segment,
        ):
            yield {
                "subject": m["object"],
                "subject_role": "构件",
                "raw": step[0],
                "context_raw": segment,
                "condition": "强度达到" + step["value"],
                "modality": step["permission"],
                "parameter_or_action": step["use"],
                "polarity": "conditional_permission",
                "prerequisite": {"metric": "强度", "threshold": step["value"]},
            }
    for m in re.finditer(
        r"(?P<place>[^，。；]+?(?:轮廓线|边界线|位置|部位|处))(?P<modal>应|宜|必须)设置(?P<equipment>[^，。；]+)",
        text,
    ):
        yield {
            "raw": m[0],
            "subject": re.sub(r"^(?:醒目的|宽度[^，。；]+的)", "", m["equipment"]),
            "subject_role": "pending",
            "location": m["place"].lstrip("-— －"),
            "parameter_or_action": "设置",
            "modality": m["modal"],
        }
