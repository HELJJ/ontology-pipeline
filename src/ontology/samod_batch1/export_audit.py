"""Read the three release serializations against the reviewed Batch 1 ABox."""

from collections import defaultdict
from dataclasses import dataclass, field
from functools import cache

import pyoxigraph as ox

from .builder import OWL_NS, RDF_NS, RDFS_NS, SKOS_NS, XSD_NS, SamodBatch1Bundle
from .grounding import CQ_IDS, rules
from .models import ONT_NAMESPACE, make_id
from .source_lock import BRANCH_IDS, ENTITIES

_SCHEMA_PREDICATES = {
    ox.NamedNode(ns + name)
    for ns, names in (
        (RDF_NS, ("type",)),
        (RDFS_NS, ("domain", "label", "range", "subClassOf")),
        (OWL_NS, ("disjointWith", "versionInfo")),
        (SKOS_NS, ("altLabel", "definition")),
        (
            ONT_NAMESPACE,
            (
                "batchTag",
                "coversCQ",
                "hasEvidence",
                "isExperimental",
                "releaseStage",
                "rulesDigest",
                "rulesVersion",
                "skeletonAnchor",
                "skeletonDigest",
                "skeletonVersion",
            ),
        ),
    )
    for name in names
}

_ALIASES = {
    "拱墙混凝土配合比设计": "拱墙混凝土配合比",
    "硅粉等掺和料": "掺和料",
    "减水剂等外加剂": "外加剂",
    "拱墙衬砌模板台车的长度": "台车长度",
    "钢筋安装": "钢筋安装过程",
}


def _iri(key: str) -> ox.NamedNode:
    return ox.NamedNode(ONT_NAMESPACE + key)


@cache
def _reviewed_abox():
    """No bundle, compiler, or exported triples participate in the expected values."""
    owners = defaultdict(set)
    subjects = defaultdict(set)
    facts = set()
    labels = {eid: (label, cls) for label, (eid, _, cls) in ENTITIES.items()}
    for code, clause in rules().items():
        for kind, sid, pid, oid, value, xsd in clause.facts:
            if kind == "object":
                term = _iri(oid)
            else:
                # Match the RDF term, including lexical form, term kind and datatype.
                lexical = str(value).lower() if isinstance(value, bool) else str(value)
                term = ox.Literal(
                    lexical, datatype=ox.NamedNode(XSD_NS + xsd.removeprefix("xsd:"))
                )
            fact = ox.Quad(_iri(sid), _iri(pid), term)
            facts.add(fact)
            owners[fact].add(code)
        for role, (eid, ref) in clause.nodes.items():
            subject = _iri(eid)
            subjects[subject].add(code)
            label, cls = labels[eid]
            links = [
                (
                    ox.NamedNode(RDF_NS + "type"),
                    ox.NamedNode(OWL_NS + "NamedIndividual"),
                ),
                (ox.NamedNode(RDF_NS + "type"), _iri(cls)),
                (ox.NamedNode(RDFS_NS + "label"), ox.Literal(label, language="zh")),
                (_iri("hasEvidence"), _iri(ref.evidence_id)),
            ]
            if label in _ALIASES:
                links.append(
                    (
                        ox.NamedNode(SKOS_NS + "altLabel"),
                        ox.Literal(_ALIASES[label], language="zh"),
                    )
                )
            # The isolated A101 subgraph has evidence, but no active CQ.
            if role not in {"special", "isolated", "ceiling"}:
                links.append((_iri("coversCQ"), ox.Literal(CQ_IDS[code])))
            for predicate, obj in links:
                owners[ox.Quad(subject, predicate, obj)].add(code)
        for branch, (eid, _) in clause.branches.items():
            link = ox.Quad(
                _iri(eid), _iri("conditionNodeId"), ox.Literal(BRANCH_IDS[code, branch])
            )
            owners[link].add(code)
    if len(facts) != 96:
        raise ValueError("Incomplete Batch 1 reference facts")
    return owners, subjects, facts


@dataclass
class ExportAudit:
    graphs: dict[str, set[ox.Quad]] = field(default_factory=dict)
    parse_errors: list[str] = field(default_factory=list)
    errors: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    matched: dict[str, int] = field(default_factory=dict)


def read_exports(bundle: SamodBatch1Bundle) -> ExportAudit:
    """Keep graph names and RDF term identity. Only schema/header statements are excluded."""
    audit = ExportAudit()
    owners, subjects, facts = _reviewed_abox()
    schema = {
        ox.NamedNode(x.iri)
        for x in (
            *bundle.classes,
            *bundle.object_properties,
            *bundle.datatype_properties,
        )
    }
    schema.update(_iri(c.skeleton_anchor_id) for c in bundle.classes)
    schema.update(
        _iri(k)
        for k in (
            "hasEvidence",
            "coversCQ",
            "conditionNodeId",
            "skeletonAnchor",
            "releaseStage",
            "batchTag",
        )
    )
    meta = bundle.metadata
    schema.add(
        _iri(
            make_id("ontology", meta.project_slug, meta.batch_tag, meta.skeleton_digest)
        )
    )
    for name, fmt, text in (
        ("ttl", ox.RdfFormat.TURTLE, bundle.ttl_text),
        ("owl", ox.RdfFormat.RDF_XML, bundle.owl_text),
        ("jsonld", ox.RdfFormat.JSON_LD, bundle.jsonld_text),
    ):
        try:
            graph = set(ox.parse(text.encode("utf-8"), format=fmt))
        except (SyntaxError, ValueError, OSError) as exc:
            audit.parse_errors.append(f"{name}:{exc}")
            for code in CQ_IDS:
                audit.errors[code].append(f"{name}:unreadable")
            continue
        audit.graphs[name] = graph
        audit.matched[name] = len(facts & graph)
        for quad in sorted(owners.keys() - graph, key=str):
            for code in sorted(owners[quad]):
                audit.errors[code].append(f"{name}:missing:{quad}")
        extras = [
            q
            for q in graph - owners.keys()
            if q.subject not in schema
            or q.subject in subjects
            or q.predicate not in _SCHEMA_PREDICATES
            or q.object in subjects
        ]
        for quad in sorted(extras, key=str):
            codes = subjects.get(quad.subject) or subjects.get(quad.object) or {"batch"}
            for code in sorted(codes):
                audit.errors[code].append(f"{name}:extra:{quad}")
    return audit
