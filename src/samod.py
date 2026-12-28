"""SAMOD pilot: execute elem_id patterns on nested JSON-LD named graphs."""


def require(condition, message):
    if not condition:
        raise ValueError(message)


# O2 v0.8 identifiers remain stable across label changes.
RULE = "sk-cls-042efde3dc3b8b17"
PROCESS = "sk-cls-f1760729fdc00dc8"
METRIC = "sk-cls-967aead5161ccb7b"
MATERIAL = "sk-cls-54ec4ddaf6235b37"
EQUIPMENT = "sk-cls-b79264b70c2a44c5"
PART = "sk-cls-c436ab931a0bd0db"
STAGE = "sk-rel-b6673750b434a36a"
PARAM = "sk-rel-2d4567aa017a301b"
DEVICE = "sk-rel-820924eb773bac14"
PROTECT = "sk-rel-851b53d0b82654d9"
CLASSES = {
    RULE: "要求",
    PROCESS: "工序",
    METRIC: "指标",
    MATERIAL: "材料",
    EQUIPMENT: "设备",
    PART: "构件",
    "condition": "适用工况",
    "damage": "损害动作",
    "capability": "能力",
}
OBJECTS = {
    STAGE: PROCESS,
    PARAM: METRIC,
    DEVICE: EQUIPMENT,
    PROTECT: PART,
    "applies": "condition",
    "coAdd": MATERIAL,
    "example": MATERIAL,
    "requires": "capability",
    "prevent": "damage",
}
DATA = {
    "name": "string",
    "mode": "string",
    "action": "string",
    "operator": "string",
    "lower": "integer",
    "upper": "double",
    "unit": "string",
    "purpose": "string",
    "radiusOperator": "string",
    "radius": "integer",
    "radiusUnit": "string",
    "logic": "string",
}
CONTEXT = {
    "@vocab": "urn:samod:",
    "s": "urn:samod:",
    "owl": "http://www.w3.org/2002/07/owl#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "source": {"@type": "@json"},
    "upper": {"@id": "s:upper", "@type": "xsd:double"},
}


def tbox():
    terms = [
        {"@id": "s:" + k, "@type": "owl:Class", "rdfs:label": v}
        for k, v in CLASSES.items()
    ]
    for k, v in OBJECTS.items():
        domain = {"example": MATERIAL, "requires": EQUIPMENT}.get(k, RULE)
        terms.append(
            {
                "@id": "s:" + k,
                "@type": "owl:ObjectProperty",
                "rdfs:domain": {"@id": "s:" + domain},
                "rdfs:range": {"@id": "s:" + v},
            }
        )
    for k, v in DATA.items():
        terms.append(
            {
                "@id": "s:" + k,
                "@type": "owl:DatatypeProperty",
                "rdfs:range": {"@id": "xsd:" + v},
            }
        )
    return terms


# One constraint per evidence branch. Local node IDs describe mentions, never products.
def facts():
    def entity(cls, name, **attrs):
        return {"@type": cls, "name": name, **attrs}

    def length():
        return {
            DEVICE: entity(EQUIPMENT, "拱墙衬砌模板台车"),
            PARAM: entity(METRIC, "长度"),
        }

    return [
        (
            112,
            {
                STAGE: entity(PROCESS, "混凝土浇筑"),
                PARAM: entity(METRIC, "软管口与浇筑面垂直距离"),
                PROTECT: entity(PART, "防水板"),
                "purpose": "防止混凝土拌合物直接冲击防水板",
                "action": "控制在",
                "operator": "<=",
                "upper": 2.2,
                "unit": "m",
                "mode": "宜",
            },
        ),
        (
            111,
            {
                STAGE: entity(PROCESS, "拱墙混凝土配合比设计"),
                "action": "同时加入",
                "mode": "宜",
                "coAdd": [
                    entity(MATERIAL, "掺和料", example=entity(MATERIAL, "硅粉")),
                    entity(MATERIAL, "外加剂", example=entity(MATERIAL, "减水剂")),
                ],
            },
        ),
        (
            45,
            {
                STAGE: entity(PROCESS, "二次衬砌混凝土施工"),
                "action": "采用",
                "mode": "宜",
                DEVICE: entity(
                    EQUIPMENT,
                    "整体衬砌台车",
                    requires=[
                        entity("capability", c)
                        for c in ("全液压自动行走", "满足分仓布料")
                    ],
                ),
            },
        ),
        (
            101,
            {
                **length(),
                "applies": entity("condition", "一般"),
                "operator": "[]",
                "lower": 9,
                "upper": 12.0,
                "unit": "m",
                "mode": "一般",
            },
        ),
        (
            101,
            {
                **length(),
                "applies": entity(
                    "condition",
                    "黄土隧道及平曲线半径小于 1200 m 的隧道",
                    radiusOperator="<",
                    radius=1200,
                    radiusUnit="m",
                    logic="pending",
                ),
                "operator": "<=",
                "upper": 9.0,
                "unit": "m",
                "mode": "不应大于",
            },
        ),
        (
            57,
            {
                STAGE: entity(PROCESS, "钢筋安装"),
                "action": "防止",
                PROTECT: entity(PART, "防水板"),
                "mode": "应",
                "prevent": [entity("damage", d) for d in ("划伤", "刺破", "烧伤")],
            },
        ),
    ]


