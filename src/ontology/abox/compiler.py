"""Resolve O4 vocabulary and check extracted assertions before creating O1 records."""

import re
from collections import defaultdict
from datetime import date, datetime
from graphlib import TopologicalSorter
from unicodedata import normalize
from urllib.parse import urlsplit

from src.ontology.contracts import ABox, Axiom, Material, Record, TBox
from src.step1_ingest.processing.quality_gate import fingerprint


class Mention(Record):
    name: str
    aliases: tuple[str, ...]
    qualifier: str | None
    class_index: int
    quote: str


class Fact(Record):
    subject: int
    property_index: int
    target: int | None
    value: str | None
    quote: str


class Extraction(Record):
    unit: int
    mentions: tuple[Mention, ...]
    facts: tuple[Fact, ...]


class Response(Record):
    units: tuple[Extraction, ...]


def _get(rows, index):
    if not 0 <= index < len(rows):
        raise ValueError("unknown O5 index")
    return rows[index]


def _key(name):
    return " ".join(normalize("NFKC", name).split())


def _literal(kind, value):
    if not value.strip():
        raise ValueError("empty literal")
    if kind == "xsd:string":
        return
    if kind == "xsd:integer" and re.fullmatch(r"[+-]?[0-9]+", value):
        return
    if kind == "xsd:decimal" and re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value
    ):
        return
    if kind == "xsd:boolean" and value in {"true", "false", "0", "1"}:
        return
    if kind == "xsd:date" and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        date.fromisoformat(value)
        return
    if kind == "xsd:dateTime" and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))?",
        value,
    ):
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return
    if kind == "xsd:anyURI" and not re.search(
        r'[\s<>"{}|\\^\x00-\x1f]|%(?![0-9A-Fa-f]{2})', value
    ):
        uri = urlsplit(value)
        if uri.scheme and (
            uri.netloc or (uri.scheme not in {"http", "https"} and uri.path)
        ):
            return
    raise ValueError("invalid O5 literal")


class Vocabulary:
    def __init__(self, tbox: TBox):
        values = defaultdict(set)
        for a in tbox.items:
            values[a.subject, a.predicate].add(a.object)

        def one(node, predicate):
            items = values[node, predicate]
            if len(items) != 1:
                raise ValueError("missing or ambiguous O4 declaration")
            return next(iter(items))

        kinds = {s: one(s, p) for s, p in values if p == "rdf:type"}
        self.classes = sorted(s for s, k in kinds.items() if k == "owl:Class")
        if not self.classes:
            raise ValueError("no O4 classes")
        self.properties = sorted(
            s
            for s, k in kinds.items()
            if k in {"owl:ObjectProperty", "owl:DatatypeProperty"}
        )
        self.signature = {}
        self.maximum = {}
        graph = TopologicalSorter()
        for cls in self.classes:
            graph.add(cls)
            for parent in values[cls, "rdfs:subClassOf"]:
                if parent in self.classes:
                    graph.add(cls, parent)
                elif kinds.get(parent) == "owl:Restriction":
                    prop = one(parent, "owl:onProperty")
                    if prop not in self.properties or one(prop, "rdfs:domain") != cls:
                        raise ValueError("invalid O4 restriction")
                    if values[parent, "owl:maxCardinality"]:
                        self.maximum[prop] = int(one(parent, "owl:maxCardinality"))
                else:
                    raise ValueError("unknown superclass")
        self.types = {}
        for cls in graph.static_order():
            self.types[cls] = {cls}
            for parent in values[cls, "rdfs:subClassOf"]:
                self.types[cls].update(self.types.get(parent, ()))
        for prop in self.properties:
            domain, target = one(prop, "rdfs:domain"), one(prop, "rdfs:range")
            relation = kinds[prop] == "owl:ObjectProperty"
            if domain not in self.classes or not (
                target in self.classes
                if relation
                else target
                in {
                    "xsd:string",
                    "xsd:integer",
                    "xsd:decimal",
                    "xsd:boolean",
                    "xsd:date",
                    "xsd:dateTime",
                    "xsd:anyURI",
                }
            ):
                raise ValueError("invalid O4 signature")
            self.signature[prop] = domain, target, relation
        self.prompt = {
            "classes": [
                [
                    one(c, "rdfs:label"),
                    sorted(values[c, "skos:altLabel"]),
                    sorted(values[c, "skos:definition"]),
                    sorted(self.classes.index(p) for p in self.types[c] - {c}),
                ]
                for c in self.classes
            ],
            "properties": [
                [
                    one(p, "rdfs:label"),
                    self.classes.index(d),
                    self.classes.index(t) if r else t,
                ]
                for p, (d, t, r) in self.signature.items()
            ],
        }


