"""Checks for the O4/O5 profile. No RDF parsers, external resolution or inference I/O."""

import re
from collections import defaultdict
from datetime import date, datetime
from graphlib import CycleError, TopologicalSorter
from urllib.parse import urlsplit

from src.step1_ingest.processing.quality_gate import fingerprint

TYPE = "rdf:type"
LABEL = "rdfs:label"
ALT = "skos:altLabel"
DEF = "skos:definition"
SOURCE = "o4:sourceTerm"
COVER = "o4:coversCQ"
SUB = "rdfs:subClassOf"
DOMAIN = "rdfs:domain"
RANGE = "rdfs:range"
ON = "owl:onProperty"
MIN = "owl:minCardinality"
MAX = "owl:maxCardinality"
CLASS = "owl:Class"
OBJ = "owl:ObjectProperty"
DATA = "owl:DatatypeProperty"
REST = "owl:Restriction"
PROFILE = {
    CLASS: ("class", {TYPE, LABEL, ALT, DEF, SOURCE, SUB, COVER}),
    OBJ: ("property", {TYPE, LABEL, DOMAIN, RANGE, COVER}),
    DATA: ("property", {TYPE, LABEL, DOMAIN, RANGE, COVER}),
    REST: ("restriction", {TYPE, ON, MIN, MAX}),
}
DATATYPES = {
    "xsd:" + k
    for k in ("string", "integer", "decimal", "boolean", "date", "dateTime", "anyURI")
}


def literal(kind, value):
    if not value.strip():
        return False
    if kind == "xsd:string":
        return True
    if kind == "xsd:boolean":
        return value in {"true", "false", "0", "1"}
    if kind == "xsd:integer":
        return bool(re.fullmatch(r"[+-]?[0-9]+", value))
    if kind == "xsd:decimal":
        return bool(re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value))
    try:
        if kind == "xsd:date" and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            date.fromisoformat(value)
            return True
        if kind == "xsd:dateTime" and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-5][0-9]:[0-5][0-9](?:\.[0-9]+)?(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))?",
            value,
        ):
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            return True
        if kind == "xsd:anyURI" and not re.search(
            r'[\s<>"{}|\\^\x00-\x1f]|%(?![0-9A-Fa-f]{2})', value
        ):
            uri = urlsplit(value)
            return bool(
                uri.scheme
                and (uri.netloc or (uri.scheme not in {"http", "https"} and uri.path))
            )
    except ValueError:
        pass
    return False


class Index:
    def __init__(self, box, prefix, error):
        self.rows = defaultdict(dict)
        self.nodes = {}
        self.error = error
        for a in box.items:
            s, p, o = a.subject, a.predicate, a.object
            if a.id != prefix + fingerprint((s, p, o)):
                error(a, "axiom_identity")
            if o in self.rows[s, p]:
                error(a, "duplicate_triple")
            self.rows[s, p][o] = a
            self.nodes.setdefault(s, a)

    def values(self, s, p):
        return self.rows.get((s, p), {})

    def one(self, s, p):
        values = self.values(s, p)
        if len(values) != 1:
            self.error(self.nodes[s], "expected_one_" + p)
            return None
        return next(iter(values))


def closure(parents):
    result = {}
    for node in TopologicalSorter(parents).static_order():
        result[node] = {node}.union(*(result[p] for p in parents.get(node, ())))
    return result


def bounds(low, high, count):
    if high is not None and count > high:
        return "above_maximum"
    if count < low:
        return "below_minimum"