def walk(node, path):
    yield path, node
    for prop, value in node.items():
        if prop in OBJECTS:
            for i, child in enumerate(value if isinstance(value, list) else [value]):
                yield from walk(child, f"{path}.{prop}.{i}")


def graph(n, attrs, ans):
    ev = ans["evidence"]
    span = ans["source_span"]
    if n == 101 and attrs["applies"].get("logic"):
        text = ev["source_text"]
        span = [text.index("黄土隧道"), text.index("。")]
    start, end = span
    gid = f"s:{ev['id']}.{start}"
    root = {"@type": RULE, **attrs}
    for path, node in walk(root, gid + ".rule"):
        node["@id"] = path
    return {
        "@id": gid,
        "@graph": [root],
        "source": {
            "cq_id": ans["cq_id"],
            "currency": ans["currency"],
            "standard_code": ans["standard_code"],
            "clause": ans["clause"],
            "evidence": ev,
            "source_span": span,
            "fragment": ev["source_text"][start:end],
        },
    }


# Selectors bind variables on the same ?constraint. All properties are elem_ids.
PLANS = {
    112: (
        {STAGE: "混凝土浇筑", PARAM: "软管口与浇筑面垂直距离"},
        [PARAM, "operator", "upper", "unit", PROTECT, "purpose", "action"],
    ),
    111: ({STAGE: "拱墙混凝土配合比设计"}, [STAGE, "coAdd", "action"]),
    45: ({STAGE: "二次衬砌混凝土施工"}, [DEVICE, "action"]),
    101: (
        {DEVICE: "拱墙衬砌模板台车", PARAM: "长度", "applies": "一般"},
        [DEVICE, PARAM, "applies", "operator", "lower", "upper", "unit"],
    ),
    57: ({STAGE: "钢筋安装", PROTECT: "防水板"}, ["prevent", PROTECT, "action"]),
}


def build(answers):
    queries = []
    for n, (where, select) in PLANS.items():
        a = answers[n]
        queries.append(
            {
                "cq_id": a["cq_id"],
                "question": a["question"],
                "n": n,
                "constraint": {"var": "?constraint", "elem_id": RULE},
                "where": [{"elem_id": k, "name": v} for k, v in where.items()],
                "select": [{"elem_id": k} for k in ["mode", *select]],
            }
        )
    graphs = [graph(n, attrs, answers[n]) for n, attrs in facts()]
    return {
        "ontology": {"@context": CONTEXT, "@graph": tbox() + graphs},
        "queries": queries,
    }


def execute(ontology, query):
    """Return whole object subtrees, never a product of parallel lists."""
    filters = {w["elem_id"]: w["name"] for w in query["where"]}
    fields = [s["elem_id"] for s in query["select"]]
    for g in ontology["@graph"]:
        for node in g.get("@graph", []):
            if node["@type"] != query["constraint"]["elem_id"]:
                continue
            if "applies" in node and (
                "applies" not in filters or node["applies"].get("logic") == "pending"
            ):
                continue
            if all(
                node.get(k, {}).get("name") == v for k, v in filters.items()
            ) and all(k in node for k in fields):
                yield g, node["@id"], {k: node[k] for k in fields}


