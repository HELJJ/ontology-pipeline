"""O4 structural proposal and checked compilation to O1 axioms."""

from collections import defaultdict
from graphlib import TopologicalSorter
from typing import Literal
from unicodedata import normalize

from src.ontology.contracts import Axiom, Questions, Record, TBox, Terms
from src.step1_ingest.processing.quality_gate import fingerprint


class Support(Record):
    term: int
    quote: str


class Edge(Record):
    child: int
    parent: int
    support: Support


class Property(Record):
    label: str
    domain: int
    target: int | None
    datatype: (
        Literal["string", "boolean", "integer", "decimal", "date", "dateTime", "anyURI"]
        | None
    )
    minimum: int | None
    maximum: int | None
    support: Support
    constraint_quote: str | None


class Coverage(Record):
    question: int
    terms: tuple[int, ...]
    properties: tuple[int, ...]


class Proposal(Record):
    synonyms: tuple[tuple[int, ...], ...]
    hierarchy: tuple[Edge, ...]
    properties: tuple[Property, ...]
    coverage: tuple[Coverage, ...]


def _key(value):
    return " ".join(normalize("NFKC", value).split())


def _get(rows, index):
    if not 0 <= index < len(rows):
        raise ValueError("dangling reference")
    return rows[index]


def _classes(terms, synonyms):
    # Only collapse equal definitions with a shared name automatically.
    graph = {i: set() for i in range(len(terms))}
    seen = {}
    for i, term in enumerate(terms):
        for name in (term.label, *term.aliases):
            j = seen.setdefault((_key(name), _key(term.definition)), i)
            graph[i].add(j)
            graph[j].add(i)
    for group in synonyms:
        if len(set(group)) < 2:
            raise ValueError("invalid synonym group")
        first = _get(terms, group[0])
        aliases = {_key(a) for a in first.aliases}
        for i in group[1:]:
            term = _get(terms, i)
            if not (
                _key(term.definition) == _key(first.definition)
                or aliases.intersection(_key(n) for n in (term.label, *term.aliases))
                or _key(first.label) in {_key(n) for n in term.aliases}
            ):
                raise ValueError("unsupported synonym merge")
            graph[group[0]].add(i)
            graph[i].add(group[0])
    classes = {}
    for i in graph:
        if i in classes:
            continue
        stack = [i]
        while stack:
            j = stack.pop()
            if j not in classes:
                classes[j] = "urn:o4:class:" + fingerprint(terms[i].id)
                stack.extend(graph[j])
    return [classes[i] for i in graph]


def _hierarchy(classes, edges):
    graph = TopologicalSorter()
    resolved = []
    for edge in edges:
        child, parent = _get(classes, edge.child), _get(classes, edge.parent)
        graph.add(child, parent)
        resolved.append((child, parent, edge.support))
    graph.prepare()
    return resolved


def _bounds(low, high):
    if any(n is not None and n < 0 for n in (low, high)) or (
        low is not None and high is not None and low > high
    ):
        raise ValueError("invalid cardinality")
    return {"owl:minCardinality": low, "owl:maxCardinality": high}


def _support(terms, source):
    term = _get(terms, source.term)
    if not source.quote.strip() or source.quote not in term.definition:
        raise ValueError("unsupported quotation")
    return term.evidence


def compile_tbox(terms: Terms, questions: Questions, plan: Proposal) -> TBox:
    """Inputs must be in the same ID order used in the prompt."""
    rows = terms.items
    classes = _classes(rows, plan.synonyms)
    facts = defaultdict(set)

    def add(subject, predicate, obj, evidence):
        facts[subject, predicate, obj].update(evidence)

    canonical = {}
    by_term = {}
    for term, cls in zip(rows, classes):
        by_term[term.id] = cls
        add(cls, "rdf:type", "owl:Class", term.evidence)
        add(cls, "o4:sourceTerm", term.id, term.evidence)
        add(cls, "skos:definition", term.definition, term.evidence)
        label = canonical.setdefault(cls, term.label)
        for name in (term.label, *term.aliases):
            add(
                cls,
                "rdfs:label" if name == label else "skos:altLabel",
                name,
                term.evidence,
            )

    def evidence(node):
        return facts[node, "rdf:type", "owl:Class"]

    for child, parent, source in _hierarchy(classes, plan.hierarchy):
        refs = evidence(child).union(evidence(parent), _support(rows, source))
        add(child, "rdfs:subClassOf", parent, refs)

    properties = []
    signatures = {}
    for prop in plan.properties:
        domain = _get(classes, prop.domain)
        if not _key(prop.label) or (prop.target is None) == (prop.datatype is None):
            raise ValueError("invalid property name or range")
        refs = evidence(domain).union(_support(rows, prop.support))
        if prop.target is not None:
            target = _get(classes, prop.target)
            refs.update(evidence(target))
            kind = "owl:ObjectProperty"
        else:
            target = "xsd:" + prop.datatype
            kind = "owl:DatatypeProperty"
        node = "urn:o4:property:" + fingerprint([domain, _key(prop.label)])
        signature = (target, prop.minimum, prop.maximum)
        if signatures.setdefault(node, signature) != signature:
            raise ValueError("conflicting property declarations")
        properties.append((node, domain, target, refs))
        add(node, "rdf:type", kind, refs)
        add(node, "rdfs:label", _key(prop.label), refs)
        add(node, "rdfs:domain", domain, refs)
        add(node, "rdfs:range", target, refs)
        for predicate, bound in _bounds(prop.minimum, prop.maximum).items():
            if bound is None:
                continue
            if (
                not prop.constraint_quote
                or not prop.constraint_quote.strip()
                or prop.constraint_quote not in prop.support.quote
            ):
                raise ValueError("missing constraint support")
            restriction = "urn:o4:restriction:" + fingerprint(node)
            add(domain, "rdfs:subClassOf", restriction, refs)
            add(restriction, "rdf:type", "owl:Restriction", refs)
            add(restriction, "owl:onProperty", node, refs)
            add(restriction, predicate, str(bound), refs)

    covered = set()
    for link in plan.coverage:
        q = _get(questions.items, link.question)
        if link.question in covered or not (link.terms or link.properties):
            raise ValueError("duplicate or empty CQ coverage")
        covered.add(link.question)
        nodes = {_get(classes, i) for i in link.terms}
        for i in link.properties:
            node, domain, target, refs = _get(properties, i)
            add(node, "o4:coversCQ", q.id, refs.union(q.evidence))
            nodes.add(domain)
            if target in canonical:
                nodes.add(target)
        if any(by_term.get(t) not in nodes for t in q.term_ids):
            raise ValueError("missing CQ term coverage")
        for cls in nodes:
            add(cls, "o4:coversCQ", q.id, evidence(cls).union(q.evidence))
    if len(covered) != len(questions.items):
        raise ValueError("uncovered CQ")

    return TBox(
        schema_version="1.0",
        stage="tbox",
        items=tuple(
            Axiom(
                id="urn:o4:axiom:" + fingerprint(triple),
                subject=triple[0],
                predicate=triple[1],
                object=triple[2],
                evidence=tuple(sorted(refs, key=lambda c: c.model_dump_json())),
            )
            for triple, refs in sorted(facts.items())
        ),
    )
