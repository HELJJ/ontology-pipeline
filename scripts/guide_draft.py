"""Two owner-confirmed guide CQs only. No generated or blind-test input."""

import argparse
import json
import os
from hashlib import sha256
from pathlib import Path

from pyoxigraph import RdfFormat, Store
from pyshacl import validate
from rdflib import Graph
from rdflib.compare import isomorphic

from src.ontology.o2_values import normalize
from src.ontology.o3 import digest, require
from src.ontology.o3_lite import check_plan, identity
from src.ontology.o3_model import inputs, ready
from src.ontology.o3_verify import physical

CONFIRMED = "d0ffde0f38654e7448f76b08a2445e8afd31c0391b64abce2ed2a6cdce981e03"
NS = "urn:ontology:guide:draft:v1:"
PREFIX = f"""PREFIX g: <{NS}>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX sh: <http://www.w3.org/ns/shacl#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
"""
LINKS = ["subject", "metric", "role", "applies", "evidence"]
TYPES = {
    "lower": "decimal",
    "upper": "decimal",
    "include_lower": "boolean",
    "include_upper": "boolean",
    "page": "integer",
    "start": "integer",
    "end": "integer",
}
CONTEXT = {
    "@vocab": NS,
    "g": NS,
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    **{k: {"@type": "@id"} for k in LINKS},
    **{k: {"@type": "xsd:" + v} for k, v in TYPES.items()},
}
SHAPES = (
    PREFIX
    + """
g:Check a sh:NodeShape ; sh:targetClass g:Deviation ;
 sh:property [ sh:path g:lower ; sh:lessThanOrEquals g:upper ] ;
 sh:property [ sh:path g:unit ; sh:hasValue "mm" ] ;
 sh:property [ sh:path g:applies ; sh:minCount 2 ; sh:maxCount 2 ; sh:class g:Term ] ;
 sh:property [ sh:path g:evidence ; sh:minCount 1 ; sh:maxCount 1 ; sh:class g:Evidence ] .
"""
    + "".join(
        f"g:Check sh:property [ sh:path g:{k} ; sh:minCount 1 ; sh:maxCount 1 ; sh:datatype xsd:{TYPES[k]} ] .\n"
        for k in ("lower", "upper", "include_lower", "include_upper")
    )
    + "".join(
        f"g:Check sh:property [ sh:path g:{k} ; sh:minCount 1 ; sh:maxCount 1 ; sh:class g:Term ] .\n"
        for k in ("subject", "metric", "role")
    )
)