def inspect_graph(terms, questions, tbox, abox, error):
    t = Index(tbox, "urn:o4:axiom:", error)
    a = Index(abox, "urn:o5:axiom:", error)
    kinds = {s: t.one(s, TYPE) for s in t.nodes}
    classes = {s for s, k in kinds.items() if k == CLASS}
    props = {s for s, k in kinds.items() if k in (OBJ, DATA)}
    restrictions = {s for s, k in kinds.items() if k == REST}
    parents = {s: set() for s in sorted(classes)}
    owners = defaultdict(set)
    sources = defaultdict(set)
    covered = defaultdict(set)
    domains, ranges = {}, {}
    term_map = {i.id: i for i in terms.items}
    cq_map = {i.id: i for i in questions.items}

    for s, k in kinds.items():
        if k not in PROFILE:
            error(t.nodes[s], "unknown_declaration")
            continue
        if not s.startswith("urn:o4:" + PROFILE[k][0] + ":"):
            error(t.nodes[s], "resource_kind")
        if k != REST:
            t.one(s, LABEL)
        if k == CLASS and (not t.values(s, SOURCE) or not t.values(s, DEF)):
            error(t.nodes[s], "incomplete_class")
        if s in props:
            domains[s], ranges[s] = t.one(s, DOMAIN), t.one(s, RANGE)
            if domains[s] not in classes or ranges[s] not in (
                classes if k == OBJ else DATATYPES
            ):
                error(t.nodes[s], "invalid_signature")

    for row in tbox.items:
        s, p, o = row.subject, row.predicate, row.object
        if kinds[s] not in PROFILE or p not in PROFILE[kinds[s]][1]:
            error(row, "illegal_predicate")
        elif p == SUB:
            if o in classes:
                parents[s].add(o)
            elif o in restrictions:
                owners[o].add(s)
            else:
                error(row, "unknown_parent")
        elif p == SOURCE:
            sources[o].add(s)
            term = term_map.get(o)
            if (
                not term
                or term.definition not in t.values(s, DEF)
                or not set(term.evidence) <= set(row.evidence)
            ):
                error(row, "source_term_mismatch")
        elif p == COVER:
            q = cq_map.get(o)
            declaration = next(iter(t.values(s, TYPE).values()), None)
            if (
                not q
                or not declaration
                or set(q.evidence).union(declaration.evidence) != set(row.evidence)
            ):
                error(row, "cq_evidence_mismatch")
            covered[o].add(s)
            if s in props:
                covered[o].update([domains[s], ranges[s]])
    for term in terms.items:
        if len(sources[term.id]) != 1:
            error(term, "term_mapping")
    for q in questions.items:
        if not covered[q.id] or any(
            not sources[i] or not sources[i] <= covered[q.id] for i in q.term_ids
        ):
            error(q, "cq_coverage")
    try:
        ancestors = closure(parents)
    except CycleError as exc:
        error(t.nodes[exc.args[1][0]], "subclass_cycle")
        ancestors = {s: {s} for s in classes}

    limits = defaultdict(dict)
    for r in sorted(restrictions):
        prop = t.one(r, ON)
        if prop not in props or owners[r] != {domains[prop]}:
            error(t.nodes[r], "restriction_scope")
            continue
        low, high = 0, None
        for pred in (MIN, MAX):
            if t.values(r, pred):
                value = t.one(r, pred)
                if not value or not re.fullmatch("[0-9]{1,100}", value):
                    error(t.nodes[r], "invalid_bound")
                elif pred == MIN:
                    low = int(value)
                else:
                    high = int(value)
        group = limits[domains[prop]]
        if (
            prop in group
            or not (t.values(r, MIN) or t.values(r, MAX))
            or (high is not None and low > high)
        ):
            error(t.nodes[r], "invalid_restriction")
        group[prop] = (low, high, r)

    types = {}
    for s, node in a.nodes.items():
        cls = a.one(s, TYPE)
        a.one(s, LABEL)
        if not s.startswith("urn:o5:instance:") or cls not in classes:
            error(node, "invalid_instance")
        types[s] = ancestors.get(cls, set())
    for row in abox.items:
        s, p, o = row.subject, row.predicate, row.object
        if p in {LABEL, ALT, TYPE}:
            continue
        if p not in props:
            error(row, "undeclared_property")
        elif domains[p] not in types[s]:
            error(row, "domain")
        elif kinds[p] == OBJ and ranges[p] not in types.get(o, set()):
            error(row, "object_range")
        elif kinds[p] == DATA and not literal(ranges[p], o):
            error(row, "datatype_range")
    for s, lineage in types.items():
        for cls in sorted(lineage):
            for prop, (low, high, r) in limits[cls].items():
                failure = bounds(low, high, len(a.values(s, prop)))
                if failure:
                    error(a.nodes[s], failure, t.nodes[r], *a.values(s, prop).values())
    return t, a