def render(n, r):
    mode = r["mode"]
    if n == 112:
        require(
            r["operator"] == "<="
            and r[PROTECT]["name"] == "防水板"
            and r["purpose"] == "防止混凝土拌合物直接冲击防水板",
            "distance",
        )
        return f"{r[PARAM]['name']}{mode}{r['action']} {r['upper']:g} {r['unit']} 以内"
    if n == 101:
        require(
            r["operator"] == "[]" and mode == r["applies"]["name"] == "一般", "range"
        )
        return f"{r[DEVICE]['name']}的{r[PARAM]['name']}{mode}为 {r['lower']} {r['unit']}～{r['upper']:g} {r['unit']}"
    if n == 111:
        materials = "及".join(
            m["example"]["name"] + "等" + m["name"] for m in r["coAdd"]
        )
        return r[STAGE]["name"] + mode + r["action"] + materials
    if n == 45:
        device = r[DEVICE]
        return (
            mode
            + r["action"]
            + "、".join(c["name"] for c in device["requires"])
            + "的"
            + device["name"]
        )
    return (
        mode
        + r["action"]
        + "、".join(d["name"] for d in r["prevent"])
        + r[PROTECT]["name"]
    )


def validate(model, answers):
    ontology = model["ontology"]
    terms = ontology["@graph"]
    schema = tbox()
    require(
        ontology["@context"] == CONTEXT and terms[: len(schema)] == schema,
        "schema drift",
    )
    graphs = terms[len(schema) :]
    require(len(graphs) == 6, "branch count")
    ids = set()
    for g in graphs:
        (root,) = g["@graph"]
        for path, node in walk(root, g["@id"] + ".rule"):
            require(path == node["@id"] and path not in ids, "node identity")
            ids.add(path)
            require(
                node["@type"] in CLASSES
                and node.keys() <= {"@type", "@id", *OBJECTS, *DATA},
                "unknown term",
            )
            for prop in node.keys() & OBJECTS.keys():
                value = node[prop]
                children = value if isinstance(value, list) else [value]
                require(
                    bool(children)
                    and all(c["@type"] == OBJECTS[prop] for c in children),
                    "range " + prop,
                )
            for prop in node.keys() & DATA.keys():
                require(
                    type(node[prop])
                    is {"integer": int, "double": float, "string": str}[DATA[prop]],
                    "datatype " + prop,
                )
    require([q["n"] for q in model["queries"]] == list(PLANS), "CQ coverage")
    results = []
    for q in model["queries"]:
        n = q["n"]
        a = answers[n]
        matches = list(execute(ontology, q))
        require(len(matches) == 1, f"A{n:03}: expected one constraint")
        g, node_id, projection = matches[0]
        answer = render(n, projection)
        src = g["source"]
        require(
            a["cq_id"] == q["cq_id"]
            and a["question"] == q["question"]
            and answer == a["display_answer"] == a["quote_answer"] == src["fragment"]
            and src["source_span"] == a["source_span"]
            and src["evidence"] == a["evidence"],
            f"A{n:03}: grounding",
        )
        results.append(
            {
                "cq_id": q["cq_id"],
                "constraint_id": node_id,
                "answer": answer,
                "bindings": projection,
                "source_span": src["source_span"],
                "graph_id": g["@id"],
                "evidence_id": src["evidence"]["id"],
            }
        )
        if n == 101:
            base = [w for w in q["where"] if w["elem_id"] != "applies"]
            for label in (
                None,
                "黄土隧道",
                "平曲线半径小于 1200 m",
                "黄土隧道及平曲线半径小于 1200 m 的隧道",
            ):
                where = base + (
                    [{"elem_id": "applies", "name": label}] if label else []
                )
                require(
                    not list(execute(ontology, {**q, "where": where})), "exception leak"
                )
    # Closed pilot: also reject extra triples, altered branches and weakened selectors.
    require(model == build(answers), "unexpected pilot assertion or query")
    return results