def _ground(row, quote, *parts):
    if (
        not quote.strip()
        or quote not in row.unit.source_text
        or any(not s.strip() or s not in quote for s in parts)
    ):
        raise ValueError("ungrounded O5 assertion")
    start = row.unit.source_text.index(quote)
    end = start + len(quote)
    cursor = start
    for left, right in sorted(s.span for s in row.unit.sources):
        if row.unit.source_text[cursor : min(left, end)].strip():
            break
        cursor = max(cursor, right)
        if cursor >= end:
            return
    if row.unit.source_text[cursor:end].strip():
        raise ValueError("unlocated O5 quotation")


def compile_abox(vocab: Vocabulary, rows: list[tuple[Material, Extraction]]) -> ABox:
    # An explicit alias may align a short mention with a unique full name.
    # Never resolve competing owners by first occurrence.
    owners = defaultdict(set)

    def identity(row, m):
        cls = _get(vocab.classes, m.class_index)
        scope = row.release.document_sha256, cls, _key(m.qualifier or "")
        return scope, _key(m.name)

    for row, unit in rows:
        for m in unit.mentions:
            _ground(
                row,
                m.quote,
                m.name,
                *m.aliases,
                *(() if m.qualifier is None else (m.qualifier,)),
            )
            scope, name = identity(row, m)
            for alias in m.aliases:
                if _key(alias) != name:
                    owners[scope, _key(alias)].add(name)

    if any(len(names) > 1 for names in owners.values()):
        raise ValueError("ambiguous O5 alias")
    triples = defaultdict(set)
    counts = defaultdict(set)
    for row, unit in rows:

        def add(s, p, o, citation=row.citation):
            triples[s, p, o].add(citation)

        ids = []
        for m in unit.mentions:
            scope, name = identity(row, m)
            seen = set()
            while (scope, name) in owners:
                options = owners[scope, name]
                if name in seen:
                    raise ValueError("ambiguous O5 alias")
                seen.add(name)
                name = next(iter(options))
            node = "urn:o5:instance:" + fingerprint([scope, name])
            ids.append(node)
            add(node, "rdf:type", scope[1])
            for label in (m.name, *m.aliases):
                add(
                    node,
                    "rdfs:label" if _key(label) == name else "skos:altLabel",
                    label,
                )
        for f in unit.facts:
            m = _get(unit.mentions, f.subject)
            subject = ids[f.subject]
            prop = _get(vocab.properties, f.property_index)
            domain, target, relation = vocab.signature[prop]
            if domain not in vocab.types[vocab.classes[m.class_index]]:
                raise ValueError("O5 domain mismatch")
            if relation:
                if f.target is None or f.value is not None:
                    raise ValueError("expected object relation")
                other = _get(unit.mentions, f.target)
                if target not in vocab.types[vocab.classes[other.class_index]]:
                    raise ValueError("O5 range mismatch")
                obj = ids[f.target]
                _ground(row, f.quote, m.name, other.name)
            else:
                if f.target is not None or f.value is None:
                    raise ValueError("expected data property")
                obj = f.value
                _literal(target, obj)
                _ground(row, f.quote, m.name, obj)
            counts[subject, prop].add(obj)
            if (
                prop in vocab.maximum
                and len(counts[subject, prop]) > vocab.maximum[prop]
            ):
                raise ValueError("O5 maximum exceeded")
            add(subject, prop, obj)
    if not triples:
        raise ValueError("no grounded instances")
    return ABox(
        schema_version="1.0",
        stage="abox",
        items=tuple(
            Axiom(
                id="urn:o5:axiom:" + fingerprint(key),
                subject=key[0],
                predicate=key[1],
                object=key[2],
                evidence=tuple(sorted(refs, key=lambda c: c.model_dump_json())),
            )
            for key, refs in sorted(triples.items())
        ),
    )
