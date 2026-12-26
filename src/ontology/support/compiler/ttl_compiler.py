import re
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from pyoxigraph import Literal, NamedNode, RdfFormat, Triple

from src.ontology.export import _roundtrip

from ..ir.base import EvidenceIntegrityError, fingerprint, identifier
from ..ir.config_store import encode
from ..ir.repository import OntologyIRRepository
from .precheck import precheck

NS = {
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "skos": "http://www.w3.org/2004/02/skos/core#",
}


def serialize(rows, slug, version, skeleton_digest, rules_digest, preview):
    ns = dict(NS, ont=f"urn:ontology:{slug}:")
    triples = set()

    def iri(key):
        prefix, sep, name = key.partition(":")
        return NamedNode(ns[prefix] + name if sep else ns["ont"] + key)

    def add(s, p, o):
        triples.add(Triple(iri(s), iri(p), iri(o) if isinstance(o, str) else o))

    head = identifier("ontology", slug, version, skeleton_digest, rules_digest, preview)
    add(head, "rdf:type", "owl:Ontology")
    add(head, "owl:versionInfo", Literal(version))
    add(head, "ont:skeletonDigest", Literal(skeleton_digest))
    add(head, "ont:rulesDigest", Literal(rules_digest))
    if preview:
        add(head, "ont:isDraftPreview", Literal(True))
    add("ont:hasEvidence", "rdf:type", "owl:AnnotationProperty")
    for row in rows:
        key, p = row.id, row.payload
        for ev in row.evidence_ids:
            add(key, "ont:hasEvidence", ev)
        add(key, "rdfs:label", Literal(row.label, language="zh"))
        add(key, "skos:definition", Literal(row.definition, language="zh"))
        for alias in row.aliases:
            add(key, "skos:altLabel", Literal(alias, language="zh"))
        if row.type == "class":
            add(key, "rdf:type", "owl:Class")
            for parent in p.parent_ids:
                add(key, "rdfs:subClassOf", parent)
            for other in p.disjoint_with:
                add(key, "owl:disjointWith", other)
        elif row.type == "axiom":
            if p.axiom_kind == "subclass_restriction":
                add(p.subject_id, "rdfs:subClassOf", key)
                add(key, "rdf:type", "owl:Restriction")
                add(key, "owl:onProperty", p.on_property_id)
                for name, value in (
                    ("min", p.min_cardinality),
                    ("max", p.max_cardinality),
                ):
                    if value is not None:
                        add(
                            key,
                            "owl:" + name + "Cardinality",
                            Literal(str(value), datatype=iri("xsd:nonNegativeInteger")),
                        )
            else:
                pred = (
                    "owl:disjointWith"
                    if p.axiom_kind == "disjoint"
                    else "owl:equivalentClass"
                )
                add(p.subject_id, pred, p.object_id)
                add(key, "rdf:type", "owl:Axiom")
                add(key, "owl:annotatedSource", p.subject_id)
                add(key, "owl:annotatedProperty", pred)
                add(key, "owl:annotatedTarget", p.object_id)
        else:
            for domain in p.domain_ids:
                add(key, "rdfs:domain", domain)
            if row.type == "object_property":
                add(key, "rdf:type", "owl:ObjectProperty")
                for target in p.range_ids:
                    add(key, "rdfs:range", target)
                if p.inverse_of:
                    add(key, "owl:inverseOf", p.inverse_of)
                for feature in p.characteristics:
                    add(key, "rdf:type", "owl:" + feature.title() + "Property")
            else:
                add(key, "rdf:type", "owl:DatatypeProperty")
                add(key, "rdfs:range", p.xsd_datatype)
    lines = [f"@prefix {k}: <{v}> ." for k, v in ns.items()]
    lines.extend(sorted(str(t) + " ." for t in triples))
    blob = ("\n".join(lines) + "\n").encode()
    _roundtrip(blob, RdfFormat.TURTLE, triples)
    return blob, len(triples)


def compile_ttl(
    repo: OntologyIRRepository,
    root,
    *,
    project_slug,
    version,
    build_id,
    skeleton_digest,
    rules_digest,
    include_draft_preview=False,
):
    for value in (project_slug, build_id):
        if (
            not re.fullmatch(r"[\w-][\w.-]*", value)
            or value.lower() == "preview"
            or value.endswith(".")
        ):
            raise ValueError("invalid slug/build")
    if not all(
        re.fullmatch("[a-f0-9]{64}", d) for d in (skeleton_digest, rules_digest)
    ):
        raise ValueError("invalid config digest")
    preview = include_draft_preview
    rows, excluded = precheck(repo, preview)
    configs = repo.active_configs()
    if not configs and not preview:
        raise ValueError("formal compilation requires approved O2 configuration")
    if configs:
        if set(configs) != {"scope", "skeleton", "extraction_rules"}:
            raise ValueError("incomplete O2 configuration")
        scope, sk, rules = (
            configs[k] for k in ("scope", "skeleton", "extraction_rules")
        )
        if (
            scope.project_slug != project_slug
            or sk.scope_digest != scope.config_digest
            or rules.skeleton_digest != sk.config_digest
            or sk.config_digest != skeleton_digest
            or rules.config_digest != rules_digest
        ):
            raise ValueError("unbound config digests")
        if not preview and any(c.review_status == "draft" for c in configs.values()):
            raise ValueError("draft configuration")
        eligible = {
            (d.document_sha256, d.result_sha256, d.m7_status)
            for d in scope.documents.drafting
            if preview or d.release_eligibility == "formal_eligible"
        }
        evidence = {
            e.id: (e.document_sha256, e.result_sha256, e.m7_status)
            for e in repo.iter_evidences()
        }
        for row in rows:
            if (
                row.derivation.skeleton_version != sk.version
                or row.derivation.rules_version not in (None, rules.version)
            ):
                raise ValueError("stale derivation " + row.id)
            if any(evidence[key] not in eligible for key in row.evidence_ids):
                raise EvidenceIntegrityError("outside drafting scope " + row.id)
    blob, count = serialize(
        rows, project_slug, version, skeleton_digest, rules_digest, preview
    )
    folder = Path(root) / "compiled"
    if preview:
        folder = folder / "preview"
    name = "ontology.preview.ttl" if preview else "ontology.ttl"
    path = folder / build_id
    manifest = {
        "project_slug": project_slug,
        "version": version,
        "preview": preview,
        "skeleton_digest": skeleton_digest,
        "rules_digest": rules_digest,
        "input_digest": fingerprint([r.model_dump(mode="json") for r in rows]),
        "element_count": len(rows),
        "excluded": excluded,
        "excluded_count": len(excluded),
        "triple_count": count,
        "roundtrip": True,
        "file": name,
        "bytes": len(blob),
        "sha256": sha256(blob).hexdigest(),
    }
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp) / "output"
        stage.mkdir()
        (stage / name).write_bytes(blob)
        (stage / "compile_manifest.json").write_bytes(encode(manifest))
        stage.rename(path)
    return path / name