# Reuse the SAMOD batch1 make_id convention, in a separate namespace.
def make_id(prefix, *keys):
    raw = json.dumps(keys, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"g:{prefix}-" + sha256(raw.encode()).hexdigest()[:16]


def query(key):
    obj, metric, role, unknown, quals = key
    require(unknown is None and len(quals) == 2, "unexpected condition key")
    return (
        PREFIX
        + f"""
SELECT ?fact ?lower ?upper ?unit ?include_lower ?include_upper ?scope ?timing
 ?conditions ?exceptions ?source ?section ?page ?block ?start ?end ?quote ?document ?parse ?uid
WHERE {{
 ?fact a g:Deviation ; g:subject g:t{obj} ; g:metric g:t{metric} ; g:role g:t{role} ;
   g:applies g:t{quals[0][1]}, g:t{quals[1][1]} ;
   g:lower ?lower ; g:upper ?upper ; g:unit ?unit ;
   g:include_lower ?include_lower ; g:include_upper ?include_upper ;
   g:scope ?scope ; g:timing ?timing ; g:conditions ?conditions ; g:exceptions ?exceptions ;
   g:evidence ?e .
 ?e g:source ?source ; g:section ?section ; g:page ?page ; g:block ?block ;
    g:start ?start ; g:end ?end ; g:quote ?quote ; g:document ?document ; g:parse ?parse ; g:uid ?uid .
}}
"""
    )


def approved(root):
    raw = (root / "handoff/draft.json").read_bytes()
    require(sha256(raw).hexdigest() == CONFIRMED, "outside owner confirmation")
    draft = json.loads(raw)
    c, u = inputs(root, False)
    physical(u)
    target = draft["target"]
    require(
        target["dataset"] == "modeling"
        and target["candidate_id"] == c["candidate_id"]
        and target["snapshot_id"] == c["snapshot_id"]
        and len(draft["proposals"]) == 2,
        "mixed versions",
    )
    return c, u, draft["proposals"]


def extract(p, c, u):
    b = p["binding"]
    check_plan(b, u)
    uid = b["unit_id"]
    r = u[uid]
    require(
        ready(r) and all(ready(u[d["unit_id"]]) for d in b["dependencies"]), "not ready"
    )
    reviewed = c["approved"]
    require(
        set(b["requires"])
        <= {identity(x) for group in reviewed.values() for x in group},
        "unreviewed term",
    )
    q = b["quantity"]

    def rule(group, token):
        matches = [
            x
            for x in reviewed[group]
            if x["token"] == token and digest(x["scope"]) == c["unit_scopes"][uid]
        ]
        require(len(matches) == 1, "missing scoped numeric rule")
        return matches[0]

    interval = normalize(
        rule("value_normalization", q["operator"]),
        rule("unit_rules", q["unit"]),
        q["dimension"],
        q["values"],
    )
    (anchor,) = p["anchors"]
    require(anchor in r["unit"]["sources"], "anchor drift")
    evidence = {
        "@id": make_id("row", uid, b["span"]),
        "@type": "Evidence",
        "source": r["filename"],
        "document": r["document_sha256"],
        "parse": r["result_sha256"],
        "uid": uid,
        "section": p["expected_answer"]["section"],
        "page": anchor["physical_page"],
        "block": anchor["block"],
        "start": b["span"][0],
        "end": b["span"][1],
        "quote": b["raw"],
    }
    key = p["condition_key"]
    fact = {
        "@id": make_id("assertion", b["id"], key),
        "@type": "Deviation",
        **{k: "g:t" + v for k, v in zip(LINKS[:3], key[:3], strict=True)},
        "applies": ["g:t" + v for _, v in key[4]],
        "scope": b["scope"],
        "timing": b["qualifiers"][1],
        "conditions": b["condition_state"],
        "exceptions": b["exception_state"],
        "unit": q["unit"],
        "evidence": evidence["@id"],
        "rawValue": b["value"],
        **{
            k: interval[k] for k in ("lower", "upper", "include_lower", "include_upper")
        },
    }
    # Turtle emits integral xsd:decimal values with a decimal point.
    for field in ("lower", "upper"):
        if "." not in fact[field]:
            fact[field] += ".0"
    return fact, evidence


def build(root, out):
    c, u, ps = approved(root)
    out.mkdir(mode=0o700)

    def save(name, data):
        (out / name).write_text(
            data
            if isinstance(data, str)
            else json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf8",
        )

    schema = (
        PREFIX
        + "g:Term a owl:Class . g:Deviation a owl:Class . g:Evidence a owl:Class .\n"
    )
    schema += "".join(f"g:{k} a owl:ObjectProperty .\n" for k in LINKS)
    schema += "".join(
        f"g:{k} a owl:DatatypeProperty ; rdfs:range xsd:{v} .\n"
        for k, v in TYPES.items()
    )
    save("schema.ttl", schema)
    save("context.jsonld", {"@context": CONTEXT})
    save("shapes.ttl", SHAPES)
    nodes = [
        {
            "@id": "g:t" + t["elem_id"],
            "@type": "Term",
            "label": t["label"],
            "kind": t["kind"],
        }
        for t in c["approved"]["terms"]
    ]
    queries = {f"CQ-{i:02}": query(p["condition_key"]) for i, p in enumerate(ps, 1)}
    for cq, sparql in queries.items():
        save(cq + ".rq", sparql)
    for p in ps:
        nodes.extend(extract(p, c, u))
    g = Graph().parse(data=schema, format="turtle")
    g.parse(data=json.dumps({"@context": CONTEXT, "@graph": nodes}), format="json-ld")
    for name, fmt in [
        ("draft.ttl", "turtle"),
        ("draft.rdf", "xml"),
        ("draft.jsonld", "json-ld"),
    ]:
        opts = (
            {"context": CONTEXT, "use_native_types": False} if fmt == "json-ld" else {}
        )
        g.serialize(destination=out / name, format=fmt, **opts)
        require(
            isomorphic(g, Graph().parse(out / name, format=fmt)),
            "serialization drift " + name,
        )
    ok, _, report = validate(g, shacl_graph=Graph().parse(data=SHAPES, format="turtle"))
    save("shacl.txt", report)
    require(ok, "SHACL violation")
    store = Store()
    store.load(path=out / "draft.ttl", format=RdfFormat.TURTLE)
    results = {}
    for (cq, sparql), p in zip(queries.items(), ps, strict=True):
        rows = store.query(sparql)
        cols = rows.variables
        (row,) = list(rows)
        got = {v.value: row[v].value for v in cols}
        ans = p["expected_answer"]
        expected = ans["deviation_mm"]
        b = p["binding"]
        require(
            all(
                got[k] == str(expected[k]).lower()
                for k in ("lower", "upper", "include_lower", "include_upper")
            )
            and got["unit"] == "mm"
            and got["quote"] == ans["verbatim"]
            and got["uid"] == b["unit_id"]
            and got["source"] == ans["source"]
            and got["quote"]
            == u[got["uid"]]["source_text"][int(got["start"]) : int(got["end"])]
            and [got["scope"], got["timing"]] == b["qualifiers"],
            "answer or evidence mismatch",
        )
        results[cq] = {"question": p["question"], "key": p["condition_key"], **got}
    save(
        "results.json",
        {
            "state": "isolated-draft",
            "confirmation": CONFIRMED,
            "snapshot": c["snapshot_id"],
            "candidate": c["candidate_id"],
            "answers": results,
        },
    )
    return results


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.root, args.output), ensure_ascii=False))
