"""O4/O5 wire terms to an RDF graph with per-axiom provenance."""

import json

from pyoxigraph import Literal, NamedNode, Triple

from src.step1_ingest.processing.quality_gate import fingerprint

VERSION = "o7-1.0"
NS = {
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "o4": "urn:o4:",
    "o7": "urn:o7:",
}
TEXT = {
    "rdfs:label",
    "skos:altLabel",
    "skos:definition",
    "o4:sourceTerm",
    "o4:coversCQ",
}
BOUNDS = {"owl:minCardinality", "owl:maxCardinality"}
LINKS = {"rdf:type", "rdfs:subClassOf", "rdfs:domain", "rdfs:range", "owl:onProperty"}
RANGES = {
    "xsd:" + name
    for name in (
        "string",
        "boolean",
        "integer",
        "decimal",
        "date",
        "dateTime",
        "anyURI",
    )
}


def iri(value):
    prefix, _, local = value.partition(":")
    return NamedNode(NS[prefix] + local if prefix in NS else value)


def object_node(predicate, value, kinds, ranges):
    if predicate in TEXT:
        return Literal(value)
    if predicate in LINKS or kinds.get(predicate) == "owl:ObjectProperty":
        return iri(value)
    if predicate in BOUNDS:
        if not value.isascii() or not value.isdecimal():
            raise ValueError("invalid cardinality")
        return Literal(value, datatype=iri("xsd:nonNegativeInteger"))
    if (
        kinds.get(predicate) == "owl:DatatypeProperty"
        and ranges.get(predicate) in RANGES
    ):
        return Literal(value, datatype=iri(ranges[predicate]))
    raise ValueError("unknown predicate or missing datatype")


def _index(box, predicate):
    result = {}
    for item in box.items:
        if item.predicate != predicate:
            continue
        if result.setdefault(item.subject, item.object) != item.object:
            raise ValueError("ambiguous property schema")
    return result


def _json(value):
    return Literal(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )


def evidence_node(citation):
    return iri("urn:o7:evidence:" + fingerprint(citation.model_dump(mode="json")))


def source_triples(material):
    node = evidence_node(material.citation)
    yield Triple(
        node, iri("o7:citation"), _json(material.citation.model_dump(mode="json"))
    )
    yield Triple(
        node,
        iri("o7:sources"),
        _json([source.model_dump(mode="json") for source in material.unit.sources]),
    )


def graph(context):
    terms, questions, tbox, abox, validation = context.previous
    kinds = _index(tbox, "rdf:type")
    ranges = _index(tbox, "rdfs:range")
    triples = set()

    def add(subject, predicate, obj):
        triples.add(Triple(subject, iri(predicate), obj))

    ontology = iri(
        "urn:o7:ontology:"
        + fingerprint([doc.document_sha256 for doc in context.request.documents])
    )
    add(ontology, "rdf:type", iri("owl:Ontology"))
    add(ontology, "owl:versionIRI", iri("urn:o7:version:" + context.build_id))
    add(ontology, "owl:versionInfo", Literal(context.build_id))
    add(ontology, "o7:exporter", Literal(VERSION))
    for name, record in (
        ("request", context.request),
        ("terms", terms),
        ("cq", questions),
        ("validation", validation),
    ):
        add(ontology, "o7:" + name, _json(record.model_dump(mode="json")))

    citations = set(validation.evidence)
    for stage in context.previous:
        for item in stage.items:
            citations.update(item.evidence)
    refs = []
    for material in context.materials:
        if material.citation in citations:
            refs.append(material.citation)
            triples.update(source_triples(material))
            add(ontology, "o7:evidence", evidence_node(material.citation))
    if set(refs) != citations:
        raise PermissionError("unknown citation")

    seen = set()
    for box in (tbox, abox):
        for ax in box.items:
            node = iri(ax.id)
            if node in seen:
                raise ValueError("duplicate axiom IRI")
            seen.add(node)
            subject, predicate = iri(ax.subject), iri(ax.predicate)
            obj = object_node(ax.predicate, ax.object, kinds, ranges)
            triples.add(Triple(subject, predicate, obj))
            add(node, "rdf:type", iri("owl:Axiom"))
            add(node, "owl:annotatedSource", subject)
            add(node, "owl:annotatedProperty", predicate)
            add(node, "owl:annotatedTarget", obj)
            add(node, "o7:stage", Literal(box.stage))
            for citation in ax.evidence:
                add(node, "o7:evidence", evidence_node(citation))
    for predicate in {t.predicate for t in triples}:
        if predicate.value.startswith(("urn:o7:", NS["skos"])) or predicate in (
            iri("o4:sourceTerm"),
            iri("o4:coversCQ"),
        ):
            add(predicate, "rdf:type", iri("owl:AnnotationProperty"))
    return triples, tuple(refs)
